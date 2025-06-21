from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.utils.utils_salary_structure import SalaryStructureUtils, PayrollCalculationUtils, \
    SalaryStructureValidator


class SalaryStructureAdvancedViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Advanced operations for salary structures including copying, calculations, and bulk operations.
    """
    permission_classes = [IsAuthenticated]

    @action(detail=True, methods=['post'])
    def copy_structure(self, request, pk=None):
        """Copy an existing salary structure with all its components"""
        try:
            source_structure = get_object_or_404(SalaryStructure, pk=pk)

            # Get parameters from request
            new_name = request.data.get('new_name')
            company_id = request.data.get('company_id')
            copy_allowances = request.data.get('copy_allowances', True)
            copy_deductions = request.data.get('copy_deductions', True)

            if not new_name:
                return Response(
                    {"error": "new_name is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get company if company_id is provided
            company = None
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                except Company.DoesNotExist:
                    return Response(
                        {"error": "Company not found"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Check if structure with same name exists
            target_company = company or source_structure.company
            if SalaryStructure.objects.filter(
                    company=target_company,
                    structure_name=new_name
            ).exists():
                return Response(
                    {"error": "A salary structure with this name already exists"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():

                # Copy the structure
                new_structure = SalaryStructureUtils.copy_salary_structure(
                    source_structure=source_structure,
                    new_name=new_name,
                    company=company,
                    copy_allowances=copy_allowances,
                    copy_deductions=copy_deductions
                )

                # Log the action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=str(new_structure.id),
                    changes={
                        'action': 'copy_structure',
                        'source_structure_id': source_structure.id,
                        'new_name': new_name,
                        'copy_allowances': copy_allowances,
                        'copy_deductions': copy_deductions
                    }
                )

                # Return the new structure
                serializer = SalaryStructureDetailSerializer(new_structure)
                return Response(serializer.data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['get'])
    def calculate_salary_breakdown(self, request, pk=None):
        """Calculate detailed salary breakdown for a structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)

            # Get custom base salary if provided
            custom_base_salary = request.query_params.get('base_salary')
            if custom_base_salary:
                try:
                    custom_base_salary = Decimal(custom_base_salary)
                except:
                    return Response(
                        {"error": "Invalid base_salary value"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Calculate breakdown
            breakdown = PayrollCalculationUtils.get_salary_breakdown_for_employee(
                structure=structure,
                custom_base_salary=custom_base_salary
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'calculate_salary_breakdown'}
            )

            return Response(breakdown)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['get'])
    def validate_structure(self, request, pk=None):
        """Validate if a salary structure is complete and ready for use"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)

            # Validate structure
            validation_result = SalaryStructureValidator.validate_structure_completeness(structure)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'validate_structure'}
            )

            return Response(validation_result)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['put'])
    def bulk_update_allowances(self, request, pk=None):
        """Bulk update allowances for a salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            allowances_data = request.data.get('allowances', [])

            if not isinstance(allowances_data, list):
                return Response(
                    {"error": "allowances must be a list"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Bulk update allowances
                new_allowances = SalaryStructureUtils.bulk_update_allowances(
                    structure=structure,
                    allowances_data=allowances_data
                )

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'bulk_update_allowances',
                        'allowances_count': len(new_allowances),
                        'allowances_data': allowances_data
                    }
                )

                # Return updated structure
                serializer = SalaryStructureDetailSerializer(structure)
                return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def bulk_update_deductions(self, request, pk=None):
        """Bulk update deductions for a salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            deductions_data = request.data.get('deductions', [])

            if not isinstance(deductions_data, list):
                return Response(
                    {"error": "deductions must be a list"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Bulk update deductions
                new_deductions = SalaryStructureUtils.bulk_update_deductions(
                    structure=structure,
                    deductions_data=deductions_data
                )

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'bulk_update_deductions',
                        'deductions_count': len(new_deductions),
                        'deductions_data': deductions_data
                    }
                )

                # Return updated structure
                serializer = SalaryStructureDetailSerializer(structure)
                return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'])
    def compare_structures(self, request):
        """Compare multiple salary structures"""
        try:
            structure_ids = request.data.get('structure_ids', [])
            custom_base_salary = request.data.get('base_salary')

            if not structure_ids or len(structure_ids) < 2:
                return Response(
                    {"error": "At least 2 structure IDs are required for comparison"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if custom_base_salary:
                try:
                    custom_base_salary = Decimal(custom_base_salary)
                except:
                    return Response(
                        {"error": "Invalid base_salary value"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Get structures and calculate breakdowns
            comparison_data = []

            for structure_id in structure_ids:
                try:
                    structure = SalaryStructure.objects.get(pk=structure_id)
                    breakdown = PayrollCalculationUtils.get_salary_breakdown_for_employee(
                        structure=structure,
                        custom_base_salary=custom_base_salary
                    )

                    comparison_data.append({
                        'structure_id': structure.id,
                        'structure_name': structure.structure_name,
                        'company_name': structure.company.name,
                        'breakdown': breakdown
                    })

                except SalaryStructure.DoesNotExist:
                    return Response(
                        {"error": f"Salary structure with ID {structure_id} not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id='comparison',
                changes={
                    'action': 'compare_structures',
                    'structure_ids': structure_ids,
                    'custom_base_salary': str(custom_base_salary) if custom_base_salary else None
                }
            )

            return Response({
                'comparison': comparison_data,
                'base_salary_used': str(custom_base_salary) if custom_base_salary else 'structure_default'
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def get_company_structures_summary(self, request):
        """Get summary of all salary structures for a company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            structures = SalaryStructure.objects.filter(company_id=company_id).select_related('salary_grade')

            summary_data = []
            for structure in structures:
                breakdown = SalaryStructureUtils.calculate_net_salary(structure)
                summary_data.append({
                    'id': structure.id,
                    'structure_name': structure.structure_name,
                    'salary_grade': structure.salary_grade.grade_name if structure.salary_grade else None,
                    'base_salary': structure.base_salary,
                    'gross_salary': breakdown['gross_salary'],
                    'net_salary': breakdown['net_salary'],
                    'allowances_count': structure.salarystructureallowance_set.count(),
                    'deductions_count': structure.salarystructurededuction_set.count(),
                    'is_active': structure.is_active,
                    'created_at': structure.created_at
                })

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=f'company_{company_id}',
                changes={'action': 'get_company_structures_summary'}
            )

            return Response({
                'company_id': company_id,
                'structures': summary_data,
                'total_structures': len(summary_data)
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
