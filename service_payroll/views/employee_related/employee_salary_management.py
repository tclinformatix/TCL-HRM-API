from datetime import datetime

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from manage_permissions.manage_permission_decorators import require_permission

class EmployeeSalaryManagementViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Advanced operations for employee salary management including salary calculations and reports.
    """
    permission_classes = [IsAuthenticated]

    @require_permission(['employee-salary-management'],['view'])
    @action(detail=False, methods=['get'])
    def get_employee_salary_breakdown(self, request):
        """Get complete salary breakdown for an employee"""
        employee_id = request.query_params.get('employee_id')
        calculation_date = request.query_params.get('date')

        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            if calculation_date:
                calc_date = datetime.strptime(calculation_date, '%Y-%m-%d').date()
            else:
                calc_date = timezone.now().date()

            # Get current salary structure
            salary_assignment = EmployeeSalaryStructure.objects.filter(
                employee_id=employee_id,
                effective_from__lte=calc_date,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=calc_date)
            ).first()

            if not salary_assignment:
                return Response(
                    {"error": "No active salary structure found for this employee"},
                    status=status.HTTP_404_NOT_FOUND
                )

            # Get active allowances
            allowances = EmployeeAllowance.objects.filter(
                employee_id=employee_id,
                effective_from__lte=calc_date,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=calc_date)
            )

            # Get active deductions
            deductions = EmployeeDeduction.objects.filter(
                employee_id=employee_id,
                effective_from__lte=calc_date,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=calc_date)
            )

            # Calculate breakdown
            base_salary = salary_assignment.salary_amount
            total_allowances = sum(allowance.amount if allowance.amount>0 else allowance.allowance_type.default_amount for allowance in allowances)
            total_deductions = sum(deduction.amount if deduction.amount>0 else deduction.deduction_type.default_amount for deduction in deductions)
            gross_salary = base_salary + total_allowances
            net_salary = gross_salary - total_deductions

            breakdown = {
                'employee_id': employee_id,
                'calculation_date': calc_date.isoformat(),
                'salary_structure': {
                    'id': salary_assignment.salary_structure.id,
                    'name': salary_assignment.salary_structure.structure_name,
                    'effective_from': salary_assignment.effective_from.isoformat(),
                    'effective_to': salary_assignment.effective_to.isoformat() if salary_assignment.effective_to else None,
                },
                'base_salary': float(base_salary),
                'allowances': [
                    {
                        'id': allowance.id,
                        'type': "Overridden" if allowance.amount > 0 else allowance.allowance_type.allowance_name,
                        'amount': float(allowance.amount) if allowance.amount>0 else float(allowance.allowance_type.default_amount)
                    } for allowance in allowances
                ],
                'deductions': [
                    {
                        'id': deduction.id,
                        'type': "Overridden" if deduction.amount else deduction.deduction_type.deduction_name,
                        'amount': float(deduction.amount) if deduction.amount>0 else float(deduction.deduction_type.default_amount)
                    } for deduction in deductions
                ],
                'totals': {
                    'total_allowances': float(total_allowances),
                    'total_deductions': float(total_deductions),
                    'gross_salary': float(gross_salary),
                    'net_salary': float(net_salary)
                }
            }

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryManagement',
                record_id=f'breakdown_{employee_id}',
                changes={'action': 'get_employee_salary_breakdown'}
            )

            return Response(breakdown)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-salary-management','employee-salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def get_employees_without_salary_structure(self, request):
        """Get employees who don't have active salary structure assignments"""
        company_id = request.query_params.get('company_id')

        try:
            today = timezone.now().date()

            # Get employees with active salary structures
            employees_with_structures = EmployeeSalaryStructure.objects.filter(
                effective_from__lte=today,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
            ).values_list('employee_id', flat=True)

            # Get employees without structures
            employees_query = EmployeeBasicInformation.objects.filter(
                employee_status='Active'
            ).exclude(employee_id__in=employees_with_structures)

            if company_id:
                employees_query = employees_query.filter(employee_company_id=company_id)

            serializer = EmployeeListSerializer(employees_query, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryManagement',
                record_id='employees_without_structures',
                changes={'action': 'get_employees_without_salary_structure'}
            )

            return Response({
                'employees': serializer.data,
                'count': len(serializer.data)
            })

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-salary-management','employee-salary-structures'],['create'])
    @action(detail=False, methods=['post'])
    def assign_salary_structure_to_employees(self, request):
        """Bulk assign salary structure to multiple employees"""
        employee_ids = request.data.get('employee_ids', [])
        salary_structure_id = request.data.get('salary_structure_id')
        effective_from = request.data.get('effective_from')
        custom_base_salary = request.data.get('custom_base_salary')

        if not employee_ids or not salary_structure_id or not effective_from:
            return Response(
                {"error": "employee_ids, salary_structure_id, and effective_from are required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            effective_from_date = datetime.strptime(effective_from, '%Y-%m-%d').date()
            salary_structure = get_object_or_404(SalaryStructure, pk=salary_structure_id)

            created_assignments = []
            errors = []

            with transaction.atomic():
                for employee_id in employee_ids:
                    try:
                        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)

                        # Check for overlapping assignments
                        overlapping = EmployeeSalaryStructure.objects.filter(
                            employee_id=employee_id,
                            is_active=True,
                            effective_from__lte=effective_from_date,
                        ).filter(
                            models.Q(effective_to__isnull=True) |
                            models.Q(effective_to__gte=effective_from_date)
                        )

                        if overlapping.exists():
                            errors.append({
                                'employee_id': employee_id,
                                'error': 'Overlapping salary structure assignment exists'
                            })
                            continue

                        assignment = EmployeeSalaryStructure.objects.create(
                            employee=employee,
                            salary_structure=salary_structure,
                            effective_from=effective_from_date,
                            custom_base_salary=Decimal(custom_base_salary) if custom_base_salary else None,
                            is_active=True
                        )

                        created_assignments.append({
                            'id': assignment.id,
                            'employee_id': employee_id,
                            'salary_structure_id': salary_structure_id,
                            'effective_from': effective_from
                        })

                    except EmployeeBasicInformation.DoesNotExist:
                        errors.append({
                            'employee_id': employee_id,
                            'error': 'Employee not found'
                        })

                if errors and not created_assignments:
                    transaction.set_rollback(True)
                    return Response(
                        {"error": "No assignments could be created", "details": errors},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                # Log the bulk action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeSalaryStructure',
                    record_id='bulk_assign',
                    changes={
                        'action': 'assign_salary_structure_to_employees',
                        'assignments_created': len(created_assignments),
                        'errors': len(errors),
                        'assignments': created_assignments,
                        'errors_detail': errors
                    }
                )

                return Response({
                    'message': f'Successfully created {len(created_assignments)} assignments',
                    'assignments': created_assignments,
                    'errors': errors
                }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)