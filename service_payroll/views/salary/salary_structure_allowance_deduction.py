from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from manage_permissions.manage_permission_decorators import require_permission


class SalaryStructureAllowanceDeductionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structure allowances and deductions.
    Since we removed the through models, this now manages the M2M relationships directly.
    """
    permission_classes = [IsAuthenticated]

    # ==================== ALLOWANCE MANAGEMENT ====================

    @require_permission(['salary-allowance-deduction'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_structure_allowances(self, request):
        """Fetch allowances for a specific salary structure"""
        structure_id = request.query_params.get('structure_id')
        if not structure_id:
            return Response({"error": "structure_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            allowances = salary_structure.allowances.all()
            serializer = AllowanceTypeBasicSerializer(allowances, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=f'allowances_structure_{structure_id}'
            )

            return Response({
                'structure_id': structure_id,
                'structure_name': salary_structure.structure_name,
                'allowances': serializer.data,
                'allowances_count': allowances.count()
            })
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-allowance-deduction'],['update'])
    @action(detail=False, methods=['post'])
    def add_allowance_to_structure(self, request):
        """Add an allowance to a salary structure"""
        structure_id = request.data.get('structure_id')
        allowance_id = request.data.get('allowance_id')
        
        if not structure_id or not allowance_id:
            return Response(
                {"error": "Both structure_id and allowance_id are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            allowance_type = get_object_or_404(AllowanceType, pk=allowance_id)

            # Validate that allowance belongs to the same company
            if allowance_type.company != salary_structure.company:
                return Response(
                    {"error": "Allowance must belong to the same company as the salary structure"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Check if allowance is already added
            if salary_structure.allowances.filter(id=allowance_id).exists():
                return Response(
                    {"error": "Allowance is already added to this salary structure"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Add the allowance to the structure
                salary_structure.allowances.add(allowance_type)

                # Log the action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=f'allowance_added_{structure_id}_{allowance_id}',
                    changes={
                        'structure_id': structure_id,
                        'allowance_id': allowance_id,
                        'allowance_name': allowance_type.allowance_name,
                        'action': 'allowance_added'
                    }
                )

                return Response({
                    'message': f'Allowance "{allowance_type.allowance_name}" added to structure "{salary_structure.structure_name}"',
                    'structure_id': structure_id,
                    'allowance_id': allowance_id
                }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-allowance-deduction'],['delete'])
    @action(detail=False, methods=['delete'])
    def remove_allowance_from_structure(self, request):
        """Remove an allowance from a salary structure"""
        structure_id = request.data.get('structure_id')
        allowance_id = request.data.get('allowance_id')
        
        if not structure_id or not allowance_id:
            return Response(
                {"error": "Both structure_id and allowance_id are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            allowance_type = get_object_or_404(AllowanceType, pk=allowance_id)

            # Check if allowance is actually in the structure
            if not salary_structure.allowances.filter(id=allowance_id).exists():
                return Response(
                    {"error": "Allowance is not in this salary structure"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Remove the allowance from the structure
                salary_structure.allowances.remove(allowance_type)

                # Log the action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructure',
                    record_id=f'allowance_removed_{structure_id}_{allowance_id}',
                    changes={
                        'structure_id': structure_id,
                        'allowance_id': allowance_id,
                        'allowance_name': allowance_type.allowance_name,
                        'action': 'allowance_removed'
                    }
                )

                return Response({
                    'message': f'Allowance "{allowance_type.allowance_name}" removed from structure "{salary_structure.structure_name}"'
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ==================== DEDUCTION MANAGEMENT ====================

    @require_permission(['salary-allowance-deduction'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_structure_deductions(self, request):
        """Fetch deductions for a specific salary structure"""
        structure_id = request.query_params.get('structure_id')
        if not structure_id:
            return Response({"error": "structure_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            deductions = salary_structure.deductions.all()
            serializer = DeductionTypeBasicSerializer(deductions, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=f'deductions_structure_{structure_id}'
            )

            return Response({
                'structure_id': structure_id,
                'structure_name': salary_structure.structure_name,
                'deductions': serializer.data,
                'deductions_count': deductions.count()
            })
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-allowance-deduction'],['update'])
    @action(detail=False, methods=['post'])
    def add_deduction_to_structure(self, request):
        """Add a deduction to a salary structure"""
        structure_id = request.data.get('structure_id')
        deduction_id = request.data.get('deduction_id')
        
        if not structure_id or not deduction_id:
            return Response(
                {"error": "Both structure_id and deduction_id are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            deduction_type = get_object_or_404(DeductionType, pk=deduction_id)

            # Validate that deduction belongs to the same company
            if deduction_type.company != salary_structure.company:
                return Response(
                    {"error": "Deduction must belong to the same company as the salary structure"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Check if deduction is already added
            if salary_structure.deductions.filter(id=deduction_id).exists():
                return Response(
                    {"error": "Deduction is already added to this salary structure"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Add the deduction to the structure
                salary_structure.deductions.add(deduction_type)

                # Log the action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=f'deduction_added_{structure_id}_{deduction_id}',
                    changes={
                        'structure_id': structure_id,
                        'deduction_id': deduction_id,
                        'deduction_name': deduction_type.deduction_name,
                        'action': 'deduction_added'
                    }
                )

                return Response({
                    'message': f'Deduction "{deduction_type.deduction_name}" added to structure "{salary_structure.structure_name}"',
                    'structure_id': structure_id,
                    'deduction_id': deduction_id
                }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-allowance-deduction'],['delete'])
    @action(detail=False, methods=['delete'])
    def remove_deduction_from_structure(self, request):
        """Remove a deduction from a salary structure"""
        structure_id = request.data.get('structure_id')
        deduction_id = request.data.get('deduction_id')
        
        if not structure_id or not deduction_id:
            return Response(
                {"error": "Both structure_id and deduction_id are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            deduction_type = get_object_or_404(DeductionType, pk=deduction_id)

            # Check if deduction is actually in the structure
            if not salary_structure.deductions.filter(id=deduction_id).exists():
                return Response(
                    {"error": "Deduction is not in this salary structure"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Remove the deduction from the structure
                salary_structure.deductions.remove(deduction_type)

                # Log the action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructure',
                    record_id=f'deduction_removed_{structure_id}_{deduction_id}',
                    changes={
                        'structure_id': structure_id,
                        'deduction_id': deduction_id,
                        'deduction_name': deduction_type.deduction_name,
                        'action': 'deduction_removed'
                    }
                )

                return Response({
                    'message': f'Deduction "{deduction_type.deduction_name}" removed from structure "{salary_structure.structure_name}"'
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ==================== BULK OPERATIONS ====================

    @require_permission(['salary-allowance-deduction'],['update'])
    @action(detail=False, methods=['post'])
    def bulk_update_allowances(self, request):
        """Bulk update allowances for a salary structure"""
        structure_id = request.data.get('structure_id')
        allowance_ids = request.data.get('allowance_ids', [])
        
        if not structure_id:
            return Response(
                {"error": "structure_id is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)

            # Validate all allowances exist and belong to the same company
            if allowance_ids:
                allowances = AllowanceType.objects.filter(id__in=allowance_ids)
                
                if allowances.count() != len(allowance_ids):
                    return Response(
                        {"error": "Some allowance IDs are invalid"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                invalid_allowances = allowances.exclude(company=salary_structure.company)
                if invalid_allowances.exists():
                    return Response(
                        {"error": "All allowances must belong to the same company as the salary structure"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            with transaction.atomic():
                # Get old allowances for logging
                old_allowances = list(salary_structure.allowances.values_list('id', flat=True))
                
                # Set new allowances
                salary_structure.allowances.set(allowance_ids)

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=f'bulk_allowances_update_{structure_id}',
                    changes={
                        'structure_id': structure_id,
                        'old_allowances': old_allowances,
                        'new_allowances': allowance_ids,
                        'action': 'bulk_allowances_update'
                    }
                )

                return Response({
                    'message': f'Allowances updated for structure "{salary_structure.structure_name}"',
                    'structure_id': structure_id,
                    'allowances_count': len(allowance_ids)
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-allowance-deduction'],['update'])
    @action(detail=False, methods=['post'])
    def bulk_update_deductions(self, request):
        """Bulk update deductions for a salary structure"""
        structure_id = request.data.get('structure_id')
        deduction_ids = request.data.get('deduction_ids', [])
        
        if not structure_id:
            return Response(
                {"error": "structure_id is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)

            # Validate all deductions exist and belong to the same company
            if deduction_ids:
                deductions = DeductionType.objects.filter(id__in=deduction_ids)
                
                if deductions.count() != len(deduction_ids):
                    return Response(
                        {"error": "Some deduction IDs are invalid"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                invalid_deductions = deductions.exclude(company=salary_structure.company)
                if invalid_deductions.exists():
                    return Response(
                        {"error": "All deductions must belong to the same company as the salary structure"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            with transaction.atomic():
                # Get old deductions for logging
                old_deductions = list(salary_structure.deductions.values_list('id', flat=True))
                
                # Set new deductions
                salary_structure.deductions.set(deduction_ids)

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=f'bulk_deductions_update_{structure_id}',
                    changes={
                        'structure_id': structure_id,
                        'old_deductions': old_deductions,
                        'new_deductions': deduction_ids,
                        'action': 'bulk_deductions_update'
                    }
                )

                return Response({
                    'message': f'Deductions updated for structure "{salary_structure.structure_name}"',
                    'structure_id': structure_id,
                    'deductions_count': len(deduction_ids)
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    # ==================== UTILITY ENDPOINTS ====================

    @require_permission(['salary-allowance-deduction'],['view'])
    @action(detail=False, methods=['get'])
    def get_available_allowances(self, request):
        """Get available allowance types for a company"""
        company_id = request.query_params.get('company_id')
        structure_id = request.query_params.get('structure_id')
        
        if not company_id:
            return Response({"error": "company_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            # Get all active allowances for the company
            allowances = AllowanceType.objects.filter(
                company_id=company_id,
                is_active=True
            )

            # If structure_id is provided, exclude allowances already in the structure
            if structure_id:
                try:
                    salary_structure = SalaryStructure.objects.get(pk=structure_id)
                    existing_allowance_ids = salary_structure.allowances.values_list('id', flat=True)
                    allowances = allowances.exclude(id__in=existing_allowance_ids)
                except SalaryStructure.DoesNotExist:
                    pass

            serializer = AllowanceTypeListSerializer(allowances, many=True)
            return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-allowance-deduction'],['view'])
    @action(detail=False, methods=['get'])
    def get_available_deductions(self, request):
        """Get available deduction types for a company"""
        company_id = request.query_params.get('company_id')
        structure_id = request.query_params.get('structure_id')
        
        if not company_id:
            return Response({"error": "company_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            # Get all active deductions for the company
            deductions = DeductionType.objects.filter(
                company_id=company_id,
                is_active=True
            )

            # If structure_id is provided, exclude deductions already in the structure
            if structure_id:
                try:
                    salary_structure = SalaryStructure.objects.get(pk=structure_id)
                    existing_deduction_ids = salary_structure.deductions.values_list('id', flat=True)
                    deductions = deductions.exclude(id__in=existing_deduction_ids)
                except SalaryStructure.DoesNotExist:
                    pass

            serializer = DeductionTypeListSerializer(deductions, many=True)
            return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-allowance-deduction'],['view'])
    @action(detail=False, methods=['get'])
    def get_structure_summary(self, request):
        """Get complete summary of a salary structure including allowances and deductions"""
        structure_id = request.query_params.get('structure_id')
        
        if not structure_id:
            return Response({"error": "structure_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=structure_id)
            
            # Use the detailed serializer that includes allowances and deductions
            serializer = SalaryStructureDetailSerializer(salary_structure)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=f'summary_{structure_id}'
            )

            return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)