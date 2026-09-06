"""
Attendance Summary — one row per employee for a period.

This report computes nothing of its own. Every count and the rate come from
``dashboard.core.attendance_math``, which is the same module the HR Analytics
tab's attendance widgets are built from, and the rate itself is
``attendance.metrics.attendance_rate`` — the codebase's single definition.

That is deliberate and it is the whole point of the file. Before ``metrics.py``
existed, the employee monthly screen divided ``present`` alone by working days
while the PDF export of the same employee and the same month divided
``present + late + half_day + leave`` — so somebody who arrived late every day
read 0% on screen and ~100% in the file HR sent them. A report that recomputes
is a report that will eventually disagree with the dashboard that links to it.

Two figures here need reading together, and the note at the foot says so:

``Working days``  days that were neither a holiday nor a weekly off *and* on
                  which the employee had a shift. Days with no work schedule are
                  counted separately as ``Unscheduled`` rather than folded in,
                  because an employee with no schedule owes no attendance and
                  counting those days either way turns a data-entry gap into a
                  performance figure.

``Coverage``      how much of the owed period actually has an attendance row.
                  A population with 10,076 owed days and 1,311 records produces
                  a mathematically correct 9.9% that reads as a catastrophe when
                  what it says is that 87% of the period was never recorded.
                  The rate is not wrong; printing it alone would be.
"""

from attendance import metrics
from dashboard.core.attendance_math import aggregate, build_windows
from hr_reports import (
    FMT_INT, FMT_PERCENT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card,
    cards_section, chart, column, info_section, note_section, table_section,
)

#: Rows in the department/location breakdowns, and in the chart beside them.
BREAKDOWN_LIMIT = 15


def _rate_of(totals):
    return totals['rate']


class AttendanceSummaryReport(BaseWorkforceReport):
    REPORT_NAME = 'Attendance Summary'
    SHEET_TITLE = 'Attendance Summary'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        start, end = self.ctx.date_from, self.ctx.date_to

        windows = build_windows(employees, start, end)
        totals = aggregate(windows.values())

        rows = [self._row(employee, windows[employee.pk])
                for employee in employees if employee.pk in windows]
        rows.sort(key=lambda row: (row['rate'] if row['rate'] is not None else 999,
                                   row['employee_name']))

        sections = [
            cards_section(self._cards(totals)),
            info_section(self.ctx.info(params)),
            self._breakdown('Department', 'department', employees, windows),
            self._breakdown('Location', 'location', employees, windows),
            table_section(
                header='Attendance by Employee',
                columns=self._columns(),
                rows=rows,
                totals={
                    'working_days': 'sum', 'unscheduled_days': 'sum',
                    'off_days': 'sum', 'present': 'sum', 'late': 'sum',
                    'half_day': 'sum', 'on_leave': 'sum', 'exchanged_leave': 'sum',
                    'absent': 'sum', 'unrecorded_days': 'sum', 'credited_days': 'sum',
                    # Not a 'sum': the population rate is total credited over total
                    # owed, never the mean of the per-employee rates. Those differ
                    # whenever people have different numbers of working days.
                    'rate': totals['rate'],
                },
                empty_text='No employees match these filters.',
            ),
            note_section(self._note(totals), header='How to read this'),
        ]
        return {
            'company': company,
            'sub_title': f'{self.ctx.info(params)["Period"]}',
            'sections': sections,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    def _cards(self, totals):
        return [
            card('Employees', totals['employees'], fmt=FMT_INT, color='primary'),
            card('Working Days Owed', totals['working_days'], fmt=FMT_INT),
            card('Days Credited', totals['credited_days'], fmt=FMT_INT, color='success'),
            card('Attendance Rate', metrics.format_rate(totals['rate']),
                 fmt=FMT_TEXT, color='info'),
            card('Absent Days', totals['absent'], fmt=FMT_INT,
                 color='danger' if totals['absent'] else None),
            # Named "Not Recorded" rather than "Missing": the days may simply
            # never have been synced, which is a different problem from absence
            # and is fixed by a different person.
            card('Days Not Recorded', totals['unrecorded_days'], fmt=FMT_INT,
                 color='warning' if totals['unrecorded_days'] else None),
            card('Coverage',
                 'N/A' if totals['coverage'] is None else f"{totals['coverage']:.1f}%",
                 fmt=FMT_TEXT),
        ]

    @staticmethod
    def _columns():
        return [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.8),
            column('employee_name', 'Employee', FMT_TEXT, width=1.6),
            column('department', 'Department', FMT_TEXT, width=1.2),
            column('designation', 'Designation', FMT_TEXT, width=1.2),
            column('location', 'Location', FMT_TEXT, width=1.0),
            column('working_days', 'Working Days', FMT_INT, width=0.7),
            column('unscheduled_days', 'Unscheduled', FMT_INT, width=0.7),
            column('off_days', 'Off Days', FMT_INT, width=0.6),
            column('present', 'Present', FMT_INT, width=0.6),
            column('late', 'Late', FMT_INT, width=0.5),
            column('half_day', 'Half Day', FMT_INT, width=0.6),
            column('on_leave', 'On Leave', FMT_INT, width=0.6),
            column('exchanged_leave', 'Exchanged', FMT_INT, width=0.7),
            column('absent', 'Absent', FMT_INT, width=0.6),
            column('unrecorded_days', 'Not Recorded', FMT_INT, width=0.8),
            column('credited_days', 'Credited', FMT_INT, width=0.7,
                   formula='={present}+{late}+{half_day}+{on_leave}+{exchanged_leave}'),
            # Blank rather than 0.0 when nothing was owed. `working_days` sits a
            # few columns to the left, so a blank beside a zero reads correctly,
            # and 0% would read as "never showed up".
            column('rate', 'Attendance %', FMT_PERCENT, width=0.8,
                   formula='=IF({working_days}=0,"",{credited_days}/{working_days}*100)'),
        ]

    @staticmethod
    def _row(employee, window):
        return {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'designation': getattr(employee.employee_designation, 'title', '') or '—',
            'location': getattr(employee.employee_working_location, 'name', '') or '—',
            'working_days': window.working_days,
            'unscheduled_days': window.unscheduled_days,
            'off_days': window.off_days,
            'present': window.present,
            'late': window.late,
            'half_day': window.half_day,
            'on_leave': window.on_leave,
            'exchanged_leave': window.exchanged_leave,
            'absent': window.absent,
            'unrecorded_days': window.unrecorded_days,
            'credited_days': window.credited,
            'rate': window.rate,
        }

    def _breakdown(self, label, attribute, employees, windows):
        """
        Roll the same windows up by department or by location.

        Rolled up from the windows rather than re-queried, so a group total
        cannot disagree with the sum of the rows beneath it.
        """
        groups = {}
        for employee in employees:
            window = windows.get(employee.pk)
            if window is None:
                continue
            if attribute == 'department':
                name = getattr(employee.employee_department, 'name', None)
            else:
                name = getattr(employee.employee_working_location, 'name', None)
            groups.setdefault(name or 'Not assigned', []).append(window)

        rows = []
        for name, members in groups.items():
            totals = aggregate(members)
            rows.append({
                'name': name,
                'employees': totals['employees'],
                'working_days': totals['working_days'],
                'credited_days': totals['credited_days'],
                'absent': totals['absent'],
                'unrecorded_days': totals['unrecorded_days'],
                'rate': _rate_of(totals),
            })
        rows.sort(key=lambda row: (-row['employees'], row['name']))
        rows = rows[:BREAKDOWN_LIMIT]

        return breakdown_section(
            header=f'By {label}',
            rows=rows,
            columns=[
                column('name', label, FMT_TEXT, width=1.6),
                column('employees', 'Employees', FMT_INT),
                column('working_days', 'Working Days', FMT_INT),
                column('credited_days', 'Credited', FMT_INT),
                column('absent', 'Absent', FMT_INT),
                column('unrecorded_days', 'Not Recorded', FMT_INT),
                column('rate', 'Attendance %', FMT_PERCENT),
            ],
            chart=chart('bar', 'name', 'rate', title=f'Attendance % by {label.lower()}'),
            empty_text=f'No {label.lower()} could be resolved for these employees.',
        )

    @staticmethod
    def _note(totals):
        coverage = (
            'Coverage could not be computed because no working days fell in this period.'
            if totals['coverage'] is None else
            f"Coverage is {totals['coverage']:.1f}% — that share of the owed working "
            f"days has an attendance record behind it. The remaining "
            f"{totals['unrecorded_days']:,} day(s) were never recorded, which is not "
            f"the same as absence and lowers the rate exactly as absence would."
        )
        return (
            f"{metrics.ATTENDANCE_RATE_LABEL} Approved leave counts toward the "
            f"numerator: an employee on sanctioned leave has not failed to attend.\n\n"
            "Working days exclude company and location holidays, the employee's "
            "weekly off, and any day on which they had no shift assigned. Days with "
            "no shift are shown separately as Unscheduled and are never folded into "
            "the rate.\n\n"
            "An employee with no working days in the period shows a blank rate "
            "rather than 0%, because the rate is undefined rather than zero.\n\n"
            f"{coverage}"
        )
