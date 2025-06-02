from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction, IntegrityError
from audit.models import CRUDLog
from employee.models import EmployeeBasicInformation
from django_countries.fields import Country
from .models import (
    Industry, Company, CompanyLocation,
    CompanyDepartment, Designation,EmployeeIDCreationSettings,
    DepartmentType
)
from .serializers import (
    EmployeeIDCreationSettingsSerializer, IndustrySerializer, CompanyLocationSerializer,
    CompanyDepartmentSerializer,
    DesignationSerializer,
    DepartmentTypeSerializer
)
import os

class AuditLogMixin:
    """Mixin to add audit logging functionality to viewsets"""
    
    def log_action(self, action, instance=None, changes=None):
        """Create an audit log entry"""
        model_name = instance.__class__.__name__ if instance else self.queryset.model.__name__
        record_id = str(instance.pk) if instance else None
        
        ip_address = self.request.META.get('REMOTE_ADDR')
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        CRUDLog.objects.create(
            user=self.request.user,
            action=action,
            model_name=model_name,
            record_id=record_id,
            ip_address=ip_address,
            user_agent=user_agent,
            changes=changes
        )
    
    def make_json_serializable(self, data):
        """
        Recursively convert data to JSON serializable types
        Handles special cases like Country fields
        """
        if data is None:
            return None
            
        if isinstance(data, dict):
            return {key: self.make_json_serializable(value) for key, value in data.items()}
        elif isinstance(data, list):
            return [self.make_json_serializable(item) for item in data]
        elif isinstance(data, Country):
            return str(data)
        elif hasattr(data, '__dict__'):
            # Handle model instances by getting their string representation
            return str(data)
        else:
            # For basic types, just return as is
            return data
    
    def get_changes_dict(self, old_instance, new_data):
        """Get dictionary of changes between old and new data"""
        changes = {}
        for key, new_value in new_data.items():
            old_value = getattr(old_instance, key, None)
            if old_value != new_value:
                changes[key] = {
                    'old': str(old_value) if old_value is not None else None,
                    'new': str(new_value) if new_value is not None else None
                }
        return changes

class IndustryViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Industry model providing CRUD operations.
    All operations are logged for audit purposes.
    """
    
    queryset = Industry.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_industries(self, request):
        """
        Retrieves all industries.
        """
        industries = Industry.objects.all().order_by('-pk')
        serializer = IndustrySerializer(industries, many=True)
        self.log_action('READ')
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-industry', url_name='fetch-industry')
    def fetch_industry(self, request, pk=None):
        """
        Retrieves a single industry by ID.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            serializer = IndustrySerializer(industry)
            self.log_action('READ', industry)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)
    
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
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': 'Duplicate industry name'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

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
                    changes = self.get_changes_dict(industry, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_industry(self, request, pk=None):
        """
        Deletes an industry.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            industry_data = IndustrySerializer(industry).data
            with transaction.atomic():
                self.log_action('DELETE', industry, industry_data)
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
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_companies(self, request):
        """
        Retrieves all companies.
        """
        from .serializers import CompanySerializer
        
        companies = Company.objects.all().order_by('-pk')
        serializer = CompanySerializer(companies, many=True,context={'request': request})
        self.log_action('READ', changes={'count': companies.count()})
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
            self.log_action('READ', company)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_company(self, request):
        """
        Creates a new company.
        """
        from .serializers import CompanySerializer
        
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
                self.log_action('CREATE', instance, simple_data)
                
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
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_company(self, request, pk=None):
        """
        Updates an existing company.
        """
        from .serializers import CompanySerializer
        
        try:
            company = Company.objects.get(pk=pk)
            serializer = CompanySerializer(company, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(company, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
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
                self.log_action('DELETE', company, company_data)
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
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_locations(self, request):
        """
        Retrieves all company locations.
        """
        locations = CompanyLocation.objects.all().order_by('-pk')
        serializer = CompanyLocationSerializer(locations, many=True)
        self.log_action('READ')
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-location', url_name='fetch-location')
    def fetch_location(self, request, pk=None):
        """
        Retrieves a single location by ID.
        """
        try:
            location = CompanyLocation.objects.get(pk=pk)
            serializer = CompanyLocationSerializer(location)
            self.log_action('READ', location)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'Location not found'}, status=status.HTTP_404_NOT_FOUND)
    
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
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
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
                    changes = self.get_changes_dict(location, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'Location not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_location(self, request, pk=None):
        """
        Deletes a location.
        """
        try:
            location = CompanyLocation.objects.get(pk=pk)
            location_data = CompanyLocationSerializer(location).data
            with transaction.atomic():
                self.log_action('DELETE', location, location_data)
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
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_department_types(self, request):
        """
        Retrieves all departments types.
        """
        department_types = DepartmentType.objects.all().order_by('-pk')
        serializer = DepartmentTypeSerializer(department_types, many=True)
        self.log_action('READ')
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-department-type', url_name='fetch-department-type')
    def fetch_department(self, request, pk=None):
        """
        Retrieves a single department type by ID.
        """
        try:
            department_type = DepartmentType.objects.get(pk=pk)
            serializer = DepartmentTypeSerializer(department_type)
            self.log_action('READ', department_type)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department Type not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_department(self, request):
        """
        Creates a new department type.
        """
        serializer = DepartmentTypeSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_department(self, request, pk=None):
        """
        Updates an existing department type.
        """
        try:
            department_type = DepartmentType.objects.get(pk=pk)
            serializer = DepartmentTypeSerializer(department_type, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(department_type, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department Type not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_department(self, request, pk=None):
        """
        Deletes a department type.
        """
        try:
            department_type = DepartmentType.objects.get(pk=pk)
            department_type_data = DepartmentTypeSerializer(department_type).data
            with transaction.atomic():
                self.log_action('DELETE', department_type, department_type_data)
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
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_departments(self, request):
        """
        Retrieves all departments.
        """
        departments = CompanyDepartment.objects.all().order_by('-pk')
        serializer = CompanyDepartmentSerializer(departments, many=True)
        self.log_action('READ')
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-department', url_name='fetch-department')
    def fetch_department(self, request, pk=None):
        """
        Retrieves a single department by ID.
        """
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            serializer = CompanyDepartmentSerializer(department)
            self.log_action('READ', department)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
    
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
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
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
                    changes = self.get_changes_dict(department, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_department(self, request, pk=None):
        """
        Deletes a department.
        """
        try:
            department = CompanyDepartment.objects.get(pk=pk)
            department_data = CompanyDepartmentSerializer(department).data
            with transaction.atomic():
                self.log_action('DELETE', department, department_data)
                department.delete()
            return Response({'message': 'Department deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except CompanyDepartment.DoesNotExist:
            return Response({'error': 'Department not found'}, status=status.HTTP_404_NOT_FOUND)

class DesignationViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Designation model providing CRUD operations.
    """
    
    queryset = Designation.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_designations(self, request):
        """
        Retrieves all designations.
        """
        designations = Designation.objects.all().order_by('-pk')
        serializer = DesignationSerializer(designations, many=True)
        self.log_action('READ')
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-designation', url_name='fetch-designation')
    def fetch_designation(self, request, pk=None):
        """
        Retrieves a single designation by ID.
        """
        try:
            designation = Designation.objects.get(pk=pk)
            serializer = DesignationSerializer(designation)
            self.log_action('READ', designation)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
    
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
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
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
                    changes = self.get_changes_dict(designation, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_designation(self, request, pk=None):
        """
        Deletes a designation.
        """
        try:
            designation = Designation.objects.get(pk=pk)
            designation_data = DesignationSerializer(designation).data
            with transaction.atomic():
                self.log_action('DELETE', designation, designation_data)
                designation.delete()
            return Response({'message': 'Designation deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Designation.DoesNotExist:
            return Response({'error': 'Designation not found'}, status=status.HTTP_404_NOT_FOUND)

class EmployeeIDSettings(AuditLogMixin, viewsets.ModelViewSet):
    """
    Complete ViewSet for Employee ID Creation Settings
    Provides CRUD operations and analysis functionality
    """
    
    queryset = EmployeeIDCreationSettings.objects.all()
    serializer_class = EmployeeIDCreationSettingsSerializer
    permission_classes = [IsAuthenticated]
    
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
    
    def create(self, request, *args, **kwargs):
        """Create new employee ID settings"""
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            with transaction.atomic():
                settings = serializer.save()
                
                self.log_action(
                    action='CREATE',
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    def update(self, request, *args, **kwargs):
        """Update employee ID settings"""
        instance = self.get_object()
        old_data = self.get_serializer(instance).data
        
        serializer = self.get_serializer(instance, data=request.data)
        if serializer.is_valid():
            with transaction.atomic():
                settings = serializer.save()
                
                # Get changes
                changes = self.get_changes_dict(old_data, serializer.validated_data)
                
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
                action='CREATE',
                changes={
                    'location_id': location_id,
                    'department_id': department_id,
                    'generated_id': new_employee_id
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
                action='READ',
                changes=preview,
            )
            
            return Response(preview, status=status.HTTP_200_OK)
            
        except (CompanyLocation.DoesNotExist, CompanyDepartment.DoesNotExist, EmployeeIDCreationSettings.DoesNotExist) as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_404_NOT_FOUND
            )
    
    # Analysis Functions
    
    @action(detail=True, methods=['GET'], url_path='analyze-existing-ids')
    def analyze_existing_ids(self, request, pk=None):
        """
        Analyze existing employee IDs for all location/department combinations
        """
        settings = self.get_object()
        
        try:
            stats = settings.get_stats_by_combination()
            
            self.log_action(
                action='READ',
                changes={'stats_count': len(stats)}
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
                expected_prefix = settings._build_expected_prefix(location=location)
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