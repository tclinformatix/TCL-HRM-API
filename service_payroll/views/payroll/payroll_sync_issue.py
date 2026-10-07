from collections import OrderedDict

from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from ...models import PayrollRecord, PayrollRun
from ...payroll_sync import TRACKED_RUN_STATUSES, open_issues, pending_issue_ids
from ...serializers import PayrollSyncIssueSerializer


class PayrollSyncIssueViewSet(viewsets.ViewSet):
    """Changes to payroll inputs made after a run was calculated, for the run and records
    pages. Only CALCULATED and FINALIZED runs report any; see ``service_payroll.payroll_sync``."""

    permission_classes = [IsAuthenticated]

    @require_permission(['payroll-run-management', 'payroll-record-management'], ['view'])
    @action(detail=False, methods=['GET'])
    def for_run(self, request):
        try:
            run = get_object_or_404(PayrollRun.objects.select_related('company'),
                                    pk=request.query_params.get('payroll_run_id'))
            PrivateUserData.can_action(request, run.company_id)

            issues = list(
                open_issues(payroll_run=run)
                .select_related('employee', 'payroll_run', 'changed_by')
                .order_by('employee__employee_id', '-last_detected_at')
            )
            # Waiting on something other than a recalculation (an emergency advance not yet
            # migrated and disbursed): shown, but recalculating will not clear it.
            pending = pending_issue_ids(issues)
            record_ids = dict(
                PayrollRecord.objects.filter(
                    payroll_run=run, employee_id__in={i.employee_id for i in issues},
                ).values_list('employee_id', 'pk')
            )

            by_source = OrderedDict()
            employees = OrderedDict()
            for issue, row in zip(issues, PayrollSyncIssueSerializer(issues, many=True).data):
                source = by_source.setdefault(issue.source, {
                    'source': issue.source, 'label': issue.source_label, 'count': 0,
                })
                source['count'] += 1
                employee = employees.setdefault(issue.employee_id, {
                    'employee_id': issue.employee.employee_id,
                    'employee_name': issue.employee.employee_full_name(),
                    'payroll_record_id': record_ids.get(issue.employee_id),
                    'recalculable': False,
                    'issues': [],
                })
                row['clears_on_recalculate'] = issue.pk not in pending
                employee['recalculable'] |= row['clears_on_recalculate']
                employee['issues'].append(row)

            return Response({
                'payroll_run_id': run.pk,
                'payroll_run_status': run.status,
                'tracked': run.status in TRACKED_RUN_STATUSES,
                'issue_count': len(issues),
                'employee_count': len(employees),
                'pending_count': len(pending),
                'by_source': list(by_source.values()),
                'employees': list(employees.values()),
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
