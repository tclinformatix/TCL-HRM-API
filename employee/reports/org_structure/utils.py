"""
Org Structure — the reporting lines, and whether they hold together.

Built on :class:`HierarchyGraphBuilder`, the same engine behind the org chart on
the HR Analytics tab and the employee-hierarchy page. It loads every reporting
edge in scope in one query and traverses in memory, is cycle-safe, and handles
multi-manager correctly. The report does not walk the hierarchy itself: the
recursive ``get_nested_subordinates`` the old employee dashboard used was an
unbounded, cycle-unsafe N+1 that issued thousands of queries on a 500-person
org, and reproducing it here to render a table would reintroduce exactly that.

**Coverage is the first thing on the report, not a footnote.** A reporting line
exists only where somebody created an ``EmployeeReportingHierarchy`` row, and on
this deployment most employees have none. An org report that silently drew the
few dozen people who do have one would look like the organisation chart and be
nothing of the kind — so the number of employees in scope with no reporting line
at all is a card, a section, and a sentence.

Integrity comes from the builder's own ``find_cycles()``. That helper is global
by design (a cycle does not respect a company boundary), so its results are
filtered here to the employees this caller may see — otherwise the report would
name people outside the caller's grant.
"""

from collections import defaultdict

from employee.models import EmployeeReportingHierarchy
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import (
    HierarchyGraphBuilder,
)
from hr_reports import (
    FMT_INT, FMT_PERCENT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card,
    cards_section, chart, column, info_section, note_section, table_section,
)


class OrgStructureReport(BaseWorkforceReport):
    REPORT_NAME = 'Org Structure'
    SHEET_TITLE = 'Org Structure'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        by_id = {employee.pk: employee for employee in employees}

        edges = list(
            EmployeeReportingHierarchy.objects
            .filter(employee__in=employees, is_active=True)
            .select_related('employee', 'manager',
                            'employee__employee_department',
                            'employee__employee_designation',
                            'manager__employee_designation')
            .order_by('employee_id', 'hierarchy_level')
        )

        reports_to, manages = defaultdict(list), defaultdict(list)
        for edge in edges:
            if edge.manager_id:
                reports_to[edge.employee_id].append(edge.manager_id)
                manages[edge.manager_id].append(edge.employee_id)

        rows = [self._row(edge, manages) for edge in edges]
        rows.sort(key=lambda row: (row['manager_name'] or '~', row['employee_code']))

        covered = set(reports_to) | set(manages)
        uncovered = [employee for employee in employees if employee.pk not in covered]
        vacant = [edge for edge in edges if edge.manager_id is None]
        cycles = self._cycles(by_id)

        sections = [
            cards_section(self._cards(employees, covered, edges, manages,
                                      uncovered, vacant, cycles)),
            info_section(self.ctx.info(params, period=False)),
            self._span(manages, by_id),
            table_section(
                header='Reporting Lines',
                columns=self._columns(),
                rows=rows,
                empty_text='No reporting line has been recorded for anybody in scope.',
            ),
            self._integrity(uncovered, vacant, cycles, by_id),
            note_section(self._note(employees, covered, cycles), header='How to read this'),
        ]
        return {
            'company': company,
            'sub_title': (f'{len(covered)} of {len(employees)} employees have a '
                          'reporting line'),
            'sections': sections,
        }

    # ── pieces ──────────────────────────────────────────────────────────────
    @staticmethod
    def _cards(employees, covered, edges, manages, uncovered, vacant, cycles):
        coverage = len(covered) / len(employees) * 100 if employees else None
        spans = [len(reports) for reports in manages.values()]
        return [
            card('Employees in Scope', len(employees), fmt=FMT_INT, color='primary'),
            card('With a Reporting Line', len(covered), fmt=FMT_INT, color='success'),
            card('Coverage', 'N/A' if coverage is None else f'{coverage:.1f}%',
                 fmt=FMT_TEXT, color='info'),
            card('Managers', len(manages), fmt=FMT_INT),
            card('Widest Span', max(spans) if spans else 0, fmt=FMT_INT),
            card('No Reporting Line', len(uncovered), fmt=FMT_INT,
                 color='warning' if uncovered else None),
            card('Vacant Manager', len(vacant), fmt=FMT_INT,
                 color='warning' if vacant else None),
            card('Reporting Cycles', len(cycles), fmt=FMT_INT,
                 color='danger' if cycles else 'success'),
        ]

    @staticmethod
    def _columns():
        return [
            column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
            column('employee_name', 'Employee', FMT_TEXT, width=1.8),
            column('department', 'Department', FMT_TEXT, width=1.3),
            column('designation', 'Designation', FMT_TEXT, width=1.3),
            column('manager_code', 'Manager ID', FMT_TEXT, width=0.9),
            column('manager_name', 'Reports To', FMT_TEXT, width=1.8),
            column('manager_designation', 'Manager Designation', FMT_TEXT, width=1.3),
            column('level', 'Level', FMT_INT, width=0.5),
            column('primary', 'Primary', FMT_TEXT, align='center', width=0.6),
            column('direct_reports', 'Their Reports', FMT_INT, width=0.8),
        ]

    @staticmethod
    def _row(edge, manages):
        employee, manager = edge.employee, edge.manager
        return {
            'employee_code': employee.employee_id,
            'employee_name': employee.employee_full_name(),
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'designation': getattr(employee.employee_designation, 'title', '') or '—',
            'manager_code': manager.employee_id if manager else '',
            'manager_name': (manager.employee_full_name() if manager
                             else 'Vacant — no manager recorded'),
            'manager_designation': (getattr(manager.employee_designation, 'title', '')
                                    if manager else '') or '—',
            'level': edge.hierarchy_level,
            'primary': 'Yes' if edge.is_primary else 'No',
            'direct_reports': len(manages.get(employee.pk, ())),
        }

    @staticmethod
    def _span(manages, by_id):
        rows = []
        for manager_id, reports in manages.items():
            manager = by_id.get(manager_id)
            rows.append({
                'manager_code': manager_id,
                'manager_name': (manager.employee_full_name() if manager
                                 else f'{manager_id} (outside this scope)'),
                'department': (getattr(getattr(manager, 'employee_department', None),
                                       'name', '') or '—') if manager else '—',
                'direct_reports': len(reports),
            })
        rows.sort(key=lambda row: -row['direct_reports'])
        return breakdown_section(
            header='Span of Control',
            rows=rows[:25],
            columns=[
                column('manager_code', 'Manager ID', FMT_TEXT, width=0.9),
                column('manager_name', 'Manager', FMT_TEXT, width=1.9),
                column('department', 'Department', FMT_TEXT, width=1.4),
                column('direct_reports', 'Direct Reports', FMT_INT),
            ],
            chart=chart('bar', 'manager_name', 'direct_reports',
                        title='Direct reports per manager'),
            empty_text='Nobody in scope has a direct report recorded.',
        )

    def _cycles(self, by_id):
        """
        Stored reporting cycles, narrowed to employees this caller may see.

        ``find_cycles`` is global on purpose — a loop can run through a company
        the caller does not hold — so a cycle is reported only when every person
        in it is inside the caller's scope. A partly-visible cycle would name
        somebody they may not see.
        """
        cycles = []
        for cycle in HierarchyGraphBuilder.find_cycles():
            if all(member in by_id for member in cycle):
                cycles.append(cycle)
        return cycles

    def _integrity(self, uncovered, vacant, cycles, by_id):
        rows = []
        for employee in uncovered:
            rows.append({
                'issue': 'No reporting line',
                'employee_code': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'detail': 'This employee neither reports to anyone nor has anyone '
                          'reporting to them.',
            })
        for edge in vacant:
            employee = edge.employee
            rows.append({
                'issue': 'Vacant manager',
                'employee_code': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'department': getattr(employee.employee_department, 'name', '') or '—',
                'detail': 'A reporting line exists with nobody on the other end of it.',
            })
        for cycle in cycles:
            names = ' → '.join(
                by_id[member].employee_full_name() if member in by_id else str(member)
                for member in cycle
            )
            first = by_id.get(cycle[0])
            rows.append({
                'issue': 'Reporting cycle',
                'employee_code': cycle[0],
                'employee_name': first.employee_full_name() if first else str(cycle[0]),
                'department': (getattr(getattr(first, 'employee_department', None),
                                       'name', '') or '—') if first else '—',
                'detail': names,
            })
        rows.sort(key=lambda row: (row['issue'], row['employee_code']))
        return breakdown_section(
            header='Structural Issues',
            rows=rows[:200],
            columns=[
                column('issue', 'Issue', FMT_TEXT, width=1.1),
                column('employee_code', 'Employee ID', FMT_TEXT, width=0.9),
                column('employee_name', 'Employee', FMT_TEXT, width=1.7),
                column('department', 'Department', FMT_TEXT, width=1.3),
                column('detail', 'Detail', FMT_TEXT, width=2.8),
            ],
            empty_text='Every employee in scope sits on a complete reporting line.',
        )

    @staticmethod
    def _note(employees, covered, cycles):
        missing = len(employees) - len(covered)
        parts = [
            'A reporting line exists only where somebody recorded one. This report '
            'covers the employees in scope and says how many of them have a line at '
            f'all: {len(covered)} of {len(employees)}.'
        ]
        if missing:
            parts.append(
                f'The remaining {missing} employee(s) appear in the Structural Issues '
                'table and nowhere else. Any chart drawn from this data describes '
                'those with a line recorded, not the organisation — which is why the '
                'coverage figure is on the cards rather than in a footnote.'
            )
        parts.append(
            'An employee may report to more than one manager; each line is its own '
            'row, and "Primary" marks the one the org chart follows.'
        )
        if cycles:
            parts.append(
                f'{len(cycles)} reporting cycle(s) are stored: a chain of managers '
                'that leads back to where it started. These are data faults — they '
                'break any traversal that assumes a tree — and are listed in full.'
            )
        else:
            parts.append(
                'No reporting cycle was found among the employees in scope. A cycle '
                'that runs through a company you cannot see is not reported here, '
                'because naming it would name people outside your access.'
            )
        return '\n\n'.join(parts)
