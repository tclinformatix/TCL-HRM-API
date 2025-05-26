from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.response import Response
from django.db import transaction, IntegrityError
from audit.models import CRUDLog
from utils.employee_id import EmployeeID
from django_countries.fields import Country
from .models import (
    Industry, Company, CompanyLocation,
    CompanyDepartment, Designation,EmployeeIDCreationSettings,EmployeeIDHistory
)
from .serializers import (
    IndustrySerializer, CompanySerializer,
    CompanyLocationSerializer,
    CompanyDepartmentSerializer,
    DesignationSerializer
)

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
        serializer = CompanySerializer(companies, many=True)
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
            serializer = CompanySerializer(company)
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
        
        print(f"Received data: {request.data}")
        serializer = CompanySerializer(data=request.data)
        
        if not serializer.is_valid():
            print(f"Validation errors: {serializer.errors}")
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
            serializer = CompanySerializer(company, data=request.data)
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

class EmployeeIDSettings(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Designation model providing CRUD operations.
    """
    
    queryset = EmployeeIDCreationSettings.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False,methods=['POST'],url_path='generate-employee-id', url_name='generate-employee-id')
    def generate_employee_id(self, request, *args, **kwargs):
        """
        Generates a new employee ID based on the provided settings and location.
        """
        get_location_id = request.data.get('location_id')
        get_department_id = request.data.get('department_id', None)
        
        if not get_location_id:
            return Response(
                {'error': 'Location ID is required within the request data'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            location = CompanyLocation.objects.get(pk=get_location_id)
            settings = EmployeeIDCreationSettings.objects.get(company=location.company)
            if settings:
                new_employee_id = EmployeeID.generate_employee_id(settings, location, CompanyDepartment.objects.get(pk=get_department_id) if get_department_id else None)
                print(f"New Employee ID: {new_employee_id}")
                return Response(
                    {'new_employee_id': new_employee_id},
                    status=status.HTTP_200_OK
                )
        except CompanyLocation.DoesNotExist:
            return Response({'error': 'Location not found with this ID'}, status=status.HTTP_404_NOT_FOUND)
        except EmployeeIDCreationSettings.DoesNotExist:
            return Response({'error': 'Employee ID settings not found for this company'}, status=status.HTTP_404_NOT_FOUND)    
        
        return Response(
            {'message': 'Location ID received successfully'},
            status=status.HTTP_200_OK
        )
    
    @action(detail=False, methods=['POST'], url_path='get-preview', url_name='get-preview')
    def get_preview_of_employee_id(self, request, *args, **kwargs):
        """
        Retrieves a preview of the next employee ID based on the provided settings and location.
        """
        get_location_id = request.data.get('location_id')
        
        if not get_location_id:
            return Response(
                {'error': 'Location ID is required within the request data'},
                status=status.HTTP_400_BAD_REQUEST
            )
        else:
            try:
                location= CompanyLocation.objects.get(pk=get_location_id)
                settings = EmployeeIDCreationSettings.objects.get(company=location.company)
                if settings:
                    preview = EmployeeID.get_preview_of_employee_id(settings, location)
                    print(f"Next ID: {preview['preview_id']}")
                    print(f"Analysis found {preview['analysis']['matching_count']} existing IDs")
                    print(f"Highest existing number: {preview['analysis']['max_number']}")
                    # new_employee_id
                    return Response(
                        preview,
                        status=status.HTTP_200_OK
                    )
            except CompanyLocation.DoesNotExist:
                return Response({'error': 'Location not found with this ID'}, status=status.HTTP_404_NOT_FOUND)
            except EmployeeIDCreationSettings.DoesNotExist:
                return Response({'error': 'Employee ID settings not found for this company'}, status=status.HTTP_404_NOT_FOUND)    
            
            return Response(
                {'message': 'Location ID received successfully'},
                status=status.HTTP_200_OK
            )