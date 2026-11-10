from django.http import Http404
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.utils_location_attendance_settings.utils_location_attendance_settings import LocationAttendanceSettingsUtils
from system_manager.utils.error_handler import flatten_error


class LocationAttendanceSettingsViewSet(viewsets.ViewSet):
    """Per-location punch window. Same permission as the company's attendance settings."""

    permission_classes = [IsAuthenticated]

    @property
    def location_settings_utils(self):
        return LocationAttendanceSettingsUtils(self.request)

    @require_permission(['attendance-settings'], ['view'])
    @action(detail=False, methods=['get'], url_path='list')
    def list_location_settings(self, request):
        try:
            return Response(self.location_settings_utils.list_location_settings(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-settings'], ['create'])
    @action(detail=False, methods=['post'], url_path='create')
    def create_location_settings(self, request):
        try:
            return Response(self.location_settings_utils.create_location_settings(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-settings'], ['update'])
    @action(detail=True, methods=['patch'], url_path='update')
    def update_location_settings(self, request, pk=None):
        try:
            return Response(self.location_settings_utils.update_location_settings(pk), status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['attendance-settings'], ['delete'])
    @action(detail=True, methods=['delete'], url_path='delete')
    def delete_location_settings(self, request, pk=None):
        try:
            return Response(self.location_settings_utils.delete_location_settings(pk), status=status.HTTP_200_OK)
        except Http404:
            raise
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
