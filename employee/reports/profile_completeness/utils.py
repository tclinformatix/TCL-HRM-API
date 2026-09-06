"""
Profile Completeness — which employee records are missing their sub-records.

**There is no ``is_complete`` field.** Nothing in this schema records whether a
profile is finished, so completeness is derived from the presence of the five
one-to-one sub-records an employee profile is built from:

    Personal · Contact · Emergency Contact · Educational · Nationality

Those five and no others. The list is not a judgement about which information
matters — it is the set of sub-models the employee module actually creates
alongside a profile, and adding anything else to it would invent a policy the
system does not have.

**Bank information is deliberately not a completeness item.**
``EmployeeBankInformation`` is optional at model level: an employee paid in cash
has none and their profile is not defective. But payroll cannot produce a bank
advice without it, so it is reported in its own column, labelled as a payroll
prerequisite rather than a profile defect. Counting it as a defect would put
every cash-paid employee permanently on an exception list nobody can clear.

Emergency contact is a plain foreign key rather than a one-to-one, so an
employee may have several; presence means at least one.
"""

from employee.models import (
    EmployeeBankInformation, EmployeeContactInformation,
    EmployeeEducationalInformation, EmployeeEmergencyContactInformation,
    EmployeeNationalityInformation, EmployeePersonalInformation,
)
from hr_reports import (
    FMT_INT, FMT_PERCENT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card,
    cards_section, chart, column, info_section, note_section, table_section,
)

#: `(column key, label, model)` for the five required sub-records.
REQUIRED = (
    ('personal', 'Personal', EmployeePersonalInformation),
    ('contact', 'Contact', EmployeeContactInformation),
    ('emergency', 'Emergency Contact', EmployeeEmergencyContactInformation),
    ('education', 'Educational', EmployeeEducationalInformation),
    ('nationality', 'Nationality', EmployeeNationalityInformation),
)

YES, NO = 'Yes', 'Missing'


class ProfileCompletenessReport(BaseWorkforceReport):
    REPORT_NAME = 'Profile Completeness'
    SHEET_TITLE = 'Profile Completeness'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        keys = [employee.pk for employee in employees]

        # One query per sub-model, returning ids only. Touching the reverse
        # accessor per employee instead would be six queries per person.
        #
        # The relation on every one of these models is *named* ``employee_id``,
        # so ``employee_id__in`` is a lookup across the relation and
        # ``values_list('employee_id')`` yields the related primary key -- which
        # is itself the employee's id string, since that is this model's pk.
        present = {
            key: set(model.objects.filter(employee_id__in=keys)
                     .values_list('employee_id', flat=True))
            for key, _, model in REQUIRED
        }
        banked = set(EmployeeBankInformation.objects.filter(employee_id__in=keys)
                     .values_list('employee_id', flat=True))

        rows = [self._row(employee, present, banked) for employee in employees]
        rows.sort(key=lambda row: (row['completeness'], row['employee_code']))

        complete = [row for row in rows if row['missing_count'] == 0]

        sections = [
            cards_section(self._cards(rows, complete, banked, employees)),
            info_section(self.ctx.info(params, period=False)),
            self._by_item(rows, len(employees)),
            self._by_department(rows),
            table_section(
                header='Profiles',
                columns=self._columns(),
                rows=rows,
                empty_text='No employee matches these filters.',
            ),
            note_section(
                'Completeness is the share of the five required sub-records an '
                'employee has: personal, contact, emergency contact, educational and '
                'nationality. There is no completeness field on the employee record — '
                'this is derived from whether those records exist.\n\n'
                'Bank information is shown but is not counted. It is optional at model '
                'level, so an employee paid in cash is not incomplete for lacking it — '
                'but payroll cannot raise a bank advice without one, which is why it '
                'is on the report at all.\n\n'
                'An employee may hold several emergency contacts; the column says '
                'whether they hold at least one.',
                header='How this is derived',
            ),
        ]
        return {
            'company': company,
            'sub_title': f'{len(complete)} of {len(rows)} profiles complete',
            'sections': sections,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows, complete, banked, employees):
        total = len(rows)
        return [
            card('Employees', total, fmt=FMT_INT, color='primary'),
            card('Complete Profiles', len(complete), fmt=FMT_INT, color='success'),
            card('Incomplete', total - len(complete), fmt=FMT_INT,
                 color='danger' if total - len(complete) else None),
            card('Average Completeness',
                 f'{sum(row["completeness"] for row in rows) / total:.1f}%'
                 if total else 'N/A', fmt=FMT_TEXT),
            card('Missing Sub-Records', sum(row['missing_count'] for row in rows),
                 fmt=FMT_INT, color='warning'),
            card('No Bank Details', sum(1 for employee in employees
                                        if employee.pk not in banked),
                 fmt=FMT_INT, color='info'),
        ]

    @staticmethod
    def _columns():
        columns = [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
            column('employee_name', 'Employee', FMT_TEXT, width=1.9),
            column('department', 'Department', FMT_TEXT, width=1.4),
            column('designation', 'Designation', FMT_TEXT, width=1.4),
        ]
        columns += [column(key, label, FMT_TEXT, align='center', width=0.9)
                    for key, label, _ in REQUIRED]
        columns += [
            column('missing_count', 'Missing', FMT_INT, width=0.7),
            column('completeness', 'Complete %', FMT_PERCENT, width=0.9),
            column('bank', 'Bank Details', FMT_TEXT, align='center', width=1.0),
        ]
        return columns

    @staticmethod
    def _row(employee, present, banked):
        held = {key: employee.pk in present[key] for key, _, _ in REQUIRED}
        missing = sum(1 for value in held.values() if not value)
        row = {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'designation': getattr(employee.employee_designation, 'title', '') or '—',
            'missing_count': missing,
            'completeness': (len(REQUIRED) - missing) / len(REQUIRED) * 100,
            # Not counted toward completeness -- see the module docstring.
            'bank': YES if employee.pk in banked else 'Not on file',
        }
        row.update({key: (YES if held[key] else NO) for key, _, _ in REQUIRED})
        return row

    @staticmethod
    def _by_item(rows, total):
        data = []
        for key, label, _ in REQUIRED:
            missing = sum(1 for row in rows if row[key] == NO)
            data.append({
                'item': label,
                'held': total - missing,
                'missing': missing,
                'coverage': (total - missing) / total * 100 if total else None,
            })
        data.sort(key=lambda entry: -entry['missing'])
        return breakdown_section(
            header='By Sub-Record',
            rows=data,
            columns=[
                column('item', 'Sub-Record', FMT_TEXT, width=1.6),
                column('held', 'On File', FMT_INT),
                column('missing', 'Missing', FMT_INT),
                column('coverage', 'Coverage', FMT_PERCENT),
            ],
            chart=chart('bar', 'item', 'missing', title='Missing sub-records by kind'),
            empty_text='No employee matches these filters.',
        )

    @staticmethod
    def _by_department(rows):
        groups = {}
        for row in rows:
            entry = groups.setdefault(row['department'], {
                'department': row['department'], 'employees': 0,
                'incomplete': 0, 'missing': 0,
            })
            entry['employees'] += 1
            entry['missing'] += row['missing_count']
            if row['missing_count']:
                entry['incomplete'] += 1
        ordered = sorted(groups.values(), key=lambda entry: -entry['missing'])[:15]
        for entry in ordered:
            entry['coverage'] = (
                (entry['employees'] - entry['incomplete']) / entry['employees'] * 100
                if entry['employees'] else None
            )
        return breakdown_section(
            header='By Department',
            rows=ordered,
            columns=[
                column('department', 'Department', FMT_TEXT, width=1.8),
                column('employees', 'Employees', FMT_INT),
                column('incomplete', 'Incomplete', FMT_INT),
                column('missing', 'Missing Records', FMT_INT),
                column('coverage', 'Complete %', FMT_PERCENT),
            ],
            chart=chart('bar', 'department', 'incomplete',
                        title='Incomplete profiles by department'),
            empty_text='No employee matches these filters.',
        )
