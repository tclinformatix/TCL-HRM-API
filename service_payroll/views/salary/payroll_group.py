from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.error_handler import flatten_error

from ...utils.utils_payroll_group.utils_payroll_group import PayrollGroupUtils

# The screens that filter by group: their users need the group list without being allowed
# to manage groups.
FILTER_FEATURES = ['payroll-group', 'payroll-run-management', 'payroll-disbursement']


def _error(e):
    # The "already in another group" refusal carries structured conflicts the screen reads.
    if isinstance(e, ValidationError) and isinstance(e.detail, dict) and \
            str(e.detail.get('code', '')) == 'members_in_other_groups':
        detail = e.detail
        return Response({
            'error': str(detail['detail']), 'code': 'members_in_other_groups',
            'conflicts': detail['conflicts'],
        }, status=status.HTTP_409_CONFLICT)
    return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)


class PayrollGroupViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]
    permission_name = 'payroll-group'

    @property
    def group_utils(self):
        return PayrollGroupUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.group_utils.utils())
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all')
    def fetch_all(self, request):
        try:
            return Response(self.group_utils.fetch_all())
        except Exception as e:
            return _error(e)

    @require_permission(FILTER_FEATURES, ['view'])
    @action(detail=False, methods=['GET'], url_path='options')
    def options(self, request):
        try:
            return Response(self.group_utils.options())
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['create', 'update'])
    @action(detail=False, methods=['GET'], url_path='employees')
    def employees(self, request):
        try:
            return Response(self.group_utils.employees())
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=['GET'], url_path='detail')
    def retrieve_group(self, request, pk=None):
        # Not ``detail``: DRF keeps ``self.detail`` for whether the route is a detail route.
        try:
            return Response(self.group_utils.detail(pk))
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_group(self, request):
        try:
            return Response(self.group_utils.create(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=['PATCH'], url_path='update')
    def update_group(self, request, pk=None):
        try:
            return Response(self.group_utils.update(pk))
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_group(self, request, pk=None):
        try:
            return Response(self.group_utils.delete(pk))
        except Exception as e:
            return _error(e)

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=['GET'], url_path='history')
    def get_history(self, request, pk=None):
        try:
            return Response(get_instance_history(
                model_name='PayrollGroup', record_id=pk, label='Payroll Group'))
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=['GET'], url_path='model-history')
    def get_model_history(self, request):
        try:
            from ...models import PayrollGroup
            return Response(get_model_history(PayrollGroup, request))
        except Exception as e:
            return _error(e)
