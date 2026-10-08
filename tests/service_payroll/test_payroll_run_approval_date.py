"""
A payroll run records when it was approved, and by whom.

The signatory handler used to flip the status and nothing else, so every run approved
through the chain showed no approval date on its page. Now approval stamps it, a
rejection that unwinds the run clears it, and migration 0119 fills it in for runs approved
before the fix — from the accrual voucher approval raised.
"""

import importlib
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from django.apps import apps

from service_payroll.models import ERPVoucherReference, PayrollRun
from service_payroll.utils.utils_payroll.utils_payroll_signatory_handler import (
    PayrollSignatoryHandler,
)

from .test_partial_disbursement import _PartialFixture

MODULE = 'service_payroll.utils.utils_payroll.utils_payroll_signatory_handler'


class ApprovalDateTests(_PartialFixture):

    def _quietly(self):
        return [
            mock.patch(f'{MODULE}.PayrollApprovalUtil'),
            mock.patch(f'{MODULE}.post_payroll_accrual'),
            mock.patch(f'{MODULE}.notification_service'),
            mock.patch(f'{MODULE}.Permission'),
            mock.patch(f'{MODULE}.ManagePermission'),
            mock.patch('service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow'
                       '.reverse_payroll_run_vouchers', return_value=[]),
        ]

    def _handle(self, method, payload):
        patches = self._quietly()
        for patch in patches:
            patch.start()
        try:
            getattr(PayrollSignatoryHandler(), method)(self.run.pk, payload)
        finally:
            for patch in patches:
                patch.stop()
        self.run.refresh_from_db()

    def test_approval_stamps_the_date_and_the_approver(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(status='FINALIZED', approved_at=None)
        self._handle('on_approved', {'actor': self.ho_employee.employee_id})
        self.assertEqual(self.run.status, 'APPROVED')
        self.assertIsNotNone(self.run.approved_at)
        self.assertEqual(self.run.approved_by_id, self.ho_employee.pk)

    def test_an_unknown_approver_still_gets_a_date(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(status='FINALIZED', approved_at=None)
        self._handle('on_approved', {'actor': 'ERP-ONLY-USER'})
        self.assertIsNotNone(self.run.approved_at)
        self.assertIsNone(self.run.approved_by_id)

    def test_a_rejection_after_approval_clears_it(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(status='FINALIZED')
        self._handle('on_approved', {'actor': self.ho_employee.employee_id})
        self._handle('on_rejected', {})
        self.assertEqual(self.run.status, 'CALCULATED')
        self.assertIsNone(self.run.approved_at)
        self.assertIsNone(self.run.approved_by_id)


class ApprovalAttendanceLockTests(_PartialFixture):
    """Approval closes the period's attendance; unwinding the run reopens it."""

    _quietly = ApprovalDateTests._quietly
    _handle = ApprovalDateTests._handle

    def _day_record(self, day):
        from attendance.models import AttendanceRecord
        return AttendanceRecord.objects.create(employee=self.ho_employee, date=day, status='present')

    def test_approval_locks_the_periods_attendance_and_rejection_reopens_it(self):
        period = self.run.pay_period
        inside = self._day_record(period.start_date)
        PayrollRun.objects.filter(pk=self.run.pk).update(status='FINALIZED')

        self._handle('on_approved', {'actor': self.ho_employee.employee_id})
        inside.refresh_from_db()
        self.assertTrue(inside.is_locked)

        self._handle('on_rejected', {})
        inside.refresh_from_db()
        self.assertFalse(inside.is_locked)


class ApprovalDateBackfillTests(_PartialFixture):

    def _backfill(self):
        module = importlib.import_module(
            'service_payroll.migrations.0119_backfill_payroll_run_approved_at')
        module.backfill_approved_at(apps, None)
        self.run.refresh_from_db()

    def test_an_approved_run_takes_its_accrual_date(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(approved_at=None)
        when = datetime(2026, 7, 2, 10, 30, tzinfo=dt_timezone.utc)
        reference = ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, source_id=str(self.run.pk),
            company=self.company, voucher_no='JV-1', amount=0)
        ERPVoucherReference.objects.filter(pk=reference.pk).update(created_at=when)
        self._backfill()
        self.assertEqual(self.run.approved_at, when)

    def test_a_run_with_nothing_to_go_on_stays_empty(self):
        PayrollRun.objects.filter(pk=self.run.pk).update(approved_at=None)
        self._backfill()
        self.assertIsNone(self.run.approved_at)

    def test_a_recorded_date_is_never_overwritten(self):
        kept = datetime(2026, 7, 1, tzinfo=dt_timezone.utc)
        PayrollRun.objects.filter(pk=self.run.pk).update(approved_at=kept)
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, source_id=str(self.run.pk),
            company=self.company, voucher_no='JV-1', amount=0)
        self._backfill()
        self.assertEqual(self.run.approved_at, kept)
