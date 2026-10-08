from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import NotFound, ValidationError
from django.db.models import Q
from attendance.serializers.attendance_settings_serializer import AttendanceSettingsSerializer
from attendance.models import AttendanceSettings,WorkShift
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.shortcuts import get_object_or_404
from ...celery_beat import disable_company_attendance_schedule

class AttendanceSettingsUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("tracking_methods",AttendanceSettings.TRACKING_METHOD_CHOICES)
            builder.add_choices("day_choices",AttendanceSettings.DAY_CHOICES)

        return builder.build()

    def fetch_company_attendance_settings(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")
            PrivateUserData.can_action(self.request,company_id)
            attendance_Settings = AttendanceSettings.objects.filter(company_id=company_id).first()
            if not attendance_Settings:
                # 404, not 400: the page reads it as "not configured yet" and offers to
                # create them; any other failure is shown as an error.
                raise NotFound("No Attendance Settings configured for the given company.")
            return AttendanceSettingsSerializer(attendance_Settings).data
        except Exception:
            raise

    @transaction.atomic
    def create_attendance_settings(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get('company'))
            serializer = AttendanceSettingsSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            attendance_settings = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='AttendanceSettings',
                record_id=str(attendance_settings.id),
                changes=serializer.data
            )
            return AttendanceSettingsSerializer(attendance_settings).data
        except Exception:
            raise

    @transaction.atomic
    def update_attendance_settings(self,pk):
        try:
            attendance_settings = get_object_or_404(AttendanceSettings, id=pk)
            PrivateUserData.can_action(self.request,attendance_settings.company.pk)
            old_data = AttendanceSettingsSerializer(attendance_settings).data
            serializer = AttendanceSettingsSerializer(attendance_settings, data=self.request.data)
            serializer.is_valid(raise_exception=True)
            new_company = serializer.validated_data.get('company')
            if new_company:
                PrivateUserData.can_action(self.request, new_company.pk)
            serializer.save()
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='AttendanceSettings',
                record_id=str(pk),
                changes=changes
                )
            return AttendanceSettingsSerializer(attendance_settings).data
        except Exception:
            raise

    @transaction.atomic
    def delete_attendance_settings(self,pk):
        try:
            attendance_settings = get_object_or_404(AttendanceSettings, id=pk)
            PrivateUserData.can_action(self.request,attendance_settings.company.pk)
            workshifts_of_this_attendace_settings = WorkShift.objects.filter(company=attendance_settings.company)
            for workshift in workshifts_of_this_attendace_settings:
                disable_company_attendance_schedule(attendance_settings.company.id, workshift.pk)
                if workshift.company.exclude(pk=attendance_settings.company.pk).exists():
                    # Still used by another company: only detach this one.
                    workshift.company.remove(attendance_settings.company)
                else:
                    workshift.delete()
            attendance_settings_data = AttendanceSettingsSerializer(attendance_settings).data
            attendance_settings.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='AttendanceSettings',
                record_id=f"{str(pk)}",
                changes=attendance_settings_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise