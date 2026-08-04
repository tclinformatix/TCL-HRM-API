from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.models import OvertimeType
from business_company.serializers import CompanyListSerializer
from service_payroll.serializers import OvertimeTypeSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

class OvertimeRecordsUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
