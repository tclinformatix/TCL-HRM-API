"""
Employee reporting hierarchy endpoints.

A thin adapter over `employee/utils/utils_employee_hierarchy`, in the shape used by
`attendance/viewset/overtime_type_viewset.py`: a utils property per concern, one
`try/except flatten_error` per action, no business logic.

Permissions
-----------
Every action is gated on the real `employee-hierarchy` feature. Four of the reads
here were previously gated on `['restricted']`, which `manage_permissions/registry.py`
defines as a sentinel meaning "superuser only" -- so they could never be granted to
anyone, and the UI could not call them at all.

Company scoping is enforced inside the utils via `PrivateUserData.can_action`,
because the permission decorator answers "may this user do this kind of thing",
not "may they do it to this company's data".
"""

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from employee.models import EmployeeReportingHierarchy
from employee.utils.utils_employee_hierarchy.utils_employee_hierarchy import EmployeeHierarchyUtils
from employee.utils.utils_employee_hierarchy.utils_hierarchy_analytics import HierarchyAnalyticsUtils
from employee.utils.utils_employee_hierarchy.utils_hierarchy_bulk import HierarchyBulkUtils
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import HierarchyGraphBuilder
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

FEATURE = 'employee-hierarchy'


class EmployeeHierarchyViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @property
    def hierarchy_utils(self):
        return EmployeeHierarchyUtils(self.request)

    @property
    def analytics_utils(self):
        return HierarchyAnalyticsUtils(self.request)

    @property
    def bulk_utils(self):
        return HierarchyBulkUtils(self.request)

    # ------------------------------------------------------------------
    # metadata

    @require_permission([FEATURE], ['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.hierarchy_utils.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ------------------------------------------------------------------
    # reads

    @require_permission([FEATURE], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all')
    def fetch_all(self, request):
        try:
            return Response(self.hierarchy_utils.fetch_hierarchies(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['view'])
    @action(detail=True, methods=['GET'], url_path='fetch')
    def fetch_hierarchy(self, request, pk=None):
        try:
            return Response(self.hierarchy_utils.fetch_hierarchy(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-by-employee')
    def fetch_by_employee(self, request):
        try:
            return Response(self.hierarchy_utils.fetch_by_employee(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-subordinates')
    def fetch_subordinates(self, request):
        try:
            return Response(self.hierarchy_utils.fetch_subordinates(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['view'])
    @action(detail=False, methods=['GET'], url_path='employees-by-level')
    def employees_by_level(self, request):
        try:
            return Response(self.hierarchy_utils.employees_by_level(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ------------------------------------------------------------------
    # graph

    @require_permission([FEATURE], ['view'])
    @action(detail=False, methods=['GET'], url_path='graph')
    def graph(self, request):
        """
        The org graph, as a flat node/edge payload.

        One endpoint serves all three views the UI offers -- whole company,
        one department, one employee's ego graph -- because they differ only in
        which subset of the same graph they select:

            ?company_id=1                        whole company
            ?company_id=1&department_id=4        one department
            ?company_id=1&employee_id=EMP001     that employee's managers + reports
                &direction=both|up|down&depth=2
        """
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST,
                )
            PrivateUserData.can_action(request, company_id)

            department_id = request.query_params.get('department_id') or None
            location_id = request.query_params.get('location_id') or None
            employee_id = request.query_params.get('employee_id') or None
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'

            builder = HierarchyGraphBuilder(request)

            if employee_id:
                direction = request.query_params.get('direction', 'both')
                if direction not in ('up', 'down', 'both'):
                    return Response(
                        {"error": "direction must be one of: up, down, both"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                depth = request.query_params.get('depth')
                try:
                    depth = int(depth) if depth not in (None, '') else None
                except (TypeError, ValueError):
                    return Response(
                        {"error": "depth must be a whole number"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if depth is not None and depth < 1:
                    return Response(
                        {"error": "depth must be at least 1"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

                data = builder.build_employee_graph(
                    company_id, employee_id, direction=direction, depth=depth,
                    department_id=department_id, location_id=location_id,
                    include_inactive=include_inactive,
                )
                record_id = f'graph_employee_{employee_id}'
            else:
                data = builder.build_scope_graph(
                    company_id, department_id=department_id, location_id=location_id,
                    include_inactive=include_inactive,
                )
                record_id = (
                    f'graph_company_{company_id}'
                    + (f'_department_{department_id}' if department_id else '')
                    + (f'_location_{location_id}' if location_id else '')
                )

            self.hierarchy_utils.log_action(
                request=request, action='READ',
                model_name='EmployeeReportingHierarchy', record_id=record_id,
            )
            return Response(data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ------------------------------------------------------------------
    # analytics

    @require_permission([FEATURE], ['analysis'])
    @action(detail=False, methods=['GET'], url_path='analytics')
    def analytics(self, request):
        try:
            return Response(self.analytics_utils.analytics(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['analysis'])
    @action(detail=False, methods=['GET'], url_path='integrity')
    def integrity(self, request):
        try:
            return Response(self.analytics_utils.integrity(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ------------------------------------------------------------------
    # writes

    @require_permission([FEATURE], ['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_hierarchy(self, request):
        try:
            return Response(self.hierarchy_utils.create_hierarchy(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['update'])
    @action(detail=True, methods=['PATCH', 'PUT'], url_path='update')
    def update_hierarchy(self, request, pk=None):
        try:
            return Response(self.hierarchy_utils.update_hierarchy(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_hierarchy(self, request, pk=None):
        try:
            return Response(self.hierarchy_utils.delete_hierarchy(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['update'])
    @action(detail=True, methods=['POST'], url_path='deactivate')
    def deactivate_hierarchy(self, request, pk=None):
        try:
            # The record now lives in the path. The `request.data` fallback keeps
            # the legacy `deactivate/` route -- which passed it in the body --
            # working for the release in which both are routed.
            record_id = pk or request.data.get('pk')
            if not record_id:
                return Response(
                    {"error": "A reporting line id is required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                self.hierarchy_utils.deactivate_hierarchy(record_id),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['update'])
    @action(detail=False, methods=['POST'], url_path='bulk-assign')
    def bulk_assign(self, request):
        try:
            return Response(self.bulk_utils.bulk_assign(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([FEATURE], ['update'])
    @action(detail=False, methods=['POST'], url_path='reassign-manager')
    def reassign_manager(self, request):
        try:
            return Response(self.bulk_utils.reassign_manager(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ------------------------------------------------------------------
    # audit

    @require_permission([FEATURE], ['audit-view'])
    @action(detail=True, methods=['GET'], url_path='history')
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeReportingHierarchy', company='employee__employee_company', location='employee__employee_working_location',
                model_name='EmployeeReportingHierarchy',
                record_id=pk,
                label='Reporting Line',
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([FEATURE], ['audit-view-model'])
    @action(detail=False, methods=['GET'], url_path='model-history')
    def get_model_history(self, request):
        try:
            history = get_model_history(EmployeeReportingHierarchy, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Error fetching reporting hierarchy model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
