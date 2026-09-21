from django.contrib.auth import get_user_model
from rest_framework import status
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from system_manager.utils.audit_log import AuditLogMixin
from ..models import Company
from django.db import transaction
from django.db.models import Q

from system_manager.utils.pagination import Pagination

class CompanyUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        industry = self.request.query_params.get("industry","false")
        company_group = self.request.query_params.get("company_group","false")

        if static == "true":
            builder.add_choices("company_type",Company.COMPANY_TYPES)
            builder.add_choices("status",Company.STATUS_CHOICES)
        if industry == "true":
            builder.add_industry()
        if company_group == "true":
            builder.add_company_group()

        return builder.build()
