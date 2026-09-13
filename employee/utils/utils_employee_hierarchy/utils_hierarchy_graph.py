"""
Reporting-hierarchy graph construction and cycle detection.

Two things live here because they are the same problem seen from two directions:
walking the reporting graph to draw it, and walking it to find out whether a
proposed edge would close a loop.

Shape of the output
-------------------
A FLAT `{nodes: [...], edges: [...]}` payload, not a nested tree. Three reasons:

  * the client renders it with React Flow, which wants nodes and edges;
  * an employee with two managers appears once in a flat graph and twice (or is
    silently dropped) in a tree -- and multi-manager is the normal case here;
  * the nested builder this replaces recursed per node, issuing one query per
    employee. This issues a fixed number regardless of company size.

Everything is built from ONE edge query plus an in-memory traversal.
"""

from collections import defaultdict, deque

from django.db.models import Q

from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from system_manager.utils.query_params import csv_params

# A guard against pathological input rather than a product limit: without it a
# cycle that predates the 0038 constraints would spin the traversal forever.
MAX_TRAVERSAL_NODES = 20000

# Statuses that mean "still employed here", and so still belong on the org chart.
#
# 'On Leave' is included deliberately: someone on maternity or sick leave has not
# left the company, still has a manager, and still has reports who escalate to
# them. Dropping them would tear a hole in the middle of the chart for a person
# who is coming back. The excluded set is the ones who have actually gone --
# Resigned, Terminated, Retired -- plus Inactive.
#
# Note this is a WIDER set than payroll's `_get_line_managers`, which requires
# strictly 'Active' before routing an approval. That difference is intentional:
# being visible in the org chart and being able to approve a loan are not the
# same question.
EMPLOYED_STATUSES = ('Active', 'On Leave')


class HierarchyGraphBuilder:
    """
    Builds reporting graphs for a company, a department, or one employee.

    Constructed per request so the photo URLs can be absolutised against it.
    `request` may be None when only the cycle-detection helpers are needed.
    """

    def __init__(self, request=None):
        self.request = request

    # ------------------------------------------------------------------
    # edge loading

    @staticmethod
    def _base_queryset(company_id, department_id=None, location_id=None, include_inactive=False):
        """
        Every reporting edge in scope, with the employee and manager detail the
        nodes need already joined.

        `include_inactive` covers TWO independent kinds of inactive, because both
        put people in the chart who should not normally be there:

          * `EmployeeReportingHierarchy.is_active` -- a retired reporting LINE;
          * `EmployeeBasicInformation.employee_status` -- a PERSON who has
            resigned, retired or been terminated.

        The second is the one that matters day to day: an org chart is a picture
        of who works here now, and someone who left in March does not belong in it
        by default. They remain reachable with the toggle on (rendered muted), so
        the history is still inspectable.

        Scoping is on the denormalised `company` column with a fallback to the
        employee's company, so rows written before migration 0037 backfilled the
        column are still found.
        """
        queryset = EmployeeReportingHierarchy.objects.filter(
            Q(company_id=company_id) | Q(company__isnull=True, employee__employee_company_id=company_id)
        ).select_related(
            'employee', 'employee__employee_company', 'employee__employee_department',
            'employee__employee_designation', 'employee__employee_working_location',
            'employee__employee_appointment_location',
            'manager', 'manager__employee_company', 'manager__employee_department',
            'manager__employee_designation', 'manager__employee_working_location',
            'manager__employee_appointment_location',
        )

        if not include_inactive:
            queryset = queryset.filter(
                is_active=True,
                employee__employee_status__in=EMPLOYED_STATUSES,
            )
            # A row whose MANAGER has left is kept, with the manager dropped to
            # NULL by the node/edge builders. Excluding the row outright would
            # delete the surviving employee from the chart too, which is the
            # opposite of what anyone wants -- their reporting line being vacant
            # is exactly the thing that needs to be visible.

        # Both scope filters are multi-select in the UI, so they arrive as
        # `?location_id=20,19,1` and are matched with `__in`. A single id still
        # works -- `__in=['4']` is the same query as equality was.
        department_ids = csv_params(department_id)
        if department_ids:
            queryset = queryset.filter(employee__employee_department_id__in=department_ids)

        location_ids = csv_params(location_id)
        if location_ids:
            queryset = queryset.filter(
                Q(employee__employee_working_location_id__in=location_ids) |
                Q(employee__employee_appointment_location_id__in=location_ids)
            )

        return queryset

    @staticmethod
    def _manager_visible(row, include_inactive):
        """
        Should this row's manager appear as a node and an edge?

        False when the manager has left the company and inactive people are not
        being shown -- the employee stays, their line just has nobody on the other
        end of it.
        """
        if row.manager_id is None:
            return False
        if include_inactive:
            return True
        return row.manager.employee_status in EMPLOYED_STATUSES

    # ------------------------------------------------------------------
    # node / edge serialisation

    def _photo_url(self, employee):
        """
        Absolute photo URL, or None.

        The `if employee.employee_photo` guard is the whole point: the builder this
        replaces read `.url` unconditionally in two of its three paths, so a single
        employee without a photo returned a 500 for the entire tree.
        """
        if not employee or not employee.employee_photo:
            return None
        url = employee.employee_photo.url
        return self.request.build_absolute_uri(url) if self.request else url

    def _node(self, employee, depth=0, relation='report', is_focus=False):
        return {
            'id': employee.employee_id,
            'name': employee.employee_full_name(),
            'photo': self._photo_url(employee),
            'status': employee.employee_status,
            'designation': employee.employee_designation.title if employee.employee_designation else None,
            'department': employee.employee_department.name if employee.employee_department else None,
            'company': employee.employee_company.name if employee.employee_company else None,
            'working_location': (
                employee.employee_working_location.name if employee.employee_working_location else None
            ),
            'appointment_location': (
                employee.employee_appointment_location.name if employee.employee_appointment_location else None
            ),
            'depth': depth,
            'relation': relation,
            'is_focus': is_focus,
            'direct_reports': 0,
            'total_reports': 0,
        }

    @staticmethod
    def _edge(row):
        return {
            'id': f'{row.manager.employee_id}->{row.employee.employee_id}',
            'source': row.manager.employee_id,
            'target': row.employee.employee_id,
            'hierarchy_level': row.hierarchy_level,
            'is_primary': row.is_primary,
            'record_id': row.id,
        }

    # ------------------------------------------------------------------
    # adjacency

    @staticmethod
    def _adjacency(rows, visible):
        """
        `reports_to[employee] -> [managers]` and `manages[manager] -> [reports]`,
        built once and reused by every traversal below.

        `visible(row)` decides whether the row contributes an edge -- it filters
        out rows with no manager, and rows whose manager has left the company when
        those are being hidden. Applying it HERE rather than at each use is what
        keeps the report counts, the depths and the drawn edges agreeing with each
        other: a manager who is not on the chart must not be counted as managing
        anyone either.
        """
        reports_to = defaultdict(list)
        manages = defaultdict(list)
        for row in rows:
            if not visible(row):
                continue
            reports_to[row.employee_id].append(row.manager_id)
            manages[row.manager_id].append(row.employee_id)
        return reports_to, manages

    @staticmethod
    def _count_reports(manages, employee_id):
        """Direct and total (transitive) report counts, cycle-safe."""
        direct = len(manages.get(employee_id, ()))
        seen = set()
        queue = deque(manages.get(employee_id, ()))
        while queue and len(seen) < MAX_TRAVERSAL_NODES:
            current = queue.popleft()
            if current in seen:
                continue
            seen.add(current)
            queue.extend(manages.get(current, ()))
        return direct, len(seen)

    # ------------------------------------------------------------------
    # public builders

    def build_scope_graph(self, company_id, department_id=None, location_id=None,
                          include_inactive=False):
        """The whole company, or one department/location slice of it."""
        rows = list(self._base_queryset(
            company_id, department_id=department_id, location_id=location_id,
            include_inactive=include_inactive,
        ))

        def visible(row):
            return self._manager_visible(row, include_inactive)

        reports_to, manages = self._adjacency(rows, visible)

        nodes = {}
        edges = []
        for row in rows:
            if row.employee_id not in nodes:
                nodes[row.employee_id] = self._node(row.employee)
            if visible(row):
                if row.manager_id not in nodes:
                    # A manager outside the filtered slice is still drawn -- an org
                    # chart that cuts the edge at the department boundary and shows
                    # a dangling line is worse than one extra node.
                    nodes[row.manager_id] = self._node(row.manager, relation='manager')
                edges.append(self._edge(row))

        # `depth` is distance from a root, so the client can lay out consistently
        # even when the slice has several roots.
        roots = [
            employee_id for employee_id in nodes
            if not reports_to.get(employee_id) or
            all(manager not in nodes for manager in reports_to[employee_id])
        ]
        self._assign_depths(nodes, manages, roots)

        for employee_id, node in nodes.items():
            node['direct_reports'], node['total_reports'] = self._count_reports(manages, employee_id)

        return {
            'scope': {
                'type': 'department' if csv_params(department_id) else 'company',
                'company_id': str(company_id) if company_id else None,
                # Lists, not the raw string: these are multi-select filters, and
                # echoing "20,19,1" back under a key named `_id` would read as one
                # identifier rather than the three that were actually applied.
                'department_id': csv_params(department_id) or None,
                'location_id': csv_params(location_id) or None,
                'employee_id': None,
                'direction': 'down',
                'depth': None,
                'include_inactive': include_inactive,
            },
            'stats': self._stats(nodes, edges, roots),
            'nodes': list(nodes.values()),
            'edges': edges,
        }

    def build_employee_graph(self, company_id, employee_id, direction='both', depth=None,
                             department_id=None, location_id=None, include_inactive=False):
        """
        One employee's ego graph: who manages them, and who they manage.

        `direction` is 'up', 'down' or 'both'. `depth` bounds the walk in each
        direction; None means unbounded.
        """
        rows = list(self._base_queryset(
            company_id, department_id=department_id, location_id=location_id,
            include_inactive=include_inactive,
        ))

        def visible(row):
            return self._manager_visible(row, include_inactive)

        reports_to, manages = self._adjacency(rows, visible)

        employees_by_id = {}
        for row in rows:
            employees_by_id[row.employee_id] = row.employee
            if visible(row):
                employees_by_id[row.manager_id] = row.manager

        focus = employees_by_id.get(employee_id)
        if focus is None:
            # The employee may exist but hold no reporting line at all. Returning
            # them as a lone node is far more useful than an empty graph, because
            # "nobody manages this person" is exactly what the caller needs to see.
            focus = EmployeeBasicInformation.objects.filter(
                employee_id=employee_id, employee_company_id=company_id,
            ).select_related(
                'employee_company', 'employee_department', 'employee_designation',
                'employee_working_location', 'employee_appointment_location',
            ).first()
            if focus is None:
                return self._empty_employee_graph(company_id, employee_id, direction, depth)

        included = {employee_id: 0}
        if direction in ('up', 'both'):
            self._walk(employee_id, reports_to, depth, included, sign=-1)
        if direction in ('down', 'both'):
            self._walk(employee_id, manages, depth, included, sign=1)

        nodes = {}
        for member_id, relative_depth in included.items():
            employee = employees_by_id.get(member_id) or (focus if member_id == employee_id else None)
            if employee is None:
                continue
            relation = 'self' if member_id == employee_id else ('manager' if relative_depth < 0 else 'report')
            node = self._node(employee, depth=relative_depth, relation=relation,
                              is_focus=member_id == employee_id)
            node['direct_reports'], node['total_reports'] = self._count_reports(manages, member_id)
            nodes[member_id] = node

        edges = [
            self._edge(row) for row in rows
            if visible(row) and row.manager_id in nodes and row.employee_id in nodes
        ]

        return {
            'scope': {
                'type': 'employee',
                'company_id': str(company_id) if company_id else None,
                'department_id': csv_params(department_id) or None,
                'location_id': csv_params(location_id) or None,
                'employee_id': employee_id,
                'direction': direction,
                'depth': depth,
                'include_inactive': include_inactive,
            },
            'stats': self._stats(nodes, edges, [employee_id]),
            'nodes': list(nodes.values()),
            'edges': edges,
        }

    # ------------------------------------------------------------------
    # traversal helpers

    @staticmethod
    def _walk(start_id, adjacency, max_depth, included, sign):
        """
        Breadth-first walk recording signed depth: negative upward (managers),
        positive downward (reports). `included` is updated in place.
        """
        queue = deque([(start_id, 0)])
        visited = {start_id}
        while queue and len(included) < MAX_TRAVERSAL_NODES:
            current, distance = queue.popleft()
            if max_depth is not None and distance >= max_depth:
                continue
            for neighbour in adjacency.get(current, ()):
                if neighbour in visited:
                    continue
                visited.add(neighbour)
                # An employee reachable both up and down keeps the shallower depth.
                proposed = sign * (distance + 1)
                if neighbour not in included or abs(proposed) < abs(included[neighbour]):
                    included[neighbour] = proposed
                queue.append((neighbour, distance + 1))

    @staticmethod
    def _assign_depths(nodes, manages, roots):
        queue = deque((root, 0) for root in roots)
        seen = set(roots)
        for root in roots:
            if root in nodes:
                nodes[root]['depth'] = 0
        while queue:
            current, distance = queue.popleft()
            for report in manages.get(current, ()):
                if report in seen:
                    continue
                seen.add(report)
                if report in nodes:
                    nodes[report]['depth'] = distance + 1
                queue.append((report, distance + 1))

    @staticmethod
    def _stats(nodes, edges, roots):
        depths = [node['depth'] for node in nodes.values()]
        return {
            'node_count': len(nodes),
            'edge_count': len(edges),
            'max_depth': max(depths) if depths else 0,
            'min_depth': min(depths) if depths else 0,
            'roots': sorted(root for root in roots if root in nodes),
            'primary_edges': sum(1 for edge in edges if edge['is_primary']),
        }

    @staticmethod
    def _empty_employee_graph(company_id, employee_id, direction, depth):
        return {
            'scope': {
                'type': 'employee',
                'company_id': str(company_id) if company_id else None,
                'department_id': None,
                'location_id': None,
                'employee_id': employee_id,
                'direction': direction,
                'depth': depth,
                'include_inactive': False,
            },
            'stats': {
                'node_count': 0, 'edge_count': 0, 'max_depth': 0,
                'min_depth': 0, 'roots': [], 'primary_edges': 0,
            },
            'nodes': [],
            'edges': [],
        }

    # ------------------------------------------------------------------
    # cycle detection

    @staticmethod
    def would_create_cycle(employee, manager, exclude_record_id=None):
        """
        Would making `manager` a manager of `employee` close a loop?

        The single implementation. It previously existed three times -- in the
        serializer, in `HierarchyValidator`, and not at all on the bulk path, which
        is how the bulk endpoint could write cycles the single-record endpoint
        rejected.

        Accepts model instances or bare employee ids.
        """
        employee_id = getattr(employee, 'employee_id', employee)
        manager_id = getattr(manager, 'employee_id', manager)

        if employee_id is None or manager_id is None:
            return False
        if employee_id == manager_id:
            return True

        rows = EmployeeReportingHierarchy.objects.filter(
            is_active=True, manager__isnull=False,
        )
        if exclude_record_id is not None:
            rows = rows.exclude(id=exclude_record_id)

        reports_to = defaultdict(list)
        for child_id, parent_id in rows.values_list('employee_id', 'manager_id'):
            reports_to[child_id].append(parent_id)

        # Walk UP from the proposed manager. Reaching the employee means the
        # employee already sits above them, so the new edge would close a loop.
        queue = deque([manager_id])
        visited = set()
        while queue:
            current = queue.popleft()
            if current == employee_id:
                return True
            if current in visited or len(visited) > MAX_TRAVERSAL_NODES:
                continue
            visited.add(current)
            queue.extend(reports_to.get(current, ()))

        return False

    @staticmethod
    def find_cycles():
        """
        Every cycle currently stored, as lists of employee ids.

        Should be empty once migration 0038 is applied, but a report that can only
        say "there are no cycles because cycles are impossible" is not a report.
        """
        reports_to = defaultdict(list)
        for child_id, parent_id in EmployeeReportingHierarchy.objects.filter(
            is_active=True, manager__isnull=False,
        ).values_list('employee_id', 'manager_id'):
            reports_to[child_id].append(parent_id)

        cycles = []
        colour = {}  # 0 = in progress, 1 = done

        def visit(start):
            stack = [(start, iter(reports_to.get(start, ())))]
            path = [start]
            colour[start] = 0
            while stack:
                node, parents = stack[-1]
                advanced = False
                for parent in parents:
                    if colour.get(parent) == 0:
                        cycle = path[path.index(parent):] + [parent]
                        if cycle not in cycles:
                            cycles.append(cycle)
                    elif parent not in colour:
                        colour[parent] = 0
                        path.append(parent)
                        stack.append((parent, iter(reports_to.get(parent, ()))))
                        advanced = True
                        break
                if not advanced:
                    colour[node] = 1
                    stack.pop()
                    if path:
                        path.pop()

        for employee_id in list(reports_to):
            if employee_id not in colour:
                visit(employee_id)

        return cycles
