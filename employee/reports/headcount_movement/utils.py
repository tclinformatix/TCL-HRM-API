"""
Headcount Movement — opening, joined, left, closing, month by month.

There is no headcount table in this schema and no employment-history log that
covers the whole workforce (``EmployeeStatusChangeAudit`` records status changes
from the point it was introduced, not the joining and leaving of everybody who
came before). So headcount is *derived* from the dates on the employee record,
and the derivation is stated rather than assumed:

    employed on date D  ==  joining_date <= D  AND  (no leaving date OR leaving date > D)

``leaving date`` is the earliest non-null of the termination, resignation,
retirement and inactive dates, because the model records each separately and one
person can carry several.

Two consequences, both printed on the report:

* **An employee with no joining date cannot be placed on the timeline at all.**
  They are excluded from every month's figures and counted separately, because
  guessing a start date from the hiring date would move real people between
  months.
* **The closing figure is a reconstruction, not a snapshot.** It agrees with a
  live headcount only where the dates are complete. Where somebody's status says
  Resigned but no date says when, they are still counted as present — the date
  is what the arithmetic can see, and the mismatch is reported as its own figure
  rather than silently reconciled.
"""

import datetime as dt

from hr_reports import (
    FMT_INT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card, cards_section,
    chart, column, info_section, note_section, table_section,
)

from ..employee_master.utils import EXIT_DATE_FIELDS, exit_date_of

#: Statuses that mean the person has left, used only to spot records whose
#: status and dates disagree.
LEFT_STATUSES = ('Resigned', 'Terminated', 'Retired', 'Inactive')


def _month_starts(start, end):
    """First of each month touched by the range, in order."""
    cursor = start.replace(day=1)
    months = []
    while cursor <= end:
        months.append(cursor)
        cursor = (cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return months


def _month_end(first):
    return (first.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)


class HeadcountMovementReport(BaseWorkforceReport):
    REPORT_NAME = 'Headcount Movement'
    SHEET_TITLE = 'Headcount Movement'
    IS_LANDSCAPE = False

    def build(self, params):
        company = self.ctx.resolve_company(params)
        # Leavers are the point of the report, so the currently-employed default
        # is switched off here rather than filtered around.
        employees = list(self.ctx.employees(params, active_only=False))
        start, end = self.ctx.date_from, self.ctx.date_to

        dated, undated = [], []
        for employee in employees:
            entry = {
                'employee': employee,
                'joined': employee.employee_joining_date,
                'left': exit_date_of(employee),
            }
            (dated if entry['joined'] else undated).append(entry)

        rows = [self._month(first, dated) for first in _month_starts(start, end)]
        joiners = self._movers(dated, start, end, 'joined')
        leavers = self._movers(dated, start, end, 'left')
        contested = [entry for entry in dated + undated
                     if entry['employee'].employee_status in LEFT_STATUSES
                     and entry['left'] is None]

        sections = [
            cards_section(self._cards(rows, joiners, leavers, undated, contested)),
            info_section(self.ctx.info(params)),
            self._trend(rows),
            table_section(
                header='Movement by Month',
                columns=[
                    column('month', 'Month', FMT_TEXT, width=1.2),
                    column('opening', 'Opening', FMT_INT),
                    column('joined', 'Joined', FMT_INT),
                    column('left', 'Left', FMT_INT),
                    column('net', 'Net', FMT_INT, formula='={joined}-{left}'),
                    column('closing', 'Closing', FMT_INT),
                ],
                rows=rows,
                totals={'joined': 'sum', 'left': 'sum'},
                serial=False,
                empty_text='The period covers no whole month.',
            ),
            self._people('Joiners', joiners, 'joined'),
            self._people('Leavers', leavers, 'left'),
            note_section(self._note(undated, contested), header='How this is derived'),
        ]
        return {
            'company': company,
            'sub_title': self.ctx.info(params)['Period'],
            'sections': sections,
            'is_landscape': False,
        }

    # ── the arithmetic ──────────────────────────────────────────────────────
    @staticmethod
    def _employed_on(entry, date):
        if entry['joined'] is None or entry['joined'] > date:
            return False
        return entry['left'] is None or entry['left'] > date

    def _month(self, first, dated):
        last = _month_end(first)
        opening = sum(1 for entry in dated
                      if self._employed_on(entry, first - dt.timedelta(days=1)))
        joined = sum(1 for entry in dated if first <= entry['joined'] <= last)
        left = sum(1 for entry in dated
                   if entry['left'] and first <= entry['left'] <= last)
        return {
            'month': first.strftime('%b %Y'),
            'opening': opening,
            'joined': joined,
            'left': left,
            'net': joined - left,
            # Recomputed from the rule rather than opening + joined - left, so a
            # disagreement between the two would surface as a visible drift
            # rather than being defined away.
            'closing': sum(1 for entry in dated if self._employed_on(entry, last)),
        }

    @staticmethod
    def _movers(dated, start, end, key):
        people = [entry for entry in dated
                  if entry[key] and start <= entry[key] <= end]
        people.sort(key=lambda entry: entry[key])
        return people

    # ── presentation ────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows, joiners, leavers, undated, contested):
        opening = rows[0]['opening'] if rows else 0
        closing = rows[-1]['closing'] if rows else 0
        turnover = (len(leavers) / ((opening + closing) / 2) * 100
                    if (opening + closing) else None)
        return [
            card('Opening Headcount', opening, fmt=FMT_INT),
            card('Joined', len(joiners), fmt=FMT_INT, color='success'),
            card('Left', len(leavers), fmt=FMT_INT, color='danger'),
            card('Net Change', len(joiners) - len(leavers), fmt=FMT_INT, color='info'),
            card('Closing Headcount', closing, fmt=FMT_INT, color='primary'),
            card('Turnover', 'N/A' if turnover is None else f'{turnover:.1f}%',
                 fmt=FMT_TEXT),
            card('Not on the Timeline', len(undated), fmt=FMT_INT,
                 color='warning' if undated else None),
            card('Status Says Left, No Date', len(contested), fmt=FMT_INT,
                 color='warning' if contested else None),
        ]

    @staticmethod
    def _trend(rows):
        return breakdown_section(
            header='Headcount Trend',
            rows=rows,
            columns=[
                column('month', 'Month', FMT_TEXT, width=1.4),
                column('closing', 'Closing Headcount', FMT_INT),
            ],
            chart=chart('line', 'month', 'closing', title='Closing headcount by month'),
            empty_text='The period covers no whole month.',
        )

    @staticmethod
    def _people(header, entries, key):
        rows = []
        for entry in entries:
            employee = entry['employee']
            rows.append({
                'date': entry[key],
                'employee_code': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'designation': getattr(employee.employee_designation, 'title', '') or '—',
                'location': getattr(employee.employee_working_location, 'name', '') or '—',
                'status': employee.employee_status,
            })
        from hr_reports import FMT_DATE
        return breakdown_section(
            header=header,
            rows=rows,
            columns=[
                column('date', 'Date', FMT_DATE, width=0.9),
                column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
                column('employee_name', 'Employee', FMT_TEXT, width=1.8),
                column('department', 'Department', FMT_TEXT, width=1.3),
                column('designation', 'Designation', FMT_TEXT, width=1.3),
                column('status', 'Status', FMT_TEXT, width=0.9),
            ],
            empty_text=f'No {header.lower()} in this period.',
        )

    @staticmethod
    def _note(undated, contested):
        parts = [
            'Headcount is derived from the dates on the employee record, because '
            'this schema keeps no headcount table and no employment history that '
            'covers everybody. Someone is counted as employed on a date when their '
            'joining date is on or before it and their leaving date — the earliest '
            'of termination, resignation, retirement and inactive — is after it or '
            'absent.\n\n'
            'Closing headcount is computed from that rule directly, not as opening '
            'plus joiners less leavers, so the two can be compared rather than one '
            'being defined as the other.\n\n'
            'Turnover is leavers over the mean of opening and closing headcount for '
            'the period.'
        ]
        if undated:
            parts.append(
                f'{len(undated)} employee(s) have no joining date and cannot be placed '
                'on the timeline at all. They are excluded from every month above '
                'rather than guessed at from their hiring date, which is when the '
                'offer was made and not when they started.'
            )
        if contested:
            parts.append(
                f'{len(contested)} employee(s) carry a status of Resigned, Terminated, '
                'Retired or Inactive but no date saying when. The arithmetic can only '
                'see dates, so they are still counted as present. That is a data gap '
                'to fix, not a figure to reconcile.'
            )
        return '\n\n'.join(parts)
