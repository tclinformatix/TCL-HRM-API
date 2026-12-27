"""
My Payroll: an employee reads their own approved or paid payroll and nothing else.

Fixture: EMP-A and EMP-B are both in the approved January 2025 run.
"""

from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APITestCase

from service_payroll.models import (
    PayPeriod, PayrollRecord, PayrollRecordHold, PayrollRun,
)

from . import test_payroll_reports as reports
from . import test_payroll_record_browser as records

BASE, RUNS, dec = records.BASE, records.RUNS, records.dec
HISTORY = 'mine/reports/payroll-history'
STATEMENT = f'{RUNS}/export-my-payroll-doc/'


class MyPayrollTests(APITestCase):

    _employee = reports.PayrollReportTestCase._employee
    _earned_basis_run = reports.PayrollReportTestCase._earned_basis_run
    grant = records.PayrollRecordBrowserTests.grant
    get = records.PayrollRecordBrowserTests.get
    _run = records.PayrollRecordBrowserTests._run

    def setUp(self):
        cache.clear()
        reports.PayrollReportTestCase.setUp(self)
        self.me = self._login('EMP-A', self.employee_a)
        self.grant(self.me, 'my-payroll', 'view', 'export')
        self.client.force_authenticate(self.me)
        self._status('APPROVED')
        # Unpaid, so only the run's status can make it visible.
        PayrollRecord.objects.update(is_paid=False)

    def _login(self, username, employee=None):
        return get_user_model().objects.create_user(
            username=username, password='pass12345', email=f'{username}@t.com',
            employee_profile=employee)

    def _status(self, status):
        PayrollRun.objects.filter(pk=self.run.pk).update(status=status)

    def mine(self, **params):
        return [row['id'] for row in self.get('mine/', **params)['results']]

    def history(self, **params):
        data = self.get(f'{HISTORY}/preview/', **params)
        return next(s for s in data['sections'] if s['kind'] == 'table')['rows']

    def statement(self, **params):
        return self.client.get(STATEMENT, params)

    def test_the_permission_is_required(self):
        nobody = self._login('EMP-B', self.employee_b)
        self.client.force_authenticate(nobody)
        for path in ('mine/', f'mine/{self.record_b.pk}/', f'{HISTORY}/preview/', f'{HISTORY}/pdf/'):
            self.get(path, 403)
        self.assertEqual(self.statement(pay_period_id=self.period.pk).status_code, 403)

        self.grant(nobody, 'my-payroll', 'view')
        self.get(f'{HISTORY}/preview/')
        self.get(f'{HISTORY}/pdf/', 403)

    def test_naming_someone_else_changes_nothing(self):
        other = {'employee_id': 'EMP-B', 'search': 'EMP-B', 'payroll_run_id': self.run.pk,
                 'company_id': 999999}
        self.assertEqual(self.mine(**other), [self.record_a.pk])
        self.get(f'mine/{self.record_b.pk}/', 404)
        self.assertEqual([dec(row['net']) for row in self.history(**other)],
                         [dec(self.record_a.net_salary)])
        # A run they are not in.
        theirs = self._run('PAID', 'Theirs', employees=[self.employee_b])
        self.assertEqual(self.statement(payroll_run_id=theirs.pk).status_code, 404)

    def test_only_approved_or_paid_payroll_is_shown(self):
        period = {'pay_period_id': self.period.pk}
        for status in ('DRAFT', 'CALCULATED', 'FINALIZED', 'CANCELLED'):
            with self.subTest(status):
                self._status(status)
                self.assertEqual(self.mine(), [])
                self.assertEqual(self.history(), [])
                self.get(f'mine/{self.record_a.pk}/', 404)
                self.assertEqual(self.statement(**period).status_code, 404)
        for status in ('APPROVED', 'PAID'):
            with self.subTest(status):
                self._status(status)
                self.assertEqual(self.mine(), [self.record_a.pk])
                self.assertEqual(self.statement(**period).status_code, 200)

    def test_a_record_paid_ahead_of_its_run_is_shown_unless_cancelled(self):
        PayrollRecord.objects.filter(pk=self.record_a.pk).update(is_paid=True)
        self._status('CALCULATED')
        self.assertEqual(self.mine(), [self.record_a.pk])
        self._status('CANCELLED')
        self.assertEqual(self.mine(), [])

    def test_a_transfer_keeps_old_payslips(self):
        company = reports.Company.objects.create(
            name='Other', short_name='OT', company_type='LLC', email='o@o.com', status='ACTIVE')
        self.employee_a.employee_company = company
        self.employee_a.employee_working_location = None
        self.employee_a.employee_department = None
        self.employee_a.save()

        self.assertEqual(self.mine(), [self.record_a.pk])
        self.get(f'mine/{self.record_a.pk}/')
        for period in ({'pay_period_id': self.period.pk}, {'payroll_run_id': self.run.pk},
                       {'month': 1, 'year': 2025}):
            response = self.statement(**period)
            self.assertEqual(response.status_code, 200, period)
            self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertEqual(self.statement(pay_period_id='abc').status_code, 404)

    def test_a_hold_is_shown_without_who_or_why(self):
        PayrollRecord.objects.filter(pk=self.record_a.pk).update(remarks='For HR only')
        PayrollRecordHold.objects.create(
            payroll_run=self.run, employee=self.employee_a, reason='Suspected fraud',
            held_by=self.employee_b)
        response = self.client.get(f'{BASE}/mine/{self.record_a.pk}/')
        self.assertEqual(response.data['hold'], {'on_hold': True})
        self.assertNotIn(b'Suspected fraud', response.content)
        self.assertNotIn(b'For HR only', response.content)

    def test_dates_narrow_the_list_its_totals_and_the_file_together(self):
        february = PayPeriod.objects.create(
            company=self.company, period_name='February 2025', start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28), payment_date=date(2025, 3, 5))
        self._run('PAID', 'February', period=february, employees=[self.employee_a])
        self.assertEqual(self.get('mine/')['totals']['records'], 2)

        dates = {'date_from': '2025-01-01', 'date_to': '2025-01-31'}
        data = self.get('mine/', **dates)
        self.assertEqual([row['id'] for row in data['results']], [self.record_a.pk])
        self.assertEqual(dec(data['totals']['net_payable']), dec(self.record_a.net_salary))
        self.assertEqual(len(self.history(**dates)), 1)
        self.assertEqual(self.get(f'{HISTORY}/pdf/', **dates)['Content-Type'], 'application/pdf')
        self.get('mine/', 400, date_from='nonsense')

    def test_a_login_with_no_employee_is_told_so(self):
        admin = self._login('no-profile')
        self.grant(admin, 'my-payroll', 'view', 'export')
        self.client.force_authenticate(admin)
        self.get('mine/', 404)
        self.get(f'{HISTORY}/preview/', 400)
