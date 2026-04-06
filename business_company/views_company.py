import os

from django.db import transaction, IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from employee.models import EmployeeBasicInformation
from .models import (
    Industry, Company, CompanyLocation,
    CompanyDepartment, Designation, EmployeeIDCreationSettings,
    DepartmentType
)
from .serializers import (
    EmployeeIDCreationSettingsSerializer, IndustrySerializer, CompanyLocationSerializer,
    CompanyDepartmentSerializer,
    DesignationSerializer,
    DepartmentTypeSerializer, CompanySerializer
)
from .utils_audit import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class IndustryViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Industry model providing CRUD operations.
    All operations are logged for audit purposes.
    """
    
    queryset = Industry.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['company','industry'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_industries(self, request):
        """
        Retrieves all industries.
        """
        industries = Industry.objects.all().order_by('-pk')
        serializer = IndustrySerializer(industries, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='Industry',
            record_id='All'
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['GET'], url_path='fetch-industry', url_name='fetch-industry')
    def fetch_industry(self, request, pk=None):
        """
        Retrieves a single industry by ID.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            serializer = IndustrySerializer(industry)
            self.log_action(
                request=request,
                action='READ',
                model_name='Industry',
                record_id=industry.pk
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['industry'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_industry(self, request):
        """
        Creates a new industry.
        """
        serializer = IndustrySerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='Industry',
                        record_id=instance.pk if instance else None,
                        changes=serializer.data
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': 'Duplicate industry name'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['industry'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_industry(self, request, pk=None):
        """
        Updates an existing industry.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            old_data = IndustrySerializer(industry).data
            serializer = IndustrySerializer(industry, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(old_data, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Industry',
                        record_id=industry.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['industry'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_industry(self, request, pk=None):
        """
        Deletes an industry.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            industry_data = IndustrySerializer(industry).data
            with transaction.atomic():
                self.log_action(
                        request=request,
                        action='DELETE',
                        model_name='Industry',
                        record_id=pk,
                        changes=industry_data
                    )
                industry.delete()
            return Response({'message': 'Industry deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)

class CompanyViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Company model providing CRUD operations.
    """
    
    queryset = Company.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['record-attendance','attendance-settings','holiday','attendance-regularization-request',
                         'manual-attendance','overtime-records','overtime-types','workshifts','company','company-department',
                         'company-department-type','company-group','company-location','company-relationship','designation',
                         'employee-id-settings','bonus-records','bonus-types','salary-advance-management','salary-allowance-deduction',
                         'salary-allowance-type','salary-deduction-type','salary-grades','employee-permissions','employee-role-assign',
                         'role-permissions','loan-analytics','loan-reports','loan-types','hr-dashboard','hr-leave-requests',
                         'leave-balance','leave-policy','leave-reports','signatory-layers','investment-signatory','employee-list',
                         'add-employee','employee-allowances','employee-deductions','employee-hierarchy','employee-loans',
                         'employee-salary-management','employee-salary-structures','pay-period','payment-method-management',
                         'payroll-record-management','payroll-run-management','payroll-settings','tax-brackets','payroll-signatory',
                         'tax-management','generate-documents','encashment-signatory-layers'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_companies(self, request):
        """
        Retrieves all companies.
        """
        from .serializers import CompanySerializer
        
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        serializer = CompanySerializer(companies, many=True,context={'request': request})
        self.log_action(
            request=request,
            action='READ',
            model_name='Company',
            record_id='All'
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-company', url_name='fetch-company')
    def fetch_company(self, request, pk=None):
        """
        Retrieves a single company by ID.
        """
        from .serializers import CompanySerializer
        
        try:
            company = Company.objects.get(pk=pk)
            serializer = CompanySerializer(company,context={'request': request})
            self.log_action(
                request=request,
                action='READ',
                model_name='Company',
                record_id=pk
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_company(self, request):
        """
        Creates a new company.
        """
        serializer = CompanySerializer(data=request.data,context={'request': request})
        
        if not serializer.is_valid():
            return Response(
                {
                    'error': 'Invalid data provided',
                    'details': serializer.errors
                }, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            with transaction.atomic():
                # Set default values for required fields if not provided
                if 'status' not in serializer.validated_data:
                    serializer.validated_data['status'] = 'ACTIVE'
                
                # Create the company
                instance = serializer.save()
                
                # Log action with JSON-safe data
                simple_data = self.make_json_serializable(serializer.data)
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Company',
                    record_id=instance.pk,
                    changes=simple_data
                )
                
                # Return the created instance
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        except IntegrityError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            print(f"Unexpected error: {str(e)}")
            return Response(
                {
                    'error': 'An unexpected error occurred',
                    'details': str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['company'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_company(self, request, pk=None):
        """
        Updates an existing company.
        """
        try:
            company = Company.objects.get(pk=pk)
            serializer = CompanySerializer(company, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(CompanySerializer(company).data, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Company',
                        record_id=instance.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(
                {
                    'error': 'Invalid data provided',
                    'details': serializer.errors
                }, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_company(self, request, pk=None):
        """
        Deletes a company.
        """
        try:
            company = Company.objects.get(pk=pk)
            
            # Create a simplified dictionary of company data to log
            # Only include basic types, not complex objects
            company_data = {
                'id': str(company.id),
                'name': company.name,
                'short_name': company.short_name,
                'company_type': company.company_type,
                'status': company.status
            }
            
            # If there's a country field, explicitly convert it to string
            if hasattr(company, 'country') and company.country:
                company_data['country'] = str(company.country)
            
            with transaction.atomic():
                # Log action with simplified data
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='Company',
                    record_id=pk,
                    changes=company_data
                )
                if company.logo:
                    path = company.logo.path
                    if os.path.isfile(path):
                        os.remove(path)

                if company.big_logo:
                    path = company.big_logo.path
                    if os.path.isfile(path):
                        os.remove(path)

                if company.small_logo:
                    path = company.small_logo.path
                    if os.path.isfile(path):
                        os.remove(path)

                if company.favicon:
                    path = company.favicon.path
                    if os.path.isfile(path):
                        os.remove(path)
                        
                company.delete()
                
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            print(f"Error deleting company: {str(e)}")
            return Response(
                {
                    'error': 'An error occurred while deleting the company',
                    'details': str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

class CompanyLocationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for CompanyLocation model providing CRUD operations.
    """
    
    queryset = CompanyLocation.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['record-attendance','holiday','attendance-regularization-request',
                         'manual-attendance','workshifts','company-department','company-location',
                         'designation','employee-id-settings','salary-advance-management','employee-permissions',
                         'employee-role-assign','role-permissions','hr-dashboard','leave-reports','signatory-layers',
                         'employee-list','add-employee','employee-hierarchy','employee-salary-management',
                         'employee-salary-structures','payroll-record-management','payroll-run-management',
                         'generate-documents'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_locations(self, request):
        """
        Retrieves all company locations.
        """
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        location_pk = [_.pk for _ in locations]
        locations = CompanyLocation.objects.filter(pk__in=location_pk)
        serializer = CompanyLocationSerializer(locations, many=True)
        self.log_action(
            request=request,action="READ",record_id="All",model_name='CompanyLocation'
        )
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=True, methods=['GET'], url_path='fetch-location', url_name='fetch-location')
    def fetch_location(self, request, pk=None):
        """
        Retrieves a single location by ID.
        """
        try:
            location = CompanyLocation.objects.get(pk=pk)
            serializer = CompanyLocationSerializer(location)
            self.log_action(
                    request=request,
                    action='READ',
                    model_name='CompanyLocation',
                    record_id=location.pk,
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'Location not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-location'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_location(self, request):
        """
        Creates a new company location.
        """
        serializer = CompanyLocationSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='CompanyLocation',
                        record_id=instance.pk,
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['company-location'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_location(self, request, pk=None):
        """
        Updates an existing location.
        """
        try:
            location = CompanyLocation.objects.get(pk=pk)
            serializer = CompanyLocationSerializer(location, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(CompanyLocationSerializer(location).data, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyLocation',
                        record_id=location.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'Location not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-location'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_location(self, request, pk=None):
        """
        Deletes a location.
        """
        try:
            location = CompanyLocation.objects.get(pk=pk)
            location_data = CompanyLocationSerializer(location).data
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='CompanyLocation',
                    record_id=location.pk,
                    changes=location_data
                )
                location.delete()
            return Response({'message': 'Location deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'Location not found'}, status=status.HTTP_404_NOT_FOUND)
        
class CompanyDepartmentTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for CompanyDepartmentType model providing CRUD operations.
    """
    
    queryset = DepartmentType.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['company-department','company-department-type'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_department_types(self, request):
        """
        Retrieves all departments types.
        """

        companies = PrivateUserData._get_user_company_and_location(request)[0]
        department_types = DepartmentType.objects.filter(company__in=companies).order_by('-pk')
        serializer = DepartmentTypeSerializer(department_types, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='DepartmentType',
            record_id="All",
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['GET'], url_path='fetch-department-type', url_name='fetch-department-type')
    def fetch_department_type(self, request, pk=None):
        """
        Retrieves a single department type by ID.
        """
        try:
            department_type = DepartmentType.objects.get(pk=pk)
            serializer = DepartmentTypeSerializer(department_type)
            self.log_action(
                request=request,
                action='READ',
                model_name='DepartmentType',
                record_id=department_type.pk
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department Type not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department-type'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_department_type(self, request):
        """
        Creates a new department type.
        """
        serializer = DepartmentTypeSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='DepartmentType',
                        record_id=instance.pk,
                        changes=serializer.validated_data
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['company-department-type'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_department_type(self, request, pk=None):
        """
        Updates an existing department type.
        """
        try:
            department_type = DepartmentType.objects.get(pk=pk)
            serializer = DepartmentTypeSerializer(department_type, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(DepartmentTypeSerializer(department_type).data, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='DepartmentType',
                        record_id=department_type.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department Type not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department-type'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_department_type(self, request, pk=None):
        """
        Deletes a department type.
        """
        try:
            department_type = DepartmentType.objects.get(pk=pk)
            department_type_data = DepartmentTypeSerializer(department_type).data
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='DepartmentType',
                    record_id=department_type.pk,
                    changes=department_type_data
                )
                department_type.delete()
            return Response({'message': 'Department Type deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department Type not found'}, status=status.HTTP_404_NOT_FOUND)
        
class CompanyDepartmentViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for CompanyDepartment model providing CRUD operations.
    """
    
    queryset = CompanyDepartment.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['record-attendance','attendance-regularization-request',
                         'manual-attendance','workshifts','company-department',
                         'designation','employee-id-settings','employee-permissions',
                         'employee-role-assign','leave-reports','signatory-layers','employee-list',
                         'add-employee','employee-hierarchy','employee-salary-management','employee-salary-structures',
                         'termination-signatory','payroll-run-management','generate-documents'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_departments(self, request):
        """
        Retrieves all departments.
        """
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        departments = CompanyDepartment.objects.filter(company__in=companies, location__in=locations).order_by('-pk')
        serializer = CompanyDepartmentSerializer(departments, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyDepartment',
            record_id="All"
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-department', url_name='fetch-department')
    def fetch_department(self, request, pk=None):
        """
        Retrieves a single department by ID.
        """
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            serializer = CompanyDepartmentSerializer(department)
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyDepartment',
                record_id=department.pk
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_department(self, request):
        """
        Creates a new department.
        """
        serializer = CompanyDepartmentSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='CompanyDepartment',
                        record_id=instance.pk
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['company-department'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_department(self, request, pk=None):
        """
        Updates an existing department.
        """
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            serializer = CompanyDepartmentSerializer(department, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(CompanyDepartmentSerializer(department).data, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyDepartment',
                        record_id=instance.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_department(self, request, pk=None):
        """
        Deletes a department.
        """
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            department_data = CompanyDepartmentSerializer(department).data
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='CompanyDepartment',
                    record_id=department.pk,
                    changes=department_data
                )
                department.delete()
            return Response({'message': 'Department deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department'],['view'])
    @action(detail=True, methods=['GET'], url_path='get-department-employees', url_name='employees')
    def get_department_employees(self, request, pk=None):
        """Get all employees in a specific department with their designations."""
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            
            # Get filter parameters
            status_filter = request.query_params.get('status', 'Active')
            search = request.query_params.get('search', '')
            
            # Filter employees
            employees_query = EmployeeBasicInformation.objects.filter(
                employee_department=department
            ).select_related(
                'employee_designation', 
                'employee_company', 
                'employee_appointment_location',
                'employee_working_location'
            )
            
            if status_filter and status_filter != 'All':
                employees_query = employees_query.filter(employee_status=status_filter)
            
            if search:
                employees_query = employees_query.filter(
                    Q(employee_first_name__icontains=search) |
                    Q(employee_last_name__icontains=search) |
                    Q(employee_id__icontains=search)
                )
            
            employees = employees_query.order_by('employee_designation__designation_weight', 'employee_id')
            
            employees_data = []
            for emp in employees:
                employees_data.append({
                    'employee_id': emp.employee_id,
                    'full_name': emp.employee_full_name(),
                    'first_name': emp.employee_first_name,
                    'middle_name': emp.employee_middle_name,
                    'last_name': emp.employee_last_name,
                    'status': emp.employee_status,
                    'hiring_date': emp.employee_hiring_date,
                    'joining_date': emp.employee_joining_date,
                    'designation': {
                        'id': emp.employee_designation.id,
                        'title': emp.employee_designation.title,
                        'weight': emp.employee_designation.designation_weight,
                        'is_management': emp.employee_designation.is_management,
                        'is_executive': emp.employee_designation.is_executive
                    } if emp.employee_designation else None,
                    'appointment_location': {
                        'id': emp.employee_appointment_location.id,
                        'name': emp.employee_appointment_location.name
                    } if emp.employee_appointment_location else None,
                    'working_location': {
                        'id': emp.employee_working_location.id,
                        'name': emp.employee_working_location.name
                    } if emp.employee_working_location else None
                })
            
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyDepartment, EmployeeBasicInformation',
                record_id=department.pk
            )
            return Response({
                'department': {
                    'id': department.id,
                    'name': department.name,
                    'description': department.description
                },
                'total_employees': len(employees_data),
                'employees': employees_data
            }, status=status.HTTP_200_OK)
            
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['GET'], url_path='all-designations', url_name='all-designations')
    def get_all_designations(self, request, pk=None):
        """Get all designations for a department."""
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            
            designations = Designation.objects.filter(
                Q(department=department) | Q(department__isnull=True),
                company=department.company
            ).order_by('designation_weight', 'title')
            
            designations_data = []
            for designation in designations:
                designations_data.append({
                    'id': designation.id,
                    'title': designation.title,
                    'description': designation.description,
                    'weight': designation.designation_weight,
                    'is_management': designation.is_management,
                    'is_executive': designation.is_executive,
                    'department_specific': designation.department == department
                })
            
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyDepartment, Designation',
                record_id=department.pk
            )
            return Response({
                'department': department.name,
                'designations': designations_data
            }, status=status.HTTP_200_OK)
            
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['POST'], url_path='assign-employee-department', url_name='assign-employee')
    def assign_employee_to_department(self, request):
        """Assign or move employee to a department."""
        employee_id = request.data.get('employee_id')
        department_id = request.data.get('department_id')
        designation_id = request.data.get('designation_id')
        company_id = request.data.get('company_id')  # New company_id parameter
        
        if not employee_id or not department_id:
            return Response({
                'error': 'employee_id and department_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                employee = EmployeeBasicInformation.objects.get(pk=employee_id)
                department = CompanyDepartment.objects.get(pk=department_id)
                
                # If company_id is provided, validate all entities belong to this company
                if company_id:
                    try:
                        company = Company.objects.get(pk=company_id)
                        
                        # Validate employee belongs to specified company
                        if employee.employee_company != company:
                            return Response({
                                'error': f'Employee {employee_id} does not belong to company {company.name}'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        # Validate department belongs to specified company
                        if department.company != company:
                            return Response({
                                'error': f'Department {department.name} does not belong to company {company.name}'
                            }, status=status.HTTP_400_BAD_REQUEST)
                            
                    except Company.DoesNotExist:
                        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
                
                # Validate department belongs to same company as employee (existing validation)
                if department.company != employee.employee_company:
                    return Response({
                        'error': 'Department does not belong to employee company'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                old_department = employee.employee_department
                old_designation = employee.employee_designation
                employee.employee_department = department
                
                # Optionally update designation
                if designation_id:
                    try:
                        designation = Designation.objects.get(pk=designation_id)
                        
                        # Validate designation belongs to employee's company
                        if designation.company != employee.employee_company:
                            return Response({
                                'error': 'Designation does not belong to employee company'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        # If company_id provided, also validate designation belongs to specified company
                        if company_id and designation.company.id != int(company_id):
                            return Response({
                                'error': f'Designation {designation.title} does not belong to specified company'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        employee.employee_designation = designation
                        
                    except Designation.DoesNotExist:
                        return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
                
                employee.save()
                
                # Enhanced logging with company information
                log_changes = {
                    'operation': 'assign_employee_to_department',
                    'old_department': old_department.name if old_department else None,
                    'new_department': department.name,
                    'old_designation': old_designation.title if old_designation else None,
                    'new_designation': employee.employee_designation.title if employee.employee_designation else None,
                    'company': employee.employee_company.name if employee.employee_company else None,
                    'specified_company_id': company_id
                }
                
                if request.user.is_authenticated:
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyDepartment, EmployeeBasicInformation, Designation',
                        record_id=f"CompanyDepartment Record: {department.pk}, EmployeeBasicInformation: {employee.employee_id}, Designation: {designation.pk}",
                        changes=log_changes
                    )
                
                return Response({
                    'message': 'Employee assigned to department successfully',
                    'employee': {
                        'id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'company': employee.employee_company.name if employee.employee_company else None,
                        'old_department': old_department.name if old_department else None,
                        'new_department': department.name,
                        'old_designation': old_designation.title if old_designation else None,
                        'new_designation': employee.employee_designation.title if employee.employee_designation else None
                    }
                }, status=status.HTTP_200_OK)
                
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['company-department'],['delete'])
    @action(detail=False, methods=['POST'], url_path='remove-employee-from-department', url_name='remove-employee')
    def remove_employee_from_department(self, request):
        """Assign or move employee to a department."""
        employee_id = request.data.get('employee_id')
        department_id = request.data.get('department_id')
        designation_id = request.data.get('designation_id')
        company_id = request.data.get('company_id')  # New company_id parameter
        
        if not employee_id or not department_id:
            return Response({
                'error': 'employee_id and department_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:

            with transaction.atomic():
                employee = EmployeeBasicInformation.objects.get(pk=employee_id)
                department = CompanyDepartment.objects.get(pk=department_id)
                
                # If company_id is provided, validate all entities belong to this company
                if company_id:
                    try:
                        company = Company.objects.get(pk=company_id)
                        
                        # Validate employee belongs to specified company
                        if employee.employee_company != company:
                            return Response({
                                'error': f'Employee {employee_id} does not belong to company {company.name}'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        # Validate department belongs to specified company
                        if department.company != company:
                            return Response({
                                'error': f'Department {department.name} does not belong to company {company.name}'
                            }, status=status.HTTP_400_BAD_REQUEST)
                            
                    except Company.DoesNotExist:
                        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
                
                # Validate department belongs to same company as employee (existing validation)
                if department.company != employee.employee_company:
                    return Response({
                        'error': 'Department does not belong to employee company'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                old_department = employee.employee_department
                old_designation = employee.employee_designation
                
                # Reset department and designation
                employee.employee_department = None
                
                # Optionally reset designation
                if designation_id:
                    try:
                        designation = Designation.objects.get(pk=designation_id)
                        
                        # Validate designation belongs to employee's company
                        if designation.company != employee.employee_company:
                            return Response({
                                'error': 'Designation does not belong to employee company'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        # If company_id provided, also validate designation belongs to specified company
                        if company_id and designation.company.id != int(company_id):
                            return Response({
                                'error': f'Designation {designation.title} does not belong to specified company'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        employee.employee_designation = None  # Reset designation
                        
                    except Designation.DoesNotExist:
                        return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
                
                employee.save()
                
                # Enhanced logging with company information
                log_changes = {
                    'operation': 'remove_employee_from_department',
                    'old_department': old_department.name if old_department else None,
                    'old_designation': old_designation.title if old_designation else None,
                    'employee': employee.employee_id,
                    'company': employee.employee_company.name if employee.employee_company else None
                }

                if request.user.is_authenticated:
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyDepartment, EmployeeBasicInformation, Designation',
                        record_id=f"CompanyDepartment Record: {department.pk}, EmployeeBasicInformation: {employee.employee_id}, Designation: {designation.pk if employee.employee_designation else 'None'}",
                        changes=log_changes
                    )

                return Response({
                    'message': 'Employee removed from department successfully',
                    'employee': {
                        'id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'company': employee.employee_company.name if employee.employee_company else None,
                        'old_department': old_department.name if old_department else None,
                        'old_designation': old_designation.title if old_designation else None
                    }
                }, status=status.HTTP_200_OK)

        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['company-department'],['assign'])
    @action(detail=False, methods=['POST'], url_path='bulk-assign-employees-department', url_name='bulk-assign-employees')
    def bulk_assign_employees(self, request):
        """Bulk assign multiple employees to department with optional designation."""
        employee_ids = request.data.get('employee_ids', [])
        department_id = request.data.get('department_id')
        designation_id = request.data.get('designation_id')  # Add designation_id parameter
        company_id = request.data.get('company_id')
        
        if not employee_ids or not department_id:
            return Response({
                'error': 'employee_ids and department_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not isinstance(employee_ids, list):
            return Response({
                'error': 'employee_ids must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                department = CompanyDepartment.objects.get(pk=department_id)
                designation = None
                
                # If company_id is provided, validate department belongs to this company
                if company_id:
                    try:
                        company = Company.objects.get(pk=company_id)
                        
                        # Validate department belongs to specified company
                        if department.company != company:
                            return Response({
                                'error': f'Department {department.name} does not belong to company {company.name}'
                            }, status=status.HTTP_400_BAD_REQUEST)
                            
                    except Company.DoesNotExist:
                        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
                
                # Validate designation if provided
                if designation_id:
                    try:
                        designation = Designation.objects.get(pk=designation_id)
                        
                        # Validate designation belongs to department's company
                        if designation.company != department.company:
                            return Response({
                                'error': f'Designation {designation.title} does not belong to department company {department.company.name}'
                            }, status=status.HTTP_400_BAD_REQUEST)
                        
                        # If company_id provided, also validate designation belongs to specified company
                        if company_id and designation.company.id != int(company_id):
                            return Response({
                                'error': f'Designation {designation.title} does not belong to specified company'
                            }, status=status.HTTP_400_BAD_REQUEST)
                            
                    except Designation.DoesNotExist:
                        return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
                
                # Get employees
                employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
                
                if len(employees) != len(employee_ids):
                    found_ids = [emp.employee_id for emp in employees]
                    missing_ids = [emp_id for emp_id in employee_ids if emp_id not in found_ids]
                    return Response({
                        'error': 'Some employees were not found',
                        'missing_employee_ids': missing_ids
                    }, status=status.HTTP_404_NOT_FOUND)
                
                # Track different types of results
                updated_employees = []
                skipped_employees = []
                company_mismatch_employees = []
                
                for employee in employees:
                    # If company_id provided, validate employee belongs to specified company
                    if company_id and employee.employee_company.id != int(company_id):
                        company_mismatch_employees.append({
                            'employee_id': employee.employee_id,
                            'name': employee.employee_full_name(),
                            'current_company': employee.employee_company.name,
                            'reason': f'Employee belongs to {employee.employee_company.name}, not specified company'
                        })
                        continue
                    
                    # Check if department belongs to same company as employee
                    if department.company != employee.employee_company:
                        skipped_employees.append({
                            'employee_id': employee.employee_id,
                            'name': employee.employee_full_name(),
                            'employee_company': employee.employee_company.name,
                            'department_company': department.company.name,
                            'reason': 'Employee and department belong to different companies'
                        })
                        continue
                    
                    # Update employee department and designation
                    old_dept = employee.employee_department
                    old_designation = employee.employee_designation
                    
                    employee.employee_department = department
                    
                    # Update designation if provided
                    if designation:
                        employee.employee_designation = designation
                    
                    employee.save()
                    
                    updated_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'company': employee.employee_company.name,
                        'old_department': old_dept.name if old_dept else None,
                        'new_department': department.name,
                        'old_designation': old_designation.title if old_designation else None,
                        'new_designation': employee.employee_designation.title if employee.employee_designation else None
                    })
                
                # Enhanced logging with detailed information
                log_changes = {
                    'operation': 'bulk_assign_employees',
                    'total_requested': len(employee_ids),
                    'successfully_updated': len(updated_employees),
                    'skipped_company_mismatch': len(skipped_employees),
                    'company_validation_failures': len(company_mismatch_employees),
                    'department': department.name,
                    'department_company': department.company.name,
                    'designation': designation.title if designation else None,
                    'designation_assigned': bool(designation_id),
                    'specified_company_id': company_id,
                    'requested_employee_ids': employee_ids
                }
                
                if request.user.is_authenticated:
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyDepartment, EmployeeBasicInformation',
                        record_id=department.pk,
                        changes=log_changes
                    )
                
                # Prepare response
                assignment_message = f'department {department.name}'
                if designation:
                    assignment_message += f' with designation {designation.title}'
                
                response_data = {
                    'message': f'Bulk assignment completed',
                    'summary': {
                        'total_requested': len(employee_ids),
                        'successfully_assigned': len(updated_employees),
                        'skipped_different_companies': len(skipped_employees),
                        'company_validation_failures': len(company_mismatch_employees),
                        'designation_assigned': bool(designation_id)
                    },
                    'assignment_details': {
                        'department': {
                            'id': department.id,
                            'name': department.name,
                            'company': department.company.name
                        },
                        'designation': {
                            'id': designation.id,
                            'title': designation.title,
                            'is_management': designation.is_management,
                            'is_executive': designation.is_executive
                        } if designation else None
                    },
                    'updated_employees': updated_employees
                }
                
                # Add skipped employees to response if any
                if skipped_employees:
                    response_data['skipped_employees'] = skipped_employees
                
                # Add company mismatch employees to response if any
                if company_mismatch_employees:
                    response_data['company_mismatch_employees'] = company_mismatch_employees
                
                # Determine response status and message
                if len(updated_employees) == 0:
                    response_data['message'] = 'No employees were assigned - all were skipped due to validation failures'
                    status_code = status.HTTP_400_BAD_REQUEST
                elif len(updated_employees) < len(employee_ids):
                    response_data['message'] = f'Partial success: {len(updated_employees)} of {len(employee_ids)} employees assigned to {assignment_message}'
                    status_code = status.HTTP_207_MULTI_STATUS  # Partial success
                else:
                    response_data['message'] = f'Successfully assigned all {len(updated_employees)} employees to {assignment_message}'
                    status_code = status.HTTP_200_OK
                
                return Response(response_data, status=status_code)
                    
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['company-department'],['create'])
    @action(detail=False, methods=['POST'], url_path='bulk-create', url_name='bulk-create')
    def bulk_create_departments(self, request):
        """
        Bulk create multiple departments at once.
        Expected payload:
        {
            "company":9,
            "company_location": 14,
            "departments": [
                {
                    "name": "Department Name 2",
                    "department_type": ["HR & Admin","Finance and Banking"],
                    "description": "Description",
                    "parent_department": null,
                    "department_id_prefix": "DEPT"
                }
            ]
        }
        """
        departments_data = request.data.get('departments', [])
        company= request.data.get('company')
        company_location=request.data.get('company_location')
        
        if not company or not company_location:
            return Response({
                'error': 'Company and Company Location are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not departments_data:
            return Response({
                'error': 'Departments list is required and cannot be empty'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not isinstance(departments_data, list):
            return Response({
                'error': 'departments must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
            
        print(f"Data Recieved:{request.data}")
        
        try:
            company_obj = Company.objects.get(pk=company)
        except Company.DoesNotExist:
            return Response({'error': 'No company found'}, status=status.HTTP_404_NOT_FOUND)
        try:
            company_location_obj = CompanyLocation.objects.get(pk=company_location)
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'No company location found'}, status=status.HTTP_404_NOT_FOUND)
        
        try:
            with transaction.atomic():
                created_departments = []
                validation_errors = []                
                
                for i,dept_data in enumerate(departments_data):
                    # Validate department data
                    if not isinstance(dept_data, dict):
                        validation_errors.append({
                            'index': i,
                            'error': 'Each department must be a dictionary item'
                        })
                        continue
                    if 'name' not in dept_data or not dept_data['name']:
                        validation_errors.append({
                            'index': i,
                            'error': 'Department name is required'
                        })
                        continue
                    
                    if CompanyDepartment.objects.filter(name=dept_data['name'], company=company_obj,location=company_location_obj).exists():
                        validation_errors.append({
                            'index': i,
                            'error': f'Department with name {dept_data["name"]} already exists for company {company_obj.name} and location {company_location_obj.name}'
                        })
                        continue

                    dept_type_list=[]
                    for j in dept_data.get('department_type', []):
                        try:
                            department_type_obj=DepartmentType.objects.get(department_type=j, company=company_obj)
                            dept_type_list.append(department_type_obj.pk)
                            print(f"Department Type:{department_type_obj.department_type}")
                        except DepartmentType.DoesNotExist:
                            validation_errors.append({
                                'index': i,
                                'error': f'Department type {j} does not exist for company {company_obj.name}'
                            })
                            continue
                    if dept_data['parent_department'] is not None:
                        print("parent_department:", dept_data['parent_department'])
                        try:
                            parent_department_obj = CompanyDepartment.objects.get(name=dept_data['parent_department'], company=company_obj)
                        except CompanyDepartment.DoesNotExist:
                            validation_errors.append({
                                'index': i,
                                'error': f'Parent department {dept_data["parent_department"]} does not exist for company {company_obj.name}'
                            })
                            continue
                    print(f"Adding department {i+1}:\nName: {dept_data['name']},\nTypes: {dept_type_list}\nDescription: {dept_data.get('description', '')},\nParent: {parent_department_obj.name if dept_data.get('parent_department') else None},\nPrefix: {dept_data.get('department_id_prefix', '')}")
                    serialized_data = {
                        'company': company_obj.pk,
                        'location': company_location_obj.pk,
                        'name': dept_data['name'],
                        'department_type': dept_type_list,
                        'description': dept_data.get('description', ''),
                        'parent_department': parent_department_obj.pk if dept_data.get('parent_department') else None,
                        'department_id_prefix': dept_data.get('department_id_prefix', '')
                    }
                    serializer= CompanyDepartmentSerializer(data=serialized_data)
                    if not serializer.is_valid():
                        validation_errors.append({
                            'index': i,
                            'error': serializer.errors
                        })
                        continue
                    else:
                        instance=serializer.save()
                        created_departments.append({
                                'id': instance.id,
                                'name': instance.name,
                                'company': instance.company.name,
                                'location': instance.location.name if instance.location else None,
                                'department_id_prefix': instance.department_id_prefix,
                                'description': instance.description
                            })
                if validation_errors:
                    if len(created_departments) == 0:
                        return Response({
                            'error': 'No departments were created due to validation errors',
                            'validation_errors': validation_errors
                        }, status=status.HTTP_400_BAD_REQUEST)
                    else:
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='CompanyDepartment',
                            record_id=f'Bulk creation of department for company {company_obj.name}',
                            changes={
                                'total_created': len(created_departments),
                                'created_departments': [dept['name'] for dept in created_departments]
                            },
                        )
                        return Response({
                            'total_created': len(created_departments),
                            'message': 'Some departments could not be created due to validation errors',
                            'validation_errors': validation_errors
                        }, status=status.HTTP_200_OK)
                else:
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='CompanyDepartment',
                        record_id=f'Bulk creation of department for company {company_obj.name}',
                        changes={
                            'total_created': len(created_departments),
                            'created_departments': [dept['name'] for dept in created_departments]
                        },
                    )
                    return Response({
                        'message': 'Departments created successfully',
                        'total_created': len(created_departments),
                        'departments': created_departments
                    }, status=status.HTTP_201_CREATED)
               
        except Exception as e:
            return Response({
                'error': 'Transaction error',
                'details': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
                    

        
        return Response(status=status.HTTP_501_NOT_IMPLEMENTED)
        
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='department-analysis', url_name='department-analysis')
    def get_department_analysis(self, request):
        """
        Get comprehensive analysis of all departments for a company.
        """
        company_id = request.query_params.get('company_id')
        
        if not company_id:
            return Response({
                'error': 'company_id parameter is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            company = Company.objects.get(pk=company_id)
            departments = CompanyDepartment.objects.filter(company=company).select_related(
                'location', 'parent_department'
            ).prefetch_related('department_type')
            
            # Basic statistics
            total_departments = departments.count()
            root_departments = departments.filter(parent_department__isnull=True).count()
            
            # Employee analysis
            from employee.models import EmployeeBasicInformation
            total_employees = EmployeeBasicInformation.objects.filter(
                employee_company=company, employee_status='Active'
            ).count()
            
            employees_with_dept = EmployeeBasicInformation.objects.filter(
                employee_company=company, 
                employee_status='Active',
                employee_department__isnull=False
            ).count()
            
            # Department breakdown
            department_details = []
            for dept in departments:
                # Employee count for this department
                dept_employees = EmployeeBasicInformation.objects.filter(
                    employee_department=dept, employee_status='Active'
                ).count()
                
                # Sub-departments count
                sub_depts = CompanyDepartment.objects.filter(parent_department=dept).count()
                
                # Hierarchy depth
                depth = self._calculate_depth(dept)
                
                department_details.append({
                    'id': dept.id,
                    'name': dept.name,
                    'description': dept.description,
                    'location': dept.location.name if dept.location else None,
                    'parent_department': dept.parent_department.name if dept.parent_department else None,
                    'department_types': [dt.department_type for dt in dept.department_type.all()],
                    'employee_count': dept_employees,
                    'sub_departments_count': sub_depts,
                    'hierarchy_depth': depth,
                    'department_id_prefix': dept.department_id_prefix
                })
            
            # Location distribution
            location_stats = {}
            for dept in departments:
                location_name = dept.location.name if dept.location else 'No Location'
                location_stats[location_name] = location_stats.get(location_name, 0) + 1
            
            analysis_data = {
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'summary': {
                    'total_departments': total_departments,
                    'root_departments': root_departments,
                    'nested_departments': total_departments - root_departments,
                    'total_company_employees': total_employees,
                    'employees_with_departments': employees_with_dept,
                    'employees_without_departments': total_employees - employees_with_dept
                },
                'location_distribution': location_stats,
                'departments': department_details
            }
            
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyDepartment',
                record_id=f'Analysis for company {company_id}'
            )
            
            return Response(analysis_data, status=status.HTTP_200_OK)
            
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({
                'error': 'Error generating department analysis',
                'details': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['company-department'],['view'])
    @action(detail=False, methods=['GET'], url_path='hierarchy-structure', url_name='hierarchy-structure')
    def get_hierarchy_structure(self, request):
        """
        Get hierarchical structure of departments showing parent-child relationships.
        """
        company_id = request.query_params.get('company_id')
        
        if not company_id:
            return Response({
                'error': 'company_id parameter is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            company = Company.objects.get(pk=company_id)
            departments = CompanyDepartment.objects.filter(company=company).select_related(
                'location', 'parent_department'
            )
            
            # Build hierarchy tree
            def build_tree(parent_id=None):
                children = []
                child_depts = departments.filter(parent_department_id=parent_id)
                
                for dept in child_depts:
                    # Get employee count
                    from employee.models import EmployeeBasicInformation
                    emp_count = EmployeeBasicInformation.objects.filter(
                        employee_department=dept, employee_status='Active'
                    ).count()
                    
                    dept_data = {
                        'id': dept.id,
                        'name': dept.name,
                        'description': dept.description,
                        'location': dept.location.name if dept.location else None,
                        'employee_count': emp_count,
                        'hierarchy_depth': self._calculate_depth(dept),
                        'children': build_tree(dept.id)
                    }
                    children.append(dept_data)
                
                return children
            
            hierarchy_tree = build_tree()
            
            # Calculate max depth
            max_depth = 0
            for dept in departments:
                depth = self._calculate_depth(dept)
                max_depth = max(max_depth, depth)
            
            response_data = {
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'statistics': {
                    'total_departments': departments.count(),
                    'root_departments': departments.filter(parent_department__isnull=True).count(),
                    'max_hierarchy_depth': max_depth
                },
                'hierarchy': hierarchy_tree
            }
            
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyDepartment',
                record_id=f'Hierarchy for company {company_id}'
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({
                'error': 'Error generating hierarchy structure',
                'details': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['GET'], url_path='hierarchy-position', url_name='hierarchy-position')
    def get_department_hierarchy_position(self, request, pk=None):
        """
        Get hierarchical position and relationships of a specific department.
        """
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            
            # Get ancestors (path to root)
            ancestors = []
            current = department.parent_department
            while current:
                ancestors.append({
                    'id': current.id,
                    'name': current.name
                })
                current = current.parent_department
            
            # Get direct children
            children = CompanyDepartment.objects.filter(parent_department=department)
            children_data = []
            for child in children:
                from employee.models import EmployeeBasicInformation
                emp_count = EmployeeBasicInformation.objects.filter(
                    employee_department=child, employee_status='Active'
                ).count()
                
                children_data.append({
                    'id': child.id,
                    'name': child.name,
                    'employee_count': emp_count,
                    'has_children': CompanyDepartment.objects.filter(parent_department=child).exists()
                })
            
            # Get siblings
            siblings = CompanyDepartment.objects.filter(
                parent_department=department.parent_department,
                company=department.company
            ).exclude(id=department.id)
            
            siblings_data = []
            for sibling in siblings:
                from employee.models import EmployeeBasicInformation
                emp_count = EmployeeBasicInformation.objects.filter(
                    employee_department=sibling, employee_status='Active'
                ).count()
                
                siblings_data.append({
                    'id': sibling.id,
                    'name': sibling.name,
                    'employee_count': emp_count
                })
            
            # Calculate depth and path
            depth = self._calculate_depth(department)
            path_names = [ancestor['name'] for ancestor in reversed(ancestors)] + [department.name]
            
            # Get employee count for this department
            from employee.models import EmployeeBasicInformation
            employee_count = EmployeeBasicInformation.objects.filter(
                employee_department=department, employee_status='Active'
            ).count()
            
            position_data = {
                'department': {
                    'id': department.id,
                    'name': department.name,
                    'description': department.description,
                    'location': department.location.name if department.location else None,
                    'employee_count': employee_count
                },
                'hierarchy_info': {
                    'depth': depth,
                    'is_root': department.parent_department is None,
                    'is_leaf': len(children_data) == 0,
                    'full_path': ' → '.join(path_names)
                },
                'relationships': {
                    'parent': {
                        'id': department.parent_department.id,
                        'name': department.parent_department.name
                    } if department.parent_department else None,
                    'ancestors': ancestors,
                    'children': children_data,
                    'siblings': siblings_data
                },
                'statistics': {
                    'children_count': len(children_data),
                    'siblings_count': len(siblings_data),
                    'ancestors_count': len(ancestors)
                }
            }
            
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyDepartment',
                record_id=department.pk
            )
            
            return Response(position_data, status=status.HTTP_200_OK)
            
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

    def _calculate_depth(self, department):
        """Calculate hierarchy depth of a department"""
        depth = 0
        current = department
        visited = set()
        
        while current.parent_department and current.id not in visited:
            visited.add(current.id)
            depth += 1
            current = current.parent_department
            if depth > 20:  # Safety limit
                break
        
        return depth

class DesignationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Designation model providing CRUD operations.
    """
    
    queryset = Designation.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['designation','employee-list','add-employee','generate-documents', 'salary-increment-approval'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_designations(self, request):
        """
        Retrieves all designations.
        """

        companies = PrivateUserData._get_user_company_and_location(request)[0]
        designations = Designation.objects.filter(company__in=companies)
        serializer = DesignationSerializer(designations, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='Designation',
            record_id='All'
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-designation', url_name='fetch-designation')
    def fetch_designation(self, request, pk=None):
        """
        Retrieves a single designation by ID.
        """
        try:
            designation = Designation.objects.get(pk=pk)
            serializer = DesignationSerializer(designation)
            self.log_action(
                request=request,
                action='READ',
                model_name='Designation',
                record_id=designation.pk
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department','designation'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_designation(self, request):
        """
        Creates a new designation.
        """
        serializer = DesignationSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='Designation',
                        record_id=instance.pk
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['designation'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_designation(self, request, pk=None):
        """
        Updates an existing designation.
        """
        try:
            designation = Designation.objects.get(pk=pk)
            serializer = DesignationSerializer(designation, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(DesignationSerializer(designation).data, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Designation',
                        record_id=designation.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['designation'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_designation(self, request, pk=None):
        """
        Deletes a designation.
        """
        try:
            designation = Designation.objects.get(pk=pk)
            designation_data = DesignationSerializer(designation).data
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='Designation',
                    record_id=designation.pk,
                    changes=designation_data
                )
                designation.delete()
            return Response({'message': 'Designation deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-department'],['assign'])
    @action(detail=False, methods=['POST'], url_path='assign-employee-designation', url_name='assign-employee')
    def assign_employee_designation(self, request):
        """Assign or update employee designation."""
        employee_id = request.data.get('employee_id')
        designation_id = request.data.get('designation_id')
        
        if not employee_id or not designation_id:
            return Response({
                'error': 'employee_id and designation_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                employee = EmployeeBasicInformation.objects.get(pk=employee_id)
                designation = Designation.objects.get(pk=designation_id)
                
                # Validate designation belongs to same company
                if designation.company != employee.employee_company:
                    return Response({
                        'error': 'Designation does not belong to employee company'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                # Update employee designation
                old_designation = employee.employee_designation
                employee.employee_designation = designation
                employee.save()
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='Designation, Employee Basic Information',
                    record_id=f"Designation {designation_id}, Employee {employee_id}",
                    changes={
                        'old_designation': old_designation,
                        'new_designation': designation
                    }
                )
                
                return Response({
                    'message': 'Employee designation updated successfully',
                    'employee': {
                        'id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'old_designation': old_designation.title if old_designation else None,
                        'new_designation': designation.title
                    }
                }, status=status.HTTP_200_OK)
                
        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['designation'],['assign'])
    @action(detail=False, methods=['POST'], url_path='remove-employee-designation', url_name='remove-employee')
    def remove_employee_designation(self, request):
        """Remove employee designation."""
        employee_id = request.data.get('employee_id')
        designation_id = request.data.get('designation_id')
        
        if not employee_id or not designation_id:
            return Response({
                'error': 'employee_id and designation_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                employee = EmployeeBasicInformation.objects.get(pk=employee_id)
                designation = Designation.objects.get(pk=designation_id)

                # Validate designation belongs to same company
                if designation.company != employee.employee_company:
                    return Response({
                        'error': 'Designation does not belong to employee company'
                    }, status=status.HTTP_400_BAD_REQUEST)

                # Update employee designation
                old_designation = employee.employee_designation
                employee.employee_designation = None
                employee.save()

                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='Designation, Employee Basic Information',
                    record_id=f"Designation {designation_id}, Employee {employee_id}",
                    changes={
                        'old_designation': old_designation,
                        'new_designation': None
                    }
                )

                return Response({
                    'message': 'Employee designation removed successfully',
                    'employee': {
                        'id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'old_designation': old_designation.title if old_designation else None,
                        'new_designation': None
                    }
                }, status=status.HTTP_200_OK)

        except EmployeeBasicInformation.DoesNotExist:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['company-department','designation'],['view'])
    @action(detail=True, methods=['GET'], url_path='get-employees-designation', url_name='employees-designation')
    def get_designation_employees(self, request, pk=None):
        """Get all employees with a specific designation."""
        try:
            designation = Designation.objects.get(pk=pk)
            
            employees = EmployeeBasicInformation.objects.filter(
                employee_designation=designation,
                employee_status='Active'
            ).select_related('employee_department', 'employee_company')
            
            employees_data = []
            for emp in employees:
                employees_data.append({
                    'employee_id': emp.employee_id,
                    'full_name': emp.employee_full_name(),
                    'department': emp.employee_department.name if emp.employee_department else None,
                    'status': emp.employee_status,
                    'joining_date': emp.employee_joining_date
                })
            
            self.log_action(
                request=request,
                action='READ',
                model_name='Designation, EmployeeBasicInformation',
                record_id=designation.pk
            )
            return Response({
                'designation': {
                    'id': designation.id,
                    'title': designation.title,
                    'is_management': designation.is_management,
                    'is_executive': designation.is_executive
                },
                'total_employees': len(employees_data),
                'employees': employees_data
            }, status=status.HTTP_200_OK)
            
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['company-department'],['view'])
    @action(detail=False, methods=['GET'], url_path='by-department/(?P<department_id>[^/.]+)', url_name='by-department')
    def get_by_department(self, request, department_id=None):
        """Get all designations for a specific department."""
        try:
            if department_id == 'null':
                designations = Designation.objects.filter(department__isnull=True)
            else:
                department = CompanyDepartment.objects.get(pk=department_id)
                designations = Designation.objects.filter(
                    Q(department=department) | Q(department__isnull=True),
                    company=department.company
                )
            
            designations = designations.order_by('designation_weight', 'title')
            serializer = DesignationSerializer(designations, many=True)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='Designation, CompanyDepartment',
                record_id=f"Designation fetched by CompanyDepartment, {department.name}",
            )

            return Response({
                'department_id': department_id,
                'designations': serializer.data
            }, status=status.HTTP_200_OK)
            
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['designation'],['assign'])
    @action(detail=False, methods=['POST'], url_path='bulk-assign-employees', url_name='bulk-assign-employees')
    def bulk_assign_employee_designations(self, request):
        """Bulk assign designation to multiple employees."""
        employee_ids = request.data.get('employee_ids', [])
        designation_id = request.data.get('designation_id')
        
        if not employee_ids or not designation_id:
            return Response({
                'error': 'employee_ids and designation_id are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                designation = Designation.objects.get(pk=designation_id)
                employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
                
                if len(employees) != len(employee_ids):
                    return Response({
                        'error': 'Some employees were not found'
                    }, status=status.HTTP_404_NOT_FOUND)
                
                updated_employees = []
                for employee in employees:
                    if designation.company != employee.employee_company:
                        continue  # Skip employees from different companies
                    
                    old_designation = employee.employee_designation
                    employee.employee_designation = designation
                    employee.save()
                    
                    updated_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'old_designation': old_designation.title if old_designation else None,
                        'new_designation': designation.title
                    })
                
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='Designation',
                    record_id='Multiple',
                    changes={
                        'changes':updated_employees
                    }
                )
                
                return Response({
                    'message': f'Successfully assigned {designation.title} to {len(updated_employees)} employees',
                    'updated_employees': updated_employees
                }, status=status.HTTP_200_OK)
                
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['designation'],['create'])
    @action(detail=False, methods=['POST'], url_path='bulk-create', url_name='bulk-create')
    def bulk_create_designations(self, request):
        """
        Bulk create multiple designations at once.
        Expected payload:
        {
            "designations": [
                {
                    "company": 1,
                    "department": 2,
                    "title": "Senior Developer",
                    "description": "Leads development projects",
                    "designation_weight": 10,
                    "is_management": false,
                    "is_executive": false
                },
                ...
            ]
        }
        """
        designations_data = request.data.get('designations', [])
        
        if not designations_data:
            return Response({
                'error': 'designations list is required and cannot be empty'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not isinstance(designations_data, list):
            return Response({
                'error': 'designations must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                created_designations = []
                validation_errors = []
                
                # Validate all designations first
                for i, designation_data in enumerate(designations_data):
                    serializer = DesignationSerializer(data=designation_data)
                    if not serializer.is_valid():
                        validation_errors.append({
                            'index': i,
                            'designation_title': designation_data.get('title', f'Designation {i+1}'),
                            'errors': serializer.errors
                        })
                
                # If any validation errors, return them without creating anything
                if validation_errors:
                    return Response({
                        'error': 'Validation failed for some designations',
                        'validation_errors': validation_errors,
                        'total_requested': len(designations_data),
                        'failed_validations': len(validation_errors)
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                # Create all designations if validation passes
                for i, designation_data in enumerate(designations_data):
                    try:
                        serializer = DesignationSerializer(data=designation_data)
                        if serializer.is_valid():
                            instance = serializer.save()
                            created_designations.append({
                                'id': instance.id,
                                'title': instance.title,
                                'company': instance.company.name,
                                'department': instance.department.name if instance.department else None,
                                'designation_weight': instance.designation_weight,
                                'is_management': instance.is_management,
                                'is_executive': instance.is_executive,
                                'description': instance.description
                            })
                        else:
                            # This shouldn't happen since we validated above, but just in case
                            validation_errors.append({
                                'index': i,
                                'designation_title': designation_data.get('title', f'Designation {i+1}'),
                                'errors': serializer.errors
                            })
                    except IntegrityError as e:
                        validation_errors.append({
                            'index': i,
                            'designation_title': designation_data.get('title', f'Designation {i+1}'),
                            'errors': {'integrity_error': str(e)}
                        })
                    except Exception as e:
                        validation_errors.append({
                            'index': i,
                            'designation_title': designation_data.get('title', f'Designation {i+1}'),
                            'errors': {'unexpected_error': str(e)}
                        })
                
                # If there were any creation errors, rollback the transaction
                if validation_errors:
                    raise Exception("Creation errors occurred")
                
                # Log the bulk creation action
                log_changes = {
                    'operation': 'bulk_create_designations',
                    'total_requested': len(designations_data),
                    'successfully_created': len(created_designations),
                    'designations_created': [desig['title'] for desig in created_designations],
                    'companies_involved': list(set([desig['company'] for desig in created_designations])),
                    'management_positions': sum(1 for desig in created_designations if desig['is_management']),
                    'executive_positions': sum(1 for desig in created_designations if desig['is_executive'])
                }
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Designation',
                    record_id=f"Bulk created {len(created_designations)} designations",
                    changes=log_changes
                )
                
                return Response({
                    'message': f'Successfully created {len(created_designations)} designations',
                    'summary': {
                        'total_requested': len(designations_data),
                        'successfully_created': len(created_designations),
                        'failed_creations': 0,
                        'management_positions_created': sum(1 for desig in created_designations if desig['is_management']),
                        'executive_positions_created': sum(1 for desig in created_designations if desig['is_executive'])
                    },
                    'created_designations': created_designations
                }, status=status.HTTP_201_CREATED)
                
        except Exception as e:
            # If we reach here, there were creation errors after validation passed
            return Response({
                'error': 'Bulk creation failed due to creation errors',
                'message': 'Some designations failed to create after validation passed',
                'validation_errors': validation_errors,
                'summary': {
                    'total_requested': len(designations_data),
                    'successfully_created': len(created_designations),
                    'failed_creations': len(validation_errors)
                },
                'created_designations': created_designations
            }, status=status.HTTP_400_BAD_REQUEST)

class EmployeeIDSettings(AuditLogMixin, viewsets.ModelViewSet):
    """
    Complete ViewSet for Employee ID Creation Settings
    Provides CRUD operations and analysis functionality
    """
    
    queryset = EmployeeIDCreationSettings.objects.all()
    serializer_class = EmployeeIDCreationSettingsSerializer
    permission_classes = [IsAuthenticated]
    
    @require_permission(['employee-id-settings'],['view'])
    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.user.is_superuser:
            return queryset
        if (hasattr(self.request.user, 'employee_profile') and 
            self.request.user.employee_profile and 
            self.request.user.employee_profile.employee_company):
            return queryset.filter(company=self.request.user.employee_profile.employee_company)
        return queryset.none()
    
    # CRUD Operations with Audit Logging
    
    @require_permission(['employee-id-settings'],['create'])
    def create(self, request, *args, **kwargs):
        """Create new employee ID settings"""
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            with transaction.atomic():
                instance = serializer.save()

                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeIDCreationSettings',
                    record_id=instance.pk,
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-id-settings'],['update','delete'])
    def update(self, request, *args, **kwargs):
        """Update employee ID settings"""
        instance = self.get_object()
        old_data = self.get_serializer(instance).data
        
        serializer = self.get_serializer(instance, data=request.data)
        if serializer.is_valid():
            with transaction.atomic():
                settings = serializer.save()
                
                # Get changes
                changes = self._get_changes(old_data, serializer.validated_data)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeIDCreationSettings',
                    record_id=str(settings.id),
                    changes=changes
                )
                
                return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    # Core Employee ID Generation Functions
    
    @require_permission(['employee-id-settings','add-employee'],['view','generate'])
    @action(detail=False, methods=['POST'], url_path='generate-employee-id')
    def generate_employee_id(self, request):
        """
        Generate a new employee ID based on location and optional department
        
        Required: location_id
        Optional: department_id, company_id
        """
        location_id = request.data.get('location_id')
        department_id = request.data.get('department_id')
        company_id = request.data.get('company_id')
        
        if not location_id:
            return Response(
                {'error': 'location_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            # Get location
            location = get_object_or_404(CompanyLocation, pk=location_id)
            
            # Get department if provided
            department = None
            if department_id:
                department = get_object_or_404(CompanyDepartment, pk=department_id)
            # Get settings for the company
            settings = get_object_or_404(EmployeeIDCreationSettings, company=location.company)
            
            # Generate the employee ID
            new_employee_id = settings.generate_employee_id(
                location=location,
                department=department
            )

            # Log the action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='EmployeeIDCreationSettings',
                record_id=str(settings.id),
                changes={
                    'location_id': location.pk,
                    'department_id': department.pk if department else None,
                    'generated_employee_id': new_employee_id
                }
            )
            
            return Response({
                'employee_id': new_employee_id,
                'location': location.name,
                'department': department.name if department else None,
                'company': location.company.name
            }, status=status.HTTP_201_CREATED)
            
        except CompanyLocation.DoesNotExist:
            return Response(
                {'error': 'Location not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        except CompanyDepartment.DoesNotExist:
            return Response(
                {'error': 'Department not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        except EmployeeIDCreationSettings.DoesNotExist:
            return Response(
                {'error': 'Employee ID settings not found for this company'},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response(
                {'error': f'Error generating employee ID: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['employee-id-settings'],['preview'])
    @action(detail=False, methods=['POST'], url_path='preview')
    def get_preview(self, request):
        """
        Preview the next employee ID without generating it
        """
        location_id = request.data.get('location_id')
        department_id = request.data.get('department_id')
        
        if not location_id:
            return Response(
                {'error': 'location_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            # Get location
            location = get_object_or_404(CompanyLocation, pk=location_id)
            
            # Get department if provided
            department = None
            if department_id:
                department = get_object_or_404(CompanyDepartment, pk=department_id)
            
            # Get settings
            settings = get_object_or_404(EmployeeIDCreationSettings, company=location.company)
            
            # Get preview
            preview = settings.preview_format(location=location, department=department)
            # Log the read action
            self.log_action(
                request=request,
                action='Read',
                model_name='EmployeeIDCreationSettings',
                record_id=str(settings.id),
                changes={
                    'preview': preview
                }
            )
            
            return Response(preview, status=status.HTTP_200_OK)
            
        except (CompanyLocation.DoesNotExist, CompanyDepartment.DoesNotExist, EmployeeIDCreationSettings.DoesNotExist) as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_404_NOT_FOUND
            )
    
    # Analysis Functions
    
    @require_permission(['employee-id-settings'],['analysis'])
    @action(detail=True, methods=['GET'], url_path='analyze-existing-ids')
    def analyze_existing_ids(self, request, pk=None):
        """
        Analyze existing employee IDs for all location/department combinations
        """
        settings = self.get_object()
        
        try:
            stats = settings.get_stats_by_combination()
            
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeIDCreationSettings',
                record_id=str(settings.id),
                changes={
                    'operation':"AnalyzeExistingIDs",
                    'stats': stats
                }
            )
            
            return Response({
                'company': settings.company.name,
                'analysis_results': stats,
                'total_combinations': len(stats)
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Error analyzing existing IDs: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['POST'], url_path='analyze-specific-combination')
    def analyze_specific_combination(self, request):
        """
        Analyze existing employee IDs for a specific location/department combination
        """
        location_id = request.data.get('location_id')
        department_id = request.data.get('department_id')
        
        if not location_id:
            return Response(
                {'error': 'location_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            location = get_object_or_404(CompanyLocation, pk=location_id)
            department = None
            if department_id:
                department = get_object_or_404(CompanyDepartment, pk=department_id)
            
            settings = get_object_or_404(EmployeeIDCreationSettings, company=location.company)
            
            analysis = settings.analyze_existing_employee_ids(location=location, department=department)
            
            return Response({
                'location': location.name,
                'department': department.name if department else None,
                'analysis': analysis
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Error analyzing combination: {str(e)}'},
                status=status.HTTP_404_NOT_FOUND
            )
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['POST'], url_path='validate-settings')
    def validate_settings(self, request, pk=None):
        """
        Validate employee ID settings configuration
        """
        settings = self.get_object()
        
        try:
            # Test validation
            settings.clean()
            
            # Test preview generation for different combinations
            validation_results = []
            
            # Get some locations for testing
            locations = CompanyLocation.objects.filter(company=settings.company)[:3]
            
            for location in locations:
                try:
                    preview = settings.preview_format(location=location)
                    validation_results.append({
                        'location': location.name,
                        'preview_id': preview['preview_id'],
                        'valid': True,
                        'message': 'Valid configuration'
                    })
                except Exception as e:
                    validation_results.append({
                        'location': location.name,
                        'preview_id': None,
                        'valid': False,
                        'message': str(e)
                    })
            
            return Response({
                'settings_valid': True,
                'validation_results': validation_results
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'settings_valid': False,
                'error': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)
    
    # Utility Functions
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='company-locations/(?P<company_id>[^/.]+)')
    def get_company_locations(self, request, company_id=None):
        """
        Get all locations for a specific company
        """
        if not company_id:
            return Response(
                {'error': 'company_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            company = get_object_or_404(Company, pk=company_id)
            locations = CompanyLocation.objects.filter(company=company)
            
            location_data = [{
                'id': loc.id,
                'name': loc.name,
                'location_type': loc.location_type,
                'location_id_prefix': getattr(loc, 'location_id_prefix', None)
            } for loc in locations]
            
            return Response({
                'company': company.name,
                'locations': location_data
            }, status=status.HTTP_200_OK)
            
        except Company.DoesNotExist:
            return Response(
                {'error': 'Company not found'},
                status=status.HTTP_404_NOT_FOUND
            )
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='company-departments/(?P<company_id>[^/.]+)')
    def get_company_departments(self, request, company_id=None):
        """
        Get all departments for a specific company
        """
        if not company_id:
            return Response(
                {'error': 'company_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            company = get_object_or_404(Company, pk=company_id)
            departments = CompanyDepartment.objects.filter(company=company)
            
            department_data = [{
                'id': dept.id,
                'name': dept.name,
                'description': dept.description
            } for dept in departments]
            
            return Response({
                'company': company.name,
                'departments': department_data
            }, status=status.HTTP_200_OK)
            
        except Company.DoesNotExist:
            return Response(
                {'error': 'Company not found'},
                status=status.HTTP_404_NOT_FOUND
            )
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['POST'], url_path='sync-with-existing-data')
    def sync_with_existing_data(self, request, pk=None):
        """
        Synchronize settings with existing employee data
        """
        settings = self.get_object()
        
        try:
            # Get analysis for all combinations
            stats = settings.get_stats_by_combination()
            
            self.log_action(
                action='UPDATE',
                changes={'synced_combinations': len(stats)}
            )
            
            return Response({
                'message': 'Successfully synchronized with existing data',
                'combinations_analyzed': len(stats),
                'stats': stats
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Error synchronizing data: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

# Additional ViewSet for Employee ID History/Analytics (if needed)
class EmployeeIDAnalyticsViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Employee ID analytics and reporting
    """
    permission_classes = [IsAuthenticated]
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='usage-statistics')
    def get_usage_statistics(self, request):
        """
        Get overall employee ID usage statistics
        """
        try:
            # Get statistics across all companies
            stats = {
                'total_employees': EmployeeBasicInformation.objects.count(),
                'companies_with_settings': EmployeeIDCreationSettings.objects.count(),
                'total_companies': Company.objects.count(),
            }
            
            # Get per-company breakdown
            company_stats = []
            for company in Company.objects.all():
                employee_count = EmployeeBasicInformation.objects.filter(employee_company=company).count()
                has_settings = EmployeeIDCreationSettings.objects.filter(company=company).exists()
                
                company_stats.append({
                    'company_name': company.name,
                    'employee_count': employee_count,
                    'has_id_settings': has_settings
                })
            
            return Response({
                'overall_stats': stats,
                'company_breakdown': company_stats
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Error getting statistics: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['POST'], url_path='validate-employee-id')
    def validate_employee_id(self, request):
        """
        Validate if an employee ID follows the company's format
        """
        employee_id = request.data.get('employee_id')
        company_id = request.data.get('company_id')
        
        if not employee_id or not company_id:
            return Response(
                {'error': 'employee_id and company_id are required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            company = get_object_or_404(Company, pk=company_id)
            settings = get_object_or_404(EmployeeIDCreationSettings, company=company)
            
            # Check if employee ID exists
            exists = EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists()
            
            # Try to extract number and validate format
            locations = CompanyLocation.objects.filter(company=company)
            valid_format = False
            matched_location = None
            
            for location in locations:
                expected_prefix = settings.build_expected_prefix(location=location)
                if employee_id.startswith(expected_prefix):
                    valid_format = True
                    matched_location = location.name
                    break
            
            return Response({
                'employee_id': employee_id,
                'exists': exists,
                'valid_format': valid_format,
                'matched_location': matched_location,
                'company': company.name
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {'error': f'Error validating employee ID: {str(e)}'},
                status=status.HTTP_404_NOT_FOUND
            )
        