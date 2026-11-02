from rest_framework.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404

from attendance.models import LocationAttendanceSettings
from attendance.serializers.attendance_settings_serializer import LocationAttendanceSettingsSerializer
from business_company.models import CompanyLocation
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData


class LocationAttendanceSettingsUtils(AuditLogMixin):
    """A location's own punch window, overriding the company's AttendanceSettings."""

    def __init__(self, request):
        self.request = request

    def list_location_settings(self):
        """Every location of the company the user can see, with its override or null."""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required.")
        PrivateUserData.can_action(self.request, company_id)

        _, location_ids = PrivateUserData._get_user_company_and_location(self.request, only_id=True)
        locations = CompanyLocation.objects.filter(company_id=company_id, pk__in=location_ids).order_by('name')
        overrides = {
            row.location_id: row
            for row in LocationAttendanceSettings.objects.filter(company_id=company_id).select_related('location')
        }
        return [
            {
                'location': location.pk,
                'location_name': location.name,
                'override': (
                    LocationAttendanceSettingsSerializer(overrides[location.pk]).data
                    if location.pk in overrides else None
                ),
            }
            for location in locations
        ]

    @transaction.atomic
    def create_location_settings(self):
        PrivateUserData.can_action(self.request, self.request.data.get('company'), self.request.data.get('location'))
        serializer = LocationAttendanceSettingsSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        location_settings = serializer.save()
        self.log_action(
            request=self.request,
            action='CREATE',
            model_name='LocationAttendanceSettings',
            record_id=str(location_settings.id),
            changes=serializer.data,
        )
        return LocationAttendanceSettingsSerializer(location_settings).data

    @transaction.atomic
    def update_location_settings(self, pk):
        location_settings = get_object_or_404(LocationAttendanceSettings, id=pk)
        PrivateUserData.can_action(self.request, location_settings.company_id, location_settings.location_id)
        old_data = LocationAttendanceSettingsSerializer(location_settings).data
        serializer = LocationAttendanceSettingsSerializer(location_settings, data=self.request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_location = serializer.validated_data.get('location')
        if new_location:
            PrivateUserData.can_action(self.request, location_settings.company_id, new_location.pk)
        serializer.save()
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='LocationAttendanceSettings',
            record_id=str(pk),
            changes=self._get_changes(old_data, serializer.data),
        )
        return LocationAttendanceSettingsSerializer(location_settings).data

    @transaction.atomic
    def delete_location_settings(self, pk):
        location_settings = get_object_or_404(LocationAttendanceSettings, id=pk)
        PrivateUserData.can_action(self.request, location_settings.company_id, location_settings.location_id)
        data = LocationAttendanceSettingsSerializer(location_settings).data
        location_settings.delete()
        self.log_action(
            request=self.request,
            action='DELETE',
            model_name='LocationAttendanceSettings',
            record_id=str(pk),
            changes=data,
        )
        return {'success': "Deleted Successfully"}
