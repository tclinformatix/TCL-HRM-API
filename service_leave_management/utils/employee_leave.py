from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from .utils_service_leavel_management import ServiceLeaveManagementUtils
from ..models import LeaveRequest,CompanyLeavePolicy,EmployeeLeaveBalance
from django.utils import timezone
from django.db.models import Sum
from system_manager.utils.pagination import Pagination

class EmployeeLeave(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        leave = self.request.query_params.get("leave","false")


        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
            builder.add_choices("status",LeaveRequest.STATUS_CHOICES)
        if leave == "true":
            builder.add_leave()

        return builder.build()

    def get_employee_eligible_leave_policies(self):
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            return ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(employee)
        except Exception:
            raise

    def get_employee_leave_breakdown(self,leave_policy_id):
        try:
            current_year = timezone.now().year
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=employee,year=current_year,leave_policy=leave_policy)
            pending_leave_days = LeaveRequest.objects.filter(employee=employee,leave_policy=leave_policy,status='Pending').aggregate(total=Sum('leave_days'))['total'] or 0

            leave_breakdown = {
                'annual_leave_entitlement': leave_policy.leave_days_per_year,
                'current_leave_balance': employee_leave_balance.leave_balance,
                'pending_leave_days': pending_leave_days,
                'usable_leave_days': max(
                    0,
                    employee_leave_balance.leave_balance - pending_leave_days
                )
            }
            return leave_breakdown
        except Exception:
            raise

    def fetch_employee_leave_requests(self):
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            queryset = LeaveRequest.objects.filter(employee=employee)

            leave_policy_id = self.request.query_params.get('leave_policy_id')
            status_ = self.request.query_params.get("status")
            start_date = self.request.query_params.get("start_date")
            end_date = self.request.query_params.get("end_date")
            search = self.request.query_params.get("search")

            if leave_policy_id:
                queryset = queryset.filter(leave_policy__id=leave_policy_id)
            if status_:
                queryset = queryset.filter(status=status_)
            if start_date:
                queryset = queryset.filter(leave_start_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(leave_start_date__lte=end_date)
            if search:
                queryset = queryset.filter(leave_policy__leave_type__icontains=search)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeBasicInformationListSerializer(page, many=True,context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)
            
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeBasicInformation',
                record_id='all'
            )

        except Exception:
            raise