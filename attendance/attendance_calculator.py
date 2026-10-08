"""
Turning a day's punches into a day's attendance. Pure functions - no database, no
network, no clock of its own.

Everything the old ``BiotimeService.process_employee_attendance`` did per employee,
inline, interleaved with a dozen queries, lives here as a function of its inputs. That
is what makes it testable: the night-shift and 24-hour cases that were impossible to
exercise before are now three-line unit tests.

Bugs corrected relative to the original, each of which produced wrong numbers rather
than an error:

* ``punches_datetime`` was read in the shared tail of the function but only ever
  assigned in the non-strict branch, so any company with ``strict_attendance`` and a
  night or 24-hour shift raised ``NameError`` mid-sync.
* Session pairing chose ``min(valid_checkouts)`` while its own log line said "latest
  among" - the earliest checkout between two check-ins, understating worked time.
* ``determine_missing_checkout_time`` compared ``current_time.time() < shift_end.time()``.
  For a 22:00-06:00 shift at 23:00 that reads ``23:00 < 06:00`` -> False, so a person
  three hours into a night shift was recorded as having left at 06:00 the next morning.
* The same function clamped a missing checkout to ``attendance_date 23:59:59``, which
  truncates every overnight shift at midnight.
* ``int(punch['punch_state'])`` raised ``TypeError`` on a missing value, and only 0/1
  were understood - discarding ~17% of real punches (Unknown and Break Out).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .models import AttendanceStatus, PunchState
from .shift_resolver import ShiftWindow

#: Two punches from the same person closer together than this are one press of the
#: reader, not two events.
DUPLICATE_PUNCH_WINDOW = dt.timedelta(seconds=60)

#: A single punch, or a first/last pair closer together than this, cannot describe a
#: worked day - it is one appearance at the reader.
MIN_SESSION_SPAN = dt.timedelta(minutes=5)


@dataclass(frozen=True)
class Punch:
    """A raw punch, decoupled from both the BioTime payload and the ORM row."""

    punch_time: dt.datetime
    punch_state: int = PunchState.UNKNOWN
    area_alias: str = ''
    terminal_alias: str = ''
    biotime_id: Optional[int] = None

    @property
    def is_in(self) -> bool:
        return self.punch_state in (PunchState.CHECK_IN, PunchState.OVERTIME_IN, PunchState.BREAK_IN)

    @property
    def is_out(self) -> bool:
        return self.punch_state in (PunchState.CHECK_OUT, PunchState.OVERTIME_OUT, PunchState.BREAK_OUT)

    @property
    def is_typed(self) -> bool:
        return self.is_in or self.is_out


@dataclass
class DayContext:
    """Everything about the day that is not the punches or the shift."""

    now: dt.datetime
    today: dt.date
    is_holiday: bool = False
    on_leave: bool = False
    overtime_enabled: bool = False
    strict: bool = False
    #: The company's own zone. Used *only* for rendering: every instant here is an
    #: aware datetime, so arithmetic and comparison are correct without it, but a
    #: punch read back from the database arrives in UTC and formats as UTC unless it
    #: is converted first. See ``_local``.
    tz: Optional[dt.tzinfo] = None


@dataclass
class DayResult:
    check_in_time: Optional[dt.datetime] = None
    check_out_time: Optional[dt.datetime] = None
    status: str = AttendanceStatus.ABSENT
    workhours: float = 0.0
    overtime_hours: float = 0.0
    late_minutes: int = 0
    break_minutes: int = 0
    check_in_location: str = ''
    check_out_location: str = ''
    notes: str = ''
    sessions: list = field(default_factory=list)
    #: True while the person is still on shift and we are showing a live figure.
    still_working: bool = False
    #: The day's first punch is typed as a departure with no arrival before it, so
    #: either the reader mislabelled it or earlier punches are missing. The engine
    #: uses this to mark the record provisional rather than let a floor read as a
    #: measurement.
    leading_checkout: bool = False


# ---------------------------------------------------------------------------
# Individual pieces, each independently testable
# ---------------------------------------------------------------------------

def late_minutes_for(check_in_time: Optional[dt.datetime], window: ShiftWindow) -> int:
    """
    Minutes late beyond the grace period.

    Works for every shift shape because ``window.grace_dt`` is already an absolute
    instant resolved against the shift's own start date. The old implementation
    rebuilt it from ``date + workshift.start_time`` in a *different* timezone from the
    one the punch was parsed in, and existed in two separate copies that disagreed.
    """
    if not check_in_time:
        return 0

    if check_in_time <= window.grace_dt:
        return 0

    # A 24-hour shift's grace runs from its start; arriving more than a full day later
    # is a different shift, not lateness.
    if window.is_24h and (check_in_time - window.start_dt) > dt.timedelta(hours=24):
        return 0

    return max(0, int((check_in_time - window.grace_dt).total_seconds() // 60))


def determine_status(check_in_time, window: ShiftWindow, ctx: DayContext) -> str:
    """Status from check-in versus grace. Leave and holiday outrank both."""
    if ctx.on_leave:
        return AttendanceStatus.ON_LEAVE
    if ctx.is_holiday:
        return AttendanceStatus.HOLIDAY
    if not check_in_time:
        return AttendanceStatus.ABSENT

    # Compare at minute resolution: a check-in at 09:15:30 against a 09:15:00 grace
    # cutoff is not a late arrival, it is the same minute.
    if check_in_time.replace(second=0, microsecond=0) <= window.grace_dt.replace(second=0, microsecond=0):
        return AttendanceStatus.PRESENT
    if window.flexible:
        return AttendanceStatus.PRESENT
    return AttendanceStatus.LATE


def resolve_missing_checkout(window: ShiftWindow, check_in_time, ctx: DayContext):
    """
    Infer a checkout when the person never punched out.

    Returns ``(check_out_time, zero_out_hours)``. ``check_out_time`` of ``None`` means
    "still on shift, compute live".

    Compares absolute instants throughout. The original compared wall-clock *times*
    (``now.time() < shift_end.time()``), which is only ever correct for a shift that
    starts and ends on the same calendar day.
    """
    if ctx.now < window.end_dt:
        # Still inside the shift, whatever calendar day either end falls on.
        return None, False

    # Shift is over and no checkout was recorded. Assume they left at shift end, and
    # zero the hours so an un-punched day is never silently paid as a full one.
    if check_in_time and check_in_time > window.end_dt:
        # Punched in after their own shift ended - clamp forward, not back to the
        # calendar day, so an overnight shift is not truncated at midnight.
        return max(check_in_time, window.end_dt), True

    return window.end_dt, True


def dedupe(punches: Sequence[Punch]) -> list[Punch]:
    """Collapse reader double-presses, keeping the first of each burst."""
    kept: list[Punch] = []
    for punch in sorted(punches, key=lambda p: (p.punch_time, p.biotime_id or 0)):
        if kept and (punch.punch_time - kept[-1].punch_time) < DUPLICATE_PUNCH_WINDOW:
            # Same instant, but a typed punch tells us more than an Unknown one.
            if punch.is_typed and not kept[-1].is_typed:
                kept[-1] = punch
            continue
        kept.append(punch)
    return kept


def split_in_out(punches: Sequence[Punch]) -> tuple[list, list]:
    """
    Separate check-ins from check-outs.

    Roughly one punch in six carries ``punch_state = 255`` (Unknown) and some days
    contain no ``Check Out`` at all, so trusting ``punch_state`` alone leaves every
    such day with an empty checkout list and a fabricated "missing checkout". Typed
    punches are believed; untyped ones alternate from the last known state, starting
    with IN.
    """
    check_ins: list[dt.datetime] = []
    check_outs: list[dt.datetime] = []
    expecting_in = True

    for punch in punches:
        if punch.is_in:
            check_ins.append(punch.punch_time)
            expecting_in = False
        elif punch.is_out:
            check_outs.append(punch.punch_time)
            expecting_in = True
        else:
            if expecting_in:
                check_ins.append(punch.punch_time)
            else:
                check_outs.append(punch.punch_time)
            expecting_in = not expecting_in

    return check_ins, check_outs


def pair_sessions(check_ins, check_outs, fallback_out, ctx: DayContext):
    """
    Pair check-ins with check-outs into worked sessions.

    Each check-in takes the **latest** checkout before the next check-in. The original
    took ``min(...)`` here while logging "latest among", so a person who stepped out
    and back repeatedly had their day systematically understated.
    """
    sessions = []
    for index, session_in in enumerate(check_ins):
        if index < len(check_ins) - 1:
            next_in = check_ins[index + 1]
            candidates = [out for out in check_outs if session_in < out < next_in]
            if not candidates:
                continue
            session_out = max(candidates)
        else:
            candidates = [out for out in check_outs if out > session_in]
            if candidates:
                session_out = max(candidates)
            elif fallback_out is not None:
                session_out = fallback_out
            else:
                continue

        if session_out > session_in:
            sessions.append({
                'in': session_in,
                'out': session_out,
                'minutes': (session_out - session_in).total_seconds() / 60,
            })

    return sessions


def compute_hours(total_minutes, sessions, window: ShiftWindow, check_out_time, ctx: DayContext):
    """
    Net worked hours, break minutes and overtime.

    Break handling is unchanged from the original: real gaps between sessions in
    strict mode, the shift's scheduled break otherwise. Overtime is time past shift
    end, and on a holiday every worked hour is overtime.
    """
    if ctx.is_holiday:
        worked = max(0.0, total_minutes / 60)
        overtime = worked if ctx.overtime_enabled else 0.0
        return round(worked, 2), round(overtime, 2), 0

    if len(sessions) > 1:
        # Strict mode: `total_minutes` is the sum of the *sessions*, so the gaps
        # between them are already excluded. Reporting the break is useful; deducting
        # it again is not. The original did deduct it again, understating every
        # multi-session day by its own break length.
        break_minutes = sum(
            int((sessions[i + 1]['in'] - sessions[i]['out']).total_seconds() / 60)
            for i in range(len(sessions) - 1)
        )
        worked = max(0.0, total_minutes) / 60
    else:
        # A single span from first punch to last: the scheduled break sits inside it
        # and has to come off.
        break_minutes = window.break_minutes if total_minutes > window.break_minutes else 0
        worked = max(0.0, total_minutes - break_minutes) / 60

    overtime = 0.0
    if ctx.overtime_enabled and check_out_time and check_out_time > window.end_dt:
        overtime = (check_out_time - window.end_dt).total_seconds() / 3600

    # Overtime is a subset of work hours (it can never exceed them), even when the
    # employee stays long after a late start.
    overtime = min(overtime, worked)
    return round(worked, 2), round(max(0.0, overtime), 2), break_minutes


# ---------------------------------------------------------------------------
# The whole day
# ---------------------------------------------------------------------------

def compute_day(punches: Sequence[Punch], window: ShiftWindow, ctx: DayContext) -> DayResult:
    """
    Build the day's attendance from its punches.

    ``punches`` must already be the punches this shift *owns* - see
    :func:`attendance.shift_resolver.ownership_window`. Filtering by calendar date
    here would be wrong for exactly the shifts this rewrite is about.
    """
    ordered = dedupe(punches)

    if not ordered:
        return DayResult(
            status=determine_status(None, window, ctx),
            notes=_no_punch_note(window, ctx),
        )

    check_ins, check_outs = split_in_out(ordered)

    first_punch = ordered[0].punch_time
    last_punch = ordered[-1].punch_time
    span = last_punch - first_punch

    # Position decides the day's ends, not punch_state.
    #
    # The ownership window has already established that these punches belong to this
    # shift, so the first one is the arrival and the last one is the departure. Letting
    # punch_state choose instead lets a mislabelled reader report a day that sits
    # *inside* its own punches. TCL10095 on 2026-08-31 punched 16:15, 16:38, 17:04 and
    # 18:07 and was recorded as 16:38 -> 17:04: twenty-six minutes out of an hour and
    # fifty-two, because the first punch was typed Check Out and the last Check In,
    # so `check_ins[0]` skipped the real start and `max(check_outs)` skipped the real
    # end. Both discarded times we actually held.
    #
    # These readers are demonstrably unreliable - a sampled production day carried 1251
    # punches typed Check In against 214 Check Out, and the site's exit reader ("HO Back
    # Exit") reports Check In on the way out. This is the same first-in/last-out rule the
    # no-checkout branch below already relied on, applied consistently rather than only
    # when the states happen to be missing entirely.
    leading_checkout = bool(check_ins) and check_ins[0] > first_punch
    check_in_time = first_punch

    # When the states yield no checkout at all but the punches clearly span a working
    # day, the last punch is still the departure - falling back to an assumed shift-end
    # checkout would throw away a time we know.
    if not check_outs and span >= MIN_SESSION_SPAN:
        check_outs = [last_punch]
        check_ins = [t for t in check_ins if t < last_punch] or [check_in_time]

    # A single appearance at the reader, or a first/last pair seconds apart, is not a
    # worked day - it is one punch. Treat the checkout as missing.
    has_real_checkout = bool(check_outs) and span >= MIN_SESSION_SPAN

    zero_hours = False
    if has_real_checkout:
        check_out_time = last_punch
    else:
        check_out_time, zero_hours = resolve_missing_checkout(window, check_in_time, ctx)

    still_working = check_out_time is None

    if ctx.strict:
        effective_out = check_out_time if check_out_time is not None else ctx.now
        sessions = pair_sessions(check_ins, check_outs, effective_out, ctx)
        total_minutes = sum(session['minutes'] for session in sessions)
    else:
        sessions = []
        effective_out = check_out_time if check_out_time is not None else ctx.now
        total_minutes = max(0.0, (effective_out - check_in_time).total_seconds() / 60)

    workhours, overtime_hours, break_minutes = compute_hours(
        total_minutes, sessions, window, check_out_time, ctx
    )

    if zero_hours:
        # Shift ended with no checkout punch: we know when they arrived, not when they
        # left, so the arrival stands but the hours do not.
        workhours = 0.0
        overtime_hours = 0.0

    status = determine_status(check_in_time, window, ctx)

    return DayResult(
        check_in_time=check_in_time,
        check_out_time=check_out_time,
        status=status,
        workhours=workhours,
        overtime_hours=overtime_hours,
        late_minutes=late_minutes_for(check_in_time, window),
        break_minutes=break_minutes,
        check_in_location=ordered[0].area_alias or 'Unknown',
        check_out_location=(ordered[-1].area_alias or 'Unknown') if check_out_time else '',
        notes=_note(ordered, check_ins, check_outs, check_in_time, check_out_time,
                    window, ctx, still_working, has_real_checkout, leading_checkout),
        sessions=sessions,
        still_working=still_working,
        leading_checkout=leading_checkout,
    )


def _local(moment: Optional[dt.datetime], tz: Optional[dt.tzinfo]) -> Optional[dt.datetime]:
    """
    The wall-clock reading of ``moment`` for the person who was standing at the reader.

    Every instant in this module is an aware datetime, so comparisons and arithmetic
    are already correct without this - but *rendering* is not. Punches are read back
    from the database, and Django hands those back in UTC, so formatting one directly
    prints UTC. In a +06:00 company that turned a 10:42 AM arrival into "04:42 AM" in
    the note attached to the record, which reads as the sync having invented punches.

    Windows come from ``shift_resolver`` already localised, so they were unaffected -
    which is precisely what made the note self-contradictory: a shift printed as
    10:00 AM to 06:00 PM alongside punches printed six hours earlier.
    """
    if moment is None or tz is None:
        return moment
    return moment.astimezone(tz)


def _shift_summary(window: ShiftWindow, tz: Optional[dt.tzinfo] = None) -> str:
    kind = '24-hour shift' if window.is_24h else ('night shift' if window.is_night else 'shift')
    suffix = '' if window.source == 'assigned' else ' [no work schedule found - default shift assumed]'
    start = _local(window.start_dt, tz)
    end = _local(window.end_dt, tz)
    return (
        f"{kind.capitalize()} {start:%Y-%m-%d %I:%M %p} "
        f"to {end:%Y-%m-%d %I:%M %p}{suffix}"
    )


def _no_punch_note(window: ShiftWindow, ctx: DayContext) -> str:
    if ctx.on_leave:
        return 'Employee on approved leave'
    if ctx.is_holiday:
        return ''
    return (
        'Auto-marked absent - no punches within the shift window. '
        f"{_shift_summary(window, ctx.tz)}."
    )


def _note(ordered, check_ins, check_outs, check_in_time, check_out_time,
          window, ctx, still_working, has_real_checkout, leading_checkout=False) -> str:
    tz = ctx.tz
    check_in_local = _local(check_in_time, tz)
    check_out_local = _local(check_out_time, tz)

    if still_working:
        out_text = 'Still working (live calculation)'
    elif not has_real_checkout:
        out_text = f"{check_out_local:%I:%M:%S %p} (assumed - no checkout punch)"
    else:
        out_text = f"{check_out_local:%I:%M:%S %p}"

    all_punches = ', '.join(
        f"{_local(p.punch_time, tz):%d %b %I:%M:%S %p}" for p in ordered
    )

    # The day's first punch is typed as a departure with no arrival before it, which
    # means either the reader mislabelled it or the earlier punches were never
    # ingested. Either way the arrival below is a floor, not a measurement - say so
    # rather than let it read as a confident late arrival.
    warning = (
        '\nNOTE: the first punch of this day is typed as a check-out, so punches for '
        'this day may be incomplete - the check-in shown is the earliest punch held, '
        'not necessarily the arrival.'
        if leading_checkout else ''
    )

    return (
        f"Auto-imported from BioTime. "
        f"IN: {check_in_local:%I:%M:%S %p}, OUT: {out_text}. "
        f"{len(ordered)} punch(es) ({len(check_ins)} in, {len(check_outs)} out).\n"
        f"{_shift_summary(window, tz)}.\n"
        f"All punches: {all_punches}{warning}"
    )
