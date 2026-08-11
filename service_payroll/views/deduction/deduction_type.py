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


class DeductionTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing deduction types.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return DeductionType.objects.filter(company__in=companies).select_related('company')

    @require_permission(['salary-deduction-type','salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all deduction types"""
        try:
            queryset = self.get_queryset(request)
            serializer = DeductionTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch deduction types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_deduction_type(self, request, pk=None):
        """Fetch a single deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)
            serializer = DeductionTypeSerializer(deduction_type)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Deduction type not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-deduction-type'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch deduction types by company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            queryset = self.get_queryset(request).filter(company_id=company_id)
            serializer = DeductionTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id=f'company_{company_id}'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch deduction types for company: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_active(self, request):
        """Fetch only active deduction types"""
        try:
            queryset = self.get_queryset(request).filter(is_active=True)
            serializer = DeductionTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id='active_only'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch active deduction types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_category(self, request):
        """Fetch deduction types by category"""
        try:
            category = request.query_params.get('category')
            if not category:
                return Response(
                    {"error": "category parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            queryset = self.get_queryset(request).filter(category=category)
            serializer = DeductionTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id=f'category_{category}'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch deduction types for category: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_mandatory(self, request):
        """Fetch only mandatory deduction types"""
        try:
            queryset = self.get_queryset(request).filter(is_mandatory=True)
            serializer = DeductionTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='DeductionType',
                record_id='mandatory_only'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch mandatory deduction types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['create'])
    @action(detail=False, methods=['post'])
    def create_deduction_type(self, request):
        """Create a new deduction type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid JSON data"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = DeductionTypeSerializer(data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    deduction_type = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='DeductionType',
                        record_id=str(deduction_type.id),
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
                {"error": "Duplicate deduction code for this company"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to create deduction type: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['update'])
    @action(detail=True, methods=['put'])
    def update_deduction_type(self, request, pk=None):
        """Update a deduction type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            deduction_type = get_object_or_404(DeductionType, pk=pk)

            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data

            serializer = DeductionTypeSerializer(deduction_type, data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    updated_deduction_type = serializer.save()

                    # Get new data and compare for changes
                    new_data = DeductionTypeSerializer(updated_deduction_type).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DeductionType',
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
                {"error": "Duplicate deduction code for this company"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update deduction type: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-deduction-type'],['update'])
    @action(detail=True, methods=['patch'])
    def partial_update_deduction_type(self, request, pk=None):
        """Partially update a deduction type"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            deduction_type = get_object_or_404(DeductionType, pk=pk)

            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data

            serializer = DeductionTypeSerializer(deduction_type, data=request.data, partial=True)

            if serializer.is_valid():
                with transaction.atomic():
                    updated_deduction_type = serializer.save()

                    # Get new data and compare for changes
                    new_data = DeductionTypeSerializer(updated_deduction_type).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DeductionType',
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
                {"error": "Duplicate deduction code for this company"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            return Response(
                {"error": f"Failed to update deduction type: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-deduction-type'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_deduction_type(self, request, pk=None):
        """Delete a deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)

            # Get data for logging before deleting
            deduction_type_data = DeductionTypeSerializer(deduction_type).data

            with transaction.atomic():
                deduction_type.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='DeductionType',
                    record_id=str(pk),
                    changes=deduction_type_data
                )

                return Response(
                    {"message": "Deduction type deleted successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )

        except Exception as e:
            return Response(
                {"error": f"Failed to delete deduction type: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-deduction-type'],['update'])
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle active status of a deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)

            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data

            with transaction.atomic():
                deduction_type.is_active = not deduction_type.is_active
                deduction_type.save()

                # Get new data and compare for changes
                new_data = DeductionTypeSerializer(deduction_type).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='DeductionType',
                    record_id=str(pk),
                    changes=changes
                )

                return Response(
                    {
                        "message": f"Deduction type {'activated' if deduction_type.is_active else 'deactivated'} successfully",
                        "is_active": deduction_type.is_active
                    },
                    status=status.HTTP_200_OK
                )

        except Exception as e:
            return Response(
                {"error": f"Failed to toggle deduction type status: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-deduction-type'],['update'])
    @action(detail=True, methods=['patch'])
    def toggle_mandatory_status(self, request, pk=None):
        """Toggle mandatory status of a deduction type"""
        try:
            deduction_type = get_object_or_404(DeductionType, pk=pk)

            # Get old data for change tracking
            old_data = DeductionTypeSerializer(deduction_type).data

            with transaction.atomic():
                deduction_type.is_mandatory = not deduction_type.is_mandatory
                deduction_type.save()

                # Get new data and compare for changes
                new_data = DeductionTypeSerializer(deduction_type).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='DeductionType',
                    record_id=str(pk),
                    changes=changes
                )

                return Response(
                    {
                        "message": f"Deduction type marked as {'mandatory' if deduction_type.is_mandatory else 'non-mandatory'} successfully",
                        "is_mandatory": deduction_type.is_mandatory
                    },
                    status=status.HTTP_200_OK
                )

        except Exception as e:
            return Response(
                {"error": f"Failed to toggle deduction type mandatory status: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-deduction-type'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_create(self, request):
        """Bulk create deduction types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if not isinstance(request.data, list):
                return Response(
                    {"error": "Expected a list of deduction type data"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            created_deduction_types = []
            errors = []

            with transaction.atomic():
                for i, deduction_type_data in enumerate(request.data):
                    serializer = DeductionTypeSerializer(data=deduction_type_data)

                    if serializer.is_valid():
                        deduction_type = serializer.save()
                        created_deduction_types.append(serializer.data)

                        # Log individual create actions
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='DeductionType',
                            record_id=str(deduction_type.id),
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
                            "error": "Some deduction types could not be created",
                            "created": created_deduction_types,
                            "errors": errors
                        },
                        status=status.HTTP_400_BAD_REQUEST
                    )

                return Response(
                    {
                        "message": f"Successfully created {len(created_deduction_types)} deduction types",
                        "created": created_deduction_types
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
                {"error": f"Failed to bulk create deduction types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['update'])
    @action(detail=False, methods=['patch'])
    def bulk_update_status(self, request):
        """Bulk update active status of deduction types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            deduction_type_ids = request.data.get('deduction_type_ids', [])
            is_active = request.data.get('is_active', True)

            if not deduction_type_ids:
                return Response(
                    {"error": "deduction_type_ids is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            updated_count = 0

            with transaction.atomic():
                for deduction_type_id in deduction_type_ids:
                    try:
                        deduction_type = DeductionType.objects.get(pk=deduction_type_id)
                        old_data = DeductionTypeSerializer(deduction_type).data

                        deduction_type.is_active = is_active
                        deduction_type.save()

                        new_data = DeductionTypeSerializer(deduction_type).data
                        changes = self._get_changes(old_data, new_data)

                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='DeductionType',
                            record_id=str(deduction_type_id),
                            changes=changes
                        )

                        updated_count += 1

                    except DeductionType.DoesNotExist:
                        continue

                return Response(
                    {
                        "message": f"Successfully updated {updated_count} deduction types",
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
                {"error": f"Failed to bulk update deduction types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-deduction-type'],['update'])
    @action(detail=False, methods=['patch'])
    def bulk_update_mandatory_status(self, request):
        """Bulk update mandatory status of deduction types"""
        try:
            # Handle invalid JSON data
            if not hasattr(request, 'data') or request.data is None:
                return Response(
                    {"error": "Invalid data format"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            deduction_type_ids = request.data.get('deduction_type_ids', [])
            is_mandatory = request.data.get('is_mandatory', True)

            if not deduction_type_ids:
                return Response(
                    {"error": "deduction_type_ids is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            updated_count = 0

            with transaction.atomic():
                for deduction_type_id in deduction_type_ids:
                    try:
                        deduction_type = DeductionType.objects.get(pk=deduction_type_id)
                        old_data = DeductionTypeSerializer(deduction_type).data

                        deduction_type.is_mandatory = is_mandatory
                        deduction_type.save()

                        new_data = DeductionTypeSerializer(deduction_type).data
                        changes = self._get_changes(old_data, new_data)

                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='DeductionType',
                            record_id=str(deduction_type_id),
                            changes=changes
                        )

                        updated_count += 1

                    except DeductionType.DoesNotExist:
                        continue

                return Response(
                    {
                        "message": f"Successfully updated {updated_count} deduction types",
                        "updated_count": updated_count,
                        "is_mandatory": is_mandatory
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
                {"error": f"Failed to bulk update deduction types: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )