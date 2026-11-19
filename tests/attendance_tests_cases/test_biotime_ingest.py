"""
Storing raw BioTime punches, and deciding what that dirties.

The regressions guarded here are the ones the live API's own behaviour forces on us:
it offers no usable cursor, it uploads punches up to ~13 hours late, and roughly one
punch in six carries a state that is neither Check In nor Check Out.
"""

import datetime as dt
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from attendance.biotime_client import BiotimeClient, resolve_emp_codes, store_punches
from attendance.models import (
    AttendanceRecomputeQueue,
    AttendanceSettings,
    BioTime,
    BiotimePunch,
    PunchState,
    WorkShift,
)
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule


class IngestTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Punch Co', employee_id_prefix='TCL')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        BioTime.objects.create(
            company=self.company,
            bio_time_base_url='http://biotime.invalid',
            bio_time_username='u',
            bio_time_password='p',
            bio_time_auth_url='/api-token-auth/',
            bio_time_transaction_url='/iclock/api/transactions/',
        )
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
            time_zone='Asia/Dhaka',
        )
        self.date = dt.date(2026, 7, 1)
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TCL10115',
            employee_first_name='Punch',
            employee_last_name='Person',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=self.date - dt.timedelta(days=365),
        )
        self.client_obj = BiotimeClient(self.company)

    def raw(self, emp_code, when, state=PunchState.CHECK_IN, upload=None, biotime_id=None):
        return {
            'id': biotime_id,
            'emp_code': emp_code,
            'punch_time': when,
            'punch_state': str(int(state)),
            'area_alias': 'HO',
            'terminal_alias': 'HO Front',
            'terminal_sn': 'SN1',
            'upload_time': upload or when,
        }


class IdempotentIngestTest(IngestTestBase):
    """
    BioTime has no usable cursor: ``id__gte``, ``ordering`` and ``upload_time__gte``
    are all silently ignored, leaving a punch_time range as the only filter. The
    poller therefore re-reads overlapping windows, which is only viable because
    storing the same punch twice is a no-op.
    """

    def test_storing_the_same_window_twice_creates_no_duplicates(self):
        rows = [
            self.raw('10115', '2026-07-01 09:00:00', PunchState.CHECK_IN, biotime_id=1),
            self.raw('10115', '2026-07-01 18:00:00', PunchState.CHECK_OUT, biotime_id=2),
        ]

        first = store_punches(self.company, rows, self.client_obj)
        second = store_punches(self.company, rows, self.client_obj)

        self.assertEqual(len(first), 2)
        self.assertEqual(second, [], 're-reading an overlapping window inserted duplicates')
        self.assertEqual(BiotimePunch.objects.count(), 2)

    def test_only_genuinely_new_punches_are_returned(self):
        store_punches(self.company, [
            self.raw('10115', '2026-07-01 09:00:00', PunchState.CHECK_IN),
        ], self.client_obj)

        fresh = store_punches(self.company, [
            self.raw('10115', '2026-07-01 09:00:00', PunchState.CHECK_IN),
            self.raw('10115', '2026-07-01 18:00:00', PunchState.CHECK_OUT),
        ], self.client_obj)

        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0].punch_state, PunchState.CHECK_OUT)

    def test_duplicate_rows_within_one_batch_are_collapsed(self):
        """The API can repeat a row across page boundaries."""
        row = self.raw('10115', '2026-07-01 09:00:00', PunchState.CHECK_IN)
        fresh = store_punches(self.company, [row, dict(row)], self.client_obj)

        self.assertEqual(len(fresh), 1)
        self.assertEqual(BiotimePunch.objects.count(), 1)


class PunchStateIngestTest(IngestTestBase):
    """
    A sampled production day: 1251 Check In, 292 Unknown, 214 Check Out, 15 Break Out.
    The old parser did ``int(punch.get('punch_state', None))`` and understood only 0
    and 1, so it raised TypeError on a missing value and discarded ~17% of traffic.
    """

    def test_unknown_and_break_states_are_stored(self):
        fresh = store_punches(self.company, [
            self.raw('10115', '2026-07-01 09:00:00', PunchState.CHECK_IN),
            self.raw('10115', '2026-07-01 12:00:00', PunchState.BREAK_OUT),
            self.raw('10115', '2026-07-01 18:00:00', PunchState.UNKNOWN),
        ], self.client_obj)

        self.assertEqual(len(fresh), 3)
        self.assertEqual(
            set(BiotimePunch.objects.values_list('punch_state', flat=True)),
            {int(PunchState.CHECK_IN), int(PunchState.BREAK_OUT), int(PunchState.UNKNOWN)},
        )

    def test_a_missing_punch_state_does_not_raise(self):
        row = self.raw('10115', '2026-07-01 09:00:00')
        row['punch_state'] = None

        fresh = store_punches(self.company, [row], self.client_obj)

        self.assertEqual(len(fresh), 1)
        self.assertEqual(fresh[0].punch_state, int(PunchState.UNKNOWN))

    def test_an_unparseable_punch_time_is_skipped_not_fatal(self):
        good = self.raw('10115', '2026-07-01 09:00:00')
        bad = self.raw('10115', 'not-a-timestamp')

        fresh = store_punches(self.company, [bad, good], self.client_obj)

        self.assertEqual(len(fresh), 1)


class EmployeeResolutionTest(IngestTestBase):
    """
    BioTime's emp_code may or may not carry the company's employee-id prefix -
    observed codes are bare numerics like ``10115`` while ours read ``TCL10115``.
    """

    def test_bare_code_resolves_through_the_company_prefix(self):
        fresh = store_punches(self.company, [
            self.raw('10115', '2026-07-01 09:00:00'),
        ], self.client_obj)

        self.assertEqual(fresh[0].employee_id, self.employee.pk)

    def test_prefixed_code_also_resolves(self):
        fresh = store_punches(self.company, [
            self.raw('TCL10115', '2026-07-01 09:00:00'),
        ], self.client_obj)

        self.assertEqual(fresh[0].employee_id, self.employee.pk)

    def test_an_unknown_code_is_stored_unresolved_rather_than_dropped(self):
        """
        A device registered to someone not yet onboarded. The punch is a fact; losing
        it would mean it could never be claimed once that person exists.
        """
        fresh = store_punches(self.company, [
            self.raw('99999', '2026-07-01 09:00:00'),
        ], self.client_obj)

        self.assertEqual(len(fresh), 1)
        self.assertIsNone(fresh[0].employee_id)
        self.assertEqual(BiotimePunch.objects.filter(employee__isnull=True).count(), 1)

    def test_a_whole_batch_of_codes_resolves_in_one_query(self):
        with self.assertNumQueries(1):
            resolved = resolve_emp_codes(self.company, ['10115', 'TCL10115', '99999'])

        self.assertEqual(resolved['10115'], self.employee.pk)
        self.assertNotIn('99999', resolved)


class LateUploadTest(IngestTestBase):
    """
    The regression that decides the whole polling design.

    Measured upload lag over one production day: p50 0.0h, p90 0.2h, p99 8.0h,
    max 13.0h. Since ``punch_time`` is the only filter BioTime honours, a high-water
    mark on it would advance past punches that had not been uploaded yet and never
    look back. A punch that only becomes visible hours later must still land, and must
    still dirty the day it actually belongs to - not the day it was noticed.
    """

    def setUp(self):
        super().setUp()
        shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            grace_period_minutes=15, break_duration_minutes=60,
        )
        shift.company.add(self.company)
        EmployeeWorkSchedule.objects.create(
            employee=self.employee, workshift=shift,
            effective_from=self.date - dt.timedelta(days=30),
            effective_to=None, is_current=True,
        )

    def test_a_punch_uploaded_13_hours_late_still_lands_and_dirties_its_own_day(self):
        from attendance.tasks import ingest_window

        # The morning arrival, uploaded that evening.
        late_row = self.raw(
            '10115', '2026-07-01 09:00:00', PunchState.CHECK_IN,
            upload='2026-07-01 22:00:00',
        )

        with mock.patch.object(BiotimeClient, 'fetch_transactions', return_value=[late_row]), \
                mock.patch.object(BiotimeClient, 'authenticate', return_value='tok'):
            stored, queued = ingest_window(
                self.company,
                timezone.now() - dt.timedelta(hours=48),
                timezone.now(),
            )

        self.assertEqual(stored, 1)
        self.assertEqual(queued, 1)

        queued_rows = list(AttendanceRecomputeQueue.objects.values_list('employee_id', 'date'))
        self.assertEqual(
            queued_rows, [(self.employee.pk, self.date)],
            'a late-uploaded punch dirtied the wrong day',
        )

    def test_a_punch_outside_the_shift_still_dirties_its_day(self):
        """
        00:03 against a 09:00-17:00 shift used to fall in no shift's window, so the poll
        queued nothing and the day sat absent until someone resynced it by hand.
        """
        from attendance.tasks import ingest_window

        row = self.raw('10115', '2026-07-01 00:03:00', PunchState.CHECK_IN)

        with mock.patch.object(BiotimeClient, 'fetch_transactions', return_value=[row]), \
                mock.patch.object(BiotimeClient, 'authenticate', return_value='tok'):
            stored, queued = ingest_window(
                self.company, timezone.now() - dt.timedelta(hours=48), timezone.now(),
            )

        self.assertEqual((stored, queued), (1, 1))
        self.assertEqual(
            list(AttendanceRecomputeQueue.objects.values_list('employee_id', 'date')),
            [(self.employee.pk, self.date)],
        )

    def test_a_quiet_poll_queues_nothing(self):
        from attendance.tasks import ingest_window

        with mock.patch.object(BiotimeClient, 'fetch_transactions', return_value=[]), \
                mock.patch.object(BiotimeClient, 'authenticate', return_value='tok'):
            stored, queued = ingest_window(
                self.company, timezone.now() - dt.timedelta(hours=2), timezone.now()
            )

        self.assertEqual((stored, queued), (0, 0))
        self.assertEqual(AttendanceRecomputeQueue.objects.count(), 0)


class NightShiftOwnershipIngestTest(IngestTestBase):

    def setUp(self):
        super().setUp()
        shift = WorkShift.objects.create(
            name='Night', start_time=dt.time(22, 0), end_time=dt.time(6, 0),
            is_night_shift=True, grace_period_minutes=15, break_duration_minutes=60,
        )
        shift.company.add(self.company)
        EmployeeWorkSchedule.objects.create(
            employee=self.employee, workshift=shift,
            effective_from=self.date - dt.timedelta(days=30),
            effective_to=None, is_current=True,
        )

    def test_a_morning_checkout_dirties_the_previous_day(self):
        """
        A 06:00 punch on the 2nd closes the shift that started at 22:00 on the 1st.
        Keying by calendar date - as the old sync did - would file it on the 2nd,
        where it would become a phantom check-in.
        """
        from attendance.tasks import ingest_window

        rows = [
            self.raw('10115', '2026-07-01 22:00:00', PunchState.CHECK_IN),
            self.raw('10115', '2026-07-02 06:00:00', PunchState.CHECK_OUT),
        ]

        with mock.patch.object(BiotimeClient, 'fetch_transactions', return_value=rows), \
                mock.patch.object(BiotimeClient, 'authenticate', return_value='tok'):
            ingest_window(
                self.company,
                timezone.now() - dt.timedelta(days=3),
                timezone.now(),
            )

        dirty = set(AttendanceRecomputeQueue.objects.values_list('date', flat=True))
        self.assertEqual(dirty, {self.date}, f"expected only {self.date} to be dirty, got {dirty}")
