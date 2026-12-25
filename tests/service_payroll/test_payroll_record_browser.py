"""
The Payroll Records menu: who sees which records, and that its figures are the sheet's.

Fixture: Site A and Site B each have one employee in one calculated January 2025 run. The
reader holds only the Payroll Records permission and only Site A.
"""

import re
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

import openpyxl
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APITestCase

from manage_permissions.models import (
    Action, Feature, Permission, UserExtentededPermission, UserPermission,
)
from service_payroll.models import (
    EmergencyAdvancePayout, PayPeriod, PayrollLineItem, PayrollRecord, PayrollRecordHold,
    PayrollRecordPayment, PayrollRun, PayrollSyncIssue,
)

from . import test_payroll_reports as reports

BASE = '/api/service_payroll/payroll-records'
RUNS = '/api/service_payroll/payroll-runs'
D = Decimal


def dec(value):
    return Decimal(str(value).replace(',', ''))


class PayrollRecordBrowserTests(APITestCase):

    _employee = reports.PayrollReportTestCase._employee
    _earned_basis_run = reports.PayrollReportTestCase._earned_basis_run

    def setUp(self):
        cache.clear()
        reports.PayrollReportTestCase.setUp(self)
        self.admin = self.user
        self.reader = self._user('EMP-READER')
        self.grant(self.reader, 'payroll-record-management', 'view', 'export')
        self.client.force_authenticate(self.reader)

    # ── helpers ─────────────────────────────────────────────────────────────
    def _user(self, employee_id):
        """Works at Site A, so Site A is the only location they are given."""
        profile = self._employee(employee_id, self.location_a)
        return get_user_model().objects.create_user(
            username=employee_id, password='pass12345', email=f'{employee_id}@t.com',
            employee_profile=profile)

    def grant(self, user, feature, *actions):
        feature, _ = Feature.objects.get_or_create(name=feature)
        permissions = [
            Permission.objects.get_or_create(
                feature=feature, action=Action.objects.get_or_create(name=action)[0])[0]
            for action in actions]
        grant, _ = UserPermission.objects.get_or_create(user=user, permission_type='GRANT')
        grant.permission.add(*permissions)
        cache.clear()

    def get(self, path, expect=200, **params):
        response = self.client.get(f'{BASE}/{path}', params)
        self.assertEqual(response.status_code, expect, getattr(response, 'data', response.content))
        return response.data if expect == 200 and hasattr(response, 'data') else response

    def browse(self, expect=200, **params):
        return self.get('browse/', expect, company_id=self.company.pk, **params)

    def ids(self, **params):
        return {row['employee_id'] for row in self.browse(**params)['results']}

    def _run(self, status, name='Extra', period=None, employees=(), location=None):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=period or self.period, run_name=name, status=status)
        for employee in employees:
            PayrollRecord.objects.create(
                payroll_run=run, employee=employee, base_salary=D('10000'),
                **({'payroll_location': location} if location else {}))
        return run

    def _pin_locations(self):
        PayrollRecord.objects.filter(pk=self.record_a.pk).update(payroll_location=self.location_a)
        PayrollRecord.objects.filter(pk=self.record_b.pk).update(payroll_location=self.location_b)

    # ── permission ──────────────────────────────────────────────────────────
    def test_the_payroll_records_permission_alone_is_enough(self):
        self._pin_locations()
        self.assertEqual(self.ids(payroll_run_id=self.run.pk), {'EMP-A'})

    def test_without_the_permission_everything_is_refused(self):
        self.client.force_authenticate(self._user('EMP-NOBODY'))
        for path in ('browse/', 'browse/utils/', 'browse/runs/', 'browse/forecast/',
                     f'browse/{self.record_a.pk}/', 'reports/payroll-register/preview/',
                     'reports/payroll-employee-history/pdf/'):
            with self.subTest(path):
                self.get(path, 403, company_id=self.company.pk)

    def test_view_does_not_grant_downloads(self):
        viewer = self._user('EMP-VIEWER')
        self.grant(viewer, 'payroll-record-management', 'view')
        self.client.force_authenticate(viewer)
        self.get('reports/payroll-register/preview/', 200, payroll_run_id=self.run.pk)
        for kind in ('pdf', 'excel'):
            self.get(f'reports/payroll-register/{kind}/', 403, payroll_run_id=self.run.pk)

    def test_another_company_is_refused(self):
        other = reports.Company.objects.create(
            name='Other', short_name='OT', company_type='LLC', email='o@o.com', status='ACTIVE')
        self.get('browse/', 400, company_id=other.pk, payroll_run_id=self.run.pk)

    # ── location ────────────────────────────────────────────────────────────
    def test_other_locations_are_hidden_everywhere(self):
        self._pin_locations()
        self.assertEqual(self.ids(pay_period_id=self.period.pk), {'EMP-A'})
        self.browse(404, employee_id='EMP-B')
        self.get(f'browse/{self.record_a.pk}/')
        self.get(f'browse/{self.record_b.pk}/', 404)
        self.get('browse/forecast/', 404, company_id=self.company.pk, employee_id='EMP-B')
        self.get(f'{self.record_a.pk}/fetch-payroll-record/')
        self.get(f'{self.record_b.pk}/fetch-payroll-record/', 404)

        options = self.get('browse/utils/', company_id=self.company.pk, employee='true')
        self.assertEqual([e['employee_id'] for e in options['employees']['results']], ['EMP-A'])

        (run,) = self.get('browse/runs/', company_id=self.company.pk)['results']
        self.assertEqual(run['totals']['records'], 1)
        self.assertEqual(run['locations'], ['Site A'])
        self.assertEqual(dec(run['totals']['net_payable']), dec(self.record_a.net_salary))

    def test_other_locations_are_hidden_in_every_download(self):
        self._pin_locations()
        register = self.get('reports/payroll-register/preview/', payroll_run_id=self.run.pk)
        table = next(s for s in register['sections'] if s['kind'] == 'table')
        self.assertEqual([row['employee_code'] for row in table['rows']], ['EMP-A'])

        period = self.get('reports/payroll-pay-period/preview/', pay_period_id=self.period.pk)
        table = next(s for s in period['sections'] if s['kind'] == 'table')
        self.assertEqual([row['headcount'] for row in table['rows']], [1])

        for prefix in (f'{BASE}/reports', '/api/service_payroll/payroll/reports'):
            self.grant(self.reader, 'payroll-reports', 'view')
            response = self.client.get(
                f'{prefix}/payroll-employee-history/preview/', {'employee_id': 'EMP-B'})
            self.assertEqual(response.status_code, 400, prefix)

        payslips = {'company': self.company.pk, 'payroll_run_id': self.run.pk}
        one = self.client.get(f'{RUNS}/export-payroll-batch-doc/',
                              {**payslips, 'employee_id': 'EMP-A'})
        self.assertEqual(one.status_code, 200)
        self.assertEqual(one['Content-Type'], 'application/pdf')
        hidden = self.client.get(f'{RUNS}/export-payroll-batch-doc/',
                                 {**payslips, 'employee_id': 'EMP-B'})
        self.assertEqual(hidden.status_code, 404)

    def test_the_shared_run_export_is_only_narrowed_for_records_only_users(self):
        """With nothing left in scope the export has no rows; a run manager still gets it all."""
        self._pin_locations()
        PayrollRecord.objects.filter(pk=self.record_a.pk).delete()
        params = {'company': self.company.pk, 'payroll_run': self.run.pk, 'type': 'excel'}
        narrowed = self.client.get(f'{RUNS}/export-payroll/', params)
        self.assertEqual(narrowed.status_code, 404)

        self.grant(self.reader, 'payroll-run-management', 'export')
        whole = self.client.get(f'{RUNS}/export-payroll/', params)
        self.assertEqual(whole.status_code, 200)

    def test_a_run_with_nothing_readable_is_not_listed_in_the_period_download(self):
        self._pin_locations()
        self._run('APPROVED', 'Site B only', employees=[self.employee_b],
                  location=self.location_b)
        period = self.get('reports/payroll-pay-period/preview/', pay_period_id=self.period.pk)
        table = next(s for s in period['sections'] if s['kind'] == 'table')
        self.assertEqual([row['run_name'] for row in table['rows']], ['January Regular'])

    def test_the_run_warnings_name_only_readable_employees(self):
        self._pin_locations()
        for employee, record in ((self.employee_a, self.record_a), (self.employee_b, self.record_b)):
            PayrollSyncIssue.objects.create(
                payroll_run=self.run, employee=employee, pay_period=self.period,
                source='salary_advance', source_label='Salary Advance',
                object_id=str(record.pk), change_type='UPDATED')
            EmergencyAdvancePayout.objects.create(
                employee=employee, pay_period=self.period, amount=D('100'), reason='x')

        def named():
            url = '/api/service_payroll'
            params = {'payroll_run_id': self.run.pk}
            sync = self.client.get(f'{url}/payroll-sync-issues/for-run/', params).data
            urgent = self.client.get(f'{url}/emergency-advance-payouts/for-run/', params).data
            return {e['employee_id'] for e in sync['employees']}, set(urgent['by_employee'])

        self.assertEqual(named(), ({'EMP-A'}, {'EMP-A'}))
        self.grant(self.reader, 'payroll-run-management', 'view')
        self.assertEqual(named(), ({'EMP-A', 'EMP-B'}, {'EMP-A', 'EMP-B'}))

    def test_a_granted_location_opens_up(self):
        self._pin_locations()
        extra = UserExtentededPermission.objects.create(user=self.reader)
        extra.locations.add(self.location_b)
        self.assertEqual(self.ids(payroll_run_id=self.run.pk), {'EMP-A', 'EMP-B'})

    def test_a_transfer_leaves_old_records_with_the_old_location(self):
        self._pin_locations()
        self.employee_a.employee_working_location = self.location_b
        self.employee_a.save()
        (row,) = self.browse(employee_id='EMP-A')['results']
        self.assertEqual(row['location'], 'Site A')
        # Today's pay belongs to Site B, which this reader was not given.
        self.get('browse/forecast/', 404, company_id=self.company.pk, employee_id='EMP-A')

    def test_a_superuser_still_sees_records_with_no_saved_location(self):
        PayrollRecord.objects.update(payroll_location=None)
        self.assertEqual(self.browse(pay_period_id=self.period.pk)['count'], 0)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.ids(payroll_run_id=self.run.pk), {'EMP-A', 'EMP-B'})

    # ── status ──────────────────────────────────────────────────────────────
    def test_only_calculated_onwards_is_shown(self):
        self._pin_locations()
        for run_status in ('DRAFT', 'CANCELLED', 'FINALIZED', 'APPROVED', 'PAID'):
            self._run(run_status, run_status, employees=[self.employee_a],
                      location=self.location_a)
        rows = self.browse(employee_id='EMP-A')['results']
        self.assertEqual({row['run']['status'] for row in rows},
                         {'CALCULATED', 'FINALIZED', 'APPROVED', 'PAID'})
        listed = self.get('browse/runs/', company_id=self.company.pk)['results']
        self.assertEqual({run['status'] for run in listed},
                         {'CALCULATED', 'FINALIZED', 'APPROVED', 'PAID'})
        history = self.get('reports/payroll-employee-history/preview/', employee_id='EMP-A')
        table = next(s for s in history['sections'] if s['kind'] == 'table')
        self.assertEqual(len(table['rows']), 4)

    def test_a_scope_is_required(self):
        self.browse(400)

    # ── figures ─────────────────────────────────────────────────────────────
    def test_totals_equal_the_register_and_do_not_change_by_page(self):
        self.client.force_authenticate(self.admin)
        earned_run, _record = self._earned_basis_run()
        # Deductions beyond the salary: the sheet never prints a negative Net Payable.
        over = self._run('CALCULATED', 'Over-deducted', employees=[self.employee_a])
        over_record = over.payroll_records.get()
        over_record.loan_deductions = {'Personal Loan': '15000.00'}
        over_record.save()

        for run in (self.run, earned_run, over):
            with self.subTest(run.run_name):
                register = self.get('reports/payroll-register/preview/', payroll_run_id=run.pk)
                cards = {c['label']: dec(c['value']) for c in next(
                    s for s in register['sections'] if s['kind'] == 'cards')['items']}
                whole = self.browse(payroll_run_id=run.pk)
                paged = self.browse(payroll_run_id=run.pk, page_size=1)
                self.assertEqual(whole['totals'], paged['totals'])
                self.assertEqual(whole['totals']['records'], cards['Employees'])
                for key, label in (('monthly_total', 'Total Monthly Salary'),
                                   ('deductions_total', 'Total Deductions'),
                                   ('net_payable', 'Net Payable')):
                    self.assertEqual(dec(whole['totals'][key]), cards[label], label)
                    self.assertEqual(sum(dec(row[key]) for row in whole['results']),
                                     cards[label], label)

    def test_paid_and_outstanding_follow_the_record(self):
        self.client.force_authenticate(self.admin)
        PayrollRecord.objects.filter(pk=self.record_b.pk).update(amount_paid=D('1000'))
        data = self.browse(payroll_run_id=self.run.pk)
        self.record_a.refresh_from_db(); self.record_b.refresh_from_db()
        self.assertEqual(dec(data['totals']['paid']), self.record_a.net_salary + D('1000'))
        self.assertEqual(dec(data['totals']['outstanding']),
                         self.record_b.net_salary - D('1000'))
        self.assertEqual(self.ids(payroll_run_id=self.run.pk, payment_status='PAID'), {'EMP-A'})
        self.assertEqual(self.ids(payroll_run_id=self.run.pk, payment_status='PARTIAL'), {'EMP-B'})
        self.assertEqual(self.ids(payroll_run_id=self.run.pk, payment_status='UNPAID'), set())

    def test_search_and_filters_narrow_rows_and_totals_together(self):
        self.client.force_authenticate(self.admin)
        data = self.browse(payroll_run_id=self.run.pk, search='EMP-B')
        self.assertEqual([row['employee_id'] for row in data['results']], ['EMP-B'])
        self.assertEqual(data['totals']['records'], 1)
        self.assertEqual(self.browse(employee_id='EMP-A', date_from='2025-02-01')['count'], 0)
        self.assertEqual(self.browse(employee_id='EMP-A', date_to='2025-01-01')['count'], 1)

    def _filterable_run(self):
        """The fixture's run with something for every filter to tell apart."""
        self.client.force_authenticate(self.admin)
        self._pin_locations()
        other = reports.CompanyDepartment.objects.create(company=self.company, name='Accounts')
        PayrollRecord.objects.filter(pk=self.record_a.pk).update(department=self.department)
        PayrollRecord.objects.filter(pk=self.record_b.pk).update(
            department=other, amount_paid=D('1000'))
        third = self._employee('EMP-C', self.location_b)
        PayrollRecord.objects.create(
            payroll_run=self.run, employee=third, base_salary=D('12000'),
            payroll_location=self.location_b, department=self.department)
        return other

    def test_every_file_holds_the_rows_and_totals_on_screen(self):
        accounts = self._filterable_run()
        filters = (
            ({}, {'EMP-A', 'EMP-B', 'EMP-C'}),
            ({'location_id': self.location_b.pk}, {'EMP-B', 'EMP-C'}),
            ({'department_id': self.department.pk}, {'EMP-A', 'EMP-C'}),
            ({'payment_status': 'PAID'}, {'EMP-A'}),
            ({'payment_status': 'PARTIAL'}, {'EMP-B'}),
            ({'payment_status': 'UNPAID'}, {'EMP-C'}),
            ({'search': 'EMP-B'}, {'EMP-B'}),
            ({'search': 'Accounts'}, {'EMP-B'}),
            # The first letter is wrong, which only the slower second pass forgives.
            ({'search': 'Rester'}, {'EMP-A', 'EMP-B', 'EMP-C'}),
            ({'location_id': self.location_b.pk, 'department_id': self.department.pk,
              'payment_status': 'UNPAID', 'search': 'Tester'}, {'EMP-C'}),
            ({'location_id': self.location_a.pk, 'department_id': accounts.pk}, set()),
        )
        for params, expected in filters:
            for slug, subject in (('payroll-register', {'payroll_run_id': self.run.pk}),
                                  ('payroll-pay-period', {'pay_period_id': self.period.pk})):
                with self.subTest(slug=slug, **params):
                    screen = self.browse(**subject, **params)
                    self.assertEqual({row['employee_id'] for row in screen['results']}, expected)
                    data = self.get(f'reports/{slug}/preview/', **subject, **params)
                    cards = {c['label']: dec(c['value']) for c in next(
                        s for s in data['sections'] if s['kind'] == 'cards')['items']}
                    self.assertEqual(
                        [cards['Total Monthly Salary'], cards['Total Deductions'],
                         cards['Net Payable']],
                        [dec(screen['totals'][key])
                         for key in ('monthly_total', 'deductions_total', 'net_payable')])
                    table = next(s for s in data['sections'] if s['kind'] == 'table')
                    if slug == 'payroll-register':
                        self.assertEqual({row['employee_code'] for row in table['rows']}, expected)
                    else:
                        self.assertEqual(sum(row['headcount'] for row in table['rows']),
                                         len(expected))

    def test_the_payroll_sheet_and_payslips_follow_the_filters(self):
        self._filterable_run()
        for params, expected in (
                ({}, {'EMP-A', 'EMP-B', 'EMP-C'}),
                ({'location_id': self.location_b.pk, 'payment_status': 'UNPAID'}, {'EMP-C'}),
                ({'search': 'Accounts'}, {'EMP-B'})):
            with self.subTest(**params):
                sheet = self.client.get(f'{RUNS}/export-payroll/', {
                    'company': self.company.pk, 'payroll_run': self.run.pk,
                    'type': 'excel', **params})
                self.assertEqual(sheet.status_code, 200)
                book = openpyxl.load_workbook(BytesIO(sheet.content))
                cells = {cell for page in book for row in page.iter_rows(values_only=True)
                         for cell in row if isinstance(cell, str)}
                self.assertEqual(cells & {'EMP-A', 'EMP-B', 'EMP-C'}, expected)

                slips = self.client.get(f'{RUNS}/export-payroll-batch-doc/', {
                    'company': self.company.pk, 'payroll_run_id': self.run.pk, **params})
                self.assertEqual(slips.status_code, 200)
                # One page each; the text itself is compressed.
                self.assertEqual(len(re.findall(rb'/Type /Page\b', slips.content)), len(expected))

        for path, run in (('export-payroll', 'payroll_run'),
                          ('export-payroll-batch-doc', 'payroll_run_id')):
            refused = self.client.get(f'{RUNS}/{path}/', {
                'company': self.company.pk, run: self.run.pk, 'payment_status': 'NOPE'})
            self.assertEqual(refused.status_code, 400, path)

    def test_a_file_names_the_filters_that_narrowed_it(self):
        self._filterable_run()
        data = self.get('reports/payroll-register/preview/', payroll_run_id=self.run.pk,
                        location_id=self.location_b.pk, department_id=self.department.pk,
                        payment_status='UNPAID', search='Tester')
        info = next(s['data'] for s in data['sections'] if s['kind'] == 'info')
        self.assertEqual((info['location'], info['department'], info['payment_status'],
                          info['search']), ('Site B', 'Operations', 'Unpaid', 'Tester'))
        plain = self.get('reports/payroll-register/preview/', payroll_run_id=self.run.pk)
        info = next(s['data'] for s in plain['sections'] if s['kind'] == 'info')
        self.assertEqual(info['department'], 'All departments')
        self.assertNotIn('payment_status', info)

    def test_the_history_file_follows_its_filters(self):
        self._filterable_run()
        data = self.get('reports/payroll-employee-history/preview/', employee_id='EMP-A',
                        payment_status='UNPAID')
        table = next(s for s in data['sections'] if s['kind'] == 'table')
        self.assertEqual(table['rows'], [])

    def test_the_payslip_carries_its_payments_and_hold(self):
        self._pin_locations()
        PayrollRecordPayment.objects.create(
            payroll_run=self.run, employee=self.employee_a, payroll_record=self.record_a,
            amount=D('500'), payment_date=date(2025, 2, 5), payment_method='BANK')
        PayrollRecordHold.objects.create(
            payroll_run=self.run, employee=self.employee_a, reason='Clearance')
        data = self.get(f'browse/{self.record_a.pk}/')
        self.assertEqual([dec(p['amount']) for p in data['payments']], [D('500')])
        self.assertEqual(data['hold']['reason'], 'Clearance')
        self.assertTrue(data['record']['on_hold'])
        self.assertEqual(dec(data['breakdown']['totals']['net_wage']), self.record_a.net_salary)

    # ── dropdowns ───────────────────────────────────────────────────────────
    def test_dropdowns_offer_only_what_leads_somewhere(self):
        self._pin_locations()
        PayPeriod.objects.create(
            company=self.company, period_name='Empty', start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28), payment_date=date(2025, 3, 5), status='OPEN')
        self.employee_a.employee_status = 'Resigned'
        self.employee_a.save()
        data = self.get('browse/utils/', company_id=self.company.pk, company='true',
                        pay_period='true', payroll_run='true', employee='true', location='true',
                        department='true', selected_employee='EMP-A')
        self.assertEqual([p['period_name'] for p in data['payperiods']['results']],
                         ['January 2025'])
        self.assertEqual([r['run_name'] for r in data['payroll_run']['results']],
                         ['January Regular'])
        self.assertEqual([e['employee_id'] for e in data['employees']['results']], ['EMP-A'])
        self.assertEqual([loc['name'] for loc in data['locations']['results']], ['Site A'])
        self.assertEqual(data['companies'], [
            {'id': self.company.pk, 'name': self.company.name, 'short_name': self.company.short_name}])

    # ── estimate ────────────────────────────────────────────────────────────
    def _current_period(self):
        today = timezone.localdate()
        return PayPeriod.objects.create(
            company=self.company, period_name='Now', start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=15), payment_date=today + timedelta(days=20),
            status='OPEN')

    def test_the_estimate_is_computed_and_leaves_nothing_behind(self):
        self._pin_locations()
        self._current_period()

        def counts():
            return [m.objects.count() for m in (PayrollRun, PayrollRecord, PayrollLineItem)]
        before = counts()
        data = self.get('browse/forecast/', company_id=self.company.pk, employee_id='EMP-A')
        self.assertTrue(data['has_forecast'], data)
        self.assertGreater(dec(data['net']), 0)
        self.assertEqual(counts(), before)
        self.assertEqual(self.browse(employee_id='EMP-A')['count'], 1)

    def test_no_current_period_is_an_answer_not_an_error(self):
        self._pin_locations()
        data = self.get('browse/forecast/', company_id=self.company.pk, employee_id='EMP-A')
        self.assertFalse(data['has_forecast'])
        self.assertEqual(data['scenario'], 'NO_PERIOD')

    # ── unusual pay ─────────────────────────────────────────────────────────
    def _pay(self, period, nets, location=None, run_status='CALCULATED'):
        """One run in ``period`` paying each employee exactly the net given."""
        run = self._run(run_status, f'{period.period_name} pay', period=period)
        for employee, net in nets.items():
            record = PayrollRecord.objects.create(
                payroll_run=run, employee=employee, base_salary=D('10000'),
                payroll_location=location or self.location_a)
            PayrollRecord.objects.filter(pk=record.pk).update(net_salary=net)
        return run

    def _flag_periods(self):
        self.client.force_authenticate(self.admin)
        months = [PayPeriod.objects.create(
            company=self.company, period_name=f'{name} 2025', start_date=date(2025, month, 1),
            end_date=date(2025, month, 28), payment_date=date(2025, month, 28), status='OPEN')
            for month, name in ((3, 'March'), (4, 'April'))]
        people = {key: self._employee(f'EMP-{key}', self.location_a)
                  for key in ('UNDER', 'EXACT', 'OVER', 'UP', 'NEW', 'ZERO', 'SPLIT')}
        self._pay(months[0], {people['UNDER']: 10000, people['EXACT']: 10000,
                              people['OVER']: 10000, people['UP']: 10000,
                              people['ZERO']: 0, people['SPLIT']: 10000})
        self._pay(months[1], {people['UNDER']: 8010, people['EXACT']: 8000,
                              people['OVER']: 7990, people['UP']: 12000,
                              people['NEW']: 10000, people['ZERO']: 10000,
                              people['SPLIT']: 5000})
        self._pay(months[1], {people['SPLIT']: 5000})
        return months, people

    def test_a_large_change_is_flagged_from_the_limit_up(self):
        (_march, april), _people = self._flag_periods()
        flagged = self.browse(pay_period_id=april.pk, flag='LARGE_CHANGE')
        self.assertEqual({row['employee_id'] for row in flagged['results']},
                         {'EMP-EXACT', 'EMP-OVER', 'EMP-UP'})
        self.assertEqual(flagged['totals']['records'], 3)
        everyone = self.browse(pay_period_id=april.pk)
        rows = {row['employee_id']: row for row in everyone['results']}
        self.assertEqual(rows['EMP-EXACT']['flags'], ['LARGE_CHANGE'])
        self.assertEqual((rows['EMP-EXACT']['earlier']['period_name'],
                          rows['EMP-EXACT']['earlier']['change_percent']), ('March 2025', -20.0))
        # No earlier pay, or none taken home, gives nothing to measure against.
        self.assertIsNone(rows['EMP-NEW']['earlier'])
        self.assertEqual((rows['EMP-NEW']['flags'], rows['EMP-ZERO']['flags']), ([], []))
        # Two runs of one period are that period's pay, not two halves of it.
        self.assertEqual(rows['EMP-SPLIT']['flags'], [])
        self.assertEqual(everyone['flags']['LARGE_CHANGE'], 3)
        self.assertEqual(flagged['flags'], everyone['flags'])

        for limit, expected in (('10', 4), ('30', 0), ('50', 0)):
            self.assertEqual(self.browse(pay_period_id=april.pk, flag='LARGE_CHANGE',
                                         change_limit=limit)['count'], expected, limit)
        self.browse(400, pay_period_id=april.pk, change_limit='15')
        self.browse(400, pay_period_id=april.pk, flag='NOPE')

    def test_pay_that_deductions_used_up_is_flagged(self):
        self.client.force_authenticate(self.admin)
        run = self._run('CALCULATED', 'Over', employees=[self.employee_a])
        record = run.payroll_records.get()
        record.loan_deductions = {'Personal Loan': '15000.00'}
        record.save()
        (row,) = self.browse(payroll_run_id=run.pk, flag='ANY')['results']
        self.assertEqual(row['flags'], ['NO_TAKE_HOME', 'DEDUCTIONS_EXCEED'])
        # All of the pay, and no more than it.
        record.loan_deductions = {'Personal Loan': '10000.00'}
        record.save()
        (row,) = self.browse(payroll_run_id=run.pk, flag='ANY')['results']
        self.assertEqual(row['flags'], ['NO_TAKE_HOME'])

    def test_a_flag_never_measures_against_pay_the_reader_cannot_see(self):
        (march, april), people = self._flag_periods()
        PayrollRecord.objects.filter(payroll_run__pay_period=march,
                                     employee=people['OVER']).update(
            payroll_location=self.location_b)
        self.client.force_authenticate(self.reader)
        rows = {row['employee_id']: row
                for row in self.browse(pay_period_id=april.pk)['results']}
        self.assertIsNone(rows['EMP-OVER']['earlier'])
        self.assertEqual(rows['EMP-OVER']['flags'], [])
        self.assertEqual(rows['EMP-EXACT']['flags'], ['LARGE_CHANGE'])

    def test_files_follow_the_unusual_pay_filter(self):
        (_march, april), _people = self._flag_periods()
        params = {'pay_period_id': april.pk, 'flag': 'LARGE_CHANGE', 'change_limit': '10',
                  'search': 'EMP-UNDER'}
        screen = self.browse(**params)
        self.assertEqual(screen['count'], 1)
        data = self.get('reports/payroll-pay-period/preview/', **params)
        cards = {c['label']: dec(c['value']) for c in next(
            s for s in data['sections'] if s['kind'] == 'cards')['items']}
        self.assertEqual(cards['Total Monthly Salary'], screen['totals']['monthly_total'])
        info = next(s['data'] for s in data['sections'] if s['kind'] == 'info')
        self.assertEqual((info['unusual_pay'], info['large_change_from']),
                         ('Large change in net pay', '10%'))

    # ── two periods ─────────────────────────────────────────────────────────
    def _two_periods(self):
        """January is the fixture. February: A twice, B gone, C new, D unchanged."""
        self._pin_locations()
        PayrollRecord.objects.filter(payroll_run=self.run).update(department=self.department)
        self.employee_b.employee_status = 'Resigned'
        self.employee_b.save()
        joiner = self._employee('EMP-C', self.location_a)
        steady = self._employee('EMP-D', self.location_a)
        self.employee_a.employee_joining_date = date(2024, 1, 1)
        self.employee_a.save()
        joiner.employee_joining_date = date(2025, 2, 1)
        joiner.save()
        PayrollRecord.objects.create(payroll_run=self.run, employee=steady,
                                     base_salary=D('10000'), payroll_location=self.location_a)
        self.february = PayPeriod.objects.create(
            company=self.company, period_name='February 2025', start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28), payment_date=date(2025, 3, 5), status='OPEN')
        # An empty period between nothing and nothing: created ahead, never run.
        PayPeriod.objects.create(
            company=self.company, period_name='Stub', start_date=date(2025, 1, 15),
            end_date=date(2025, 1, 20), payment_date=date(2025, 1, 25), status='OPEN')
        self._run('CALCULATED', 'Feb 1', period=self.february, location=self.location_a,
                  employees=[self.employee_a, joiner, steady])
        self._run('CALCULATED', 'Feb 2', period=self.february, location=self.location_a,
                  employees=[self.employee_a])

    def compare(self, expect=200, **params):
        return self.get('browse/compare/', expect, company_id=self.company.pk,
                        **{'pay_period_id': self.february.pk, **params})

    def test_the_groups_add_up_to_the_whole_change(self):
        self._two_periods()
        self.client.force_authenticate(self.admin)
        data = self.compare()
        rows = {row['employee_id']: row for row in data['results']}
        self.record_a.refresh_from_db(); self.record_b.refresh_from_db()

        self.assertEqual(data['subject']['earlier']['period_name'], 'January 2025')
        self.assertEqual({key: row['group'] for key, row in rows.items()}, {
            'EMP-A': 'CHANGED', 'EMP-B': 'EARLIER_ONLY', 'EMP-C': 'THIS_ONLY'})
        # Both February runs count, once, as one person.
        self.assertEqual(rows['EMP-A']['net'], D('20000'))
        self.assertEqual(rows['EMP-A']['change'], D('20000') - self.record_a.net_salary)
        self.assertEqual((rows['EMP-B']['movement'], rows['EMP-C']['movement'],
                          rows['EMP-A']['movement']), ('LEFT', 'JOINED', None))

        summary = data['summary']
        self.assertEqual(summary['groups']['SAME']['count'], 1)
        self.assertEqual((summary['employees_now'], summary['employees_then']), (3, 3))
        self.assertEqual(sum(group['change'] for group in summary['groups'].values()),
                         summary['change'])
        for period, key in ((self.february, 'net_now'), (self.period, 'net_then')):
            self.assertEqual(summary[key],
                             self.browse(pay_period_id=period.pk)['totals']['net_payable'])
        sizes = [abs(row['change']) for row in data['results']]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual([row['employee_id'] for row in self.compare(group='SAME')['results']],
                         ['EMP-D'])

    def test_comparing_the_other_way_round_names_nobody_a_joiner(self):
        self._two_periods()
        self.client.force_authenticate(self.admin)
        data = self.compare(pay_period_id=self.period.pk, compare_period_id=self.february.pk)
        self.assertEqual({row['movement'] for row in data['results']}, {None})

    def test_a_comparison_keeps_to_the_readers_locations_and_filters(self):
        self._two_periods()
        data = self.compare()
        self.assertEqual({row['employee_id'] for row in data['results']}, {'EMP-A', 'EMP-C'})
        self.assertEqual(data['summary']['employees_then'], 2)
        self.assertEqual({row['employee_id'] for row in self.compare(search='EMP-C')['results']},
                         {'EMP-C'})
        self.assertEqual(self.compare(location_id=self.location_b.pk)['count'], 0)
        report = self.get('reports/payroll-comparison/preview/', pay_period_id=self.february.pk,
                          compare_period_id=self.period.pk)
        table = next(s for s in report['sections'] if s.get('title', s.get('header')) == 'Employees Behind the Change')
        self.assertEqual({row['employee_code'] for row in table['rows']}, {'EMP-A', 'EMP-C'})

    def test_a_comparison_needs_two_periods(self):
        self._two_periods()
        self.compare(400, compare_period_id=self.february.pk)
        self.compare(404, compare_period_id=999999)
        first = self.compare(pay_period_id=self.period.pk)
        self.assertIsNone(first['subject']['earlier'])
        self.assertEqual(first['results'], [])
        # Two runs would tell the reader about runs that are not theirs to see.
        self.get('reports/payroll-comparison/preview/', 400, payroll_run_id=self.run.pk,
                 compare_run_id=self.run.pk)

    def test_the_comparison_file_matches_the_screen(self):
        self._two_periods()
        self.client.force_authenticate(self.admin)
        both = {'pay_period_id': self.february.pk, 'compare_period_id': self.period.pk}
        for params in ({}, {'search': 'EMP-B'}, {'location_id': self.location_a.pk},
                       {'group': 'CHANGED'}):
            with self.subTest(**params):
                screen = self.compare(**both, **params)
                data = self.get('reports/payroll-comparison/preview/', **both, **params)
                cards = {c['label']: dec(c['value']) for c in next(
                    s for s in data['sections'] if s['kind'] == 'cards')['items']}
                self.assertEqual(
                    [cards['February 2025'], cards['January 2025'], cards['Change']],
                    [screen['summary'][key] for key in ('net_now', 'net_then', 'change')])
                table = next(s for s in data['sections']
                             if s.get('title', s.get('header')) == 'Employees Behind the Change')
                self.assertEqual(
                    {row['employee_code']: dec(row['movement']) for row in table['rows']},
                    {row['employee_id']: row['change'] for row in screen['results']})
        for kind in ('pdf', 'excel'):
            self.get(f'reports/payroll-comparison/{kind}/', **both)
            response = self.client.get(
                f'/api/service_payroll/payroll/reports/payroll-comparison/{kind}/', both)
            self.assertEqual(response.status_code, 200)

    # ── the history report ──────────────────────────────────────────────────
    def test_the_history_report_in_every_format_and_date_range(self):
        self._pin_locations()
        february = PayPeriod.objects.create(
            company=self.company, period_name='February 2025', start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28), payment_date=date(2025, 3, 5), status='OPEN')
        self._run('PAID', 'February', period=february, employees=[self.employee_a],
                  location=self.location_a)

        def cards(**params):
            data = self.get('reports/payroll-employee-history/preview/',
                            employee_id='EMP-A', company_id=self.company.pk, **params)
            section = next(s for s in data['sections'] if s['kind'] == 'cards')
            return {c['label']: dec(c['value']) for c in section['items']}, data

        both, _data = cards()
        self.assertEqual(both['Net Payable'], self.record_a.net_salary + D('10000'))
        # January is only calculated, February is paid.
        self.assertEqual(both['Net Not Final Yet'], self.record_a.net_salary)
        self.assertEqual(both['Total Monthly Salary'] - both['Total Deductions'],
                         both['Net Payable'])
        only_february, data = cards(date_from='2025-02-01')
        info = next(s['data'] for s in data['sections'] if s['kind'] == 'info')
        self.assertEqual(info['pay_periods'], '1')
        self.assertNotIn('Net Not Final Yet', only_february)

        self.grant(self.reader, 'payroll-reports', 'view', 'export')
        for prefix in (f'{BASE}/reports', '/api/service_payroll/payroll/reports'):
            for kind, magic in (('pdf', b'%PDF'), ('excel', b'PK')):
                response = self.client.get(f'{prefix}/payroll-employee-history/{kind}/',
                                           {'employee_id': 'EMP-A'})
                self.assertEqual(response.status_code, 200)
                body = (b''.join(response.streaming_content) if response.streaming
                        else response.content)
                self.assertTrue(body.startswith(magic), (prefix, kind))

    def test_every_download_renders(self):
        self._pin_locations()
        for slug, params in (('payroll-register', {'payroll_run_id': self.run.pk}),
                             ('payroll-pay-period', {'pay_period_id': self.period.pk})):
            for kind in ('pdf', 'excel'):
                self.assertEqual(
                    self.client.get(f'{BASE}/reports/{slug}/{kind}/', params).status_code, 200)
