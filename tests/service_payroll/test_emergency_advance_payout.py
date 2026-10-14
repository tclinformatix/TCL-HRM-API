"""
Emergency Advance & Early Payouts, and the payroll sync warnings.

The fixture's June 2026 run is APPROVED: ADV001 is owed 48,500. October 2026 has no run
yet. These cases pin:

* **the mode is decided by the employee's payroll** — approved means disburse the computed
  net, anything earlier means a NOT_MIGRATED placeholder at the salary-structure default;
* **disbursing pays through payroll's own mark-as-paid** and leaves a DISBURSED row, and
  refuses rather than paying when the salary is held, paid, or under an open request;
* **importing into Salary Advance** marks the row MIGRATED once, and deleting the draft
  advance puts it back;
* **sync issues** open when a payroll input changes under a CALCULATED/FINALIZED run, are
  ignored for changes payroll does not read, and close when the employee is recalculated.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

from rest_framework import status

from attendance.models import AttendanceSettings
from employee.models import EmployeeBasicInformation
from service_payroll import payroll_sync
from service_payroll.models import (
    AllowanceType, EmergencyAdvancePayout, EmployeeAllowance, EmployeeSalaryStructure,
    PayPeriod, PayrollPaymentCollection, PayrollRecord, PayrollRecordHold, PayrollRun,
    PayrollSettings, PayrollSyncIssue, SalaryAdvance, SalaryStructure,
)

from .test_partial_disbursement import POST, _erp_answer, _PartialFixture

BASE = '/api/service_payroll/emergency-advance-payouts/'
ADVANCE_CREATE = '/api/service_payroll/salary-advances/create/'
SYNC_FOR_RUN = '/api/service_payroll/payroll-sync-issues/for-run/'


class _EmergencyFixture(_PartialFixture):

    def setUp(self):
        super().setUp()
        # created_by / migrated_by are resolved from request.user.username.
        EmployeeBasicInformation.objects.create(
            employee_id='ADVTEST', employee_first_name='Payroll', employee_last_name='Officer',
            employee_company=self.company, employee_status='Active',
            employee_salary_location=self.head_office, employee_joining_date=date(2020, 1, 1))
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('50000.00'), is_active=True)
        for employee in (self.ho_employee, self.site_employee):
            EmployeeSalaryStructure.objects.create(
                employee=employee, salary_structure=self.structure,
                effective_from=date(2024, 1, 1), is_active=True)
        self.october = PayPeriod.objects.create(
            company=self.company, period_name='October 2026',
            start_date=date(2026, 10, 1), end_date=date(2026, 10, 31),
            payment_date=date(2026, 11, 5))
        # Importing a row creates a salary advance, which is capped by the employee's
        # projected net pay — so payroll has to be configured enough to project it.
        AttendanceSettings.objects.get_or_create(company=self.company, defaults={
            'tracking_methods': ['manual'],
            'working_days': ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            'standard_work_hours': Decimal('8.00'),
        })
        PayrollSettings.objects.get_or_create(company=self.company, defaults={
            'payroll_frequency': 'MONTHLY', 'currency': 'BDT', 'pay_period_start_day': 1,
            'pay_period_end_day': 31, 'default_payment_date': 5,
            'standard_working_hours_per_day': 8, 'tax_calculation_enabled': False,
        })

    def _state(self, employee, period):
        return self.client.get(f'{BASE}period-state/', {
            'company_id': self.company.pk, 'employee_id': employee.employee_id,
            'pay_period_id': period.pk})

    def _create(self, employee, period, **extra):
        body = {'company_id': self.company.pk, 'employee': employee.employee_id,
                'pay_period': period.pk, **extra}
        return self.client.post(f'{BASE}create/', body, format='json')

    def _disburse(self, employee, period, **extra):
        body = {'company_id': self.company.pk, 'employee': employee.employee_id,
                'pay_period': period.pk, 'payment_date': '2026-07-05',
                'disbursement': {'method': 'BANK'}, **extra}
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(f'{BASE}disburse/', body, format='json')
        return response, post

    def _calculated_october_run(self, *employees):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.october, status='CALCULATED',
            run_name='Regular Payroll - October 2026',
            fiscal_start_year=date(2026, 7, 1), fiscal_end_year=date(2027, 6, 30))
        for employee in employees:
            run.employees.add(employee)
            PayrollRecord.objects.create(payroll_run=run, employee=employee,
                                         base_salary=Decimal('50000'))
        return run


class PeriodStateTests(_EmergencyFixture):

    def test_an_approved_salary_is_disbursed_at_its_outstanding_net(self):
        response = self._state(self.ho_employee, self.period)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['mode'], 'DISBURSE')
        self.assertEqual(response.data['amount'], Decimal('48500.00'))
        self.assertFalse(response.data['amount_editable'])

    def test_a_period_without_payroll_offers_the_structure_default(self):
        response = self._state(self.ho_employee, self.october)
        self.assertEqual(response.data['mode'], 'NOT_MIGRATED')
        self.assertEqual(response.data['payroll_status'], 'NO_RUN')
        self.assertEqual(response.data['default_amount'], Decimal('50000.00'))
        self.assertTrue(response.data['amount_editable'])
        self.assertIsNone(response.data['warning'])

    def test_the_custom_base_salary_wins_over_the_structure(self):
        EmployeeSalaryStructure.objects.filter(employee=self.ho_employee).update(
            custom_base_salary=Decimal('61000.00'))
        response = self._state(self.ho_employee, self.october)
        self.assertEqual(response.data['default_amount'], Decimal('61000.00'))

    def test_a_calculated_run_warns(self):
        self._calculated_october_run(self.ho_employee)
        response = self._state(self.ho_employee, self.october)
        self.assertEqual(response.data['mode'], 'NOT_MIGRATED')
        self.assertIn('already calculated', response.data['warning'])

    def test_a_paid_salary_is_blocked(self):
        self._pay(['ADV001'])
        response = self._state(self.ho_employee, self.period)
        self.assertEqual(response.data['mode'], 'BLOCKED')
        self.assertIn('already been paid', response.data['blocked_reason'])

    def test_a_held_salary_is_blocked(self):
        PayrollRecordHold.objects.create(payroll_run=self.run, employee=self.ho_employee,
                                         reason='Clearance')
        response = self._state(self.ho_employee, self.period)
        self.assertEqual(response.data['mode'], 'BLOCKED')
        self.assertIn('on hold', response.data['blocked_reason'])

    def test_an_open_early_payout_request_blocks(self):
        PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=self.ho_employee, status='PENDING',
            amount=Decimal('48500'))
        response = self._state(self.ho_employee, self.period)
        self.assertEqual(response.data['mode'], 'BLOCKED')
        self.assertEqual(response.data['early_payout_request']['status'], 'PENDING')


class DisburseTests(_EmergencyFixture):

    def test_disbursing_pays_the_salary_and_records_it(self):
        response, post = self._disburse(self.ho_employee, self.period, reason='Hospital bill')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(post.call_count, 1, 'one ERP voucher, posted by mark_as_paid')

        record = PayrollRecord.objects.get(payroll_run=self.run, employee=self.ho_employee)
        self.assertTrue(record.is_paid)

        row = EmergencyAdvancePayout.objects.get(pk=response.data['id'])
        self.assertEqual(row.kind, EmergencyAdvancePayout.KIND_EARLY_PAYOUT)
        self.assertEqual(row.status, EmergencyAdvancePayout.STATUS_DISBURSED)
        self.assertEqual(row.amount, Decimal('48500.00'))
        self.assertEqual(row.payroll_run, self.run)
        self.assertEqual(row.disbursed_by.employee_id, 'ADVTEST')

    def test_a_second_disburse_is_refused(self):
        self._disburse(self.ho_employee, self.period)
        response, post = self._disburse(self.ho_employee, self.period)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(post.call_count, 0)
        self.assertEqual(EmergencyAdvancePayout.objects.count(), 1)

    def test_an_unapproved_period_cannot_be_disbursed(self):
        response, post = self._disburse(self.ho_employee, self.october)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('not approved', response.data['error'])
        self.assertEqual(post.call_count, 0)

    def test_an_erp_refusal_leaves_nothing_behind(self):
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingError,
        )
        body = {'company_id': self.company.pk, 'employee': 'ADV001', 'pay_period': self.period.pk,
                'payment_date': '2026-07-05', 'disbursement': {'method': 'BANK'}}
        with mock.patch(POST, side_effect=ERPAccountingError('No bank account mapped')):
            response = self.client.post(f'{BASE}disburse/', body, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(EmergencyAdvancePayout.objects.exists())
        self.assertFalse(PayrollRecord.objects.get(
            payroll_run=self.run, employee=self.ho_employee).is_paid)


class NotMigratedTests(_EmergencyFixture):

    def test_saving_at_the_default(self):
        response = self._create(self.ho_employee, self.october, amount='50000')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        row = EmergencyAdvancePayout.objects.get(pk=response.data['id'])
        self.assertEqual(row.status, EmergencyAdvancePayout.STATUS_NOT_MIGRATED)
        self.assertEqual(row.kind, EmergencyAdvancePayout.KIND_EMERGENCY_ADVANCE)
        self.assertEqual(row.amount_source, EmergencyAdvancePayout.AMOUNT_SOURCE_SALARY_DEFAULT)

    def test_an_edited_amount_is_manual(self):
        response = self._create(self.ho_employee, self.october, amount='12000')
        self.assertEqual(response.data['amount_source'], 'MANUAL')
        self.assertEqual(Decimal(response.data['amount']), Decimal('12000.00'))

    def test_one_open_placeholder_per_period(self):
        self._create(self.ho_employee, self.october, amount='1000')
        response = self._create(self.ho_employee, self.october, amount='2000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', response.data['error'])

    def test_an_approved_period_cannot_be_saved_as_not_migrated(self):
        response = self._create(self.ho_employee, self.period, amount='1000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already approved', response.data['error'])

    def test_only_not_migrated_rows_can_be_edited_or_deleted(self):
        response, _ = self._disburse(self.ho_employee, self.period)
        pk = response.data['id']
        self.assertEqual(self.client.patch(f'{BASE}{pk}/update/', {'amount': '1'}, format='json')
                         .status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.delete(f'{BASE}{pk}/delete/').status_code,
                         status.HTTP_400_BAD_REQUEST)

    def test_employee_context(self):
        self._pay(['ADV001'])
        self._create(self.ho_employee, self.october, amount='5000')
        response = self.client.get(f'{BASE}employee-context/', {
            'company_id': self.company.pk, 'employee_id': 'ADV001'})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['last_salary_disbursement']['amount_paid'], Decimal('48500.00'))
        self.assertIsNone(response.data['last_salary_advance'])
        self.assertEqual(len(response.data['not_migrated']), 1)


class MigrationTests(_EmergencyFixture):

    def _import(self, row, **overrides):
        body = {'employee': row.employee_id, 'advance_amount': str(row.amount),
                'advance_date': '2026-10-01', 'recovery_start_period': row.pay_period_id,
                'recovery_installments': 1, 'source_emergency_record': row.pk, **overrides}
        return self.client.post(ADVANCE_CREATE, body, format='json')

    def _row(self):
        response = self._create(self.ho_employee, self.october, amount='20000')
        return EmergencyAdvancePayout.objects.get(pk=response.data['id'])

    def test_importing_marks_the_row_migrated(self):
        row = self._row()
        response = self._import(row)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        row.refresh_from_db()
        self.assertEqual(row.status, EmergencyAdvancePayout.STATUS_MIGRATED)
        self.assertEqual(row.migrated_advance_id, response.data['id'])
        self.assertEqual(response.data['emergency_source']['id'], row.pk)

    def test_a_row_is_imported_once(self):
        row = self._row()
        self._import(row)
        SalaryAdvance.objects.update(status='APPROVED')  # let a second advance be raised
        response = self._import(row)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(SalaryAdvance.objects.count(), 1, 'the second advance rolled back')

    def test_the_employee_must_match(self):
        row = self._row()
        response = self._import(row, employee='ADV002')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(SalaryAdvance.objects.exists())

    def test_deleting_the_draft_advance_puts_the_row_back(self):
        row = self._row()
        advance_id = self._import(row).data['id']
        response = self.client.delete(f'/api/service_payroll/salary-advances/{advance_id}/delete/')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        row.refresh_from_db()
        self.assertEqual(row.status, EmergencyAdvancePayout.STATUS_NOT_MIGRATED)
        self.assertIsNone(row.migrated_advance_id)

    def test_the_import_list_holds_only_not_migrated_rows(self):
        row = self._row()
        self._disburse(self.ho_employee, self.period)
        response = self.client.get('/api/service_payroll/salary-advances/importable-emergency-records/',
                                   {'company_id': self.company.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual([r['id'] for r in response.data['results']], [row.pk])


class PayrollSyncTests(_EmergencyFixture):

    def setUp(self):
        super().setUp()
        self.october_run = self._calculated_october_run(self.ho_employee, self.site_employee)
        self.allowance_type = AllowanceType.objects.create(
            company=self.company, allowance_name='Mobile', allowance_code='MOB')

    def _allowance(self, employee, **extra):
        return EmployeeAllowance.objects.create(
            employee=employee, allowance_type=self.allowance_type, amount=Decimal('1500'),
            effective_from=date(2026, 10, 1), **extra)

    def _issues(self, run=None):
        return PayrollSyncIssue.objects.filter(payroll_run=run or self.october_run,
                                               resolved_at__isnull=True)

    def test_an_input_added_after_calculation_opens_an_issue(self):
        allowance = self._allowance(self.ho_employee)
        issue = self._issues().get()
        self.assertEqual(issue.employee, self.ho_employee)
        self.assertEqual(issue.source, 'employee_allowance')
        self.assertEqual(issue.object_id, str(allowance.pk))
        self.assertEqual(issue.change_type, 'CREATED')

    def test_an_emergency_advance_under_a_calculated_run_is_flagged(self):
        response = self._create(self.ho_employee, self.october, amount='3000')
        issue = self._issues().get()
        self.assertEqual(issue.source, 'emergency_advance')
        self.assertTrue(self.client.get(f"{BASE}{response.data['id']}/fetch/").data['has_sync_issue'])

    def test_an_inactive_input_is_not_flagged(self):
        self._allowance(self.ho_employee, is_active=False)
        self.assertFalse(self._issues().exists())

    def test_an_edit_payroll_does_not_read_is_not_flagged(self):
        with payroll_sync.suppressed():
            allowance = self._allowance(self.ho_employee)
        allowance.remarks = 'Renamed the note'
        allowance.save()
        self.assertFalse(self._issues().exists())

    def test_a_money_edit_is_flagged_once(self):
        with payroll_sync.suppressed():
            allowance = self._allowance(self.ho_employee)
        for amount in ('1600', '1700'):
            allowance.amount = Decimal(amount)
            allowance.save()
        issue = self._issues().get()
        self.assertEqual(issue.change_type, 'UPDATED')

    def test_deactivating_is_flagged_and_deleting_too(self):
        with payroll_sync.suppressed():
            allowance = self._allowance(self.ho_employee)
        allowance.is_active = False
        allowance.save()
        self.assertEqual(self._issues().get().change_type, 'UPDATED')

        with payroll_sync.suppressed():
            other = self._allowance(self.site_employee)
        other.delete()
        self.assertEqual(self._issues().get(employee=self.site_employee).change_type, 'DELETED')

    def test_an_input_outside_the_window_is_not_flagged(self):
        EmployeeAllowance.objects.create(
            employee=self.ho_employee, allowance_type=self.allowance_type,
            amount=Decimal('1500'), effective_from=date(2026, 11, 1))
        self.assertFalse(self._issues().exists())

    def test_approved_and_draft_runs_are_not_tracked(self):
        for run_status in ('APPROVED', 'DRAFT'):
            PayrollSyncIssue.objects.all().delete()
            self.october_run.status = run_status
            self.october_run.save(update_fields=['status'])
            self._allowance(self.ho_employee)
            self.assertFalse(self._issues().exists(), run_status)

    def test_recalculating_resolves(self):
        self._allowance(self.ho_employee)
        self._allowance(self.site_employee)
        payroll_sync.resolve_issues(self.october_run, [self.ho_employee])
        self.assertEqual(list(self._issues().values_list('employee_id', flat=True)),
                         [self.site_employee.pk])
        payroll_sync.resolve_issues(self.october_run)
        self.assertFalse(self._issues().exists())

    def test_the_run_endpoint_groups_by_employee_and_source(self):
        self._allowance(self.ho_employee)
        self._create(self.ho_employee, self.october, amount='3000')
        response = self.client.get(SYNC_FOR_RUN, {'payroll_run_id': self.october_run.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['issue_count'], 2)
        self.assertEqual(response.data['employee_count'], 1)
        self.assertEqual({s['source'] for s in response.data['by_source']},
                         {'employee_allowance', 'emergency_advance'})
        employee = response.data['employees'][0]
        self.assertEqual(employee['employee_id'], 'ADV001')
        self.assertIsNotNone(employee['payroll_record_id'])

    def _emergency_issue(self, row):
        return PayrollSyncIssue.objects.filter(
            payroll_run=self.october_run, source='emergency_advance', object_id=str(row.pk)).first()

    def test_recalculating_leaves_a_not_migrated_record_flagged(self):
        response = self._create(self.ho_employee, self.october, amount='3000')
        self._allowance(self.ho_employee)
        payroll_sync.resolve_issues(self.october_run, [self.ho_employee])
        open_now = self._issues()
        self.assertEqual(list(open_now.values_list('source', flat=True)), ['emergency_advance'],
                         'the allowance is in the payroll now; the emergency advance is not')
        self.assertEqual(open_now.get().object_id, str(response.data['id']))

    def test_a_migrated_record_stays_flagged_until_its_advance_is_disbursed(self):
        row = EmergencyAdvancePayout.objects.get(
            pk=self._create(self.ho_employee, self.october, amount='3000').data['id'])
        advance = SalaryAdvance.objects.create(
            employee=self.ho_employee, advance_amount=Decimal('3000'),
            advance_date=date(2026, 10, 1), recovery_start_period=self.october,
            recovery_installments=1, installment_amount=Decimal('3000'),
            remaining_balance=Decimal('3000'), status='APPROVED')
        row.status = EmergencyAdvancePayout.STATUS_MIGRATED
        row.migrated_advance = advance
        row.save()

        payroll_sync.resolve_issues(self.october_run)
        self.assertIsNotNone(self._emergency_issue(row), 'approved is not yet recovered by payroll')

        advance.status = 'DISBURSED'
        advance.save()
        payroll_sync.resolve_issues(self.october_run)
        self.assertFalse(self._issues().exists(), 'disbursed: payroll recovers it, both resolve')

    def test_a_deleted_record_resolves_on_recalculation(self):
        pk = self._create(self.ho_employee, self.october, amount='3000').data['id']
        self.client.delete(f'{BASE}{pk}/delete/')
        payroll_sync.resolve_issues(self.october_run)
        self.assertFalse(self._issues().exists())

    def test_the_run_endpoint_says_what_recalculating_will_clear(self):
        self._create(self.ho_employee, self.october, amount='3000')
        self._allowance(self.site_employee)
        data = self.client.get(SYNC_FOR_RUN, {'payroll_run_id': self.october_run.pk}).data
        self.assertEqual(data['pending_count'], 1)
        by_employee = {e['employee_id']: e for e in data['employees']}
        self.assertFalse(by_employee['ADV001']['recalculable'])
        self.assertFalse(by_employee['ADV001']['issues'][0]['clears_on_recalculate'])
        self.assertTrue(by_employee['ADV002']['recalculable'])

    def test_an_advance_becoming_recoverable_is_flagged(self):
        with payroll_sync.suppressed():
            advance = SalaryAdvance.objects.create(
                employee=self.ho_employee, advance_amount=Decimal('9000'),
                advance_date=date(2026, 9, 20), recovery_start_period=self.october,
                recovery_installments=3, installment_amount=Decimal('3000'),
                remaining_balance=Decimal('9000'), status='APPROVED')
        self.assertFalse(self._issues().exists())
        advance.status = 'DISBURSED'
        advance.save()
        self.assertEqual(self._issues().get().source, 'salary_advance')
