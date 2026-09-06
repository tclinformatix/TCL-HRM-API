"""
Attendance Exceptions — the days that need somebody to do something.

Four kinds of exception live in the attendance record itself and are read
straight out of it: an absence, a late arrival, a half-punched day, and a record
the system itself does not fully trust. A fifth — a working day with no record
at all — is not in the table, because its whole nature is that nothing was
written; it is counted from the same working-day calendar the summary uses and
reported per employee rather than per date.

That split is the honest one. Listing "not recorded" as dated rows would mean
walking every employee across every day of the period to manufacture rows for
days that do not exist, and the result would dwarf the real exceptions it was
meant to sit beside. The count is what a reader acts on: an employee with 18
unrecorded days in a month has an ingest problem, not eighteen incidents.

``Provisional`` is included as an exception deliberately. It means the raw
punches behind a record were not known to be complete when the record was
computed — a 48-hour reconcile window was for a time the deepest ingest that had
ever run, so a whole day's morning arrivals were once derived from no punches at
all. Those records are still written, because a missing row is worse than a
hedged one, but they are exactly what somebody should re-check.
"""

from django.db.models import Case, IntegerField, Q, Sum, When

from attendance.metrics import ATTENDED_STATUSES
from attendance.models import AttendanceRecord, AttendanceStatus
from dashboard.core.attendance_math import build_windows
from hr_reports import (
    FMT_DATE, FMT_INT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card,
    cards_section, chart, column, info_section, note_section, table_section,
)

#: Detail rows are capped. The counts above the table are complete; the list is
#: the newest slice of it, and the note says so rather than letting a reader
#: assume a truncated list is the whole story.
ROW_LIMIT = 2000

ABSENT = 'Absent'
LATE = 'Late arrival'
MISSING_PUNCH = 'Missing punch'
PROVISIONAL = 'Unverified data'

#: The order they are listed in, worst first.
KINDS = (ABSENT, MISSING_PUNCH, LATE, PROVISIONAL)


class AttendanceExceptionReport(BaseWorkforceReport):
    REPORT_NAME = 'Attendance Exceptions'
    SHEET_TITLE = 'Attendance Exceptions'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        start, end = self.ctx.date_from, self.ctx.date_to

        threshold = self._threshold(params)
        wanted = self.ctx._str(params, 'exception_type')
        if wanted and wanted not in KINDS:
            from django.core.exceptions import ValidationError
            raise ValidationError(f"'{wanted}' is not an exception type.")

        records = list(
            AttendanceRecord.objects
            .filter(employee__in=employees, date__gte=start, date__lte=end)
            .filter(self._exception_predicate(threshold))
            .select_related('employee', 'employee__employee_department',
                            'employee__employee_working_location')
            .order_by('-date', 'employee_id')
        )

        rows = []
        for record in records:
            for kind in self._kinds_of(record, threshold):
                if wanted and kind != wanted:
                    continue
                rows.append(self._row(record, kind))

        counts = {kind: 0 for kind in KINDS}
        for row in rows:
            counts[row['kind']] += 1

        windows = build_windows(employees, start, end)
        gaps = sorted(
            (
                {
                    'employee_code': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'department': getattr(employee.employee_department, 'name', '') or '—',
                    'working_days': windows[employee.pk].working_days,
                    'unrecorded_days': windows[employee.pk].unrecorded_days,
                }
                for employee in employees
                if employee.pk in windows and windows[employee.pk].unrecorded_days
            ),
            key=lambda entry: -entry['unrecorded_days'],
        )
        unrecorded_total = sum(entry['unrecorded_days'] for entry in gaps)

        shown = rows[:ROW_LIMIT]
        sections = [
            cards_section([
                card('Absences', counts[ABSENT], fmt=FMT_INT,
                     color='danger' if counts[ABSENT] else None),
                card('Missing Punches', counts[MISSING_PUNCH], fmt=FMT_INT,
                     color='warning' if counts[MISSING_PUNCH] else None),
                card(f'Late Arrivals (>{threshold} min)', counts[LATE], fmt=FMT_INT,
                     color='warning' if counts[LATE] else None),
                card('Unverified Records', counts[PROVISIONAL], fmt=FMT_INT,
                     color='info' if counts[PROVISIONAL] else None),
                card('Days Not Recorded', unrecorded_total, fmt=FMT_INT,
                     color='danger' if unrecorded_total else None),
                card('Employees Affected',
                     len({row['employee_code'] for row in rows} | {g['employee_code'] for g in gaps}),
                     fmt=FMT_INT, color='primary'),
            ]),
            info_section(self.ctx.info(params, extra={
                'Late Threshold': f'{threshold} minute(s)',
                'Exception Type': wanted or 'All types',
            })),
            self._by_kind(counts),
            self._by_department(rows),
            table_section(
                header='Exceptions',
                columns=[
                    column('date', 'Date', FMT_DATE, width=0.9),
                    column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
                    column('employee_name', 'Employee', FMT_TEXT, width=1.8),
                    column('department', 'Department', FMT_TEXT, width=1.3),
                    column('location', 'Location', FMT_TEXT, width=1.1),
                    column('kind', 'Exception', FMT_TEXT, width=1.1),
                    column('detail', 'Detail', FMT_TEXT, width=2.4),
                ],
                rows=shown,
                empty_text='No exceptions of this kind in this period.',
            ),
            breakdown_section(
                header='Days Never Recorded, by Employee',
                rows=gaps[:50],
                columns=[
                    column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
                    column('employee_name', 'Employee', FMT_TEXT, width=1.8),
                    column('department', 'Department', FMT_TEXT, width=1.3),
                    column('working_days', 'Working Days', FMT_INT),
                    column('unrecorded_days', 'Not Recorded', FMT_INT),
                ],
                empty_text='Every owed working day in this period has a record behind it.',
            ),
            note_section(self._note(len(rows), len(shown), unrecorded_total, threshold),
                         header='How to read this'),
        ]
        return {
            'company': company,
            'sub_title': self.ctx.info(params)['Period'],
            'sections': sections,
        }

    # ── selection ───────────────────────────────────────────────────────────
    def _threshold(self, params):
        """Minutes past the grace period before an arrival is worth listing."""
        value = self.ctx._int(params, 'late_threshold')
        return 1 if value is None else max(value, 1)

    @staticmethod
    def _exception_predicate(threshold):
        """
        The SQL prefilter. Every row it returns carries at least one exception;
        which ones is decided in Python by ``_kinds_of``, because a single row
        can carry several and the report lists each.
        """
        attended = Q(status__in=ATTENDED_STATUSES)
        return (
            Q(status=AttendanceStatus.ABSENT)
            | Q(late_minutes__gte=threshold)
            | (attended & (Q(check_in_time__isnull=True) | Q(check_out_time__isnull=True)))
            | ~Q(data_confidence=AttendanceRecord.CONFIDENCE_CONFIRMED)
        )

    @staticmethod
    def _kinds_of(record, threshold):
        kinds = []
        if record.status == AttendanceStatus.ABSENT:
            kinds.append(ABSENT)
        if record.status in ATTENDED_STATUSES and (
            record.check_in_time is None or record.check_out_time is None
        ):
            kinds.append(MISSING_PUNCH)
        if (record.late_minutes or 0) >= threshold:
            kinds.append(LATE)
        if record.data_confidence != AttendanceRecord.CONFIDENCE_CONFIRMED:
            kinds.append(PROVISIONAL)
        return kinds

    @staticmethod
    def _row(record, kind):
        employee = record.employee
        if kind == LATE:
            detail = f'{record.late_minutes} minute(s) late'
        elif kind == MISSING_PUNCH:
            missing = []
            if record.check_in_time is None:
                missing.append('check-in')
            if record.check_out_time is None:
                missing.append('check-out')
            detail = f"No {' or '.join(missing)} recorded"
        elif kind == PROVISIONAL:
            detail = (record.provisional_reason
                      or record.get_data_confidence_display())
        else:
            detail = record.notes or record.manually_attendance_notes or ''
        return {
            'date': record.date,
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'location': getattr(employee.employee_working_location, 'name', '') or '—',
            'kind': kind,
            'detail': detail,
        }

    # ── breakdowns ──────────────────────────────────────────────────────────
    @staticmethod
    def _by_kind(counts):
        rows = [{'kind': kind, 'count': counts[kind]} for kind in KINDS if counts[kind]]
        return breakdown_section(
            header='By Exception Type',
            rows=rows,
            columns=[column('kind', 'Exception', FMT_TEXT, width=2.0),
                     column('count', 'Occurrences', FMT_INT)],
            chart=chart('donut', 'kind', 'count', title='Exceptions by type'),
            share_column='count',
            empty_text='No record-level exceptions in this period.',
        )

    @staticmethod
    def _by_department(rows):
        groups = {}
        for row in rows:
            groups[row['department']] = groups.get(row['department'], 0) + 1
        ordered = sorted(groups.items(), key=lambda pair: -pair[1])[:15]
        return breakdown_section(
            header='By Department',
            rows=[{'department': name, 'count': count} for name, count in ordered],
            columns=[column('department', 'Department', FMT_TEXT, width=2.0),
                     column('count', 'Occurrences', FMT_INT)],
            chart=chart('bar', 'department', 'count', title='Exceptions by department'),
            share_column='count',
            empty_text='No record-level exceptions in this period.',
        )

    # ── prose ───────────────────────────────────────────────────────────────
    @staticmethod
    def _note(total, shown, unrecorded, threshold):
        capped = (
            '' if shown >= total else
            f'\n\nThe cards count all {total:,} occurrences; the table lists the '
            f'{shown:,} most recent. Narrow by department, by exception type or to a '
            f'shorter period to see the rest.'
        )
        return (
            'One attendance record can carry more than one exception — a late arrival '
            'with no check-out is listed twice, once under each — so the occurrence '
            'total is not a count of days.\n\n'
            f'A late arrival is listed at {threshold} minute(s) or more past the grace '
            'period configured for the shift; the grace period itself is applied when '
            'the record is computed, not here.\n\n'
            f'"Days not recorded" ({unrecorded:,}) counts owed working days with no '
            'attendance row at all. It is listed per employee rather than per date '
            'because there is no record to point at, and it is not absence: absence is '
            'a recorded judgement, this is a gap in the data.'
            + capped
        )
