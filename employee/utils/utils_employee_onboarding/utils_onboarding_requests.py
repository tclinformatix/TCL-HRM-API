from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation, EmployeeOnboardingRequest
from employee.serializer.employee_onboarding.employee_onboarding_request_serializer import (
    EmployeeOnboardingRequestDetailSerializer,
    EmployeeOnboardingRequestListSerializer,
)
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError, fetch_signatory_bulk
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from .decisions import own_turn
from .service import AUDIT_MODEL, TASK_TYPE, send_to_signatories

MAX_BULK = 100


class EmployeeOnboardingRequestUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(request)

    def _queryset(self):
        return EmployeeOnboardingRequest.objects.filter(
            Q(working_location__in=self.locations) | Q(working_location__isnull=True),
            company__in=self.companies,
        )

    def _get(self, pk):
        request_obj = get_object_or_404(EmployeeOnboardingRequest, pk=pk)
        PrivateUserData.can_action(self.request, request_obj.company_id, request_obj.working_location_id)
        return request_obj

    def _employee_code(self):
        profile = getattr(self.request.user, 'employee_profile', None)
        return profile.employee_id if profile else None

    def utils(self):
        builder = MetadataBuilder(self.request)
        if self.request.query_params.get('static', 'false') == 'true':
            builder.add_serializer('companies', self.companies, CompanyListSerializer)
            builder.add_choices('status', EmployeeOnboardingRequest.STATUS_CHOICES)
            builder.add_choices('request_type', EmployeeOnboardingRequest.TYPE_CHOICES)
            builder.add_choices('source', EmployeeOnboardingRequest.SOURCE_CHOICES)
        return builder.build()

    def fetch_all(self):
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        PrivateUserData.can_action(self.request, company_id)

        queryset = self._queryset().filter(company_id=company_id)
        for name in ('status', 'request_type', 'source'):
            values = [value for value in params.get(name, '').split(',') if value]
            if values:
                queryset = queryset.filter(**{f'{name}__in': values})
        if params.get('employee_id'):
            queryset = queryset.filter(employee_code=params['employee_id'])
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(employee_code__icontains=search)
                | Q(employee_name__icontains=search)
                | Q(submitted_by_name__icontains=search)
            )

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset.order_by('-submitted_at', '-id'), self.request)
        serializer = EmployeeOnboardingRequestListSerializer(
            page, many=True, context={'request': self.request, 'awaiting_me': self._awaiting_me(page)})
        return paginator.get_paginated_response(serializer.data)

    def _awaiting_me(self, page):
        """Ids on this page that the logged-in signatory can decide now."""
        employee_code = self._employee_code()
        ids = [r.pk for r in page if r.status == EmployeeOnboardingRequest.STATUS_PENDING and r.routed_at]
        if not employee_code or not ids:
            return set()
        chains = fetch_signatory_bulk(TASK_TYPE, ids, employee_code, include=['details']) or {}
        return {
            pk for pk in ids
            if own_turn((chains.get(str(pk)) or {}).get('details'), employee_code, 'approve')
        }

    def details(self, pk):
        return EmployeeOnboardingRequestDetailSerializer(
            self._get(pk), context={'request': self.request}).data

    def pending_for_employee(self):
        """What is waiting for one employee, for the notice on their profile."""
        employee_code = self.request.query_params.get('employee_id')
        if not employee_code:
            raise ValidationError('Employee ID is required')
        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_code)
        PrivateUserData.can_action(
            self.request, employee.employee_company_id, employee.employee_working_location_id)
        pending = EmployeeOnboardingRequest.objects.filter(
            employee=employee, status=EmployeeOnboardingRequest.STATUS_PENDING)
        return [
            {
                'id': request_obj.pk,
                'company_id': request_obj.company_id,
                'sections': [
                    {'key': change['section'], 'label': change['label'], 'action': change['action']}
                    for change in request_obj.changes
                ],
                'submitted_by_name': request_obj.submitted_by_name,
                'submitted_at': timezone.localtime(request_obj.submitted_at).isoformat(),
            }
            for request_obj in pending
        ]

    def resend(self, pk):
        """
        Move on a Pending request that is stuck: the signatories never received it, or
        they approved it and it could not be applied.
        """
        request_obj = self._get(pk)
        if request_obj.status != EmployeeOnboardingRequest.STATUS_PENDING:
            raise ValidationError(f'This request is already {request_obj.status.lower()}.')
        if request_obj.apply_error:
            from .utils_signatory_handler import ApplyFailed, handler
            try:
                handler.on_approved(request_obj.pk, {'actor': request_obj.decided_by_code})
            except ApplyFailed as error:
                raise ValidationError(f'It still could not be applied: {error}')
            return {'success': True, 'message': 'The approved request has been applied.'}
        if request_obj.routed_at:
            raise ValidationError('This request is already with the signatories.')
        try:
            send_to_signatories(request_obj, self.request)
        except ERPSignatoryError as error:
            raise ValidationError(f'Could not send for approval: {error}')
        return {'success': True, 'message': 'Sent for approval.'}

    # ── Bulk decisions ───────────────────────────────────────────────────────

    def bulk_approve_reject(self):
        data = self.request.data
        action = str(data.get('action') or '').lower()
        comments = str(data.get('comments') or '').strip()
        request_ids = data.get('request_ids')
        if action not in ('approve', 'reject'):
            raise ValidationError("`action` must be either 'approve' or 'reject'.")
        if not isinstance(request_ids, (list, tuple)) or not request_ids:
            raise ValidationError('`request_ids` must be a non-empty list.')
        if action == 'reject' and not comments:
            raise ValidationError('A comment is required when rejecting.')
        request_ids = list(dict.fromkeys(str(request_id) for request_id in request_ids))
        if not all(request_id.isdigit() for request_id in request_ids):
            raise ValidationError('`request_ids` must be request ids.')
        if len(request_ids) > MAX_BULK:
            raise ValidationError(f'At most {MAX_BULK} requests at a time.')
        employee_code = self._employee_code()
        if not employee_code:
            raise ValidationError('Only a signatory with an employee profile can approve or reject.')

        visible = {str(r.pk): r for r in self._queryset().filter(pk__in=request_ids)}
        chains = fetch_signatory_bulk(
            TASK_TYPE, list(visible), employee_code, include=['details']) if visible else {}
        if chains is None:
            raise ValidationError('The signatory service could not be reached. Please try again.')

        # Oldest first, as they were submitted.
        results = [
            self._decide(
                request_id, visible.get(request_id), (chains.get(request_id) or {}).get('details'),
                employee_code, action, comments)
            for request_id in sorted(request_ids, key=int)
        ]
        succeeded = sum(result['success'] for result in results)
        past = 'approved' if action == 'approve' else 'rejected'
        self.log_action(
            request=self.request, action='UPDATE', model_name=AUDIT_MODEL, record_id='bulk',
            operation=f'Bulk {action}: {succeeded} of {len(results)} request(s) {past}',
            changes=[
                {
                    'field_name': f"Request #{result['request_id']}",
                    'old_value': 'Pending',
                    'new_value': past.title() if result['success'] else f"Failed: {result['message']}",
                }
                for result in results
            ],
        )
        return {
            'action': action,
            'total': len(results),
            'succeeded': succeeded,
            'failed': len(results) - succeeded,
            'results': results,
        }

    def _decide(self, request_id, request_obj, details, employee_code, action, comments):
        """One request of a bulk action. A failure is a result, never an exception."""
        result = {
            'request_id': int(request_id),
            'employee_id': request_obj.employee_code if request_obj else None,
            'employee_name': request_obj.employee_name if request_obj else None,
            'request_type': request_obj.request_type if request_obj else None,
        }

        def failed(message):
            return {**result, 'success': False, 'message': message}

        if request_obj is None:
            return failed('Request not found.')
        if request_obj.status != EmployeeOnboardingRequest.STATUS_PENDING:
            return failed(f'Already {request_obj.status.lower()}.')
        row = own_turn(details, employee_code, action)
        if row is None:
            return failed('It is not waiting for your decision.')

        rows = EmployeeOnboardingRequest.objects.filter(pk=request_obj.pk)
        # Read by record_decisions, which runs while ERP answers the call below.
        rows.update(signatory_log={**(request_obj.signatory_log or {}), 'bulk_by': employee_code})
        try:
            getattr(ERPSignatoryClient(), action)(row['pk'], employee_code, comments)
        except ERPSignatoryError as error:
            return failed(str(error))
        except Exception as error:
            return failed(f'Unexpected error: {error}')
        finally:
            current = rows.first()
            if current is not None:
                log = dict(current.signatory_log or {})
                log.pop('bulk_by', None)
                rows.update(signatory_log=log)
        if current is not None and action == 'approve' and current.apply_error:
            return failed(f'Approved, but it could not be applied: {current.apply_error}')
        return {**result, 'success': True, 'message': 'Approved.' if action == 'approve' else 'Rejected.'}


