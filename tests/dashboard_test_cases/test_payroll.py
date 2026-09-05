"""
Payroll tab: scoping, period resolution, exceptions and the forecast.

The tests that matter most here are the two that would be invisible in the
browser. `test_totals_are_the_callers_slice_not_the_runs_own` is the one this
whole tab was designed around -- `PayrollRun` caches company-wide totals, they
are right there, and reading them would hand a location-scoped officer the whole
company's payroll under their own location's heading. And
`test_two_companies_are_not_summed` pins the refusal: pay periods do not
correspond across companies, so the honest answer is a prompt rather than an
addition.

Every money assertion is against what the model itself computed
(`record.net_salary`), never against the number the fixture passed in:
`PayrollRecord.save()` calls `recalculate_totals()`, so a fixture that asserted
its own input would be testing arithmetic the application never performs.
"""
import datetime as dt
from decimal import Decimal

from service_payroll.models import (
    ERPVoucherReference,
    PayPeriod,
    PayrollRecord,
    PayrollRun,
)

from .test_workspace_foundation import WorkspaceTestBase

SUMMARY = '/api/dashboard/payroll/summary/'
PERIODS = '/api/dashboard/payroll/periods/'
DEDUCTIONS = '/api/dashboard/payroll/deductions/'
EXCEPTIONS = '/api/dashboard/payroll/exceptions/'
FORECAST = '/api/dashboard/payroll/forecast/'

#: `WorkspaceTestBase.DAY` is Monday 6 July 2026. June is therefore the last
#: period that has started, which is what `resolve_period` should pick.
JUNE = (dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3))
MAY = (dt.date(2026, 5, 1), dt.date(2026, 5, 31), dt.date(2026, 6, 3))
JULY = (dt.date(2026, 7, 1), dt.date(2026, 7, 31), dt.date(2026, 8, 3))


class PayrollTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.june = self.period(self.alpha, *JUNE, name='June 2026')

    # -- fixtures ------------------------------------------------------

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        self._seq += 1
        return PayPeriod.objects.create(
            company=company, period_name=name or f'Period {self._seq}',
            start_date=start, end_date=end, payment_date=payment, status=status,
        )

    def payroll_run(self, period, status='PAID', locations=()):
        self._seq += 1
        created = PayrollRun.objects.create(
            company=period.company, pay_period=period,
            run_name=f'Run {self._seq}', status=status,
        )
        if locations:
            created.location.set(locations)
        return created

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        """
        One payroll record. Totals are the model's own.

        `regular_deductions` is a JSON blob, which is exactly why the providers
        cannot aggregate it in SQL -- the fixture writes it the way payroll does
        so the tests exercise the Python path rather than a simplified one.
        """
        return PayrollRecord.objects.create(
            payroll_run=run, employee=employee, base_salary=base,
            regular_deductions=deductions or {},
            is_paid=is_paid,
            payment_date=run.pay_period.payment_date if is_paid else None,
        )

    def granted(self, user=None, feature='payroll-reports'):
        user = user or self.alice
        self.grant(user, (feature, 'view'))
        return user

    # -- calling -------------------------------------------------------

    def get(self, url, user=None, **params):
        return self.api(user or self.alice).get(url, params)

    def payload(self, url, user=None, **params):
        response = self.get(url, user, **params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data['data']


class PermissionTest(PayrollTestBase):

    def test_neither_grant_means_no_access(self):
        self.assertEqual(self.get(SUMMARY).status_code, 403)

    def test_the_analyst_grant_opens_the_tab(self):
        self.granted(feature='payroll-reports')

        self.assertEqual(self.get(SUMMARY).status_code, 200)

    def test_the_operator_grant_opens_the_tab_too(self):
        """
        The person who runs payroll holds `payroll-run-management`, not
        `payroll-reports`. Gating on the report feature alone would blank the tab
        for exactly the person it is most useful to, which is the reason both are
        accepted.
        """
        self.granted(feature='payroll-run-management')

        self.assertEqual(self.get(SUMMARY).status_code, 200)

    def manifest_tabs(self):
        """
        The manifest is itself gated on `analytics:view`, so every caller in
        these two tests holds it. What varies is the payroll grant beside it.
        """
        self.grant(self.alice, ('analytics', 'view'))
        response = self.api(self.alice).get('/api/dashboard/manifest/')
        self.assertEqual(response.status_code, 200, response.data)
        return {tab['key'] for tab in response.data['tabs']}

    def test_the_tab_is_offered_to_the_operator_in_the_manifest(self):
        """The manifest and the endpoint must agree about who may see this."""
        self.granted(feature='payroll-run-management')

        self.assertIn('payroll', self.manifest_tabs())

    def test_the_tab_is_absent_without_either_grant(self):
        self.assertNotIn('payroll', self.manifest_tabs())


class ScopeTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()
        self.run_june = self.payroll_run(self.june)
        # Alice is at HQ. Bob is at the Annex, in the same company and the same
        # run -- the case a location filter has to be able to separate.
        self.bob = self.employee(self.alpha, self.alpha_annex)
        self.record(self.run_june, self.alice_employee, base=50000)
        self.record(self.run_june, self.bob, base=30000)
        # Alice's own grant is HQ-only; widen it so the unfiltered case can see
        # both and the filtered case can be shown to narrow.
        self.extend_scope(self.alice, locations=[self.alpha_annex])

    def test_totals_are_the_callers_slice_not_the_runs_own(self):
        """
        The whole reason this module computes from records.

        `PayrollRun.total_net_pay` caches the run's company-wide figure. A
        location-filtered caller reading it would be handed both employees'
        salaries under one location's heading -- which is bug 1 of the old HR
        dashboard, in a different table.
        """
        everyone = self.payload(SUMMARY)
        hq_only = self.payload(SUMMARY, company_location=self.alpha_hq.id)

        self.assertEqual(everyone['totals']['employees'], 2)
        self.assertEqual(hq_only['totals']['employees'], 1)
        self.assertNotEqual(everyone['totals']['net'], hq_only['totals']['net'])

    def test_the_filtered_total_is_that_employees_own_figure(self):
        alice_record = PayrollRecord.objects.get(employee=self.alice_employee)

        hq_only = self.payload(SUMMARY, company_location=self.alpha_hq.id)

        self.assertEqual(Decimal(hq_only['totals']['net']),
                         Decimal(alice_record.net_salary))

    def test_another_companys_payroll_is_never_included(self):
        beta_employee = self.employee(self.beta, self.beta_hq)
        beta_period = self.period(self.beta, *JUNE, name='June 2026 (Beta)')
        self.record(self.payroll_run(beta_period), beta_employee, base=99999)

        payload = self.payload(SUMMARY)

        self.assertEqual(payload['totals']['employees'], 2)
        self.assertEqual(payload['company']['id'], self.alpha.id)

    def test_a_cancelled_run_is_not_money_that_moved(self):
        cancelled = self.payroll_run(self.june, status='CANCELLED')
        self.record(cancelled, self.employee(self.alpha, self.alpha_hq), base=70000)

        payload = self.payload(SUMMARY)

        self.assertEqual(payload['totals']['employees'], 2)
        # The run itself is still reported: somebody cancelled it and that is a
        # fact about the period, unlike its records.
        statuses = {row['status'] for row in payload['runs']['by_status']}
        self.assertIn('CANCELLED', statuses)


class TwoCompaniesTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()
        self.extend_scope(self.alice, companies=[self.beta], locations=[self.beta_hq])

    def test_two_companies_are_not_summed(self):
        """
        Alpha's "June 2026" and Beta's "June 2026" are different periods that
        happen to share a name. Adding them produces a total for a period that
        does not exist, so the provider asks instead.
        """
        payload = self.payload(SUMMARY)

        self.assertTrue(payload['needs_company'])
        self.assertEqual(payload['company_count'], 2)

    def test_choosing_one_company_answers(self):
        payload = self.payload(SUMMARY, company=self.alpha.id)

        self.assertNotIn('needs_company', payload)
        self.assertEqual(payload['company']['id'], self.alpha.id)

    def test_every_widget_asks_the_same_question(self):
        """A tab where three tiles prompt and two show zero is incoherent."""
        for url in (SUMMARY, PERIODS, DEDUCTIONS, EXCEPTIONS, FORECAST):
            with self.subTest(url=url):
                self.assertTrue(self.payload(url).get('needs_company'), url)


class PeriodResolutionTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()
        self.may = self.period(self.alpha, *MAY, name='May 2026')
        self.july = self.period(self.alpha, *JULY, name='July 2026')

    def test_the_default_is_the_latest_period_payroll_actually_ran_in(self):
        """
        The rule that matters, and the one the first version got wrong.

        This company generates periods ahead of itself: July has started, and it
        is empty. Opening on July reports every employee as missing a payroll
        record -- true, useless, and alarming. June is where the money is.
        """
        self.record(self.payroll_run(self.june), self.alice_employee)

        payload = self.payload(SUMMARY)

        self.assertEqual(payload['period']['id'], self.june.id)

    def test_a_cancelled_run_does_not_make_a_period_the_default(self):
        """A cancelled run is not payroll having been run in that period."""
        self.record(self.payroll_run(self.june), self.alice_employee)
        self.payroll_run(self.july, status='CANCELLED')

        payload = self.payload(SUMMARY)

        self.assertEqual(payload['period']['id'], self.june.id)

    def test_a_period_with_a_live_and_a_cancelled_run_still_counts(self):
        """
        The reason this query is an `Exists` subquery rather than a chained
        `.exclude(payrollrun__status__in=...)`: excluding across a reverse
        foreign key drops the row when ANY related object matches, so a period
        somebody restarted -- one cancelled run, one live one -- would have been
        skipped over in favour of an older month.
        """
        self.record(self.payroll_run(self.june), self.alice_employee)
        self.payroll_run(self.july, status='CANCELLED')
        self.record(self.payroll_run(self.july, status='PAID'), self.alice_employee)

        payload = self.payload(SUMMARY)

        self.assertEqual(payload['period']['id'], self.july.id)

    def test_with_no_payroll_anywhere_it_falls_back_to_the_started_period(self):
        """
        A company running its first payroll should see the period it is working
        on rather than an empty screen.
        """
        payload = self.payload(SUMMARY)

        self.assertEqual(payload['period']['id'], self.july.id)

    def test_a_named_period_wins(self):
        payload = self.payload(SUMMARY, pay_period=self.may.id)

        self.assertEqual(payload['period']['name'], 'May 2026')

    def test_another_companys_period_is_rejected_not_ignored(self):
        """
        A 400 rather than an empty page. An empty page for a valid-looking id is
        indistinguishable from "that period has no payroll", which is itself a
        disclosure about another company.
        """
        beta_period = self.period(self.beta, *JUNE, name='Beta June')

        response = self.get(SUMMARY, pay_period=beta_period.id)

        self.assertEqual(response.status_code, 400)

    def test_a_company_with_no_periods_says_so(self):
        PayPeriod.objects.filter(company=self.alpha).delete()

        payload = self.payload(SUMMARY)

        self.assertFalse(payload['periods_exist'])
        self.assertIsNone(payload['period'])

    def test_the_selected_period_does_not_change_the_history(self):
        """
        The period selector is populated from this endpoint, so it must not move
        under the selection it is driving.
        """
        self.record(self.payroll_run(self.june), self.alice_employee)

        default = self.payload(PERIODS)
        chosen = self.payload(PERIODS, pay_period=self.may.id)

        self.assertEqual([row['id'] for row in default['periods']],
                         [row['id'] for row in chosen['periods']])
        self.assertEqual(chosen['selected_period_id'], self.may.id)


class CoverageTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()
        self.missed = self.employee(self.alpha, self.alpha_hq)
        self.record(self.payroll_run(self.june), self.alice_employee)

    def test_employees_with_no_record_are_counted(self):
        """
        The number no existing screen shows. A payroll that ran for 340 of 347
        people looks finished from every angle except this one.
        """
        payload = self.payload(SUMMARY, pay_period=self.june.id)

        self.assertEqual(payload['coverage']['expected'], 2)
        self.assertEqual(payload['coverage']['with_record'], 1)
        self.assertEqual(payload['coverage']['missing'], 1)

    def test_the_missing_employee_is_named(self):
        payload = self.payload(SUMMARY, pay_period=self.june.id)

        named = {row['employee_id'] for row in payload['coverage']['sample']}
        self.assertEqual(named, {self.missed.employee_id})

    def test_somebody_who_joined_after_the_period_is_not_missing(self):
        """
        The correction that matters on real data.

        Comparing a historical period against everyone employed *now* announced
        that 293 of 347 people were missing from June, because the company grew
        from 58 to 351 over the following two months. Nobody who joined in
        August was owed a June salary.
        """
        late = self.employee(self.alpha, self.alpha_hq)
        late.employee_joining_date = dt.date(2026, 8, 1)
        late.save()

        payload = self.payload(SUMMARY, pay_period=self.june.id)

        named = {row['employee_id'] for row in payload['coverage']['sample']}
        self.assertNotIn(late.employee_id, named)
        self.assertEqual(payload['coverage']['missing'], 1)

    def test_an_employee_with_no_joining_date_stays_counted(self):
        """
        A missing joining date cannot be shown to postdate the period, and it is
        itself a data gap worth surfacing. Dropping those rows would hide people
        from the one check that would have found them.
        """
        undated = self.employee(self.alpha, self.alpha_hq)
        undated.employee_joining_date = None
        undated.save()

        payload = self.payload(SUMMARY, pay_period=self.june.id)

        named = {row['employee_id'] for row in payload['coverage']['sample']}
        self.assertIn(undated.employee_id, named)

    def test_the_headline_and_the_exception_queue_agree(self):
        """
        Two counts of one population, and they must not drift: a headline saying
        five are missing above a queue listing two hundred is worse than either
        number alone.
        """
        late = self.employee(self.alpha, self.alpha_hq)
        late.employee_joining_date = dt.date(2026, 8, 1)
        late.save()

        summary = self.payload(SUMMARY, pay_period=self.june.id)
        exceptions = self.payload(EXCEPTIONS, pay_period=self.june.id)

        group = next(row for row in exceptions['groups']
                     if row['key'] == 'missing_records')
        self.assertEqual(group['count'], summary['coverage']['missing'])


class DeductionTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()
        self.run_june = self.payroll_run(self.june)

    def test_deduction_families_come_back_in_waterfall_order(self):
        """
        Not sorted by size. The family that runs last is the one short-paid when
        a salary cannot cover everything, so the sequence is the business rule
        and re-sorting it would answer a different question.
        """
        PayrollRecord.objects.create(
            payroll_run=self.run_june, employee=self.alice_employee,
            base_salary=50000,
            attendance_deductions={'Absent': '100.00'},
            regular_deductions={'Provident Fund': '2000.00'},
            tax_deductions={'Income Tax': '5000.00'},
        )

        payload = self.payload(DEDUCTIONS, pay_period=self.june.id)

        self.assertEqual([row['family'] for row in payload['families']],
                         ['attendance_deductions', 'regular_deductions',
                          'tax_deductions'])

    def test_json_components_are_totalled_rather_than_aggregated(self):
        """
        `records.aggregate(Sum('regular_deductions'))` is a `FieldError`, not a
        slow query. Two records with the same description must add up.
        """
        bob = self.employee(self.alpha, self.alpha_hq)
        self.record(self.run_june, self.alice_employee,
                    deductions={'Provident Fund': '2000.00'})
        self.record(self.run_june, bob, deductions={'Provident Fund': '1500.00'})

        payload = self.payload(DEDUCTIONS, pay_period=self.june.id)

        regular = next(row for row in payload['families']
                       if row['family'] == 'regular_deductions')
        self.assertEqual(Decimal(regular['total']), Decimal('3500.00'))
        self.assertEqual(regular['items'][0]['label'], 'Provident Fund')

    def test_a_location_filter_narrows_the_deduction_total(self):
        annex = self.employee(self.alpha, self.alpha_annex)
        self.extend_scope(self.alice, locations=[self.alpha_annex])
        self.record(self.run_june, self.alice_employee,
                    deductions={'Provident Fund': '2000.00'})
        self.record(self.run_june, annex, deductions={'Provident Fund': '1500.00'})

        hq_only = self.payload(DEDUCTIONS, pay_period=self.june.id,
                               company_location=self.alpha_hq.id)

        regular = next(row for row in hq_only['families']
                       if row['family'] == 'regular_deductions')
        self.assertEqual(Decimal(regular['total']), Decimal('2000.00'))


class ExceptionTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()

    def group(self, payload, key):
        return next((row for row in payload['groups'] if row['key'] == key), None)

    def test_a_failed_erp_voucher_is_surfaced(self):
        """
        The accrual posts from a Celery task, so nobody is watching when it
        fails. `ERPVoucherReference` exists to record that; until now nothing
        read those rows back.
        """
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='42', company=self.alpha, amount=1000,
            status=ERPVoucherReference.STATUS_FAILED,
            last_error='Salary payable account is not set.',
        )

        group = self.group(self.payload(EXCEPTIONS), 'failed_vouchers')

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['rows'][0]['note'],
                         'Salary payable account is not set.')

    def test_a_posted_voucher_is_not_an_exception(self):
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='43', company=self.alpha, amount=1000,
            status=ERPVoucherReference.STATUS_POSTED,
        )

        self.assertIsNone(self.group(self.payload(EXCEPTIONS), 'failed_vouchers'))

    def test_another_companys_failed_voucher_is_invisible(self):
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='44', company=self.beta, amount=1000,
            status=ERPVoucherReference.STATUS_FAILED,
        )

        self.assertIsNone(self.group(self.payload(EXCEPTIONS), 'failed_vouchers'))

    def test_an_approved_salary_past_its_payment_date_is_overdue(self):
        run = self.payroll_run(self.june, status='APPROVED')
        self.record(run, self.alice_employee, is_paid=False)

        group = self.group(self.payload(EXCEPTIONS), 'overdue_payments')

        self.assertEqual(group['count'], 1)

    def test_a_draft_run_is_not_overdue(self):
        """
        A draft has not been approved for payment, so its records are not late --
        they have not been due yet. Counting them would fill the queue with rows
        nobody can act on, which is how an alert list becomes ignorable.
        """
        run = self.payroll_run(self.june, status='DRAFT')
        self.record(run, self.alice_employee, is_paid=False)

        self.assertIsNone(self.group(self.payload(EXCEPTIONS), 'overdue_payments'))

    def test_a_salary_wholly_consumed_by_deductions_is_flagged(self):
        run = self.payroll_run(self.june)
        PayrollRecord.objects.create(
            payroll_run=run, employee=self.alice_employee, base_salary=50000,
            regular_deductions={'Recovery': '50000.00'},
        )

        group = self.group(self.payload(EXCEPTIONS, pay_period=self.june.id),
                           'zero_take_home')

        self.assertEqual(group['count'], 1)

    def test_a_normal_salary_is_not_flagged(self):
        run = self.payroll_run(self.june)
        self.record(run, self.alice_employee,
                    deductions={'Provident Fund': '2000.00'})

        self.assertIsNone(
            self.group(self.payload(EXCEPTIONS, pay_period=self.june.id),
                       'zero_take_home'))

    def test_a_stuck_run_is_flagged_and_a_recent_one_is_not(self):
        stale = self.payroll_run(self.june, status='CALCULATED')
        PayrollRun.objects.filter(pk=stale.pk).update(
            updated_at=dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))
        self.payroll_run(self.june, status='CALCULATED')  # updated just now

        group = self.group(self.payload(EXCEPTIONS), 'stuck_runs')

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['rows'][0]['id'], stale.pk)


class ForecastTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.granted()
        # A settled base and an open period ahead of it to forecast into.
        self.base_run = self.payroll_run(self.june, status='PAID')
        self.future = self.period(self.alpha, *JULY, name='July 2026')

    def test_the_base_is_the_last_settled_period(self):
        record = self.record(self.base_run, self.alice_employee, base=50000)

        payload = self.payload(FORECAST)

        self.assertEqual(payload['base_period']['id'], self.june.id)
        self.assertEqual(Decimal(payload['base']['gross']),
                         Decimal(record.gross_salary))

    def test_an_unsettled_period_is_not_a_base(self):
        """
        A period whose runs are still DRAFT has figures that will change, so
        forecasting from it forecasts from a work in progress.
        """
        PayrollRun.objects.filter(pk=self.base_run.pk).update(status='DRAFT')

        payload = self.payload(FORECAST)

        self.assertIsNone(payload['base_period'])
        self.assertIsNone(payload['estimate'])
        self.assertIn('reason', payload)

    def test_what_it_does_not_model_is_stated_on_every_response(self):
        """
        A forecast whose omissions are invisible will be read as complete. They
        travel with the number, not only in the docstring.
        """
        self.record(self.base_run, self.alice_employee)

        payload = self.payload(FORECAST)

        self.assertTrue(payload['not_modelled'])
        self.assertTrue(any('ttendance' in line for line in payload['not_modelled']))

    def test_a_joiner_raises_the_estimate(self):
        self.record(self.base_run, self.alice_employee, base=50000)
        joiner = self.employee(self.alpha, self.alpha_hq)
        joiner.employee_joining_date = dt.date(2026, 7, 1)
        joiner.save()

        payload = self.payload(FORECAST)

        joiners = next(row for row in payload['adjustments']
                       if row['key'] == 'joiners')
        self.assertEqual(joiners['count'], 1)

    def test_the_estimate_is_labelled_an_estimate(self):
        self.record(self.base_run, self.alice_employee)

        payload = self.payload(FORECAST)

        self.assertEqual(payload['estimate']['label'], 'Estimated')
