from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from decimal import Decimal

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from business_company.models import Company
from manage_permissions.manage_permission_decorators import require_permission



class SalaryStructureAdvancedViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Advanced operations for salary structures including copying, calculations, and bulk operations.
    """
    permission_classes = [IsAuthenticated]

    def _copy_salary_structure(self, source_structure, new_name, company=None, copy_allowances=True, copy_deductions=True):
        """Helper method to copy a salary structure"""
        target_company = company or source_structure.company
        
        # Create new structure
        new_structure = SalaryStructure.objects.create(
            company=target_company,
            structure_name=new_name,
            salary_grade=source_structure.salary_grade if company is None else None,  # Don't copy grade if different company
            base_salary=source_structure.base_salary,
            is_active=source_structure.is_active,
            description=f"Copied from {source_structure.structure_name}"
        )
        
        # Copy allowances if requested and company allows
        if copy_allowances:
            if company is None:
                # Same company - copy all allowances
                new_structure.allowances.set(source_structure.allowances.all())
            else:
                # Different company - only copy allowances that belong to target company
                compatible_allowances = source_structure.allowances.filter(company=target_company)
                new_structure.allowances.set(compatible_allowances)
        
        # Copy deductions if requested and company allows
        if copy_deductions:
            if company is None:
                # Same company - copy all deductions
                new_structure.deductions.set(source_structure.deductions.all())
            else:
                # Different company - only copy deductions that belong to target company
                compatible_deductions = source_structure.deductions.filter(company=target_company)
                new_structure.deductions.set(compatible_deductions)
        
        return new_structure

    def _calculate_salary_breakdown(self, structure, custom_base_salary=None):
        """Helper method to calculate salary breakdown"""
        base_salary = custom_base_salary or structure.base_salary
        
        # Calculate allowances
        total_allowances = Decimal('0.00')
        allowance_details = []
        for allowance in structure.allowances.all():
            if allowance.calculation_type == 'FIXED':
                amount = allowance.default_amount
            elif allowance.calculation_type == 'PERCENTAGE':
                amount = (base_salary * allowance.default_amount) / 100
            else:
                amount = allowance.default_amount  # Default fallback
            
            total_allowances += amount
            allowance_details.append({
                'id': allowance.id,
                'name': allowance.allowance_name,
                'type': allowance.calculation_type,
                'amount': amount,
                'is_taxable': allowance.is_taxable
            })
        
        # Calculate deductions
        total_deductions = Decimal('0.00')
        deduction_details = []
        gross_salary = base_salary + total_allowances
        
        for deduction in structure.deductions.all():
            if deduction.calculation_type == 'FIXED':
                amount = deduction.default_amount
            elif deduction.calculation_type == 'PERCENTAGE':
                amount = (gross_salary * deduction.default_amount) / 100
            else:
                amount = deduction.default_amount  # Default fallback
            
            # Apply max deduction limit if set
            if deduction.max_deduction_amount and amount > deduction.max_deduction_amount:
                amount = deduction.max_deduction_amount
            
            total_deductions += amount
            deduction_details.append({
                'id': deduction.id,
                'name': deduction.deduction_name,
                'type': deduction.calculation_type,
                'category': deduction.category,
                'amount': amount
            })
        
        net_salary = gross_salary - total_deductions
        
        return {
            'base_salary': base_salary,
            'total_allowances': total_allowances,
            'gross_salary': gross_salary,
            'total_deductions': total_deductions,
            'net_salary': net_salary,
            'allowance_details': allowance_details,
            'deduction_details': deduction_details
        }

    def _validate_structure_completeness(self, structure):
        """Helper method to validate structure completeness"""
        validation_result = {
            'is_valid': True,
            'warnings': [],
            'errors': [],
            'recommendations': []
        }
        
        # Check basic requirements
        if not structure.structure_name or structure.structure_name.strip() == '':
            validation_result['errors'].append('Structure name is required')
            validation_result['is_valid'] = False
        
        if structure.base_salary <= 0:
            validation_result['errors'].append('Base salary must be greater than zero')
            validation_result['is_valid'] = False
        
        # Check allowances and deductions
        allowances_count = structure.allowances.count()
        deductions_count = structure.deductions.count()
        
        if allowances_count == 0:
            validation_result['warnings'].append('No allowances defined for this structure')
        
        if deductions_count == 0:
            validation_result['warnings'].append('No deductions defined for this structure')
        
        # Check for mandatory items
        mandatory_allowances = structure.allowances.filter(is_mandatory=True)
        mandatory_deductions = structure.deductions.filter(is_mandatory=True)
        
        if mandatory_allowances.count() < structure.company.allowance_types.filter(is_mandatory=True).count():
            validation_result['warnings'].append('Some mandatory allowances are missing')
        
        if mandatory_deductions.count() < structure.company.deduction_types.filter(is_mandatory=True).count():
            validation_result['warnings'].append('Some mandatory deductions are missing')
        
        # Check salary grade alignment
        if structure.salary_grade:
            if structure.base_salary < structure.salary_grade.min_salary:
                validation_result['warnings'].append(f'Base salary is below grade minimum ({structure.salary_grade.min_salary})')
            elif structure.base_salary > structure.salary_grade.max_salary:
                validation_result['warnings'].append(f'Base salary is above grade maximum ({structure.salary_grade.max_salary})')
        
        # Recommendations
        if allowances_count > 0 and deductions_count > 0:
            validation_result['recommendations'].append('Structure looks complete and ready for use')
        
        breakdown = self._calculate_salary_breakdown(structure)
        if breakdown['net_salary'] <= 0:
            validation_result['errors'].append('Net salary is zero or negative - check deductions')
            validation_result['is_valid'] = False
        
        return validation_result

    @require_permission(['salary-structures'],['create'])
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
                new_structure = self._copy_salary_structure(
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
                        'target_company_id': target_company.id,
                        'copy_allowances': copy_allowances,
                        'copy_deductions': copy_deductions
                    }
                )

                # Return the new structure
                serializer = SalaryStructureDetailSerializer(new_structure)
                return Response(serializer.data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-allowance-deduction','salary-structures'],['view','analysis'])
    @action(detail=True, methods=['get'])
    def calculate_salary_breakdown(self, request, pk=None):
        """Calculate detailed salary breakdown for a structure"""
        structure = get_object_or_404(SalaryStructure, pk=pk)

        # Get custom base salary if provided
        custom_base_salary = request.query_params.get('base_salary')
        if custom_base_salary:
            try:
                try:
                    custom_base_salary = Decimal(custom_base_salary)
                except Exception as e:
                    return Response(
                        {"error": "Invalid base_salary value"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                if custom_base_salary <= 0:
                    return Response(
                        {"error": "base_salary must be greater than zero"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except (ValueError, TypeError):
                return Response(
                    {"error": "Invalid base_salary value"},
                    status=status.HTTP_400_BAD_REQUEST
                )

        try:
            # Calculate breakdown
            breakdown = self._calculate_salary_breakdown(structure, custom_base_salary)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'calculate_salary_breakdown'}
            )

            return Response({
                'structure_id': structure.id,
                'structure_name': structure.structure_name,
                'calculation_base': 'custom' if custom_base_salary else 'default',
                'breakdown': breakdown
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-structures'],['analysis'])
    @action(detail=True, methods=['get'])
    def validate_structure(self, request, pk=None):
        """Validate if a salary structure is complete and ready for use"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)

            # Validate structure
            validation_result = self._validate_structure_completeness(structure)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'validate_structure'}
            )

            return Response({
                'structure_id': structure.id,
                'structure_name': structure.structure_name,
                'validation': validation_result
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['update'])
    @action(detail=True, methods=['put'])
    def bulk_update_allowances(self, request, pk=None):
        """Bulk update allowances for a salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            allowance_ids = request.data.get('allowance_ids', [])

            if not isinstance(allowance_ids, list):
                return Response(
                    {"error": "allowance_ids must be a list"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate allowances exist and belong to same company
            if allowance_ids:
                allowances = AllowanceType.objects.filter(id__in=allowance_ids)
                if allowances.count() != len(allowance_ids):
                    return Response(
                        {"error": "Some allowance IDs are invalid"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                invalid_allowances = allowances.exclude(company=structure.company)
                if invalid_allowances.exists():
                    return Response(
                        {"error": "All allowances must belong to the same company as the structure"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            with transaction.atomic():
                # Get old allowances for logging
                old_allowances = list(structure.allowances.values_list('id', flat=True))
                
                # Update allowances
                structure.allowances.set(allowance_ids)

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'bulk_update_allowances',
                        'old_allowances': old_allowances,
                        'new_allowances': allowance_ids,
                        'allowances_count': len(allowance_ids)
                    }
                )

                # Return updated structure
                serializer = SalaryStructureDetailSerializer(structure)
                return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-structures'],['update'])
    @action(detail=True, methods=['put'])
    def bulk_update_deductions(self, request, pk=None):
        """Bulk update deductions for a salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            deduction_ids = request.data.get('deduction_ids', [])

            if not isinstance(deduction_ids, list):
                return Response(
                    {"error": "deduction_ids must be a list"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate deductions exist and belong to same company
            if deduction_ids:
                deductions = DeductionType.objects.filter(id__in=deduction_ids)
                if deductions.count() != len(deduction_ids):
                    return Response(
                        {"error": "Some deduction IDs are invalid"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                invalid_deductions = deductions.exclude(company=structure.company)
                if invalid_deductions.exists():
                    return Response(
                        {"error": "All deductions must belong to the same company as the structure"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            with transaction.atomic():
                # Get old deductions for logging
                old_deductions = list(structure.deductions.values_list('id', flat=True))
                
                # Update deductions
                structure.deductions.set(deduction_ids)

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'bulk_update_deductions',
                        'old_deductions': old_deductions,
                        'new_deductions': deduction_ids,
                        'deductions_count': len(deduction_ids)
                    }
                )

                # Return updated structure
                serializer = SalaryStructureDetailSerializer(structure)
                return Response(serializer.data)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-structures'],['analysis'])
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
                    if custom_base_salary <= 0:
                        return Response(
                            {"error": "base_salary must be greater than zero"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                except (ValueError, TypeError):
                    return Response(
                        {"error": "Invalid base_salary value"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Get structures and calculate breakdowns
            comparison_data = []

            for structure_id in structure_ids:
                try:
                    structure = SalaryStructure.objects.get(pk=structure_id)
                    breakdown = self._calculate_salary_breakdown(structure, custom_base_salary)

                    comparison_data.append({
                        'structure_id': structure.id,
                        'structure_name': structure.structure_name,
                        'company_name': structure.company.name,
                        'is_active': structure.is_active,
                        'breakdown': breakdown
                    })

                except SalaryStructure.DoesNotExist:
                    return Response(
                        {"error": f"Salary structure with ID {structure_id} not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )

            # Calculate comparison summary
            net_salaries = [item['breakdown']['net_salary'] for item in comparison_data]
            comparison_summary = {
                'highest_net_salary': max(net_salaries),
                'lowest_net_salary': min(net_salaries),
                'average_net_salary': sum(net_salaries) / len(net_salaries),
                'difference_highest_lowest': max(net_salaries) - min(net_salaries)
            }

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
                'summary': comparison_summary,
                'base_salary_used': str(custom_base_salary) if custom_base_salary else 'structure_default'
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-structures'],['analysis'])
    @action(detail=False, methods=['get'])
    def get_company_structures_summary(self, request):
        """Get summary of all salary structures for a company"""
        try:
            company_id = request.query_params.get('company_id')
            include_inactive = request.query_params.get('include_inactive', 'false').lower() == 'true'
            
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get structures
            structures_query = SalaryStructure.objects.filter(company_id=company_id).select_related('salary_grade', 'company')
            if not include_inactive:
                structures_query = structures_query.filter(is_active=True)

            structures = structures_query.all()

            summary_data = []
            total_gross = Decimal('0.00')
            total_net = Decimal('0.00')
            
            for structure in structures:
                breakdown = self._calculate_salary_breakdown(structure)
                structure_data = {
                    'id': structure.id,
                    'structure_name': structure.structure_name,
                    'salary_grade': structure.salary_grade.grade_name if structure.salary_grade else None,
                    'base_salary': breakdown['base_salary'],
                    'gross_salary': breakdown['gross_salary'],
                    'net_salary': breakdown['net_salary'],
                    'allowances_count': structure.allowances.count(),
                    'deductions_count': structure.deductions.count(),
                    'is_active': structure.is_active,
                    'created_at': structure.created_at.isoformat()
                }
                summary_data.append(structure_data)
                
                if structure.is_active:
                    total_gross += breakdown['gross_salary']
                    total_net += breakdown['net_salary']

            # Calculate company-wide statistics
            active_structures = [s for s in summary_data if s['is_active']]
            company_stats = {
                'total_structures': len(summary_data),
                'active_structures': len(active_structures),
                'inactive_structures': len(summary_data) - len(active_structures),
                'average_gross_salary': total_gross / len(active_structures) if active_structures else 0,
                'average_net_salary': total_net / len(active_structures) if active_structures else 0,
                'total_gross_payroll': total_gross,
                'total_net_payroll': total_net
            }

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
                'statistics': company_stats
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['salary-structures'],['preview'])
    @action(detail=True, methods=['post'])
    def generate_payslip_preview(self, request, pk=None):
        """Generate a preview payslip for the salary structure"""
        try:
            structure = get_object_or_404(SalaryStructure, pk=pk)
            
            # Get custom base salary if provided
            custom_base_salary = request.data.get('base_salary')
            employee_name = request.data.get('employee_name', 'Sample Employee')
            
            if custom_base_salary:
                try:
                    custom_base_salary = Decimal(custom_base_salary)
                    if custom_base_salary <= 0:
                        return Response(
                            {"error": "base_salary must be greater than zero"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                except (ValueError, TypeError):
                    return Response(
                        {"error": "Invalid base_salary value"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Calculate breakdown
            breakdown = self._calculate_salary_breakdown(structure, custom_base_salary)
            
            # Generate payslip preview
            payslip_preview = {
                'header': {
                    'company_name': structure.company.name,
                    'employee_name': employee_name,
                    'structure_name': structure.structure_name,
                    'generated_date': timezone.now().date().isoformat()
                },
                'earnings': {
                    'base_salary': breakdown['base_salary'],
                    'allowances': breakdown['allowance_details'],
                    'total_allowances': breakdown['total_allowances'],
                    'gross_salary': breakdown['gross_salary']
                },
                'deductions': {
                    'deduction_details': breakdown['deduction_details'],
                    'total_deductions': breakdown['total_deductions']
                },
                'summary': {
                    'gross_salary': breakdown['gross_salary'],
                    'total_deductions': breakdown['total_deductions'],
                    'net_salary': breakdown['net_salary']
                }
            }

            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk,
                changes={'action': 'generate_payslip_preview'}
            )

            return Response(payslip_preview)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)