from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from ..models import LeaveRequest,EmployeeLeaveBalance,CompanyLeavePolicy
from django.utils import timezone

class LeaveManagement(AuditLogMixin):

    def __init__(self,request):
        self.request = request
