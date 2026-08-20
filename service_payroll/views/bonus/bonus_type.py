from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission

class BonusTypeViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return BonusType.objects.filter(company__in=companies)

    @require_permission(['bonus-records','bonus-types'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all bonus types"""
        queryset = self.get_queryset(request)
        serializer = BonusTypeSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusType',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_bonus_type(self, request, pk=None):
        """Fetch a single bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)
            serializer = BonusTypeSerializer(bonus_type)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusType',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch bonus types by company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = BonusType.objects.filter(company_id=company_id, is_active=True)
            serializer = BonusTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusType',
                record_id=f'company_{company_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['bonus-types'],['create'])
    @action(detail=False, methods=['post'])
    def create_bonus_type(self, request):

        serializer = BonusTypeSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    bonus_type = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='BonusType',
                        record_id=str(bonus_type.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
                    
            except ValidationError as e:
                # Handle model-level validation errors
                error_dict = {}
                if hasattr(e, 'error_dict'):
                    for field, errors in e.error_dict.items():
                        error_dict[field] = [str(error) for error in errors]
                else:
                    error_dict['non_field_errors'] = [str(e)]
                return Response({"error": error_dict}, status=status.HTTP_400_BAD_REQUEST)
                
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
            
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['bonus-types'],['update'])
    @action(detail=True, methods=['put'])
    def update_bonus_type(self, request, pk=None):
        """Update a bonus type with enhanced validation"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)

            # Get old data for change tracking
            old_data = BonusTypeSerializer(bonus_type).data

            serializer = BonusTypeSerializer(bonus_type, data=request.data)
            if serializer.is_valid():
                try:
                    with transaction.atomic():
                        serializer.save()

                        # Get new data and compare for changes
                        new_data = serializer.data
                        changes = self._get_changes(old_data, new_data)

                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='BonusType',
                            record_id=str(pk),
                            changes=changes
                        )

                        return Response(serializer.data)
                        
                except ValidationError as e:
                    # Handle model-level validation errors
                    error_dict = {}
                    if hasattr(e, 'error_dict'):
                        for field, errors in e.error_dict.items():
                            error_dict[field] = [str(error) for error in errors]
                    else:
                        error_dict['non_field_errors'] = [str(e)]
                    return Response({"error": error_dict}, status=status.HTTP_400_BAD_REQUEST)

            # An invalid serializer used to fall off the end of the function and return
            # None, which DRF reports as "Expected a Response ... received NoneType" —
            # a 500. Every rejected field on a bonus-type update surfaced as a server
            # error instead of a 400 naming the field.
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Http404:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            # Anything else really is a server error; reporting it as a 404 told the
            # operator the record was missing when it was sitting right there.
            return Response({"error": f"Failed to update bonus type: {flatten_error(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['bonus-types'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_bonus_type(self, request, pk=None):
        """Delete a bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)

            # Check if bonus type is being used in any bonus records
            if BonusRecord.objects.filter(bonus_type=bonus_type).exists():
                return Response(
                    {"error": "Cannot delete bonus type that is being used in bonus records"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            bonus_type_data = BonusTypeSerializer(bonus_type).data

            with transaction.atomic():
                bonus_type.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='BonusType',
                    record_id=str(pk),
                    changes=bonus_type_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['bonus-types'],['update'])
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle active status of a bonus type"""
        try:
            bonus_type = get_object_or_404(BonusType, pk=pk)

            old_status = bonus_type.is_active
            bonus_type.is_active = not bonus_type.is_active
            bonus_type.save()

            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='BonusType',
                record_id=str(pk),
                changes={
                    'is_active': {
                        'old': old_status,
                        'new': bonus_type.is_active
                    }
                }
            )

            return Response({
                'id': bonus_type.id,
                'is_active': bonus_type.is_active,
                'message': f"Bonus type {'activated' if bonus_type.is_active else 'deactivated'} successfully"
            })
        except Exception as e:
            return Response({"error": "Bonus type not found"}, status=status.HTTP_404_NOT_FOUND)