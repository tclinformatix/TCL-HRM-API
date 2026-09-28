# from system_manager.utils.private_user_data import PrivateUserData
# from system_manager.utils.metadata_builder import MetadataBuilder
# from system_manager.utils.pagination import Pagination
# from system_manager.utils.name_search import NameSearch
# from rest_framework.exceptions import ValidationError
# from system_manager.utils.audit_log import AuditLogMixin
# from business_company.serializers import CompanyListSerializer
# from django.db import transaction
# from django.db.models import Q
# from django.shortcuts import get_object_or_404
# from ...models import CompanyTermination,STATUS_CHOICES,EmployeeBasicInformation
# from signatory_bridge.client import ERPSignatoryClient


# AUDITED_FIELDS = (
#     'termination_type',
#     'termination_reason',
#     'reason_details',
#     'status',
#     'notice_period_type',
#     'standard_notice_period_days',
#     'actual_notice_period_days',
#     'notice_period_start_date',
#     'last_working_day',
#     'payment_in_lieu_amount',
#     'employee_comments',
# )

# # HR can withdraw a request until a signatory has approved it.
# CANCELLABLE_STATUSES = ('draft', 'pending')


# def _audit_snapshot(employee_termination):
#     snapshot = {}
#     for field in AUDITED_FIELDS:
#         value = getattr(employee_termination, field)
#         snapshot[field] = str(value) if value is not None else None
#     snapshot['termination_letter'] = employee_termination.termination_letter.name if employee_termination.termination_letter else None
#     return snapshot


# class EmployeeResignationManagementUtils(AuditLogMixin):

#     def __init__(self,request):
#         self.request = request
#         self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

#     def utils(self):
#         builder = MetadataBuilder(self.request)
#         static = self.request.query_params.get("static","false")
#         employee = self.request.query_params.get("employee","false")

#         if static == "true":
#             builder.add_serializer("companies",self.companies,CompanyListSerializer)
#             builder.add_choices("resignation_reason",EmployeeResignation.RESIGNATION_REASONS)
#             builder.add_choices("status",STATUS_CHOICES)
#             builder.add_choices("notice_period",NOTICE_PERIOD_TYPE_CHOICES)
#         if employee == "true":
#             builder.add_employee(status=['Active','Resigned'])

#         return builder.build()

#     def _get_resignation(self,pk,lock=False):
#         queryset = EmployeeResignation.objects.select_related('employee','employee__employee_company')
#         if lock:
#             queryset = queryset.select_for_update(of=('self',))
#         employee_resignation = get_object_or_404(queryset,pk=pk)
#         PrivateUserData.can_action(
#             self.request,
#             employee_resignation.employee.employee_company.pk,
#             employee_resignation.employee.employee_working_location_id
#         )
#         return employee_resignation

#     def _get_employee(self,employee_id):
#         if not employee_id:
#             raise ValidationError("employee is required")
#         try:
#             employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=employee_id)
#         except EmployeeBasicInformation.DoesNotExist:
#             raise ValidationError(f"Employee with ID {employee_id} not found")
#         if not employee.employee_company:
#             raise ValidationError(f"Employee {employee_id} is not assigned to a company")
#         PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location_id)
#         if employee.employee_status != 'Active':
#             raise ValidationError(f"Resignation can only be created for an active employee. Current status is '{employee.employee_status}'.")
#         return employee

#     def fetch_all(self):
#         try:
#             company_id = self.request.query_params.get("company_id")
#             if not company_id:
#                 raise ValidationError("Company Id is required")
#             PrivateUserData.can_action(self.request,company_id)

#             status_ = self.request.query_params.get("status")
#             employee_id = self.request.query_params.get("employee_id")
#             resignation_reason = self.request.query_params.get("resignation_reason")
#             search = self.request.query_params.get("search")

#             queryset = EmployeeResignation.objects.select_related(
#                 'employee','employee__employee_department','employee__employee_designation'
#             ).filter(
#                 employee__employee_company__id=company_id,
#                 employee__employee_working_location__in=self.locations,
#             ).order_by('-created_at')
#             if status_:
#                 queryset = queryset.filter(status=status_)
#             if employee_id:
#                 queryset = queryset.filter(employee__employee_id=employee_id)
#             if resignation_reason:
#                 queryset = queryset.filter(resignation_reason=resignation_reason)
#             if search:
#                 queryset = NameSearch.annotate(
#                     queryset,
#                     name_fields=(
#                         'employee__employee_first_name',
#                         'employee__employee_middle_name',
#                         'employee__employee_last_name',
#                     ),
#                 )
#                 queryset = queryset.filter(
#                     NameSearch.build_q(search)|
#                     Q(employee__employee_id__icontains=search)
#                 )

#             paginator = Pagination()
#             page = paginator.paginate_queryset(queryset, self.request)
#             serializer = EmployeeResignationListSerializer(page, many=True)
#             data = paginator.get_paginated_response(serializer.data)
#             self.log_action(
#                 request=self.request,
#                 action='READ',
#                 model_name='EmployeeResignation',
#                 record_id='all'
#             )
#             return data
#         except Exception:
#             raise

#     def details(self,pk):
#         try:
#             employee_resignation = self._get_resignation(pk)
#             return EmployeeResignationDetailSerializer(employee_resignation,context={'request':self.request,'all_false':False}).data
#         except Exception:
#             raise

#     @transaction.atomic
#     def create_request(self):
#         try:
#             employee = self._get_employee(self.request.data.get('employee'))

#             serializer = EmployeeResignationCreateSerializer(
#                 data=self.request.data,
#                 context={'request':self.request,'employee':employee}
#             )
#             serializer.is_valid(raise_exception=True)
#             employee_resignation = serializer.save()

#             self.log_action(
#                 request=self.request,
#                 action='CREATE',
#                 model_name='EmployeeResignation',
#                 record_id=employee_resignation.id,
#                 changes={
#                     'employee_id': employee.employee_id,
#                     'created_by': self.request.user.username,
#                     'status': employee_resignation.status,
#                     **_audit_snapshot(employee_resignation),
#                 }
#             )
#             return EmployeeResignationDetailSerializer(employee_resignation,context={'request':self.request,'all_false':False}).data
#         except Exception:
#             raise

#     @transaction.atomic
#     def update(self,pk):
#         try:
#             employee_resignation = self._get_resignation(pk,lock=True)
#             original_data = _audit_snapshot(employee_resignation)

#             serializer = EmployeeResignationUpdateSerializer(
#                 employee_resignation,
#                 data=self.request.data,
#                 partial=True,
#                 context={'request':self.request}
#             )
#             serializer.is_valid(raise_exception=True)
#             if not serializer.validated_data:
#                 raise ValidationError("No valid fields provided for update.")
#             employee_resignation = serializer.save()

#             self.log_action(
#                 request=self.request,
#                 action='UPDATE',
#                 model_name='EmployeeResignation',
#                 record_id=employee_resignation.id,
#                 changes={
#                     'action': 'update_request',
#                     'updated_fields': list(serializer.validated_data.keys()),
#                     'before': original_data,
#                     'after': _audit_snapshot(employee_resignation),
#                 }
#             )
#             return EmployeeResignationDetailSerializer(employee_resignation,context={'request':self.request,'all_false':False}).data
#         except Exception:
#             raise

#     @transaction.atomic
#     def cancel_request(self,pk):
#         try:
#             employee_resignation = self._get_resignation(pk,lock=True)
#             if employee_resignation.status not in CANCELLABLE_STATUSES:
#                 raise ValidationError(f"Request can only be cancelled in {' or '.join(CANCELLABLE_STATUSES)} status")

#             employee_resignation.status = 'cancelled'
#             employee_resignation.save(update_fields=['status'])

#             self.log_action(
#                 request=self.request,
#                 action='UPDATE',
#                 model_name='EmployeeResignation',
#                 record_id=employee_resignation.id,
#                 changes={
#                     'action': 'Cancel',
#                 }
#             )
#             return {'successful':'Resignation Request Cancelled Successfully'}
#         except Exception:
#             raise

#     @transaction.atomic
#     def submit(self,resignation_id,all_false=False):
#         employee_resignation = self._get_resignation(resignation_id,lock=True)
#         if employee_resignation.status != 'draft':
#             raise ValidationError('Only draft status can be submitted')
#         self._push_erp_signatory(employee_resignation)

#         self.log_action(
#             request=self.request,
#             action='UPDATE',
#             model_name='EmployeeResignation',
#             record_id=employee_resignation.id,
#             changes={'action': 'submit', 'status': employee_resignation.status}
#         )
#         return EmployeeResignationDetailSerializer(employee_resignation,context={'request': self.request,'all_false':all_false}).data

#     def _push_erp_signatory(self, employee_resignation):
#         if employee_resignation.status != 'draft':
#             return

#         employee = employee_resignation.employee
#         company = employee.employee_company
#         if not company:
#             raise ValueError(
#                 f"Cannot route resignation request {employee_resignation} to ERP signatory engine: "
#                 f"employee {employee.employee_id} has no company."
#             )
#         employee_resignation.status = 'pending'
#         employee_resignation.save(update_fields=['status'])

#         line_managers = employee_resignation._get_line_managers(employee) or []
#         department_heads = employee_resignation._get_department_heads(employee) or []
#         line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
#         department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
#         ERPSignatoryClient().create_approvals(
#             task_type=SIGNATORY_TASK_TYPE,
#             hrm_object_id=employee_resignation.pk,
#             company_id=company.id,
#             submitter_employee_id=employee.employee_id,
#             line_manager_employee_ids=line_manager_ids,
#             department_head_employee_ids=department_head_ids,
#             status='pending',
#             payload={
#                 'resignation_reason': employee_resignation.resignation_reason,
#                 'last_working_day': str(employee_resignation.last_working_day) if employee_resignation.last_working_day else None,
#             },
#         )
