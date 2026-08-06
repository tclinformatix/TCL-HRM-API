from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class AllowanceTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing allowance types.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return AllowanceType.objects.filter(company__in=companies).select_related('company')

    @require_permission(['salary-allowance-type','salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all allowance types"""
        try:
            queryset = self.get_queryset(request)
            serializer = AllowanceTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch allowance types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-allowance-type'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_allowance_type(self, request, pk=None):
        """Fetch a single allowance type"""
        try:
            allowance_type = get_object_or_404(AllowanceType, pk=pk)
            serializer = AllowanceTypeSerializer(allowance_type)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Allowance type not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-allowance-type'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch allowance types by company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            queryset = self.get_queryset(request).filter(company_id=company_id)
            serializer = AllowanceTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id=f'company_{company_id}'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch allowance types for company: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-allowance-type'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_active(self, request):
        """Fetch only active allowance types"""
        try:
            queryset = self.get_queryset(request).filter(is_active=True)
            serializer = AllowanceTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='AllowanceType',
                record_id='active_only'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch active allowance types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-allowance-type'],['create'])
    @action(detail=False, methods=['post'])
    def create_allowance_type(self, request):
        """Create a new allowance type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid JSON data"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = AllowanceTypeSerializer(data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    allowance_type = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='AllowanceType',
                        record_id=str(allowance_type.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid JSON data"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate allowance code for this company"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to create allowance type: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-allowance-type'],['update'])
    @action(detail=True, methods=['put'])
    def update_allowance_type(self, request, pk=None):
        """Update an allowance type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            allowance_type = get_object_or_404(AllowanceType, pk=pk)

            # Get old data for change tracking
            old_data = AllowanceTypeSerializer(allowance_type).data

            serializer = AllowanceTypeSerializer(allowance_type, data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    updated_allowance_type = serializer.save()

                    # Get new data and compare for changes
                    new_data = AllowanceTypeSerializer(updated_allowance_type).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='AllowanceType',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate allowance code for this company"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update allowance type: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-allowance-type'],['update'])
    @action(detail=True, methods=['patch'])
    def partial_update_allowance_type(self, request, pk=None):
        """Partially update an allowance type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            allowance_type = get_object_or_404(AllowanceType, pk=pk)

            # Get old data for change tracking
            old_data = AllowanceTypeSerializer(allowance_type).data

            serializer = AllowanceTypeSerializer(allowance_type, data=request.data, partial=True)

            if serializer.is_valid():
                with transaction.atomic():
                    updated_allowance_type = serializer.save()

                    # Get new data and compare for changes
                    new_data = AllowanceTypeSerializer(updated_allowance_type).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='AllowanceType',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            return Response(
                {"error": "Duplicate allowance code for this company"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update allowance type: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-allowance-type'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_allowance_type(self, request, pk=None):
        """Delete an allowance type"""
        try:
            allowance_type = get_object_or_404(AllowanceType, pk=pk)

            # Get data for logging before deleting
            allowance_type_data = AllowanceTypeSerializer(allowance_type).data

            with transaction.atomic():
                allowance_type.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='AllowanceType',
                    record_id=str(pk),
                    changes=allowance_type_data
                )

                return Response(
                    {"message": "Allowance type deleted successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )

        except Exception as e:
            return Response(
                {"error": f"Failed to delete allowance type: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-allowance-type'],['update'])
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle active status of an allowance type"""
        try:
            allowance_type = get_object_or_404(AllowanceType, pk=pk)

            # Get old data for change tracking
            old_data = AllowanceTypeSerializer(allowance_type).data

            with transaction.atomic():
                allowance_type.is_active = not allowance_type.is_active
                allowance_type.save()

                # Get new data and compare for changes
                new_data = AllowanceTypeSerializer(allowance_type).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='AllowanceType',
                    record_id=str(pk),
                    changes=changes
                )

                return Response(
                    {
                        "message": f"Allowance type {'activated' if allowance_type.is_active else 'deactivated'} successfully",
                        "is_active": allowance_type.is_active
                    },
                    status=status.HTTP_200_OK
                )

        except Exception as e:
            return Response(
                {"error": f"Failed to toggle allowance type status: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-allowance-type'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """Bulk create allowance types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if not isinstance(request.data, list):
                return Response(
                    {"error": "Expected a list of allowance type data"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            created_allowance_types = []
            errors = []

            with transaction.atomic():
                for i, allowance_type_data in enumerate(request.data):
                    serializer = AllowanceTypeSerializer(data=allowance_type_data)

                    if serializer.is_valid():
                        allowance_type = serializer.save()
                        created_allowance_types.append(serializer.data)

                        # Log individual create actions
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='AllowanceType',
                            record_id=str(allowance_type.id),
                            changes=serializer.data
                        )
                    else:
                        errors.append({
                            "index": i,
                            "errors": serializer.errors
                        })

                if errors:
                    return Response(
                        {
                            "error": "Some allowance types could not be created",
                            "created": created_allowance_types,
                            "errors": errors
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                return Response(
                    {
                        "message": f"Successfully created {len(created_allowance_types)} allowance types",
                        "created": created_allowance_types
                    },
                    status=status.HTTP_201_CREATED
                )

        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk create allowance types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-allowance-type'],['update'])
    @action(detail=False, methods=['patch'])
    def bulk_update_status(self, request):
        """Bulk update active status of allowance types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            allowance_type_ids = request.data.get('allowance_type_ids', [])
            is_active = request.data.get('is_active', True)

            if not allowance_type_ids:
                return Response(
                    {"error": "allowance_type_ids is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            updated_count = 0

            with transaction.atomic():
                for allowance_type_id in allowance_type_ids:
                    try:
                        allowance_type = AllowanceType.objects.get(pk=allowance_type_id)
                        old_data = AllowanceTypeSerializer(allowance_type).data

                        allowance_type.is_active = is_active
                        allowance_type.save()

                        new_data = AllowanceTypeSerializer(allowance_type).data
                        changes = self._get_changes(old_data, new_data)

                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='AllowanceType',
                            record_id=str(allowance_type_id),
                            changes=changes
                        )

                        updated_count += 1

                    except AllowanceType.DoesNotExist:
                        continue

                return Response(
                    {
                        "message": f"Successfully updated {updated_count} allowance types",
                        "updated_count": updated_count,
                        "is_active": is_active
                    },
                    status=status.HTTP_200_OK
                )

        except (ValueError, TypeError) as e:
            return Response(
                {"error": "Invalid data format"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to bulk update allowance types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )