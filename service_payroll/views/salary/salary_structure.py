from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission
from employee.serializers import EmployeeBasicInformationSerializer


class SalaryStructureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structures.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryStructure.objects.filter(company__in=companies).select_related('company', 'salary_grade').all()
    
    
    @require_permission(['salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all_employees(self, request):
        """Fetch all employees"""
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        queryset = EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
        company_id = request.query_params.get('company_id')

        if company_id:
            try:
                company = Company.objects.get(pk=company_id)
                queryset = queryset.filter(employee_company=company).order_by('employee_id')
            except:
                queryset = queryset.order_by('employee_id')
                pass

        serializer = EmployeeBasicInformationSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeBasicInformation',
            record_id='all'
        )
        
        return Response(serializer.data)

    @require_permission(['salary-allowance-deduction','salary-structures','employee-salary-management', 'salary-increment-approval'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary structures"""
        queryset = self.get_queryset(request)
        serializer = SalaryStructureSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryStructure',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['salary-allowance-deduction','salary-structures'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_salary_structure(self, request, pk=None):
        """Fetch a single salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)
            serializer = SalaryStructureDetailSerializer(salary_structure)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['create'])
    @action(detail=False, methods=['post'])
    def create_salary_structure(self, request):
        """Create a new salary structure"""
        serializer = SalaryStructureSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                salary_structure = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=str(salary_structure.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-structures'],['update'])
    @action(detail=True, methods=['put'])
    def update_salary_structure(self, request, pk=None):
        """Update a salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)

            # Get old data for change tracking
            old_data = SalaryStructureSerializer(salary_structure).data

            serializer = SalaryStructureSerializer(salary_structure, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryStructure',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_salary_structure(self, request, pk=None):
        """Delete a salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)

            # Get data for logging before deleting
            salary_structure_data = SalaryStructureSerializer(salary_structure).data

            with transaction.atomic():
                salary_structure.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes=salary_structure_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def get_related_data(self, request):
        """Get related data for salary structure creation/editing"""
        try:
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            company_ids = [pk.pk for pk in companies]
            # Get companies
            companies = Company.objects.filter(status='ACTIVE',pk__in=company_ids)
            companies_data = CompanyListSerializer(companies, many=True).data

            # Get salary grades
            salary_grades = SalaryGrade.objects.filter(is_active=True)
            salary_grades_data = SalaryGradeListSerializer(salary_grades, many=True).data

            data = {
                'companies': companies_data,
                'salary_grades': salary_grades_data,
            }

            return Response(data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

    @require_permission(['salary-structures'],['view'])
    @action(detail=True, methods=['get'], url_path='get-employees', url_name='employees')
    def get_salary_structure_employees(self, request, pk=None):
        """Get all employees with a specific salary structure."""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)
            
            assignments = EmployeeSalaryStructure.objects.filter(
                salary_structure=salary_structure,
                is_active=True
            ).select_related('employee', 'employee__employee_department', 'employee__employee_company')
            
            employees_data = []
            for assignment in assignments:
                emp = assignment.employee
                employees_data.append({
                    'assignment_id': assignment.id,
                    'employee_id': emp.employee_id,
                    'full_name': emp.employee_full_name(),
                    'department': emp.employee_department.name if emp.employee_department else None,
                    'status': emp.employee_status,
                    'effective_from': assignment.effective_from,
                    'effective_to': assignment.effective_to,
                    'salary_amount': str(assignment.salary_amount)
                })
            
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure, EmployeeSalaryStructure',
                record_id=pk
            )
            
            return Response({
                'salary_structure': {
                    'id': salary_structure.id,
                    'structure_name': salary_structure.structure_name,
                    'company': salary_structure.company.name
                },
                'total_employees': len(employees_data),
                'employees': employees_data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)


    @require_permission(['salary-structures'],['assign'])
    @action(detail=False, methods=['post'], url_path='bulk-assign-employees', url_name='bulk-assign-employees')
    def bulk_assign_employees_to_structure(self, request):
        """Bulk assign salary structure to multiple employees."""
        from decimal import Decimal, InvalidOperation
        from django.db import models
        
        employee_ids = request.data.get('employee_ids', [])
        salary_structure_id = request.data.get('salary_structure_id')
        effective_from = request.data.get('effective_from')
        custom_base_salary = request.data.get('custom_base_salary')
        custom_hourly_rate = request.data.get('custom_hourly_rate')
        
        if not employee_ids or not salary_structure_id or not effective_from:
            return Response({
                'error': 'employee_ids, salary_structure_id and effective_from are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                salary_structure = get_object_or_404(SalaryStructure, pk=salary_structure_id)
                
                employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
                
                if employees.count() != len(employee_ids):
                    return Response({
                        'error': 'Some employees were not found'
                    }, status=status.HTTP_404_NOT_FOUND)
                
                try:
                    effective_from_date = datetime.strptime(effective_from, '%Y-%m-%d').date()
                except ValueError:
                    return Response({
                        'error': 'Invalid date format. Use YYYY-MM-DD'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                # Clean up and convert custom salary values
                cleaned_base_salary = None
                cleaned_hourly_rate = None
                
                if custom_base_salary not in [None, '', 'null', 'undefined']:
                    try:
                        cleaned_base_salary = Decimal(str(custom_base_salary))
                    except (InvalidOperation, ValueError):
                        cleaned_base_salary = None
                
                if custom_hourly_rate not in [None, '', 'null', 'undefined']:
                    try:
                        cleaned_hourly_rate = Decimal(str(custom_hourly_rate))
                    except (InvalidOperation, ValueError):
                        cleaned_hourly_rate = None
                
                assigned_employees = []
                for employee in employees:
                    if salary_structure.company != employee.employee_company:
                        continue
                    
                    # Delete ALL existing assignments for this employee
                    EmployeeSalaryStructure.objects.filter(employee=employee).delete()
                    
                    # Create new assignment
                    assignment = EmployeeSalaryStructure(
                        employee=employee,
                        salary_structure=salary_structure,
                        effective_from=effective_from_date,
                        custom_base_salary=cleaned_base_salary,
                        custom_hourly_rate=cleaned_hourly_rate,
                        is_active=True
                    )
                    models.Model.save(assignment)  # Bypass custom save/clean validation
                    
                    assigned_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'salary_structure': salary_structure.structure_name,
                        'effective_from': str(effective_from_date),
                        'salary_amount': str(assignment.salary_amount)
                    })
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeSalaryStructure',
                    record_id='Multiple',
                    changes={
                        'assigned_employees': assigned_employees
                    }
                )
                
                return Response({
                    'message': f'Successfully assigned {salary_structure.structure_name} to {len(assigned_employees)} employees',
                    'assigned_employees': assigned_employees
                }, status=status.HTTP_201_CREATED)
                
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)


    @require_permission(['salary-structures'],['delete'])
    @action(detail=False, methods=['post'], url_path='bulk-remove-employees', url_name='bulk-remove-employees')
    def bulk_remove_employees_from_structure(self, request):
        """Bulk remove employees from salary structure."""
        assignment_ids = request.data.get('assignment_ids', [])
        effective_to = request.data.get('effective_to')
        
        if not assignment_ids:
            return Response({
                'error': 'assignment_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                assignments = EmployeeSalaryStructure.objects.filter(id__in=assignment_ids, is_active=True)
                
                if assignments.count() != len(assignment_ids):
                    return Response({
                        'error': 'Some assignments were not found or already inactive'
                    }, status=status.HTTP_404_NOT_FOUND)
                
                effective_to_date = None
                if effective_to:
                    try:
                        effective_to_date = datetime.strptime(effective_to, '%Y-%m-%d').date()
                    except ValueError:
                        return Response({
                            'error': 'Invalid date format. Use YYYY-MM-DD'
                        }, status=status.HTTP_400_BAD_REQUEST)
                
                removed_employees = []
                for assignment in assignments:
                    if effective_to_date:
                        if effective_to_date < assignment.effective_from:
                            continue
                        assignment.effective_to = effective_to_date
                        assignment.is_active = False
                        assignment.save()
                    else:
                        assignment.delete()
                    
                    removed_employees.append({
                        'employee_id': assignment.employee.employee_id,
                        'name': assignment.employee.employee_full_name(),
                        'salary_structure': assignment.salary_structure.structure_name,
                        'action': 'deactivated' if effective_to_date else 'deleted'
                    })
                
                self.log_action(
                    request=request,
                    action='DELETE' if not effective_to_date else 'UPDATE',
                    model_name='EmployeeSalaryStructure',
                    record_id='Multiple',
                    changes={
                        'removed_employees': removed_employees
                    }
                )
                
                return Response({
                    'message': f'Successfully removed {len(removed_employees)} employees from salary structures',
                    'removed_employees': removed_employees
                }, status=status.HTTP_200_OK)
                
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)