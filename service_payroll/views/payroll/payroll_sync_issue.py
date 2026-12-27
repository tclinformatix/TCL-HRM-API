from collections import OrderedDict

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from employee.models import EmployeeBasicInformation

from ...models import PayrollRecord, PayrollRun, PayrollSyncIssue
from ...payroll_sync import (
    TRACKED_RUN_STATUSES, dismiss_issue, open_issues, pending_issue_ids, visible_issues,
)
from ...serializers import PayrollSyncIssueSerializer
from ...utils.utils_payroll import record_browser

DISMISS_MODES = {
    'snooze': PayrollSyncIssue.DISMISS_SNOOZED,
    'dismiss': PayrollSyncIssue.DISMISS_PERMANENT,
}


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

            run_issues = open_issues(payroll_run=run).filter(
                record_browser.readable_run_employees(
                    request, run, [record_browser.RUN_FEATURE]))
            visible = visible_issues(run_issues)
            # Dismissed or snoozed by a user: still open, just not shown.
            dismissed_count = run_issues.count() - visible.count()
            issues = list(
                visible
                .select_related('employee', 'payroll_run', 'changed_by')
                .order_by('employee__employee_id', '-last_detected_at')
            )
            # Waiting on something other than a recalculation: shown, but recalculating
            # will not clear it.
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
                'dismissed_count': dismissed_count,
                'by_source': list(by_source.values()),
                'employees': list(employees.values()),
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['payroll-run-management', 'payroll-record-management'], ['update'])
    @action(detail=True, methods=['POST'])
    def dismiss(self, request, pk=None):
        """Hide one open issue: ``mode`` "snooze" (24 hours) or "dismiss" (until the object
        changes again). Either comes back on the next change to the object."""
        try:
            issue = get_object_or_404(open_issues().select_related('payroll_run', 'employee', 'changed_by'),
                                      pk=pk)
            PrivateUserData.can_action(request, issue.payroll_run.company_id)

            mode = DISMISS_MODES.get(str(request.data.get('mode', '')).lower())
            if mode is None:
                return Response({'error': 'mode must be "snooze" or "dismiss".'},
                                status=status.HTTP_400_BAD_REQUEST)

            actor = EmployeeBasicInformation.objects.filter(employee_id=request.user.username).first()
            dismiss_issue(issue, mode, actor)
            return Response(PayrollSyncIssueSerializer(issue).data, status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
