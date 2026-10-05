"""
Tests for the loan / salary-advance report engine, recovery maths and
application templates.

There were no tests covering any loan or advance report before this rework, so
these cover the parts where a silent wrong answer is most expensive: the
company-scoping map (a model rename would otherwise leak another company's
loans into a report), the arrears arithmetic (which decides who gets called a
defaulter), and the block/placeholder validation that stands between a
company-authored template and the server-side renderer.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    AdvanceRecovery, ApplicationTemplate, EmployeeLoan, LoanRepayment, LoanType,
    PayPeriod, PayrollRun, SalaryAdvance,
)
from service_payroll.reports.base import domain, recovery
from service_payroll.reports.base.flavour import ADVANCE, LOAN
from service_payroll.reports.catalogue.registry import report_slugs
from service_payroll.utils.application_templates import blocks as block_schema
from service_payroll.utils.application_templates import placeholders as placeholder_lib
from service_payroll.utils.application_templates.serializers import (
    ApplicationTemplateSerializer,
)

User = get_user_model()


class BaseBorrowingTestCase(APITestCase):
    """A company with one employee, six monthly pay periods and one loan."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='reporttester', password='testpass123',
            email='reports@example.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Report Test Company', short_name='RTC', company_type='LLC',
            email='reports@company.com', status='ACTIVE')

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='RT001', employee_first_name='Report',
            employee_last_name='Subject', employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date(2024, 1, 1))

        self.loan_type = LoanType.objects.create(
            company=self.company, loan_name='Personal Loan', loan_code='PL001',
            max_loan_amount=Decimal('100000.00'), interest_rate=Decimal('0.00'),
            max_repayment_period_months=24, repayment_type='MONTHLY',
            is_active=True)

        # Six consecutive monthly periods starting January 2025.
        self.periods = []
        for month in range(1, 7):
            end_day = 28
            self.periods.append(PayPeriod.objects.create(
                company=self.company,
                period_name=f'{date(2025, month, 1):%B %Y}',
                start_date=date(2025, month, 1),
                end_date=date(2025, month, end_day),
                payment_date=date(2025, month, end_day),
                status='OPEN'))

        # 60,000 over 6 installments of 10,000, repayment starting January.
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type,
            loan_amount=Decimal('60000.00'),
            interest_rate=Decimal('0.00'),
            loan_date=date(2025, 1, 1),
            repayment_start_date=date(2025, 1, 1),
            total_installments=6,
            installment_amount=Decimal('10000.00'),
            total_paid=Decimal('0.00'),
            remaining_balance=Decimal('60000.00'),
            status='ACTIVE')

        #: The date every arrears assertion is made against — four periods in.
        self.as_of = date(2025, 4, 15)


class CompanyScopingTests(BaseBorrowingTestCase):
    """The scoping map is checked against live model metadata, not by hand."""

    def test_no_broken_company_lookups(self):
        """A model or field rename must break this, not a report's numbers."""
        self.assertEqual(domain.validate_company_lookups(), [])

    def test_scope_excludes_another_companys_records(self):
        other_company = Company.objects.create(
            name='Other Company', short_name='OC', company_type='LLC',
            email='other@company.com', status='ACTIVE')
        other_employee = EmployeeBasicInformation.objects.create(
            employee_id='OC001', employee_first_name='Other',
            employee_last_name='Person', employee_company=other_company,
            employee_status='Active', employee_joining_date=date(2024, 1, 1))
        other_type = LoanType.objects.create(
            company=other_company, loan_name='Other Loan', loan_code='OL001',
            max_loan_amount=Decimal('1000.00'), interest_rate=Decimal('0.00'),
            max_repayment_period_months=6, repayment_type='MONTHLY')
        EmployeeLoan.objects.create(
            employee=other_employee, loan_type=other_type,
            loan_amount=Decimal('1000.00'), interest_rate=Decimal('0.00'),
            loan_date=date(2025, 1, 1),
            total_installments=1, installment_amount=Decimal('1000.00'),
            remaining_balance=Decimal('1000.00'), status='ACTIVE')

        scoped = domain.scope_to_company(EmployeeLoan.objects.all(), self.company)
        self.assertEqual([loan.pk for loan in scoped], [self.loan.pk])

    def test_empty_company_list_returns_nothing(self):
        """An empty permission set must not silently mean 'everything'."""
        scoped = domain.scope_to_companies(EmployeeLoan.objects.all(), [])
        self.assertEqual(scoped.count(), 0)


class ArrearsTests(BaseBorrowingTestCase):
    """`recovery.arrears` decides who is reported as behind on repayment."""

    def _position(self, skips=None):
        past = [p for p in self.periods if p.start_date <= self.as_of]
        self.loan.refresh_from_db()
        return recovery.loan_arrears(self.loan, past, self.as_of, skips or {})

    def test_fully_paid_up_is_not_in_arrears(self):
        """Four periods elapsed, four installments paid."""
        self.loan.total_paid = Decimal('40000.00')
        self.loan.remaining_balance = Decimal('20000.00')
        self.loan.save()

        position = self._position()
        self.assertEqual(position['expected'], Decimal('40000.00'))
        self.assertEqual(position['shortfall'], Decimal('0.00'))
        self.assertEqual(position['periods_behind'], 0)
        self.assertFalse(position['in_arrears'])

    def test_shortfall_counts_whole_installments_behind(self):
        """Two of four installments paid — two periods behind."""
        self.loan.total_paid = Decimal('20000.00')
        self.loan.remaining_balance = Decimal('40000.00')
        self.loan.save()

        position = self._position()
        self.assertEqual(position['expected'], Decimal('40000.00'))
        self.assertEqual(position['shortfall'], Decimal('20000.00'))
        self.assertEqual(position['periods_behind'], 2)
        self.assertEqual(position['genuine_periods'], 2)
        self.assertEqual(position['ageing_bucket'], '2 periods')
        self.assertTrue(position['in_arrears'])

    def test_company_skipped_periods_are_not_the_borrower_defaulting(self):
        """
        A payroll run that suspended this employee's loan deduction is the
        company's own decision. The shortfall is still reported, but it is
        attributed to the skip and the borrower is not flagged as in arrears.
        """
        self.loan.total_paid = Decimal('20000.00')
        self.loan.remaining_balance = Decimal('40000.00')
        self.loan.save()

        # Two runs that skipped this employee, in February and March.
        for period in self.periods[1:3]:
            run = PayrollRun.objects.create(
                company=self.company, pay_period=period,
                run_name=f'Run {period.period_name}',
                skip_loan_for_employee=True)
            run.skip_loan_for_employees.add(self.employee)

        past = [p for p in self.periods if p.start_date <= self.as_of]
        skips = recovery.skipped_employee_ids_by_period(self.company, past)
        position = recovery.loan_arrears(self.loan, past, self.as_of, skips)

        self.assertEqual(position['shortfall'], Decimal('20000.00'))
        self.assertEqual(position['periods_behind'], 2)
        self.assertEqual(position['skip_periods'], 2)
        self.assertEqual(position['genuine_periods'], 0)
        self.assertFalse(
            position['in_arrears'],
            'a shortfall caused entirely by company-ordered skips is not a default')

    def test_partial_skip_attribution(self):
        """One skipped period out of two behind leaves one genuine period."""
        self.loan.total_paid = Decimal('20000.00')
        self.loan.remaining_balance = Decimal('40000.00')
        self.loan.save()

        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.periods[1],
            run_name='Run February', skip_loan_for_employee=True)
        run.skip_loan_for_employees.add(self.employee)

        past = [p for p in self.periods if p.start_date <= self.as_of]
        skips = recovery.skipped_employee_ids_by_period(self.company, past)
        position = recovery.loan_arrears(self.loan, past, self.as_of, skips)

        self.assertEqual(position['skip_periods'], 1)
        self.assertEqual(position['genuine_periods'], 1)
        self.assertTrue(position['in_arrears'])

    def test_settled_loan_is_never_in_arrears(self):
        self.loan.status = 'COMPLETED'
        self.loan.total_paid = Decimal('60000.00')
        self.loan.remaining_balance = Decimal('0.00')
        self.loan.save()

        position = self._position()
        self.assertFalse(position['in_arrears'])
        self.assertEqual(position['shortfall'], Decimal('0.00'))

    def test_expected_never_exceeds_the_principal(self):
        """Ten periods elapsed on a six-installment loan still expects 60,000."""
        expected = recovery.expected_recovered_to_date(
            Decimal('60000.00'), Decimal('10000.00'), 10)
        self.assertEqual(expected, Decimal('60000.00'))


class ForwardScheduleTests(BaseBorrowingTestCase):
    """The committed-recovery projection has to add up to what is owed."""

    def test_schedule_total_equals_total_outstanding(self):
        self.loan.total_paid = Decimal('20000.00')
        self.loan.remaining_balance = Decimal('40000.00')
        self.loan.save()

        schedule = recovery.loan_forward_schedule([self.loan], self.periods)
        total = sum(slot['total'] for slot in schedule)
        self.assertEqual(total, Decimal('40000.00'))

    def test_final_period_takes_the_remainder_not_a_full_installment(self):
        """25,000 over 10,000 installments is 10,000 / 10,000 / 5,000."""
        # `EmployeeLoan.save()` owns `remaining_balance` — it recomputes it from
        # `loan_amount - total_paid` on every save, so the outstanding balance is
        # set by saying what has been paid, not by assigning the balance.
        self.loan.total_paid = Decimal('35000.00')
        self.loan.save()
        self.assertEqual(self.loan.remaining_balance, Decimal('25000.00'))

        schedule = recovery.loan_forward_schedule([self.loan], self.periods)
        amounts = [slot['total'] for slot in schedule if slot['total'] > 0]
        self.assertEqual(
            amounts, [Decimal('10000.00'), Decimal('10000.00'), Decimal('5000.00')])

    def test_empty_period_list_yields_an_empty_schedule(self):
        self.assertEqual(recovery.loan_forward_schedule([self.loan], []), [])


class ReportBuildTests(BaseBorrowingTestCase):
    """Every registered report must build, render a PDF and render an Excel."""

    def setUp(self):
        super().setUp()
        LoanRepayment.objects.create(
            loan=self.loan, pay_period=self.periods[0],
            amount_paid=Decimal('10000.00'),
            principal_amount=Decimal('10000.00'),
            interest_amount=Decimal('0.00'),
            repayment_date=date(2025, 1, 28))
        self.advance = SalaryAdvance.objects.create(
            employee=self.employee, advance_amount=Decimal('12000.00'),
            advance_date=date(2025, 1, 1),
            recovery_start_period=self.periods[0],
            recovery_installments=3,
            installment_amount=Decimal('4000.00'),
            total_recovered=Decimal('4000.00'),
            remaining_balance=Decimal('8000.00'),
            status='PAID')

    def _params(self, module, slug):
        params = {'company_id': str(self.company.pk)}
        if 'statement' in slug:
            params[LOAN.id_param if module == 'loan' else ADVANCE.id_param] = str(
                self.loan.pk if module == 'loan' else self.advance.pk)
        elif 'employee-history' in slug:
            params['employee_id'] = self.employee.pk
        elif 'pay-period' in slug:
            params['pay_period_id'] = str(self.periods[0].pk)
        return params

    def test_every_report_previews_and_exports(self):
        for module, prefix in (('loan', '/api/service_payroll/loan/reports'),
                               ('advance', '/api/service_payroll/salary-advances/reports')):
            slugs = report_slugs(module)
            self.assertTrue(slugs, f'no reports registered for {module}')
            for slug in slugs:
                params = self._params(module, slug)
                query = '&'.join(f'{k}={v}' for k, v in params.items())

                with self.subTest(report=slug, format='preview'):
                    response = self.client.get(f'{prefix}/{slug}/preview/?{query}')
                    self.assertEqual(response.status_code, status.HTTP_200_OK)
                    self.assertIn('sections', response.data)

                with self.subTest(report=slug, format='pdf'):
                    response = self.client.get(f'{prefix}/{slug}/pdf/?{query}')
                    self.assertEqual(response.status_code, status.HTTP_200_OK)
                    self.assertEqual(response['Content-Type'], 'application/pdf')
                    body = self._body(response)
                    self.assertTrue(body.startswith(b'%PDF'))

                with self.subTest(report=slug, format='excel'):
                    response = self.client.get(f'{prefix}/{slug}/excel/?{query}')
                    self.assertEqual(response.status_code, status.HTTP_200_OK)
                    self.assertTrue(len(self._body(response)) > 0)

    def test_catalogue_lists_every_registered_report(self):
        for module, prefix in (('loan', '/api/service_payroll/loan/reports'),
                               ('advance', '/api/service_payroll/salary-advances/reports')):
            response = self.client.get(f'{prefix}/catalogue/list/')
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            listed = {report['slug']
                      for group in response.data['groups']
                      for report in group['reports']}
            self.assertEqual(listed, set(report_slugs(module)))

    def test_report_requiring_a_filter_rejects_its_absence(self):
        """The hub waits for a required filter; the API still refuses without it."""
        response = self.client.get(
            f'/api/service_payroll/loan/reports/loan-pay-period/preview/'
            f'?company_id={self.company.pk}')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @staticmethod
    def _body(response):
        if getattr(response, 'streaming', False):
            return b''.join(response.streaming_content)
        return response.content


class DashboardTests(BaseBorrowingTestCase):
    """The dashboard must agree with the arrears report, not recompute it."""

    def test_dashboard_arrears_match_the_recovery_maths(self):
        self.loan.total_paid = Decimal('10000.00')
        self.loan.remaining_balance = Decimal('50000.00')
        self.loan.save()

        response = self.client.get(
            f'/api/service_payroll/loan/dashboard/company-summary/'
            f'?company_id={self.company.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        payload = response.data
        self.assertEqual(payload['kpis']['outstanding'], '50000.00')
        self.assertEqual(payload['kpis']['disbursed'], '60000.00')
        self.assertEqual(payload['kpis']['collected'], '10000.00')
        self.assertEqual(payload['kpis']['open_count'], 1)

    def test_dashboard_requires_a_company(self):
        response = self.client.get(
            '/api/service_payroll/loan/dashboard/company-summary/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ApplicationTemplateValidationTests(BaseBorrowingTestCase):
    """
    The block list is company-authored and rendered server-side, so every way
    it can be malformed has to be rejected at save time.
    """

    def _serializer(self, blocks, module='LOAN'):
        return ApplicationTemplateSerializer(data={
            'company': self.company.pk, 'module': module,
            'name': 'Test Template', 'blocks': blocks,
        })

    def test_default_blocks_are_valid(self):
        serializer = self._serializer(block_schema.default_blocks('LOAN'))
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_unknown_block_type_is_rejected(self):
        serializer = self._serializer([{'type': 'not_a_block'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('not_a_block', str(serializer.errors))

    def test_unknown_field_on_a_known_block_is_rejected(self):
        serializer = self._serializer([{'type': 'body', 'text': 'hi', 'colour': 'red'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('colour', str(serializer.errors))

    def test_unknown_placeholder_is_rejected(self):
        serializer = self._serializer(
            [{'type': 'body', 'text': 'Dear {{employee_naem}},'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('employee_naem', str(serializer.errors))

    def test_known_placeholder_is_accepted(self):
        serializer = self._serializer(
            [{'type': 'body', 'text': 'Dear {{employee_name}},'}])
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_duplicate_singleton_block_is_rejected(self):
        serializer = self._serializer([{'type': 'subject', 'text': 'A'},
                                       {'type': 'subject', 'text': 'B'}])
        self.assertFalse(serializer.is_valid())

    def test_other_modules_history_block_is_rejected(self):
        serializer = self._serializer([{'type': 'advance_history'}], module='LOAN')
        self.assertFalse(serializer.is_valid())
        self.assertIn('loan_history', str(serializer.errors))

    def test_history_limit_is_bounded(self):
        serializer = self._serializer([{'type': 'loan_history', 'limit': 5000}])
        self.assertFalse(serializer.is_valid())

    def test_request_field_from_the_other_module_is_rejected(self):
        serializer = self._serializer(
            [{'type': 'request_details', 'fields': ['advance_amount']}], module='LOAN')
        self.assertFalse(serializer.is_valid())

    def test_placeholder_resolution_reports_unknown_keys(self):
        rendered, unknown = placeholder_lib.resolve(
            'Hi {{employee_name}} and {{nonsense}}', {'employee_name': 'Rafiq'})
        self.assertIn('Rafiq', rendered)
        self.assertEqual(unknown, {'nonsense'})

    def test_only_one_default_template_per_company_and_module(self):
        first = ApplicationTemplate.objects.create(
            company=self.company, module='LOAN', name='First',
            is_default=True, blocks=block_schema.default_blocks('LOAN'))
        second = ApplicationTemplate.objects.create(
            company=self.company, module='LOAN', name='Second',
            is_default=True, blocks=block_schema.default_blocks('LOAN'))
        ApplicationTemplateSerializer._settle_default(second)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)


class ApplicationDocumentTests(BaseBorrowingTestCase):
    """The application PDF has to render whether or not there is prior borrowing."""

    def setUp(self):
        super().setUp()
        self.template = ApplicationTemplate.objects.create(
            company=self.company, module='LOAN', name='Standard',
            is_default=True, is_active=True,
            blocks=block_schema.default_blocks('LOAN'))

    def _download(self, loan):
        return self.client.get(
            f'/api/service_payroll/loan/{loan.pk}/application/pdf/')

    def test_renders_for_an_applicant_with_no_prior_loans(self):
        response = self._download(self.loan)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(ReportBuildTests._body(response).startswith(b'%PDF'))

    def test_renders_for_an_applicant_with_prior_loans(self):
        earlier = EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type,
            loan_amount=Decimal('30000.00'), interest_rate=Decimal('0.00'),
            loan_date=date(2024, 1, 1),
            repayment_start_date=date(2024, 1, 1), total_installments=6,
            installment_amount=Decimal('5000.00'),
            total_paid=Decimal('30000.00'), remaining_balance=Decimal('0.00'),
            status='COMPLETED')

        response = self._download(self.loan)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(ReportBuildTests._body(response).startswith(b'%PDF'))
        self.assertTrue(EmployeeLoan.objects.filter(pk=earlier.pk).exists())

    def test_renders_with_no_template_at_all(self):
        """No template configured falls back to the built-in block set."""
        self.template.delete()
        response = self._download(self.loan)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(ReportBuildTests._body(response).startswith(b'%PDF'))

    def test_options_reports_what_the_user_may_choose(self):
        response = self.client.get(
            f'/api/service_payroll/loan/{self.loan.pk}/application/templates/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['selected_id'], self.template.pk)
        self.assertTrue(response.data['enforce_default'])

    def test_draft_preview_validates_like_a_save(self):
        response = self.client.post(
            '/api/service_payroll/application-templates/preview/',
            {'company': self.company.pk, 'module': 'LOAN',
             'blocks': [{'type': 'not_a_block'}]},
            format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_draft_preview_resolves_the_default_blocks(self):
        response = self.client.post(
            '/api/service_payroll/application-templates/preview/',
            {'company': self.company.pk, 'module': 'LOAN',
             'blocks': block_schema.default_blocks('LOAN')},
            format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['unknown_placeholders'], [])
        self.assertEqual(len(response.data['blocks']),
                         len(block_schema.default_blocks('LOAN')))


class ModuleSettingsTests(BaseBorrowingTestCase):
    """The settings row is optional; the read endpoint always answers."""

    def test_unconfigured_company_gets_the_defaults(self):
        response = self.client.get(
            f'/api/service_payroll/loan/settings/?company_id={self.company.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data['id'])
        self.assertFalse(response.data['configured'])
        self.assertTrue(response.data['enforce_default_template'])

    def test_saving_records_the_choice(self):
        response = self.client.post(
            '/api/service_payroll/loan/settings/create/',
            {'company': self.company.pk, 'enforce_default_template': False},
            format='json')
        self.assertIn(response.status_code,
                      (status.HTTP_200_OK, status.HTTP_201_CREATED))

        response = self.client.get(
            f'/api/service_payroll/loan/settings/?company_id={self.company.pk}')
        self.assertTrue(response.data['configured'])
        self.assertFalse(response.data['enforce_default_template'])

    def test_second_create_updates_rather_than_duplicating(self):
        for enforce in (False, True):
            self.client.post(
                '/api/service_payroll/loan/settings/create/',
                {'company': self.company.pk, 'enforce_default_template': enforce},
                format='json')
        from service_payroll.models import LoanSettings
        self.assertEqual(
            LoanSettings.objects.filter(company=self.company).count(), 1)


class TextSafetyTests(APITestCase):
    """The adaptation that lets Bangla employee names survive a PDF render."""

    def test_bangla_survives_the_unicode_font(self):
        from report_engine.text_safety import UNICODE_FONT, pdf_safe
        name = 'মোঃ রফিকুল ইসলাম'
        self.assertEqual(pdf_safe(name, font=UNICODE_FONT), name)

    def test_bangla_is_degraded_on_a_built_in_font(self):
        """Helvetica has no Bangla glyphs, so the text must not pass silently."""
        from report_engine.text_safety import pdf_safe
        self.assertNotEqual(pdf_safe('মোঃ রফিকুল', font=None), 'মোঃ রফিকুল')

    def test_layout_characters_are_never_degraded(self):
        """A newline has no glyph in any cmap but must survive the filter."""
        from report_engine.text_safety import UNICODE_FONT, pdf_safe
        self.assertEqual(
            pdf_safe('The Management\nAcme Ltd', font=UNICODE_FONT),
            'The Management\nAcme Ltd')

    def test_markup_is_escaped(self):
        from report_engine.text_safety import escape_markup
        self.assertEqual(escape_markup('Rahman & Sons'), 'Rahman &amp; Sons')

    def test_substitutions_replace_unrenderable_symbols(self):
        from report_engine.text_safety import pdf_safe
        self.assertEqual(pdf_safe('A − B → C'), 'A - B -> C')


class PostedPeriodTests(BaseBorrowingTestCase):
    """Recoveries are posted at run approval; payroll_processed_date is admin-only."""

    def _run(self, period, status='APPROVED', employees=()):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=period,
            run_name=f'Run {period.period_name}', status=status)
        run.employees.add(*employees)
        return run

    def _repay(self, period, amount='10000.00'):
        return LoanRepayment.objects.create(
            loan=self.loan, pay_period=period, amount_paid=Decimal(amount),
            principal_amount=Decimal(amount), interest_amount=Decimal('0.00'),
            repayment_date=period.end_date)

    def _sheet(self, period):
        from django.test import RequestFactory
        from service_payroll.reports.loan_pay_period.utils import LoanPayPeriodReport
        request = RequestFactory().get('/')
        request.user = self.user
        result = LoanPayPeriodReport(request).build({
            'company_id': str(self.company.pk), 'pay_period_id': str(period.pk)})
        table = [s for s in result['sections'] if s['kind'] == 'table'][0]
        return result, table['rows']

    def test_approved_run_posts_the_period_without_a_processed_date(self):
        self._run(self.periods[0], 'APPROVED')
        self._run(self.periods[1], 'CALCULATED')
        self.assertTrue(recovery.period_is_posted(self.periods[0]))
        self.assertFalse(recovery.period_is_posted(self.periods[1]))

    def test_sheet_reads_the_ledger_for_an_approved_period(self):
        self._run(self.periods[0], 'PAID', [self.employee])
        self._repay(self.periods[0])
        result, rows = self._sheet(self.periods[0])
        self.assertNotIn('projected', result['sub_title'])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['outcome'], 'Deducted')
        self.assertEqual(rows[0]['deducted'], Decimal('10000.00'))

    def test_historical_balances_step_down_period_by_period(self):
        for period in self.periods[:3]:
            self._run(period, 'APPROVED', [self.employee])
            self._repay(period)
        self.loan.remaining_balance = Decimal('30000.00')
        self.loan.total_paid = Decimal('30000.00')
        self.loan.save()

        befores = [self._sheet(p)[1][0]['balance_before'] for p in self.periods[:3]]
        self.assertEqual(befores, [Decimal('60000.00'), Decimal('50000.00'),
                                   Decimal('40000.00')])

    def test_installment_and_arrears_in_one_period_are_one_row(self):
        self._run(self.periods[1], 'APPROVED', [self.employee])
        self._repay(self.periods[1], '10000.00')
        self._repay(self.periods[1], '10000.00')
        self.loan.remaining_balance = Decimal('40000.00')
        self.loan.save()
        _, rows = self._sheet(self.periods[1])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['deducted'], Decimal('20000.00'))
        self.assertEqual(rows[0]['outcome'], 'Deducted')
        self.assertIn('arrears', rows[0]['remark'])

    def test_unrecorded_rows_say_why(self):
        self._run(self.periods[0], 'APPROVED')               # employee not in it
        _, rows = self._sheet(self.periods[0])
        self.assertEqual(rows[0]['outcome'], 'Not in Payroll')
        self.assertEqual(rows[0]['not_deducted'], Decimal('0.00'))

        self._run(self.periods[1], 'APPROVED', [self.employee])
        _, rows = self._sheet(self.periods[1])
        self.assertEqual(rows[0]['outcome'], 'Missed')
        self.assertEqual(rows[0]['not_deducted'], Decimal('10000.00'))

        self._run(self.periods[2], 'APPROVED')
        self._run(self.periods[2], 'CALCULATED', [self.employee])
        _, rows = self._sheet(self.periods[2])
        self.assertEqual(rows[0]['outcome'], 'Awaiting Approval')

    def test_undisbursed_loan_is_shown_but_not_owed(self):
        self.loan.status = 'APPROVED'
        self.loan.save()
        self._run(self.periods[0], 'APPROVED', [self.employee])
        _, rows = self._sheet(self.periods[0])
        self.assertEqual(rows[0]['outcome'], 'Not Disbursed')
        self.assertEqual(rows[0]['not_deducted'], Decimal('0.00'))

    def test_future_periods_keep_the_unrun_current_period(self):
        self._run(self.periods[1], 'APPROVED')
        # Calendar well past March's start, but March has no approved run yet.
        upcoming = recovery.future_periods(self.company, as_of=date(2025, 3, 20))
        self.assertEqual(upcoming[0], self.periods[2])

    def test_default_as_of_is_the_last_posted_period(self):
        self._run(self.periods[2], 'PAID')
        self.assertEqual(recovery.default_as_of(self.company, today=date(2025, 6, 1)),
                         self.periods[2].start_date)


class RegisterSettledFilterTests(BaseBorrowingTestCase):

    def test_include_settled_never_adds_undisbursed_records(self):
        from django.test import RequestFactory
        from service_payroll.reports.loan_register.utils import LoanRegisterReport
        EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type,
            loan_amount=Decimal('5000.00'), interest_rate=Decimal('0.00'),
            loan_date=date(2025, 1, 1), repayment_start_date=date(2025, 1, 1),
            total_installments=1, installment_amount=Decimal('5000.00'),
            total_paid=Decimal('0.00'), remaining_balance=Decimal('5000.00'),
            status='PENDING')
        request = RequestFactory().get('/')
        request.user = self.user
        for flag in ('', 'true'):
            result = LoanRegisterReport(request).build(
                {'company_id': str(self.company.pk), 'include_settled': flag})
            table = [s for s in result['sections'] if s['kind'] == 'table'][-1]
            self.assertEqual(len(table['rows']), 1, flag)


class RecoveryPreviewTests(BaseBorrowingTestCase):
    """The Calculate dialog's preview must select exactly what the calculation would."""

    def setUp(self):
        super().setUp()
        from service_payroll.models import PayrollSettings
        PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False, fiscal_start=date(2024, 7, 1),
            fiscal_end=date(2025, 6, 30))
        self.loan.status = 'DISBURSED'
        self.loan.save()
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.periods[0], run_name='Run January',
            include_loans=True, include_advances=True)
        self.run.employees.add(self.employee)

    def test_preview_matches_the_calculation_selection(self):
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
        SalaryAdvance.objects.create(
            employee=self.employee, advance_amount=Decimal('6000.00'),
            advance_date=date(2025, 1, 1), recovery_start_period=self.periods[0],
            recovery_installments=2, installment_amount=Decimal('3000.00'),
            total_recovered=Decimal('0.00'), remaining_balance=Decimal('6000.00'),
            status='DISBURSED')
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/{self.run.pk}/recovery-preview/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()

        loans = PayrollUtils._calculate_loan_deductions(
            employee=self.employee, pay_period=self.periods[0], annual=False)
        advances = PayrollUtils._calculate_advance_deductions(
            employee=self.employee, pay_period=self.periods[0], annual=False)
        self.assertEqual(
            {(r['loan_id'], Decimal(r['installment'])) for r in data['loans']},
            {(i['loan'].pk, Decimal(i['amount'])) for i in loans['line_items']})
        self.assertEqual(
            {(r['advance_id'], Decimal(r['installment'])) for r in data['advances']},
            {(i['advance'].pk, Decimal(i['amount'])) for i in advances['line_items']})
        self.assertEqual(Decimal(data['totals']['loans']), Decimal('10000.00'))
        self.assertEqual(Decimal(data['totals']['advances']), Decimal('3000.00'))

    def test_preview_explains_what_it_leaves_out(self):
        SalaryAdvance.objects.create(
            employee=self.employee, advance_amount=Decimal('6000.00'),
            advance_date=date(2025, 1, 1), recovery_start_period=self.periods[0],
            recovery_installments=2, installment_amount=Decimal('3000.00'),
            total_recovered=Decimal('0.00'), remaining_balance=Decimal('6000.00'),
            status='APPROVED')
        SalaryAdvance.objects.create(
            employee=self.employee, advance_amount=Decimal('2000.00'),
            advance_date=date(2025, 1, 1), recovery_start_period=self.periods[2],
            recovery_installments=1, installment_amount=Decimal('2000.00'),
            total_recovered=Decimal('0.00'), remaining_balance=Decimal('2000.00'),
            status='DISBURSED')
        data = self.client.get(
            f'/api/service_payroll/payroll-runs/{self.run.pk}/recovery-preview/').json()
        reasons = sorted(row['reason'] for row in data['excluded'])
        self.assertEqual(reasons, ['Approved but not disbursed yet',
                                   f'Recovery starts {self.periods[2].period_name}'])
        self.assertEqual(data['advances'], [])
