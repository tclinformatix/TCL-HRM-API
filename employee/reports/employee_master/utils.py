"""
Employee Master — the roster.

One row per employee with the facts every other HR document keys off: id, name,
company, location, department, designation, employment status, the dates, and
tenure.

``Tenure`` is measured from ``employee_joining_date`` — the date the employee
actually started — not from ``employee_hiring_date``, which is when the offer
was made. Both are nullable and both occur; where joining date is absent the
tenure cell is blank rather than filled from the other, because an offer date
standing in for a start date silently lengthens somebody's service.

For a leaver, tenure ends at their leaving date rather than today. The leaving
date is the earliest non-null of termination, resignation, retirement and
inactive dates, because the model records each separately and a person who was
terminated after resigning carries both.

By default the roster covers people who currently work here. The Employment
Status filter opens it to leavers, and the parameter block always says which of
the two the document in front of you is.
"""

import datetime as dt

from hr_reports import (
    FMT_DATE, FMT_INT, FMT_NUMBER, FMT_TEXT, BaseWorkforceReport, breakdown_section,
    card, cards_section, chart, column, countif, info_section, note_section,
    table_section,
)

#: The date fields that can end someone's service, in no particular order --
#: the earliest non-null one wins, because a record may carry several.
EXIT_DATE_FIELDS = (
    'employee_termination_date',
    'employee_resigned_date',
    'employee_retired_date',
    'employee_inactive_date',
)


def exit_date_of(employee):
    dates = [getattr(employee, field) for field in EXIT_DATE_FIELDS]
    dates = [value for value in dates if value]
    return min(dates) if dates else None


class EmployeeMasterReport(BaseWorkforceReport):
    REPORT_NAME = 'Employee Master'
    SHEET_TITLE = 'Employee Master'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        # A status filter is a deliberate request to see leavers, so it turns off
        # the currently-employed default rather than intersecting with it.
        wants_status = self.ctx._str(params, 'employee_status') is not None
        employees = list(self.ctx.employees(params, active_only=not wants_status))
        as_of = self.ctx.as_of(params)

        rows = [self._row(employee, as_of) for employee in employees]
        rows.sort(key=lambda row: row['employee_code'])

        sections = [
            cards_section(self._cards(rows)),
            info_section(self.ctx.info(params, period=False, as_of=as_of, extra={
                'Population': ('Employment status as filtered' if wants_status
                               else 'Currently employed only'),
            })),
            self._by('Department', 'department', rows),
            self._by('Designation', 'designation', rows),
            self._by('Location', 'location', rows),
            self._by('Employment Status', 'status', rows, kind='donut'),
            table_section(
                header='Employees',
                columns=self._columns(),
                rows=rows,
                empty_text='No employee matches these filters.',
            ),
            note_section(
                'Tenure runs from the joining date, not the hiring date: the first is '
                'when the employee started, the second is when the offer was made. '
                'Where no joining date is recorded the cell is blank rather than '
                'filled from the other date.\n\n'
                'For anyone who has left, tenure ends at their leaving date — the '
                'earliest of the termination, resignation, retirement and inactive '
                'dates the record carries — rather than running to today.\n\n'
                'The roster shows currently employed people unless an Employment '
                'Status is chosen, which opens it to leavers of that status.',
                header='How to read this',
            ),
        ]
        return {
            'company': company,
            'sub_title': f'As at {self.ctx.info(params, period=False, as_of=as_of)["As At"]}',
            'sections': sections,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows):
        undated = sum(1 for row in rows if row['joining_date'] is None)
        tenures = [row['tenure_years'] for row in rows if row['tenure_years'] is not None]
        return [
            card('Employees', len(rows), fmt=FMT_INT, color='primary',
                 excel_formula='=COUNTA({employee_code})'),
            card('Departments', len({row['department'] for row in rows}), fmt=FMT_INT),
            card('Locations', len({row['location'] for row in rows}), fmt=FMT_INT),
            card('Designations', len({row['designation'] for row in rows}), fmt=FMT_INT),
            card('Average Tenure (years)',
                 round(sum(tenures) / len(tenures), 1) if tenures else 0,
                 fmt=FMT_NUMBER, color='info'),
            card('No Joining Date', undated, fmt=FMT_INT,
                 color='warning' if undated else None),
        ]

    @staticmethod
    def _columns():
        return [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
            column('employee_name', 'Employee', FMT_TEXT, width=1.9),
            column('company', 'Company', FMT_TEXT, width=1.2),
            column('department', 'Department', FMT_TEXT, width=1.4),
            column('designation', 'Designation', FMT_TEXT, width=1.4),
            column('location', 'Working Location', FMT_TEXT, width=1.3),
            column('status', 'Status', FMT_TEXT, width=0.9),
            column('hiring_date', 'Hired', FMT_DATE, width=0.9),
            column('joining_date', 'Joined', FMT_DATE, width=0.9),
            column('exit_date', 'Left', FMT_DATE, width=0.9),
            column('tenure_years', 'Tenure (yrs)', FMT_NUMBER, width=0.8),
        ]

    @staticmethod
    def _row(employee, as_of):
        exit_date = exit_date_of(employee)
        joining = employee.employee_joining_date
        end = exit_date or as_of
        tenure = None
        if joining and end >= joining:
            tenure = round((end - joining).days / 365.25, 1)
        return {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'company': getattr(employee.employee_company, 'name', '') or '—',
            'department': getattr(employee.employee_department, 'name', '') or 'Not assigned',
            'designation': getattr(employee.employee_designation, 'title', '') or 'Not assigned',
            'location': getattr(employee.employee_working_location, 'name', '') or 'Not assigned',
            'status': employee.employee_status,
            'hiring_date': employee.employee_hiring_date,
            'joining_date': joining,
            'exit_date': exit_date,
            'tenure_years': tenure,
        }

    @staticmethod
    def _by(label, key, rows, kind='bar'):
        groups = {}
        for row in rows:
            groups[row[key]] = groups.get(row[key], 0) + 1
        ordered = sorted(groups.items(), key=lambda pair: -pair[1])[:15]
        return breakdown_section(
            header=f'By {label}',
            rows=[{'name': name, 'employees': count} for name, count in ordered],
            columns=[
                column('name', label, FMT_TEXT, width=2.0),
                column('employees', 'Employees', FMT_INT, excel_agg=countif('name', key)),
            ],
            chart=chart(kind, 'name', 'employees', title=f'Employees by {label.lower()}'),
            share_column='employees',
            empty_text='No employee matches these filters.',
        )
