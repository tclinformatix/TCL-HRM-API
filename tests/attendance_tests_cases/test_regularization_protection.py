"""
Regression tests for the invariant that made this whole bug possible:

    once a record is regularized (or locked), no automated process may change it.

The BioTime sync used to guard its non-punching branch with
``not is_locked or not is_regularized``, which by De Morgan only protects rows that
are locked AND regularized. Manual records - typically for sites with no biometric
device, the very employees who always land in that branch - were reset to 'absent'
and de-regularized on every sync run.
"""

from datetime import date, timedelta

from django.test import TestCase
from django.utils import timezone

from attendance.biotime_service import BiotimeService
from attendance.models import (
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    BioTime,
    WorkShift,
)
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation


class SyncProtectsRegularizedRecordsTest(TestCase):
    """The non-punching branch of process_employee_attendance."""

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.location = CompanyLocation.objects.create(company=self.company, name='ST-2, Nobabpur')
        BioTime.objects.create(
            company=self.company,
            bio_time_base_url='http://biotime.invalid/',
            bio_time_username='u',
            bio_time_password='p',
        )
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
        )

        self.attendance_date = date(2026, 7, 1)
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TCL10124',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=self.attendance_date - timedelta(days=30),
        )

        self.service = BiotimeService(self.company.id)

    def _run_sync(self):
        """Run the sync with zero punches - the path manual-only employees always take."""
        return self.service.process_employee_attendance(
            biotime_records=[],
            date=self.attendance_date.strftime('%Y-%m-%d'),
            company_id=self.company.id,
            location=self.location,
        )

    def _manual_record(self, **overrides):
        defaults = dict(
            employee=self.employee,
            date=self.attendance_date,
            status=AttendanceStatus.PRESENT,
            check_in_method='manual',
            check_out_method='manual',
            check_in_location='Manual Entry',
            check_out_location='Manual Entry',
            workhours=8,
            overtime_hours=0,
            manually_attendance_notes='ST-2, Nobabpur.',
            is_regularized=True,
        )
        defaults.update(overrides)
        return AttendanceRecord.objects.create(**defaults)

    def test_regularized_record_survives_a_sync_with_no_punches(self):
        """The exact shape of the reported bug (attendance record 303858)."""
        record = self._manual_record()

        self._run_sync()

        record.refresh_from_db()
        self.assertTrue(record.is_regularized, 'sync cleared the regularization flag')
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.manually_attendance_notes, 'ST-2, Nobabpur.')
        self.assertEqual(record.check_in_method, 'manual')
        self.assertEqual(record.check_in_location, 'Manual Entry')

    def test_sync_reports_the_skip_rather_than_swallowing_it(self):
        self._manual_record()

        result = self._run_sync()

        self.assertTrue(
            any('regularized' in error.get('error', '') for error in result['errors']),
            f"expected a skip reason in errors, got {result['errors']}",
        )

    def test_locked_record_survives_a_sync_with_no_punches(self):
        record = self._manual_record(is_regularized=False, is_locked=True)

        self._run_sync()

        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertTrue(record.is_locked, 'sync unlocked a locked record')

    def test_unprotected_record_is_still_marked_absent(self):
        """The guard must not over-reach: ordinary rows still get refined."""
        record = self._manual_record(is_regularized=False, check_in_method='')

        self._run_sync()

        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceStatus.ABSENT)
        self.assertFalse(record.is_regularized)

    def test_sync_never_sets_is_regularized_false(self):
        """
        The mass-UPDATE used to write is_regularized=False outright. Even for rows it
        is allowed to touch, clearing a human's flag is not the sync's job.
        """
        record = self._manual_record(is_regularized=False)
        AttendanceRecord.objects.filter(pk=record.pk).update(is_regularized=True)

        self._run_sync()

        record.refresh_from_db()
        self.assertTrue(record.is_regularized)


class HolidaySyncProtectionTest(SyncProtectsRegularizedRecordsTest):
    """Same invariant on the holiday branch, which had no guard on its UPDATE at all."""

    def setUp(self):
        super().setUp()
        from business_company.models import Holiday

        Holiday.objects.create(
            company=self.company,
            location=self.location,
            name='Test Holiday',
            date=self.attendance_date,
        )
        self.assertTrue(Holiday.is_date_off(self.company, self.attendance_date, self.location))

    def test_unprotected_record_is_still_marked_absent(self):
        """On a holiday the refinement target is 'holiday', not 'absent'."""
        record = self._manual_record(is_regularized=False, check_in_method='')

        self._run_sync()

        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceStatus.HOLIDAY)

    def test_holiday_sync_does_not_unlock_a_locked_record(self):
        record = self._manual_record(is_regularized=False, is_locked=True)

        self._run_sync()

        record.refresh_from_db()
        self.assertTrue(record.is_locked, 'holiday branch unlocked a locked record')
        self.assertEqual(record.status, AttendanceStatus.PRESENT)


class LateCheckProtectionTest(TestCase):
    """check_late_arrivals used to rewrite any 'present' row, guard-free."""

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
        )
        self.attendance_date = date(2026, 7, 1)

    def _record(self, **overrides):
        check_in = timezone.make_aware(
            timezone.datetime(2026, 7, 1, 11, 0, 0)
        )
        defaults = dict(
            employee=self.employee,
            date=self.attendance_date,
            status=AttendanceStatus.PRESENT,
            check_in_time=check_in,
            check_in_method='manual',
            check_out_method='manual',
            check_in_location='Manual Entry',
            check_out_location='Manual Entry',
            is_regularized=True,
        )
        defaults.update(overrides)
        return AttendanceRecord.objects.create(**defaults)

    def test_regularized_present_record_is_not_flipped_to_late(self):
        from attendance.tasks import check_late_arrivals

        record = self._record()

        check_late_arrivals(
            company_id=self.company.id,
            date=self.attendance_date.strftime('%Y-%m-%d'),
        )

        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceStatus.PRESENT)


class LeaveApprovalProtectionTest(TestCase):
    """
    update_attendance_record_on_approval checked is_locked but not is_regularized,
    and bailed out mid-span on the first locked date.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
        )
        self.start = date(2026, 7, 1)
        self.end = date(2026, 7, 3)

    def _record(self, day, **overrides):
        defaults = dict(
            employee=self.employee,
            date=day,
            status=AttendanceStatus.PRESENT,
            check_in_method='manual',
            check_out_method='manual',
            check_in_location='Manual Entry',
            check_out_location='Manual Entry',
        )
        defaults.update(overrides)
        return AttendanceRecord.objects.create(**defaults)

    def _approve(self, action='Approved'):
        from service_leave_management.models import CompanyLeavePolicy
        from service_leave_management.utils.utils_service_leavel_management import (
            ServiceLeaveManagementUtils,
        )

        policy = CompanyLeavePolicy(include_holidays=True)
        return ServiceLeaveManagementUtils.update_attendance_record_on_approval(
            action, policy, self.employee, self.start, self.end
        )

    def test_regularized_day_is_skipped_and_reported(self):
        protected = self._record(self.start, is_regularized=True)

        result = self._approve()

        protected.refresh_from_db()
        self.assertEqual(protected.status, AttendanceStatus.PRESENT)
        self.assertIn('skipped', result)

    def test_a_protected_day_does_not_abort_the_rest_of_the_span(self):
        self._record(self.start, is_locked=True)
        later = self._record(self.end)

        self._approve()

        later.refresh_from_db()
        self.assertEqual(
            later.status,
            AttendanceStatus.ON_LEAVE,
            'a protected day earlier in the span stopped the remaining days from updating',
        )

    def test_rejection_keeps_a_day_that_has_a_real_punch(self):
        punched = self._record(
            self.start,
            check_in_time=timezone.make_aware(timezone.datetime(2026, 7, 1, 9, 0, 0)),
            check_in_method='biometric',
        )

        self._approve(action='Rejected')

        punched.refresh_from_db()
        self.assertEqual(
            punched.status,
            AttendanceStatus.PRESENT,
            'rejecting leave blanket-marked a genuinely punched day as absent',
        )

    def test_rejection_still_marks_an_empty_day_absent(self):
        empty = self._record(self.start)

        self._approve(action='Rejected')

        empty.refresh_from_db()
        self.assertEqual(empty.status, AttendanceStatus.ABSENT)


class NightShiftScheduleDateTest(TestCase):
    """
    The night-shift end-of-day task used to have 'yesterday' computed at schedule
    creation time and frozen into its PeriodicTask kwargs, so it reprocessed one
    stale date forever instead of closing out the previous day.
    """

    def test_task_resolves_previous_day_at_run_time(self):
        from unittest import mock

        from attendance import tasks

        company = Company.objects.create(name='Test Company')
        AttendanceSettings.objects.create(
            company=company,
            tracking_methods=['biometric'],
            working_days=['monday'],
            standard_work_hours=8,
        )
        CompanyLocation.objects.create(company=company, name='HQ')

        # BiotimeService no longer sits in the middle of this path: the task now
        # ingests punches and then recomputes from storage. The assertion is
        # unchanged in substance - which *date* the run targets.
        with mock.patch.object(tasks, 'ingest_range', return_value=0), \
                mock.patch.object(tasks, 'recompute_range') as recompute:
            recompute.return_value = tasks.RecomputeResult()
            tasks.process_company_attendance(
                company_id=company.id,
                process_previous_day=True,
            )

        processed_dates = {call.args[1] for call in recompute.call_args_list}
        expected = timezone.now().date() - timedelta(days=1)
        self.assertEqual(processed_dates, {expected})

    def test_migration_strips_the_frozen_date_from_existing_schedules(self):
        import importlib
        import json

        from django.apps import apps as global_apps
        from django_celery_beat.models import CrontabSchedule, PeriodicTask

        migration = importlib.import_module(
            'attendance.migrations.0056_unfreeze_night_shift_schedule_date'
        )

        schedule = CrontabSchedule.objects.create(minute='59', hour='11')
        frozen = PeriodicTask.objects.create(
            name='10_end_of_the_day_attendance_night_shift_1_monday',
            task='attendance.tasks.process_company_attendance',
            crontab=schedule,
            args=json.dumps(['1']),
            kwargs=json.dumps({
                'date': '2026-01-04',
                'periodic_task_name': '10_end_of_the_day_attendance_night_shift_1_monday',
            }),
        )
        untouched = PeriodicTask.objects.create(
            name='10_end_of_the_day_attendance_1_monday',
            task='attendance.tasks.process_company_attendance',
            crontab=schedule,
            kwargs=json.dumps({'periodic_task_name': '10_end_of_the_day_attendance_1_monday'}),
        )

        migration.unfreeze(global_apps, None)

        frozen.refresh_from_db()
        kwargs = json.loads(frozen.kwargs)
        self.assertNotIn('date', kwargs, 'frozen date survived the migration')
        self.assertTrue(kwargs['process_previous_day'])
        self.assertEqual(
            kwargs['periodic_task_name'],
            '10_end_of_the_day_attendance_night_shift_1_monday',
        )

        untouched.refresh_from_db()
        self.assertNotIn('process_previous_day', json.loads(untouched.kwargs))


class RepairStatusNormalisationTest(TestCase):
    """
    Audit-log payloads predate the status normalisation, so restoring them verbatim
    would reintroduce the legacy spellings the migration just cleaned up.
    """

    def test_legacy_spellings_are_canonicalised_on_restore(self):
        from attendance.repair.regularization_repair import _canonical_status

        self.assertEqual(_canonical_status('on leave'), AttendanceStatus.ON_LEAVE)
        self.assertEqual(_canonical_status('half day'), AttendanceStatus.HALF_DAY)
        self.assertEqual(_canonical_status('exchanged leave'), AttendanceStatus.EXCHANGED_LEAVE)

    def test_canonical_values_pass_through_untouched(self):
        from attendance.repair.regularization_repair import _canonical_status

        self.assertEqual(_canonical_status('present'), 'present')
        self.assertEqual(_canonical_status('on_leave'), 'on_leave')
        self.assertIsNone(_canonical_status(None))


class AuditSnapshotRecoverabilityTest(TestCase):
    """
    The audit trail is only worth having if it can actually put a record back. The
    original incident left 51 records unrecoverable because their CRUDLog entries
    carried no field values - only {action, employee_id, date}.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
        )
        self.record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=date(2026, 7, 1),
            status=AttendanceStatus.PRESENT,
            check_in_method='manual',
            check_out_method='manual',
            check_in_location='Manual Entry',
            check_out_location='Manual Entry',
            workhours=8,
            overtime_hours=0,
            manually_attendance_notes='ST-2, Nobabpur.',
            is_regularized=True,
        )

    def test_snapshot_covers_every_field_the_repair_restores(self):
        from attendance.audit_snapshot import attendance_snapshot
        from attendance.repair.regularization_repair import _RESTORABLE_FIELDS

        snapshot = attendance_snapshot(self.record)

        missing = set(_RESTORABLE_FIELDS) - set(snapshot)
        self.assertEqual(missing, set(), f'repair would look for fields the log never stores: {missing}')

    def test_a_logged_snapshot_survives_a_clobber_and_restores(self):
        """End-to-end: log -> corruption -> repair."""
        import json

        from audit.models import CRUDLog
        from attendance.audit_snapshot import attendance_snapshot
        from attendance.repair.regularization_repair import repair_regularized_attendance

        CRUDLog.objects.create(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id=str(self.record.pk),
            changes={'action': 'UPDATE', 'new_values': attendance_snapshot(self.record)},
        )

        # Reproduce exactly what the sync's mass-UPDATE used to do.
        AttendanceRecord.objects.filter(pk=self.record.pk).update(
            status=AttendanceStatus.ABSENT,
            check_in_method='',
            check_out_method='',
            check_in_location='N/A',
            check_out_location='N/A',
            workhours=0,
            overtime_hours=0,
            is_regularized=False,
            notes='Auto-marked absent - No punch records found',
        )

        summary = repair_regularized_attendance()

        self.record.refresh_from_db()
        self.assertEqual(summary['crud_log'], 1)
        self.assertTrue(self.record.is_regularized)
        self.assertEqual(self.record.status, AttendanceStatus.PRESENT)
        self.assertEqual(self.record.check_in_location, 'Manual Entry')
        self.assertEqual(self.record.manually_attendance_notes, 'ST-2, Nobabpur.')

    def test_system_action_logs_without_a_request(self):
        from audit.models import CRUDLog
        from audit.utils import log_system_action

        log_system_action(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id=self.record.pk,
            operation='Attendance regularization approved',
            actor_label='ERP Signatory Approval',
            changes={'action': 'REGULARIZATION_APPROVED'},
        )

        entry = CRUDLog.objects.get(model_name='AttendanceRecord', record_id=str(self.record.pk))
        self.assertEqual(entry.user_display_name, 'ERP Signatory Approval')
        self.assertEqual(entry.actor_label, 'ERP Signatory Approval')
        self.assertIsNone(entry.user)


class UpdateStatusEndpointTest(TestCase):
    """
    PATCH update-status saved the record and then raised NameError on two undefined
    variables in its notification block, so callers got a 400 for a write that had
    already committed. It also never set is_regularized, leaving the change for the
    next sync to overwrite.
    """

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
        )
        self.record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=date(2026, 7, 1),
            status=AttendanceStatus.ABSENT,
            check_in_method='',
            check_out_method='',
            check_in_location='N/A',
            check_out_location='N/A',
        )

    def _update(self, record, payload):
        from unittest import mock

        from django.contrib.auth import get_user_model

        from attendance.viewset.attendance_record_viewset import AttendanceRecordViewSet

        User = get_user_model()
        actor = User.objects.filter(username='hr-admin').first() or User.objects.create_superuser(
            username='hr-admin', email='hr@example.com', password='x'
        )

        view = AttendanceRecordViewSet()
        view.request = mock.Mock(data=payload, user=actor, META={})
        view.format_kwarg = None
        view.get_object = lambda: record
        view.create_log = mock.Mock()
        return view.update_attendance_status(view.request, pk=record.pk)

    def test_status_update_succeeds_and_protects_the_record(self):
        response = self._update(self.record, {'status': AttendanceStatus.PRESENT, 'notes': 'On site'})

        self.assertEqual(response.status_code, 200)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, AttendanceStatus.PRESENT)
        self.assertTrue(
            self.record.is_regularized,
            'a manual status change left the record exposed to the next sync',
        )

    def test_already_regularized_record_is_refused(self):
        self.record.is_regularized = True
        self.record.save()

        response = self._update(self.record, {'status': AttendanceStatus.PRESENT})

        self.assertEqual(response.status_code, 409)
        self.record.refresh_from_db()
        self.assertEqual(self.record.status, AttendanceStatus.ABSENT)


class AttendanceRecordProtectionPrimitivesTest(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
        )

    def _record(self, **kwargs):
        return AttendanceRecord.objects.create(
            employee=self.employee,
            status=AttendanceStatus.PRESENT,
            check_in_method='manual',
            check_out_method='manual',
            check_in_location='Manual Entry',
            check_out_location='Manual Entry',
            **kwargs,
        )

    def test_is_protected(self):
        plain = self._record(date=date(2026, 7, 1))
        regularized = self._record(date=date(2026, 7, 2), is_regularized=True)
        locked = self._record(date=date(2026, 7, 3), is_locked=True)

        self.assertFalse(plain.is_protected)
        self.assertTrue(regularized.is_protected)
        self.assertTrue(locked.is_protected)

    def test_mutable_excludes_protected_rows(self):
        plain = self._record(date=date(2026, 7, 1))
        self._record(date=date(2026, 7, 2), is_regularized=True)
        self._record(date=date(2026, 7, 3), is_locked=True)

        self.assertEqual(
            list(AttendanceRecord.objects.mutable().values_list('pk', flat=True)),
            [plain.pk],
        )
