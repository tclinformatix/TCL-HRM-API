"""
Payroll comparison and disbursement.

The two providers the redesigned Payroll Analytics page was built around, and in
each the tests that matter most are the ones that would be invisible in the
browser.

For the comparison that is **the direction of the movement** and **the
reconciliation identity**. The direction was wrong once and it did not look
wrong: a payroll that had fallen by two thirds was announced as "up 205%",
because the delta was computed as comparison-minus-baseline while the sentence
was about the baseline. It also disagreed in sign with the KPI rail directly
above it, which compares the same two periods from its own payloads. The identity
is the band's whole reason to exist: joiners, leavers and pay changes partition
everybody paid in either period, so they sum to the total movement exactly, and a
residual therefore means something moved underneath the read.

For disbursement it is the **gate**. Every other widget on this tab accepts
`payroll-reports:view` or `payroll-run-management:view`; this one requires
`payroll-run-management:mark-as-pay`, the exact grant `mark_as_paid` enforces.
The manifest and the endpoint must agree about that, because if they could differ
the tab would either render a band that 403s or hide one the endpoint would have
served -- both of which have happened in this codebase before.

Every money assertion is against what the model itself computed
(`record.net_salary`), never against the number the fixture passed in:
`PayrollRecord.save()` calls `recalculate_totals()`, so a fixture asserting its
own input would be testing arithmetic the application never performs.
"""
import datetime as dt
from decimal import Decimal

from business_company.models import CompanyDepartment
from service_payroll.models import ERPVoucherReference

from .test_payroll import MAY, PayrollTestBase

COMPARISON = '/api/dashboard/payroll/comparison/'
DISBURSEMENT = '/api/dashboard/payroll/disbursement/'
SUMMARY = '/api/dashboard/payroll/summary/'


class ComparisonPermissionTest(PayrollTestBase):
    """
    The comparison is gated exactly like the rest of the tab, and not like
    disbursement.

    Both audiences read it: the analyst who explains last month's cost and the
    operator who produced it. Gating it on the report feature alone would blank it
    for the person running payroll, which is the reason every other widget here
    accepts either grant.
    """

    def test_neither_grant_means_no_access(self):
        self.assertEqual(self.get(COMPARISON).status_code, 403)

    def test_the_analyst_grant_opens_it(self):
        self.granted(feature='payroll-reports')

        self.assertEqual(self.get(COMPARISON).status_code, 200)

    def test_the_operator_grant_opens_it_too(self):
        self.granted(feature='payroll-run-management')

        self.assertEqual(self.get(COMPARISON).status_code, 200)


class ComparisonTest(PayrollTestBase):
    """`self.june` is the period the page shows; `self.may` is what it is
    compared against."""

    def setUp(self):
        super().setUp()
        self.granted()
        self.may = self.period(self.alpha, *MAY, name='May 2026')
        self.june_run = self.payroll_run(self.june)
        self.may_run = self.payroll_run(self.may)

    def compare(self, **params):
        return self.payload(COMPARISON, **params)

    # -- which two periods ---------------------------------------------

    def test_the_default_comparison_is_the_previous_period_with_payroll(self):
        self.record(self.june_run, self.alice_employee, base=50000)
        self.record(self.may_run, self.alice_employee, base=40000)

        payload = self.compare()

        self.assertEqual(payload['baseline']['name'], 'June 2026')
        self.assertEqual(payload['comparison']['name'], 'May 2026')

    def test_an_empty_period_in_between_is_skipped(self):
        """
        Companies here generate periods a year ahead, so "the period before this
        one" is reliably an empty one -- and comparing against it reports the
        entire payroll as having appeared out of nowhere.
        """
        self.period(self.alpha, dt.date(2026, 5, 15), dt.date(2026, 5, 20),
                    dt.date(2026, 5, 25), name='Empty stub')
        self.record(self.june_run, self.alice_employee, base=50000)
        self.record(self.may_run, self.alice_employee, base=40000)

        self.assertEqual(self.compare()['comparison']['name'], 'May 2026')

    # -- the direction -------------------------------------------------

    def test_movement_is_this_period_minus_the_comparison(self):
        june = self.record(self.june_run, self.alice_employee, base=40000)
        may = self.record(self.may_run, self.alice_employee, base=50000)

        net = self.compare()['movement']['net']

        self.assertEqual(Decimal(net['value']), june.net_salary)
        self.assertEqual(Decimal(net['compare_value']), may.net_salary)
        self.assertEqual(Decimal(net['change']), june.net_salary - may.net_salary)
        self.assertLess(Decimal(net['change']), 0)
        self.assertEqual(net['direction'], 'down')

    def test_the_percentage_is_a_share_of_the_period_compared_against(self):
        """`change / previous` -- the only denominator that makes "down 20% on
        May" a true sentence."""
        self.record(self.june_run, self.alice_employee, base=40000)
        self.record(self.may_run, self.alice_employee, base=50000)

        self.assertAlmostEqual(
            self.compare()['movement']['net']['change_percent'], -20.0, places=4)

    def test_a_component_absent_from_both_periods_is_not_listed(self):
        """Zero on both sides is a component this company does not use, not a
        movement of zero."""
        self.record(self.june_run, self.alice_employee, base=40000)
        self.record(self.may_run, self.alice_employee, base=50000)

        keys = {row['key'] for row in self.compare()['movement']['components']}

        self.assertIn('net', keys)
        self.assertNotIn('bonuses', keys)

    # -- the reconciliation --------------------------------------------

    def test_the_three_groups_sum_to_the_whole_movement(self):
        """The identity this band exists to present."""
        stayer = self.alice_employee
        joiner = self.employee(self.alpha, self.alpha_hq)
        leaver = self.employee(self.alpha, self.alpha_hq)

        june_stayer = self.record(self.june_run, stayer, base=60000)
        june_joiner = self.record(self.june_run, joiner, base=30000)
        may_stayer = self.record(self.may_run, stayer, base=50000)
        may_leaver = self.record(self.may_run, leaver, base=20000)

        reconciliation = self.compare()['reconciliation']
        parts = {row['key']: Decimal(row['amount'])
                 for row in reconciliation['parts']}

        self.assertEqual(parts['joined'], june_joiner.net_salary)
        self.assertEqual(parts['left'], -may_leaver.net_salary)
        self.assertEqual(parts['changed'],
                         june_stayer.net_salary - may_stayer.net_salary)

        expected = ((june_stayer.net_salary + june_joiner.net_salary)
                    - (may_stayer.net_salary + may_leaver.net_salary))
        self.assertEqual(Decimal(reconciliation['net_change']), expected)
        self.assertEqual(sum(parts.values()), expected)
        self.assertEqual(Decimal(reconciliation['residual']), 0)
        self.assertTrue(reconciliation['balances'])

    def test_gross_movement_is_reported_separately_from_the_net(self):
        """
        Additions and subtractions offset, so the sum of the parts' magnitudes is
        LARGER than the net change they explain. Sharing the parts out of the net
        would produce percentages over 100, and captioning the magnitude sum as
        "the movement" put the bigger number under the smaller one's name.
        """
        joiner = self.employee(self.alpha, self.alpha_hq)
        leaver = self.employee(self.alpha, self.alpha_hq)
        june_joiner = self.record(self.june_run, joiner, base=30000)
        may_leaver = self.record(self.may_run, leaver, base=30000)

        reconciliation = self.compare()['reconciliation']

        # They cancel exactly, so the net change is zero and the gross is not.
        self.assertEqual(Decimal(reconciliation['net_change']), 0)
        self.assertEqual(Decimal(reconciliation['gross_movement']),
                         june_joiner.net_salary + may_leaver.net_salary)

    def test_people_are_grouped_by_which_period_paid_them(self):
        self.record(self.june_run, self.employee(self.alpha, self.alpha_hq),
                    base=30000)
        self.record(self.may_run, self.employee(self.alpha, self.alpha_hq),
                    base=20000)
        self.record(self.june_run, self.alice_employee, base=60000)
        self.record(self.may_run, self.alice_employee, base=50000)

        people = self.compare()['people']

        self.assertEqual(people['joined']['count'], 1)
        self.assertEqual(people['left']['count'], 1)
        self.assertEqual(people['changed']['count'], 1)

    # -- scope and refusal ---------------------------------------------

    def test_both_sides_are_the_callers_slice(self):
        """
        A filtered baseline against an unfiltered comparison would manufacture a
        movement out of the filter itself.
        """
        bob = self.employee(self.alpha, self.alpha_annex)
        june_alice = self.record(self.june_run, self.alice_employee, base=50000)
        self.record(self.june_run, bob, base=90000)
        may_alice = self.record(self.may_run, self.alice_employee, base=40000)
        self.record(self.may_run, bob, base=80000)

        net = self.compare(location=self.alpha_hq.id)['movement']['net']

        self.assertEqual(Decimal(net['value']), june_alice.net_salary)
        self.assertEqual(Decimal(net['compare_value']), may_alice.net_salary)

    def test_a_period_from_another_company_is_rejected(self):
        """An id from another company must be a 400, not a silently empty page."""
        other = self.period(self.beta, *MAY, name='Beta May')

        self.assertEqual(
            self.get(COMPARISON, compare_period=other.pk).status_code, 400)

    def test_nothing_to_compare_against_says_so(self):
        self.record(self.june_run, self.alice_employee, base=50000)
        self.may_run.delete()

        payload = self.compare()

        self.assertIsNone(payload['comparison'])
        self.assertIn('no earlier period', payload['reason'])

    # -- people and departments ----------------------------------------

    def test_somebody_in_two_runs_of_a_period_is_counted_once_with_both(self):
        first = self.record(self.june_run, self.alice_employee, base=50000)
        second = self.record(self.payroll_run(self.june), self.alice_employee, base=10000)
        may = self.record(self.may_run, self.alice_employee, base=40000)

        payload = self.compare()

        (row,) = payload['people']['changed']['rows']
        self.assertEqual(Decimal(row['change']),
                         first.net_salary + second.net_salary - may.net_salary)
        self.assertEqual(payload['movement']['employees']['value'], 1)
        self.assertTrue(payload['reconciliation']['balances'])

    def test_a_transfer_does_not_move_the_cost_of_an_earlier_period(self):
        record = self.record(self.june_run, self.alice_employee, base=50000)
        self.record(self.may_run, self.alice_employee, base=40000)
        paid_under = CompanyDepartment.objects.create(company=self.alpha, name='Paid Under')
        type(record).objects.filter(pk=record.pk).update(department=paid_under)

        labels = {row['label'] for row in self.compare()['by_department']}

        self.assertIn('Paid Under', labels)

    # -- what the export needs -----------------------------------------

    def test_a_single_run_per_side_is_named(self):
        self.record(self.june_run, self.alice_employee, base=50000)
        self.record(self.may_run, self.alice_employee, base=40000)

        payload = self.compare()

        self.assertEqual(payload['baseline']['run_id'], self.june_run.pk)
        self.assertEqual(payload['comparison']['run_id'], self.may_run.pk)

    def test_a_period_with_two_runs_names_no_single_run(self):
        second = self.payroll_run(self.june)
        self.record(self.june_run, self.alice_employee, base=50000)
        self.record(second, self.employee(self.alpha, self.alpha_hq), base=10000)
        self.record(self.may_run, self.alice_employee, base=40000)

        payload = self.compare()

        self.assertEqual(payload['baseline']['run_count'], 2)
        self.assertIsNone(payload['baseline']['run_id'])


class DisbursementPermissionTest(PayrollTestBase):
    """The one payroll widget whose audience is narrower than the tab's."""

    def test_the_analyst_who_may_read_payroll_may_not_read_this(self):
        self.granted(feature='payroll-reports')

        self.assertEqual(self.get(SUMMARY).status_code, 200)
        self.assertEqual(self.get(DISBURSEMENT).status_code, 403)

    def test_viewing_runs_is_not_enough_either(self):
        """
        `payroll-run-management:view` opens every other widget on the tab. Seeing
        a run is not being allowed to pay it.
        """
        self.grant(self.alice, ('payroll-run-management', 'view'))

        self.assertEqual(self.get(SUMMARY).status_code, 200)
        self.assertEqual(self.get(DISBURSEMENT).status_code, 403)

    def test_the_grant_that_disburses_opens_it(self):
        self.grant(self.alice, ('payroll-run-management', 'mark-as-pay'))

        self.assertEqual(self.get(DISBURSEMENT).status_code, 200)

    # -- and the manifest must agree -----------------------------------

    def payroll_widgets(self):
        self.grant(self.alice, ('analytics', 'view'))
        response = self.api(self.alice).get('/api/dashboard/manifest/')
        self.assertEqual(response.status_code, 200, response.data)
        tab = next((row for row in response.data['tabs']
                    if row['key'] == 'payroll'), None)
        return {widget['key'] for widget in (tab or {}).get('widgets', [])}

    def test_the_manifest_withholds_the_widget_from_a_payroll_analyst(self):
        """
        If the manifest and the endpoint could differ, the tab would either render
        a band that 403s or hide one the endpoint would have served.
        """
        self.granted(feature='payroll-reports')

        widgets = self.payroll_widgets()

        self.assertIn('payroll.summary', widgets)
        self.assertIn('payroll.comparison', widgets)
        self.assertNotIn('payroll.disbursement', widgets)

    def test_the_manifest_offers_it_to_whoever_may_disburse(self):
        self.grant(self.alice, ('payroll-run-management', 'mark-as-pay'))

        self.assertIn('payroll.disbursement', self.payroll_widgets())

    def test_reports_are_withheld_without_the_export_grant(self):
        """
        Export permission is the REPORT's, not the tab's. Somebody may hold
        `payroll-reports:view` and not `payroll-reports:export`, and the download
        must be absent from the manifest rather than 403 on click -- which is what
        makes the Reports menu render nothing at all for them.
        """
        self.granted(feature='payroll-reports')
        self.grant(self.alice, ('analytics', 'view'))

        response = self.api(self.alice).get('/api/dashboard/manifest/')
        tab = next(row for row in response.data['tabs'] if row['key'] == 'payroll')
        exports = [entry for widget in tab['widgets']
                   for entry in widget['actions']['exports']]

        self.assertEqual(exports, [])


class DisbursementTest(PayrollTestBase):

    def setUp(self):
        super().setUp()
        self.grant(self.alice, ('payroll-run-management', 'mark-as-pay'))
        self.run = self.payroll_run(self.june, status='APPROVED')

    def test_the_rate_is_by_amount_not_by_headcount(self):
        """
        Ten small salaries outstanding and one large one are different problems,
        and a rate counted by people reports them as the same one.
        """
        big = self.record(self.run, self.alice_employee, base=90000, is_paid=False)
        small = self.record(self.run, self.employee(self.alpha, self.alpha_hq),
                            base=10000, is_paid=True)

        totals = self.payload(DISBURSEMENT)['totals']

        expected = float(small.net_salary
                         / (small.net_salary + big.net_salary) * 100)
        self.assertAlmostEqual(totals['rate'], expected, places=4)
        self.assertEqual(totals['paid_count'], 1)
        self.assertEqual(totals['unpaid_count'], 1)

    def test_a_run_is_disbursable_only_once_it_has_been_approved(self):
        """
        Two separate facts, and the band needs both: a run can be disbursable and
        settled, or have money outstanding and not be approved yet.
        """
        calculated = self.payroll_run(self.june, status='CALCULATED')
        self.record(calculated, self.alice_employee, base=50000, is_paid=False)
        self.record(self.run, self.employee(self.alpha, self.alpha_hq),
                    base=50000, is_paid=False)

        rows = {row['id']: row for row in self.payload(DISBURSEMENT)['runs']}

        self.assertFalse(rows[calculated.pk]['is_disbursable'])
        self.assertTrue(rows[calculated.pk]['has_outstanding'])
        self.assertTrue(rows[self.run.pk]['is_disbursable'])

    def test_a_run_with_nothing_in_the_callers_scope_is_not_listed(self):
        """
        Not listed with zeroes: a row saying "0 of 0 paid" for a run they cannot
        see into is noise, and its presence would leak that the run exists.
        """
        bob = self.employee(self.alpha, self.alpha_annex)
        annex_only = self.payroll_run(self.june, status='APPROVED')
        self.record(annex_only, bob, base=50000, is_paid=False)
        self.record(self.run, self.alice_employee, base=50000, is_paid=False)

        rows = {row['id'] for row
                in self.payload(DISBURSEMENT, location=self.alpha_hq.id)['runs']}

        self.assertIn(self.run.pk, rows)
        self.assertNotIn(annex_only.pk, rows)

    def test_a_failed_ledger_posting_is_surfaced_on_the_run(self):
        """
        A run can be fully paid in HRM and never have reached the ledger -- the
        accrual posts from a background task, so the failure is silent. The person
        about to disburse the next one is who should know.
        """
        self.record(self.run, self.alice_employee, base=50000, is_paid=True)
        ERPVoucherReference.objects.create(
            company=self.alpha, source_id=str(self.run.pk),
            status=ERPVoucherReference.STATUS_FAILED,
            last_error='No salary payable account configured.',
        )

        row = self.payload(DISBURSEMENT)['runs'][0]

        self.assertTrue(row['voucher']['is_failed'])
        self.assertIn('salary payable', row['voucher']['error'])

    def test_a_salary_paid_before_the_method_was_recorded_is_not_assumed(self):
        """
        Blank is honest: nothing recorded it. Folding those into whichever method
        is commonest would invent history.
        """
        self.record(self.run, self.alice_employee, base=50000, is_paid=True)

        methods = self.payload(DISBURSEMENT)['methods']

        self.assertEqual(methods[0]['method'], 'unrecorded')
        self.assertEqual(methods[0]['label'], 'Not recorded')

    def test_unpaid_people_are_listed_largest_first(self):
        self.record(self.run, self.alice_employee, base=10000, is_paid=False)
        self.record(self.run, self.employee(self.alpha, self.alpha_hq),
                    base=90000, is_paid=False)

        rows = self.payload(DISBURSEMENT)['unpaid_people']['rows']

        self.assertEqual(len(rows), 2)
        self.assertGreater(Decimal(rows[0]['amount']), Decimal(rows[1]['amount']))
