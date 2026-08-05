from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from attendance.models import AttendanceRecord,AttendanceRegularizationRequest
from ...serializers.attendance_regularization_serializer import AttendanceRegularizationRequestListSerializer
from datetime import datetime

class EmployeeRegularizationUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
            builder.add_choices("attendance_choices",AttendanceRegularizationRequest.ATTENDANCE_STATUS)
            builder.add_choices("status",AttendanceRegularizationRequest.STATUS_CHOICES)
        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            requested_status = self.request.query_params.get('requested_status')
            status = self.request.query_params.get("status")
            employee_id = self.request.query_params.get('employee_id')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            search = self.request.query_params.get('search')

            queryset = AttendanceRegularizationRequest.objects.filter(
                attendance_record__employee__employee_company__id=company_id
            ).order_by('-created_at')

            if requested_status:
                queryset = queryset.filter(requested_status=requested_status)
            if status:
                queryset = queryset.filter(approved_requested_status=status)
            if employee_id:
                queryset = queryset.filter(attendance_record__employee__employee_id=employee_id)
            if start_date:
                start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                queryset = queryset.filter(date__gte=start_date)
            if end_date:
                end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                queryset = queryset.filter(date__lte=end_date)
            if search:
                queryset = queryset.filter(
                    Q(attendance_record__employee__employee_id__icontains=search)|
                    Q(attendance_record__employee__employee_first_name__icontains=search)|
                    Q(attendance_record__employee__employee_middle_name__icontains=search)|
                    Q(attendance_record__employee__employee_last_name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = AttendanceRegularizationRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='AttendanceRegularizationRequest',
                record_id='all'
            )
        except Exception:
            raise