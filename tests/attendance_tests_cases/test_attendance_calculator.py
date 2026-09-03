"""
Turning punches into a day's attendance.

These are plain unit tests - no database - because the calculator is a pure function.
That is the point of extracting it: the night-shift and 24-hour paths below were
unreachable by any test while this logic lived inside a per-employee loop that opened
transactions and issued queries.

Each class names the defect it pins down.
"""

import datetime as dt
from unittest import TestCase

from attendance.attendance_calculator import (
    DayContext,
    Punch,
    compute_day,
    late_minutes_for,
    pair_sessions,
    resolve_missing_checkout,
    split_in_out,
)
from attendance.models import AttendanceStatus, PunchState
from attendance.shift_resolver import ShiftWindow

UTC = dt.timezone.utc


def at(day, hour, minute=0, second=0):
    return dt.datetime(2026, 7, day, hour, minute, second, tzinfo=UTC)


def window(start, end, *, grace=15, break_minutes=60, is_night=False, is_24h=False,
           flexible=False, date=None):
    return ShiftWindow(
        employee_id=1,
        date=date or start.date(),
        start_dt=start,
        end_dt=end,
        grace_dt=start + dt.timedelta(minutes=grace),
        break_minutes=break_minutes,
        is_night=is_night,
        is_24h=is_24h,
        flexible=flexible,
    )


def ctx(now, **kwargs):
    kwargs.setdefault('today', now.date())
    return DayContext(now=now, **kwargs)


DAY_SHIFT = window(at(1, 9, 0), at(1, 17, 0))
NIGHT_SHIFT = window(at(1, 22, 0), at(2, 6, 0), is_night=True)
FULL_DAY_SHIFT = window(at(1, 9, 0), at(2, 9, 0), is_24h=True)


class PunchStateHandlingTest(TestCase):
    """
    A sampled production day was 1251 Check In, 292 Unknown, 214 Check Out, 15 Break
    Out - roughly one punch in six carries no usable state, and some days contain no
    Check Out at all. The old code read only 0 and 1 and dropped the rest, which left
    those days with an empty checkout list and a fabricated "missing checkout".
    """

    def test_untyped_punches_alternate_in_and_out(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.UNKNOWN),
            Punch(at(1, 13, 0), PunchState.UNKNOWN),
            Punch(at(1, 14, 0), PunchState.UNKNOWN),
            Punch(at(1, 18, 0), PunchState.UNKNOWN),
        ]
        check_ins, check_outs = split_in_out(punches)

        self.assertEqual(check_ins, [at(1, 9, 0), at(1, 14, 0)])
        self.assertEqual(check_outs, [at(1, 13, 0), at(1, 18, 0)])

    def test_typed_punches_are_believed_over_position(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(1, 12, 0), PunchState.BREAK_OUT),
            Punch(at(1, 17, 0), PunchState.CHECK_OUT),
        ]
        check_ins, check_outs = split_in_out(punches)

        self.assertEqual(check_ins, [at(1, 9, 0)])
        self.assertEqual(check_outs, [at(1, 12, 0), at(1, 17, 0)])

    def test_a_day_of_only_check_ins_still_produces_a_checkout(self):
        """The shape that used to yield "missing checkout" for a fully-punched day."""
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(1, 17, 30), PunchState.CHECK_IN),
        ]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 8, 0)))

        self.assertEqual(result.check_in_time, at(1, 9, 0))
        self.assertEqual(result.check_out_time, at(1, 17, 30))
        self.assertGreater(result.workhours, 0)


class MissingCheckoutTest(TestCase):
    """
    ``determine_missing_checkout_time`` compared wall-clock *times*
    (``now.time() < shift_end.time()``), which is only correct for a shift that starts
    and ends on the same calendar day.
    """

    def test_night_shift_worker_mid_shift_is_still_working(self):
        # 23:00 on the shift's own night. The old comparison read `23:00 < 06:00`
        # -> False, and recorded them as having left at 06:00 the next morning.
        check_out, zeroed = resolve_missing_checkout(
            NIGHT_SHIFT, at(1, 22, 0), ctx(at(1, 23, 0))
        )
        self.assertIsNone(check_out, 'a worker three hours into a night shift was checked out')
        self.assertFalse(zeroed)

    def test_night_shift_worker_after_shift_end_is_closed_at_shift_end(self):
        check_out, zeroed = resolve_missing_checkout(
            NIGHT_SHIFT, at(1, 22, 0), ctx(at(2, 9, 0))
        )
        self.assertEqual(check_out, at(2, 6, 0))
        self.assertTrue(zeroed)

    def test_overnight_checkout_is_not_truncated_at_midnight(self):
        """
        The old fallback clamped a missing checkout to ``attendance_date 23:59:59``,
        cutting every overnight shift off at midnight.
        """
        check_out, _ = resolve_missing_checkout(NIGHT_SHIFT, at(1, 22, 0), ctx(at(3, 0, 0)))
        self.assertEqual(check_out.date(), dt.date(2026, 7, 2))
        self.assertGreater(check_out, at(1, 23, 59, 59))

    def test_day_shift_worker_mid_shift_is_still_working(self):
        check_out, _ = resolve_missing_checkout(DAY_SHIFT, at(1, 9, 0), ctx(at(1, 14, 0)))
        self.assertIsNone(check_out)


class SessionPairingTest(TestCase):
    """
    Session pairing picked ``min(valid_checkouts)`` while logging "latest among",
    systematically understating the time of anyone who stepped out and back.
    """

    def test_latest_checkout_between_two_check_ins_wins(self):
        sessions = pair_sessions(
            check_ins=[at(1, 9, 0), at(1, 15, 0)],
            check_outs=[at(1, 11, 0), at(1, 13, 0), at(1, 17, 0)],
            fallback_out=None,
            ctx=ctx(at(2, 9, 0)),
        )

        self.assertEqual(len(sessions), 2)
        # 09:00 -> 13:00, not 09:00 -> 11:00.
        self.assertEqual(sessions[0]['out'], at(1, 13, 0))
        self.assertEqual(sessions[0]['minutes'], 240)
        self.assertEqual(sessions[1]['out'], at(1, 17, 0))


class NightShiftDayTest(TestCase):

    def test_a_complete_night_shift_is_eight_hours(self):
        punches = [
            Punch(at(1, 21, 55), PunchState.CHECK_IN),
            Punch(at(2, 6, 5), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, NIGHT_SHIFT, ctx(at(2, 10, 0)))

        self.assertEqual(result.status, AttendanceStatus.PRESENT)
        self.assertEqual(result.check_in_time, at(1, 21, 55))
        self.assertEqual(result.check_out_time.date(), dt.date(2026, 7, 2))
        # 8h10m worked, minus the 60-minute scheduled break.
        self.assertAlmostEqual(result.workhours, 7.17, places=2)
        self.assertEqual(result.late_minutes, 0)

    def test_late_arrival_on_a_night_shift(self):
        punches = [
            Punch(at(1, 22, 45), PunchState.CHECK_IN),
            Punch(at(2, 6, 0), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, NIGHT_SHIFT, ctx(at(2, 10, 0)))

        self.assertEqual(result.status, AttendanceStatus.LATE)
        # 22:45 against a 22:15 grace cutoff.
        self.assertEqual(result.late_minutes, 30)

    def test_still_working_mid_night_shift(self):
        punches = [Punch(at(1, 22, 0), PunchState.CHECK_IN)]
        result = compute_day(punches, NIGHT_SHIFT, ctx(at(2, 1, 0)))

        self.assertTrue(result.still_working)
        self.assertIsNone(result.check_out_time)
        self.assertEqual(result.status, AttendanceStatus.PRESENT)
        self.assertGreater(result.workhours, 0, 'a live night shift showed zero hours')


class TwentyFourHourDayTest(TestCase):

    def test_a_full_24_hour_shift(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(2, 8, 45), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, FULL_DAY_SHIFT, ctx(at(2, 12, 0)))

        self.assertEqual(result.status, AttendanceStatus.PRESENT)
        self.assertAlmostEqual(result.workhours, 22.75, places=2)
        self.assertEqual(result.overtime_hours, 0)

    def test_arriving_the_next_morning_is_not_counted_as_late(self):
        """Beyond 24 hours is a different shift, not a very late arrival."""
        self.assertEqual(late_minutes_for(at(2, 10, 0), FULL_DAY_SHIFT), 0)

    def test_late_within_the_24_hour_window(self):
        self.assertEqual(late_minutes_for(at(1, 10, 0), FULL_DAY_SHIFT), 45)


class StrictModeTest(TestCase):
    """
    Strict mode read ``punches_datetime`` in the shared tail of the function while
    only ever assigning it in the non-strict branch, so any company with
    ``strict_attendance`` and a night or 24-hour shift raised NameError mid-sync.
    """

    def test_strict_mode_on_a_night_shift_does_not_crash(self):
        punches = [
            Punch(at(1, 22, 0), PunchState.CHECK_IN),
            Punch(at(2, 2, 0), PunchState.BREAK_OUT),
            Punch(at(2, 2, 30), PunchState.CHECK_IN),
            Punch(at(2, 6, 0), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, NIGHT_SHIFT, ctx(at(2, 9, 0), strict=True))

        self.assertEqual(len(result.sessions), 2)
        self.assertEqual(result.status, AttendanceStatus.PRESENT)
        # 4h worked, then 3h30m, with a 30-minute break between them.
        self.assertAlmostEqual(result.workhours, 7.5, places=2)
        self.assertEqual(result.break_minutes, 30)

    def test_strict_mode_on_a_24_hour_shift_does_not_crash(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(2, 8, 0), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, FULL_DAY_SHIFT, ctx(at(2, 12, 0), strict=True))
        self.assertGreater(result.workhours, 0)


class NoPunchTest(TestCase):

    def test_no_punches_is_absent(self):
        result = compute_day([], DAY_SHIFT, ctx(at(2, 9, 0)))
        self.assertEqual(result.status, AttendanceStatus.ABSENT)
        self.assertIsNone(result.check_in_time)
        self.assertEqual(result.workhours, 0)

    def test_leave_outranks_absence(self):
        result = compute_day([], DAY_SHIFT, ctx(at(2, 9, 0), on_leave=True))
        self.assertEqual(result.status, AttendanceStatus.ON_LEAVE)

    def test_holiday_outranks_absence(self):
        result = compute_day([], DAY_SHIFT, ctx(at(2, 9, 0), is_holiday=True))
        self.assertEqual(result.status, AttendanceStatus.HOLIDAY)


class SinglePunchTest(TestCase):

    def test_one_punch_after_shift_end_records_arrival_but_no_hours(self):
        punches = [Punch(at(1, 9, 0), PunchState.CHECK_IN)]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0)))

        self.assertEqual(result.check_in_time, at(1, 9, 0))
        self.assertEqual(result.check_out_time, at(1, 17, 0))
        self.assertEqual(result.workhours, 0, 'an un-punched-out day was paid as worked')

    def test_two_punches_seconds_apart_are_one_appearance(self):
        punches = [
            Punch(at(1, 9, 0, 0), PunchState.UNKNOWN),
            Punch(at(1, 9, 0, 20), PunchState.UNKNOWN),
        ]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0)))

        self.assertEqual(result.workhours, 0)
        self.assertEqual(result.check_in_time, at(1, 9, 0, 0))


class OvertimeTest(TestCase):

    def test_overtime_is_time_past_shift_end(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(1, 19, 30), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0), overtime_enabled=True))
        self.assertAlmostEqual(result.overtime_hours, 2.5, places=2)

    def test_no_overtime_when_disabled(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(1, 19, 30), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0), overtime_enabled=False))
        self.assertEqual(result.overtime_hours, 0)

    def test_holiday_work_is_all_overtime(self):
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(1, 14, 0), PunchState.CHECK_OUT),
        ]
        result = compute_day(
            punches, DAY_SHIFT, ctx(at(2, 9, 0), is_holiday=True, overtime_enabled=True)
        )
        self.assertAlmostEqual(result.overtime_hours, 5.0, places=2)
        self.assertEqual(result.status, AttendanceStatus.HOLIDAY)


class FlexibleShiftTest(TestCase):

    def test_flexible_shift_is_never_late(self):
        flexible = window(at(1, 9, 0), at(1, 17, 0), flexible=True)
        punches = [
            Punch(at(1, 11, 0), PunchState.CHECK_IN),
            Punch(at(1, 19, 0), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, flexible, ctx(at(2, 9, 0)))
        self.assertEqual(result.status, AttendanceStatus.PRESENT)


class NoteRenderingTimezoneTest(TestCase):
    """
    The note attached to a record is what an HR user reads when a day looks wrong, so
    it renders in the company's own zone - not UTC.

    Reported from production for TCL10095 on 2026-09-01. BioTime held the day as
    10:42:17 IN / 12:07:26 OUT / 12:14:49 IN / 14:47:17 OUT / 17:30:29 OUT /
    17:30:32 OUT / 18:08:45 IN, all Asia/Dhaka. The stored record was correct, but its
    note read "IN: 04:42:17 AM ... All punches: 04:42:17 AM, 06:07:26 AM, ..." - every
    punch exactly six hours early, because punches are read back from the database in
    UTC and were formatted without conversion. The shift line beside them printed
    correctly (windows arrive already localised), so the note contradicted itself and
    read as though the sync had invented a 4am arrival.
    """

    DHAKA = dt.timezone(dt.timedelta(hours=6))

    def _production_day(self):
        """The real punches, expressed as the UTC instants the database returns."""
        def utc(hour, minute, second):
            local = dt.datetime(2026, 9, 1, hour, minute, second, tzinfo=self.DHAKA)
            return local.astimezone(UTC)

        return [
            Punch(utc(10, 42, 17), PunchState.CHECK_IN),
            Punch(utc(12, 7, 26), PunchState.CHECK_OUT),
            Punch(utc(12, 14, 49), PunchState.CHECK_IN),
            Punch(utc(14, 47, 17), PunchState.CHECK_OUT),
            Punch(utc(17, 30, 29), PunchState.CHECK_OUT),
            Punch(utc(17, 30, 32), PunchState.CHECK_OUT),
            Punch(utc(18, 8, 45), PunchState.CHECK_IN),
        ]

    def _shift(self):
        start = dt.datetime(2026, 9, 1, 10, 0, tzinfo=self.DHAKA)
        return window(start, start + dt.timedelta(hours=8), date=dt.date(2026, 9, 1))

    def _result(self):
        now = dt.datetime(2026, 9, 2, 9, 0, tzinfo=self.DHAKA)
        return compute_day(
            self._production_day(),
            self._shift(),
            ctx(now, today=now.date(), tz=self.DHAKA),
        )

    def test_the_note_shows_local_arrival_not_utc(self):
        note = self._result().notes
        self.assertIn('IN: 10:42:17 AM', note)
        self.assertNotIn('04:42:17 AM', note)

    def test_every_listed_punch_is_local(self):
        note = self._result().notes
        for stamp in ('10:42:17 AM', '12:07:26 PM', '12:14:49 PM',
                      '02:47:17 PM', '05:30:29 PM', '06:08:45 PM'):
            self.assertIn(stamp, note)
        # The 17:30:32 press is one second-hand of the 17:30:29 one.
        self.assertEqual(note.count('05:30:3'), 0)

    def test_the_stored_times_were_never_wrong_only_their_rendering(self):
        """Guards against 'fixing' this by shifting the data instead of the display."""
        result = self._result()
        self.assertEqual(result.check_in_time.astimezone(self.DHAKA).hour, 10)
        self.assertEqual(result.check_in_time.astimezone(self.DHAKA).minute, 42)
        self.assertEqual(result.check_in_time, dt.datetime(2026, 9, 1, 4, 42, 17, tzinfo=UTC))

    def test_the_shift_line_and_the_punches_agree(self):
        """Both halves of the note must be in the same zone; that mismatch was the tell."""
        note = self._result().notes
        self.assertIn('2026-09-01 10:00 AM to 2026-09-01 06:00 PM', note)

    def test_without_a_zone_nothing_raises(self):
        """Callers that pass no tz (unit tests, older call sites) still render."""
        now = dt.datetime(2026, 9, 2, 9, 0, tzinfo=self.DHAKA)
        result = compute_day(self._production_day(), self._shift(), ctx(now, today=now.date()))
        self.assertIn('Auto-imported from BioTime', result.notes)


class MislabelledReaderTest(TestCase):
    """
    The day's ends come from punch *position*, not punch_state.

    Reported for TCL10095 on 2026-08-31. The four punches held were
    16:15 Check Out, 16:38 Check In, 17:04 Check Out, 18:07 Check In - the site's exit
    reader ("HO Back Exit") reports Check In on the way out. Trusting the states made
    `check_ins[0]` skip the real start and `max(check_outs)` skip the real end, so the
    recorded day sat *inside* its own punches: 16:38 -> 17:04, twenty-six minutes out
    of an hour and fifty-two. Both discarded times we actually held.
    """

    def _day(self):
        return [
            Punch(at(1, 16, 15, 28), PunchState.CHECK_OUT),
            Punch(at(1, 16, 38, 14), PunchState.CHECK_IN),
            Punch(at(1, 17, 4, 25), PunchState.CHECK_OUT),
            Punch(at(1, 18, 7, 37), PunchState.CHECK_IN),
        ]

    def test_the_day_spans_its_own_punches(self):
        result = compute_day(self._day(), DAY_SHIFT, ctx(at(2, 9, 0)))

        self.assertEqual(result.check_in_time, at(1, 16, 15, 28),
                         'the first punch was discarded because it was typed Check Out')
        self.assertEqual(result.check_out_time, at(1, 18, 7, 37),
                         'the last punch was discarded because it was typed Check In')

    def test_the_note_flags_that_the_day_may_be_incomplete(self):
        """A day starting with a departure means missing punches or a bad reader."""
        result = compute_day(self._day(), DAY_SHIFT, ctx(at(2, 9, 0)))
        self.assertIn('may be incomplete', result.notes)

    def test_an_unmatched_trailing_check_in_extends_the_checkout(self):
        """Tapped in after lunch and never tapped out - the last punch is still a floor."""
        punches = [
            Punch(at(1, 9, 0), PunchState.CHECK_IN),
            Punch(at(1, 12, 0), PunchState.CHECK_OUT),
            Punch(at(1, 12, 30), PunchState.CHECK_IN),
        ]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0)))
        self.assertEqual(result.check_out_time, at(1, 12, 30))

    def test_a_well_formed_day_is_unaffected(self):
        """The common case must not move: first punch in, last punch out."""
        punches = [
            Punch(at(1, 8, 55), PunchState.CHECK_IN),
            Punch(at(1, 13, 0), PunchState.CHECK_OUT),
            Punch(at(1, 13, 30), PunchState.CHECK_IN),
            Punch(at(1, 17, 30), PunchState.CHECK_OUT),
        ]
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0)))

        self.assertEqual(result.check_in_time, at(1, 8, 55))
        self.assertEqual(result.check_out_time, at(1, 17, 30))
        self.assertNotIn('may be incomplete', result.notes)

    def test_the_full_production_day_reads_correctly(self):
        """The same day with the three morning punches that were never ingested."""
        punches = [
            Punch(at(1, 10, 16, 13), PunchState.CHECK_IN),
            Punch(at(1, 10, 16, 27), PunchState.CHECK_IN),
            Punch(at(1, 10, 42, 14), PunchState.CHECK_IN),
        ] + self._day()
        result = compute_day(punches, DAY_SHIFT, ctx(at(2, 9, 0)))

        self.assertEqual(result.check_in_time, at(1, 10, 16, 13))
        self.assertEqual(result.check_out_time, at(1, 18, 7, 37))
        self.assertNotIn('may be incomplete', result.notes)
