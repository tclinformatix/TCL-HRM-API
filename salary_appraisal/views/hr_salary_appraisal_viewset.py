from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from service_leave_management.audit_utils import AuditLogMixin
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from system_manager.utils.private_user_data import PrivateUserData
from notification.utils.service import notification_service
import os,json
from django.db.models import Q,Max
from ..models import (SalaryIncrementRequest,SalaryIncrementSignatoryLayer,
                      SalaryChangeHistory,SalaryAppraisal,CompanySalaryAppraisalSettings)
from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeBasicInformationSerializer
from ..serializer import (SalaryIncrementRequestSerializer)
from decimal import Decimal,ROUND_HALF_UP
from django.db import transaction
from django.utils import timezone
from django_celery_beat.models import PeriodicTask, CrontabSchedule
from datetime import datetime
from ..tasks import apply_salary_increment,apply_salary_appraisal
from business_company.models import Company,Designation,CompanyLocation,CompanyDepartment
from service_payroll.models import SalaryStructure,EmployeeSalaryStructure
from service_payroll.serializers import SalaryStructureSerializer,EmployeeSalaryStructureDetailSerializer
from manage_permissions.manage_permission_decorators import require_permission
from business_company.serializers import CompanySerializer,CompanyLocationSerializer,CompanyDepartmentSerializer,DesignationSerializer

SALARY_INCREMENT_REQUEST = 'SalaryIncrementRequest'

class HRSalaryAppraisalViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryIncrementRequest.objects.filter(company__in = companies,status__in = ['Pending','Approved','Rejected','Cancelled'])
    
    
    @require_permission(['hr-salary-appraisal'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def fetch_utils(self,request):
        try:

            companies, locations = PrivateUserData._get_user_company_and_location(request)
            departments = CompanyDepartment.objects.filter(company__in=companies,location__in=locations)
            designation = Designation.objects.filter(company__in=companies)
            employees = EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
            salary_structures = SalaryStructure.objects.filter(company__in=companies)
            
            company_data = CompanySerializer(companies,many=True).data
            location_data = CompanyLocationSerializer(locations,many=True).data
            department_data = CompanyDepartmentSerializer(departments,many=True).data
            designation_data = DesignationSerializer(designation,many=True).data
            employee_data = EmployeeBasicInformationSerializer(employees, many=True,context={'request': request}).data
            salary_structure_data = SalaryStructureSerializer(salary_structures,many=True).data

            data = {
                'companies':company_data,
                'locations':location_data,
                'departments':department_data,
                'designations':designation_data,
                'employees':employee_data,
                'salary_structure_data':salary_structure_data,
            }

            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['hr-salary-appraisal'],['view'])
    @action(detail=True, methods=['get'],url_path='fetch-employees')
    def fetch_employee(self, request, pk=None):
        """Fetch a single employee by ID"""
        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
            serializer = EmployeeBasicInformationSerializer(employee,context={'request': request})
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeBasicInformation',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
        
    @require_permission(['hr-salary-appraisal'],['view'])
    @action(detail=False, methods=['get'],url_path='fetch-current-salary-structure')
    def fetch_current_assignment(self, request):
        """Fetch current active salary structure assignment for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            today = timezone.now().date()
            assignment = EmployeeSalaryStructure.objects.filter(
                employee_id=employee_id,
                effective_from__lte=today,
                is_active=True
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=today)
            ).first()

            if not assignment:
                return Response({"error": "No active salary structure assignment found"},
                                status=status.HTTP_404_NOT_FOUND)

            serializer = EmployeeSalaryStructureDetailSerializer(assignment)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'current_employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['hr-salary-appraisal'],['view_salary_requests'])
    @action(detail=False,methods=['get'],url_path='get-salary-increment-request')
    def get_salary_increment_request(self,request):

        try:
            
            salary_increment_request_id = request.query_params.get('salary_request_id',None)
            query_set = self.get_queryset(request).order_by('-created_at')
            if salary_increment_request_id:
                query_set = query_set.filter(pk=salary_increment_request_id)
                serializer = SalaryIncrementRequestSerializer(query_set,many=False)
            else:
                serializer = SalaryIncrementRequestSerializer(query_set,many=True)

            self.log_action(
                request=request,
                action='READ',
                model_name=SALARY_INCREMENT_REQUEST,
                record_id='all '
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['hr-salary-appraisal'],['view_salary_appraisals'])
    @action(detail=False, methods=['get'], url_path='get-appraisals')
    def get_appraisals(self, request):
        """
        Get salary appraisals with optional filtering
        """
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Base queryset
            queryset = SalaryAppraisal.objects.filter(
                company__in=companies
            ).select_related(
                'company', 'employee', 'current_designation',
                'current_salary_structure','current_working_location','current_department', 'final_designation',
                'final_salary_structure','final_working_location','final_department'
            ).order_by('-created_at')
            
            # Optional filters
            appraisal_id = request.query_params.get('appraisal_id')
            employee_id = request.query_params.get('employee_id')
            appraisal_type = request.query_params.get('appraisal_type')
            is_applied = request.query_params.get('is_applied')
            
            if appraisal_id:
                queryset = queryset.filter(pk=appraisal_id)
            
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            if appraisal_type:
                queryset = queryset.filter(appraisal_type=appraisal_type)
            
            if is_applied is not None and hasattr(SalaryAppraisal, 'is_applied'):
                is_applied_bool = is_applied.lower() in ['true', '1', 'yes']
                queryset = queryset.filter(is_applied=is_applied_bool)
            
            # Create response data manually (or use a serializer if you have one)
            appraisals_data = []
            for appraisal in queryset:
                appraisal_data = {
                    'id': appraisal.id,
                    'company': {
                        'id': appraisal.company.id,
                        'name': appraisal.company.name
                    } if appraisal.company else None,
                    'employee': {
                        'id': appraisal.employee.employee_id,
                        'name': appraisal.employee.employee_full_name()
                    } if appraisal.employee else None,
                    'appraisal_type': appraisal.appraisal_type,
                    'current_salary': str(appraisal.current_salary),
                    'change_by': f"{str(appraisal.change_by)}%",
                    'final_salary': str(appraisal.final_salary),
                    'current_working_location': {
                        'id': appraisal.current_working_location.id,
                        'name': appraisal.current_working_location.name
                    } if appraisal.current_working_location else None,
                    'final_working_location': {
                        'id': appraisal.final_working_location.id,
                        'name': appraisal.final_working_location.name
                    } if appraisal.final_working_location else None,
                    'current_department': {
                        'id': appraisal.current_department.id,
                        'name': appraisal.current_department.name
                    } if appraisal.current_department else None,
                    'final_department': {
                        'id': appraisal.final_department.id,
                        'name': appraisal.final_department.name
                    } if appraisal.final_department else None,
                    'current_designation': {
                        'id': appraisal.current_designation.id,
                        'title': appraisal.current_designation.title
                    } if appraisal.current_designation else None,
                    'final_designation': {
                        'id': appraisal.final_designation.id,
                        'title': appraisal.final_designation.title
                    } if appraisal.final_designation else None,
                    'current_salary_structure': {
                        'id': appraisal.current_salary_structure.id,
                        'name': appraisal.current_salary_structure.structure_name
                    } if appraisal.current_salary_structure else None,
                    'final_salary_structure': {
                        'id': appraisal.final_salary_structure.id,
                        'name': appraisal.final_salary_structure.structure_name
                    } if appraisal.final_salary_structure else None,
                    'effective_from': str(appraisal.effective_from) if appraisal.effective_from else None,
                    'effective_to': str(appraisal.effective_to) if appraisal.effective_to else None,
                    'is_applied': appraisal.is_applied if hasattr(appraisal, 'is_applied') else None,
                    'applied_at': str(appraisal.applied_at) if hasattr(appraisal, 'applied_at') and appraisal.applied_at else None,
                    'created_at': str(appraisal.created_at) if hasattr(appraisal, 'created_at') else None,
                    'updated_at': str(appraisal.updated_at) if hasattr(appraisal, 'updated_at') else None
                }
                appraisals_data.append(appraisal_data)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAppraisal',
                record_id='all'
            )
            
            return Response({
                'count': len(appraisals_data),
                'results': appraisals_data
            }, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['hr-salary-appraisal'],['create'])
    @action(detail=False, methods=['post'], url_name='create-appraisal', url_path='create-appraisal')
    def create_appraisal(self, request):
        
        try:
            company_id = request.data.get('company_id')
            employee_id = request.data.get('employee_id')
            appraisal_type = request.data.get('appraisal_type', 'increment')
            change_by = Decimal(request.data.get('change_by'))
            effective_from_str = request.data.get('effective_from')
            final_department_id = request.data.get('final_department_id',None)
            final_working_location_id = request.data.get('final_location_id',None)
            final_designation_id = request.data.get('final_designation_id', None)
            final_salary_structure_id = request.data.get('final_salary_structure_id', None)
            effective_to_str = request.data.get('effective_to')
            exclude_auto_approval = request.data.get('exclude',False)

            effective_from = datetime.strptime(effective_from_str, "%Y-%m-%d").date() if effective_from_str else None
            effective_to = datetime.strptime(effective_to_str, "%Y-%m-%d").date() if effective_to_str else None

            # Validation
            if not effective_from:
                return Response({'error': "Effective from is required"}, status=status.HTTP_400_BAD_REQUEST)
            if not company_id:
                return Response({'error': 'Company Id is required'}, status=status.HTTP_400_BAD_REQUEST)
            if not employee_id:
                return Response({'error': 'Employee Id is required'}, status=status.HTTP_400_BAD_REQUEST)
            if not change_by:
                return Response({'error': 'Change amount is required'}, status=status.HTTP_400_BAD_REQUEST)
            
            # Get objects
            try:
                company = Company.objects.get(pk=company_id)
            except Company.DoesNotExist:
                return Response({'error': 'No company found with this id'}, status=status.HTTP_400_BAD_REQUEST)
            
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_company', 'employee_designation'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({'error': 'No employee found with this id'}, status=status.HTTP_400_BAD_REQUEST)
            
            final_working_location = None
            if final_working_location_id:
                try:
                    final_working_location = CompanyLocation.objects.get(pk=final_working_location_id)
                except CompanyLocation.DoesNotExist:
                    return Response({'error': 'No final working location found with this id'}, status=status.HTTP_400_BAD_REQUEST)
                
            final_department = None
            if final_department_id:
                try:
                    final_department = CompanyDepartment.objects.get(pk=final_department_id)
                except CompanyLocation.DoesNotExist:
                    return Response({'error': 'No final department found with this id'}, status=status.HTTP_400_BAD_REQUEST)

            
            final_designation = None
            if final_designation_id:
                try:
                    final_designation = Designation.objects.get(pk=final_designation_id)
                except Designation.DoesNotExist:
                    return Response({'error': 'No final designation found with this id'}, status=status.HTTP_400_BAD_REQUEST)
            
            final_salary_structure = None
            if final_salary_structure_id:
                try:
                    final_salary_structure = SalaryStructure.objects.get(pk=final_salary_structure_id)
                except SalaryStructure.DoesNotExist:
                    return Response({'error': 'No final salary structure found with this id'}, status=status.HTTP_400_BAD_REQUEST)

            with transaction.atomic():

                if exclude_auto_approval:
                    salary_appraisal_settings = CompanySalaryAppraisalSettings.objects.get(company=company)
                    salary_appraisal_settings.skip_employees.add(employee)
                    salary_appraisal_settings.save()
                # Get current employee information
                current_salary = EmployeeSalaryStructure.objects.select_related(
                    'salary_structure'
                ).get(employee=employee).salary_amount
                current_designation = employee.employee_designation
                current_salary_structure = EmployeeSalaryStructure.objects.select_related(
                    'salary_structure'
                ).get(employee=employee).salary_structure
                current_department = employee.employee_department
                current_working_location = employee.employee_working_location

                # Validate effective date
                today = datetime.now().date()
                # if effective_from < today:
                #     return Response(
                #         {'error': f"Effective from date cannot be in the past. Must be {today} or later."}, 
                #         status=status.HTTP_400_BAD_REQUEST
                #     )
                
                # Create SalaryAppraisal instance
                salary_appraisal = SalaryAppraisal.objects.create(
                    company=company,
                    employee=employee,
                    appraisal_type=appraisal_type,
                    current_designation=current_designation,
                    current_salary_structure=current_salary_structure,
                    current_salary=current_salary,
                    current_working_location=current_working_location,
                    current_department=current_department,
                    change_by=change_by,
                    final_designation=final_designation if final_designation else current_designation,
                    final_salary_structure=final_salary_structure if final_salary_structure else current_salary_structure,
                    final_working_location=final_working_location if final_working_location else current_working_location,
                    final_department = final_department if final_department else current_department,
                    effective_from=effective_from,
                    effective_to=effective_to
                )
                salary_appraisal.final_salary = salary_appraisal.get_final_salary()
                salary_appraisal.save()
                
                # Apply or schedule the appraisal
                if effective_from <= today:
                    # Apply immediately if effective today or less
                    task = apply_salary_appraisal.delay(salary_appraisal.id)
                    
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryAppraisal',
                        record_id=salary_appraisal.id
                    )
                    
                    return Response({
                        'success': 'Salary appraisal created and applied immediately',
                        'appraisal_id': salary_appraisal.id,
                        'task_id': str(task.id),
                        'effective_from': str(effective_from),
                        'effective_to': str(effective_to) if effective_to else None,
                        'final_salary': str(salary_appraisal.final_salary)
                    }, status=status.HTTP_201_CREATED)
                else:
                    # Schedule for future date using Celery Beat
                    HRSalaryAppraisalViewSet.schedule_appraisal_application(
                        salary_appraisal, effective_from
                    )
                    
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryAppraisal',
                        record_id=salary_appraisal.id
                    )
                    
                    return Response({
                        'success': f'Salary appraisal created and scheduled for {effective_from}',
                        'appraisal_id': salary_appraisal.id,
                        'effective_from': str(effective_from),
                        'effective_to': str(effective_to) if effective_to else None,
                        'final_salary': str(salary_appraisal.final_salary),
                        'message': f'The appraisal will be automatically applied on {effective_from}'
                    }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['hr-salary-appraisal'],['update'])
    @action(detail=True, methods=['put', 'patch'], url_name='update-appraisal', url_path='update-appraisal')
    def update_appraisal(self, request, pk=None):
        """
        Update an existing salary appraisal
        """
        try:
            # Get the existing appraisal
            try:
                salary_appraisal = SalaryAppraisal.objects.select_related(
                    'company', 'employee', 'current_designation', 
                    'current_salary_structure', 'final_designation', 
                    'final_salary_structure'
                ).get(pk=pk)
            except SalaryAppraisal.DoesNotExist:
                return Response(
                    {'error': 'Salary appraisal not found'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Check if already applied
            if hasattr(salary_appraisal, 'is_applied') and salary_appraisal.is_applied:
                return Response(
                    {'error': 'Cannot update an appraisal that has already been applied'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get update data
            appraisal_type = request.data.get('appraisal_type', salary_appraisal.appraisal_type)
            change_by_str = request.data.get('change_by')
            effective_from_str = request.data.get('effective_from')
            effective_to_str = request.data.get('effective_to')
            final_designation_id = request.data.get('final_designation_id')
            final_department_id = request.data.get('final_department_id',None)
            final_working_location_id = request.data.get('final_location_id',None)
            final_salary_structure_id = request.data.get('final_salary_structure_id')
            exclude_auto_approval = request.data.get('exclude',False)
            
            # Parse change_by if provided
            change_by = Decimal(change_by_str) if change_by_str else salary_appraisal.change_by
            
            # Parse dates if provided
            effective_from = (
                datetime.strptime(effective_from_str, "%Y-%m-%d").date() 
                if effective_from_str 
                else salary_appraisal.effective_from
            )
            effective_to = (
                datetime.strptime(effective_to_str, "%Y-%m-%d").date() 
                if effective_to_str 
                else salary_appraisal.effective_to
            )
            
            # Validate effective date
            today = datetime.now().date()
            if effective_from < today:
                return Response(
                    {'error': f"Effective from date cannot be in the past. Must be {today} or later."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get final designation if provided
            final_designation = salary_appraisal.final_designation
            if final_designation_id is not None:
                if final_designation_id == '':  # Allow clearing designation
                    final_designation = None
                else:
                    try:
                        final_designation = Designation.objects.get(pk=final_designation_id)
                    except Designation.DoesNotExist:
                        return Response(
                            {'error': 'No final designation found with this id'}, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
            
            # Get final salary structure if provided
            final_salary_structure = salary_appraisal.final_salary_structure
            if final_salary_structure_id is not None:
                if final_salary_structure_id == '':  # Allow clearing salary structure
                    final_salary_structure = None
                else:
                    try:
                        final_salary_structure = SalaryStructure.objects.get(pk=final_salary_structure_id)
                    except SalaryStructure.DoesNotExist:
                        return Response(
                            {'error': 'No final salary structure found with this id'}, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
            final_working_location = salary_appraisal.final_working_location
            if final_working_location_id is not None:
                if final_working_location_id == '':  # Allow clearing salary structure
                    final_working_location = None
                else:
                    try:
                        final_working_location = CompanyLocation.objects.get(pk=final_working_location_id)
                    except CompanyLocation.DoesNotExist:
                        return Response(
                            {'error': 'No final working location found with this id'}, 
                            status=status.HTTP_400_BAD_REQUEST)
            
            final_department = salary_appraisal.final_department
            if final_department_id is not None:
                if final_department_id == '':  # Allow clearing salary structure
                    final_department = None
                else:
                    try:
                        final_department = CompanyDepartment.objects.get(pk=final_department_id)
                    except CompanyLocation.DoesNotExist:
                        return Response(
                            {'error': 'No final department found with this id'}, 
                            status=status.HTTP_400_BAD_REQUEST)
                    
            with transaction.atomic():
                # Get current employee information
                company = salary_appraisal.company
                salary_appraisal_settings = CompanySalaryAppraisalSettings.objects.get(company=company)
                if exclude_auto_approval:
                    salary_appraisal_settings.skip_employees.remove(salary_appraisal.employee)
                    salary_appraisal_settings.skip_employees.add(salary_appraisal.employee)
                if not exclude_auto_approval:
                    salary_appraisal_settings.skip_employees.remove(salary_appraisal.employee)
                salary_appraisal_settings.save()
                current_emp_salary = EmployeeSalaryStructure.objects.select_related(
                    'salary_structure'
                ).filter(employee=salary_appraisal.employee, is_active=True).first()
                
                if not current_emp_salary:
                    return Response(
                        {'error': 'No active salary structure found for employee'}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                current_salary = current_emp_salary.salary_amount
                current_designation = salary_appraisal.employee.employee_designation
                current_salary_structure = current_emp_salary.salary_structure
                current_department = salary_appraisal.employee.employee_department
                current_working_location = salary_appraisal.employee.employee_working_location
            
                
                # Cancel existing scheduled task if it exists
                old_effective_from = salary_appraisal.effective_from
                if old_effective_from and old_effective_from != effective_from:
                    task_name = f"apply_salary_appraisal_{salary_appraisal.id}_{old_effective_from}"
                    try:
                        PeriodicTask.objects.filter(name=task_name).delete()
                    except PeriodicTask.DoesNotExist:
                        pass
                
                # Update the appraisal
                salary_appraisal.appraisal_type = appraisal_type
                salary_appraisal.current_salary = current_salary
                salary_appraisal.current_designation = current_designation
                salary_appraisal.current_salary_structure = current_salary_structure
                salary_appraisal.current_department = current_department
                salary_appraisal.current_working_location = current_working_location
                salary_appraisal.change_by = change_by
                salary_appraisal.final_designation = final_designation if final_designation else current_designation
                salary_appraisal.final_salary_structure = final_salary_structure if final_salary_structure else current_salary_structure
                salary_appraisal.final_department = final_department if final_department else current_department
                salary_appraisal.final_working_location = final_working_location if final_working_location else current_working_location
                salary_appraisal.effective_from = effective_from
                salary_appraisal.effective_to = effective_to
                salary_appraisal.final_salary = salary_appraisal.get_final_salary()
                salary_appraisal.save()
                
                # Apply or reschedule the appraisal
                if effective_from == today:
                    # Apply immediately if effective today
                    task = apply_salary_appraisal.delay(salary_appraisal.id)
                    
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryAppraisal',
                        record_id=salary_appraisal.id
                    )
                    
                    return Response({
                        'success': 'Salary appraisal updated and applied immediately',
                        'appraisal_id': salary_appraisal.id,
                        'task_id': str(task.id),
                        'effective_from': str(effective_from),
                        'effective_to': str(effective_to) if effective_to else None,
                        'final_salary': str(salary_appraisal.final_salary)
                    }, status=status.HTTP_200_OK)
                else:
                    # Schedule for future date using Celery Beat
                    HRSalaryAppraisalViewSet.schedule_appraisal_application(
                        salary_appraisal, effective_from
                    )
                    
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryAppraisal',
                        record_id=salary_appraisal.id
                    )
                    
                    return Response({
                        'success': f'Salary appraisal updated and scheduled for {effective_from}',
                        'appraisal_id': salary_appraisal.id,
                        'effective_from': str(effective_from),
                        'effective_to': str(effective_to) if effective_to else None,
                        'final_salary': str(salary_appraisal.final_salary),
                        'message': f'The appraisal will be automatically applied on {effective_from}'
                    }, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['hr-salary-appraisal'],['delete'])
    @action(detail=True, methods=['delete'], url_name='delete-appraisal', url_path='delete-appraisal')
    def delete_appraisal(self, request, pk=None):
        """
        Delete a salary appraisal (only if not yet applied)
        """
        try:
            try:
                salary_appraisal = SalaryAppraisal.objects.get(pk=pk)
            except SalaryAppraisal.DoesNotExist:
                return Response(
                    {'error': 'Salary appraisal not found'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Check if already applied
            if hasattr(salary_appraisal, 'is_applied') and salary_appraisal.is_applied:
                return Response(
                    {'error': 'Cannot delete an appraisal that has already been applied'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                # Cancel scheduled task if exists
                if salary_appraisal.effective_from:
                    task_name = f"apply_salary_appraisal_{salary_appraisal.id}_{salary_appraisal.effective_from}"
                    try:
                        PeriodicTask.objects.filter(name=task_name).delete()
                    except PeriodicTask.DoesNotExist:
                        pass
                
                appraisal_id = salary_appraisal.id
                salary_appraisal.delete()
                
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAppraisal',
                    record_id=appraisal_id
                )
                
                return Response({
                    'success': 'Salary appraisal deleted successfully',
                    'appraisal_id': appraisal_id
                }, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @staticmethod
    def schedule_appraisal_application(salary_appraisal, effective_from):
        """
        Schedule a salary appraisal to be applied on a specific date using Celery Beat
        """
        schedule, created = CrontabSchedule.objects.get_or_create(
            minute='0',
            hour='0',  # Midnight
            day_of_month=str(effective_from.day),
            month_of_year=str(effective_from.month),
            day_of_week='*',
        )
        
        task_name = f"apply_salary_appraisal_{salary_appraisal.id}_{effective_from}"
        
        # Create periodic task
        PeriodicTask.objects.update_or_create(
            name=task_name,
            defaults={
                'task': 'salary_appraisal.tasks.apply_salary_appraisal',
                'crontab': schedule,
                'args': json.dumps([salary_appraisal.id]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,
                'start_time': datetime.combine(effective_from, datetime.min.time()),
                'description': f'Apply salary appraisal for employee {salary_appraisal.employee.employee_id} on {effective_from}'
            }
        )
        
    @require_permission(['hr-salary-appraisal'],['approve'])
    @action(detail=True,methods=['post'],url_name='approve',url_path='approve')
    def approve_salary_increment(self,request,pk=None):

        try:

            salary_increment_request = get_object_or_404(SalaryIncrementRequest, pk=pk)

            approve_request = request.data.get('approve',False)
            exclude_auto_approval = request.data.get('exclude',False)

            if salary_increment_request.status != 'Approved':
                return Response(
                    {'error': 'Salary increment request must be approved by all layers first'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            if salary_increment_request.hr_approved:
                return Response(
                    {'error': 'This request has already been approved'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
        
            if not approve_request:
                return Response({'success':'Rejected'},status=status.HTTP_200_OK)

            with transaction.atomic():
                if exclude_auto_approval:
                    company = salary_increment_request.company
                    salary_appraisal_settings = CompanySalaryAppraisalSettings.objects.get(company=company)
                    salary_appraisal_settings.skip_employees.add(salary_increment_request.employee)
                    salary_appraisal_settings.save()

                if approve_request:
                    effective_from_str = request.data.get('effective_from')
                    effective_to_str = request.data.get('effective_to')

                    effective_from = datetime.strptime(effective_from_str, "%Y-%m-%d").date() if effective_from_str else None
                    effective_to = datetime.strptime(effective_to_str, "%Y-%m-%d").date() if effective_to_str else None

                    if not effective_from:
                        return Response({'error':"Effective from is required"},status=status.HTTP_400_BAD_REQUEST)
                    
                    today = datetime.now().date()
                    if effective_from < today:
                        return Response(
                            {'error': f"Effective from date cannot be in the past. Must be {today} or later."}, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                    salary_increment_request.hr_approved = True
                    salary_increment_request.effective_from = effective_from
                    salary_increment_request.effective_to = effective_to
                    salary_increment_request.save()

                    if effective_from == today:
                        # Apply immediately if effective today
                        task = apply_salary_increment.delay(salary_increment_request.id)
                        
                        return Response({
                            'success': 'Salary increment approved by HR and applied immediately',
                            'task_id': task.id,
                            'effective_from': str(effective_from),
                            'effective_to': str(effective_to) if effective_to else None
                        }, status=status.HTTP_200_OK)
                    else:
                        # Schedule for future date using Celery Beat
                        HRSalaryAppraisalViewSet.schedule_increment_application(salary_increment_request, effective_from)
                        
                        return Response({
                            'success': f'Salary increment approved by HR and scheduled for {effective_from}',
                            'effective_from': str(effective_from),
                            'effective_to': str(effective_to) if effective_to else None,
                            'message': f'The increment will be automatically applied on {effective_from}'
                        }, status=status.HTTP_200_OK)



            self.log_action(
                request=request,
                action='UPDATE',
                model_name=SALARY_INCREMENT_REQUEST,
                record_id='all '
            )
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @staticmethod
    def schedule_increment_application(salary_increment_request, effective_from):

        schedule, created = CrontabSchedule.objects.get_or_create(
            minute='0',
            hour='0',  # 0 AM
            day_of_month=str(effective_from.day),
            month_of_year=str(effective_from.month),
            day_of_week='*',
        )
        
        task_name = f"apply_salary_increment_{salary_increment_request.id}_{effective_from}"
        
        # Create periodic task
        PeriodicTask.objects.update_or_create(
            name=task_name,
            defaults={
                'task': 'salary_appraisal.tasks.apply_salary_increment',
                'crontab': schedule,
                'args': json.dumps([salary_increment_request.id]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,  # Run only once
                'start_time': datetime.combine(effective_from, datetime.min.time()),
                'description': f'Apply salary increment for employee {salary_increment_request.employee.employee_id} on {effective_from}'
            }
        )
    
