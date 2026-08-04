from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from django.db.models import Q
from django.utils import timezone
import uuid
import datetime
from attendance.serializers.holiday_serializer import HolidaySerializer
from . models import Holiday
from audit.models import CRUDLog
from . models import Company
from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import CompanyLocation
from manage_permissions.manage_permission_decorators import require_permission
from service_leave_management.audit_utils import AuditLogMixin
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil

class HolidayViewset(viewsets.ModelViewSet):
    """
    ViewSet for Holiday model providing CRUD operations and custom actions.
    All operations are logged for audit purposes.
    """
    queryset = Holiday.objects.all()
    serializer_class = HolidaySerializer
    permission_classes = [IsAuthenticated]
    
    def get_client_info(self, request):
        """Get client ip and user agent for logging"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return {
            'ip_address': ip,
            'user_agent': request.META.get('HTTP_USER_AGENT', '')
        }
    
    def create_log(self, request, action, model_name, record_id=None, changes=None):
        """Create a CRUD log entry"""
        client_info = self.get_client_info(request)

        # Only log if user is authenticated
        user = request.user if request.user.is_authenticated else None

        try:
            CRUDLog.objects.create(
                id=uuid.uuid4(),
                user=user,
                action=action,
                model_name=model_name,
                record_id=str(record_id) if record_id else None,
                timestamp=timezone.now(),
                ip_address=client_info['ip_address'],
                user_agent=client_info['user_agent'],
                changes=changes
            )
        except Exception as e:
            print(f"Error creating CRUD log: {str(e)}")

    def get_queryset(self,request):
        """Return the queryset for attendance settings."""
        # Get user company and location
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        if companies and locations:
            return Holiday.objects.filter(company__in=companies,location__in=locations)
        return Holiday.objects.none()
    
    @require_permission(['holiday'],['view'])
    @action(detail=False,methods=['get'],url_path='get-holidays')
    def get_holidays(self, request):
        """
        List holidays with optional filtering
        """
        queryset = self.filter_queryset(self.get_queryset(request).order_by('-created_at'))
        
        # Filter by company
        company_id = request.query_params.get('company')
        if company_id:
            queryset = queryset.filter(company_id=company_id)
            
        # Filter by location
        location_id = request.query_params.get('location')
        if location_id:
            queryset = queryset.filter(location_id=location_id)
            
        # Filter by holiday type
        if request.query_params.get('recurring_weekly') == 'true':
            queryset = queryset.filter(is_recurring_weekly=True)
        elif request.query_params.get('recurring_monthly') == 'true':
            queryset = queryset.filter(is_recurring_monthly=True)
        elif request.query_params.get('recurring_yearly') == 'true':
            queryset = queryset.filter(is_recurring_yearly=True)
        elif request.query_params.get('non_recurring') == 'true':
            queryset = queryset.filter(
                is_recurring_weekly=False,
                is_recurring_monthly=False,
                is_recurring_yearly=False
            )
            
        # Filter by date range
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date and end_date:
            queryset = queryset.filter(
                Q(date__range=[start_date, end_date]) |
                Q(end_date__range=[start_date, end_date]) |
                Q(date__lte=start_date, end_date__gte=end_date)
            )
        
        # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='Holiday',
                record_id=None,
                changes={'query_params': request.query_params.dict()}
            )
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
    @require_permission(['holiday'],['create'])
    @action(detail=False, methods=['post'], url_path='create-holidays')
    def create_holidays(self, request, *args, **kwargs):
        """
        Create a new holiday.
        This custom endpoint allows for holiday creation with auto-population of
        non-working days for weekly recurring holidays based on company settings.
        """
        # First check if we need to auto-populate non_working_days
        data = request.data.copy()  # Make a mutable copy
        
        
        # Clean up empty date fields for weekly holidays
        if data.get('is_recurring_weekly'):
            # For weekly holidays, date and end_date are not required
            if data.get('date') == '':
                data['date'] = None
            if data.get('end_date') == '':
                data['end_date'] = None
        
        # If weekly recurring but no non_working_days provided, auto-populate from company settings
        if data.get('is_recurring_weekly') and not data.get('non_working_days'):
            company_id = data.get('company')
            
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    print(f"DEBUG: Found company: {company.name}")  # Debug log
                    
                    # Check if company has attendance settings
                    if not hasattr(company, 'attendance_settings'):
                        return Response(
                            {"error": "Company attendance settings not found. Please configure company working days first."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    settings = company.attendance_settings
                    
                    all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                    
                    # Handle different formats of working_days
                    working_days = []
                    if isinstance(settings.working_days, list):
                        working_days = [day.lower().strip() for day in settings.working_days]
                    elif isinstance(settings.working_days, str):
                        # Handle comma-separated string
                        working_days = [day.lower().strip() for day in settings.working_days.split(',') if day.strip()]
                    else:
                        # Handle other iterable types
                        try:
                            working_days = [day.lower().strip() for day in settings.working_days]
                        except (TypeError, AttributeError):
                            return Response(
                                {"error": "Invalid working_days format in company settings"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    

                    # Validate working_days contains valid day names
                    valid_working_days = [day for day in working_days if day in all_days]
                    
                    if not valid_working_days:
                        return Response(
                            {"error": "No valid working days found in company settings. Please check company configuration."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    # Set non-working days as days not in working_days
                    non_working = [day for day in all_days if day not in valid_working_days]
                    
                    if non_working:
                        data['non_working_days'] = ','.join(non_working)
                    else:
                        return Response(
                            {"error": "No non-working days available. All days are marked as working days in company settings."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                        
                except Company.DoesNotExist:
                    print("DEBUG: Company not found")  # Debug log
                    return Response(
                        {"error": "Company not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                except Exception as e:
                    print(f"DEBUG: Exception occurred: {str(e)}")  # Debug log
                    import traceback
                    traceback.print_exc()  # Print full traceback for debugging
                    return Response(
                        {"error": f"Could not auto-populate non-working days: {str(e)}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            else:
                return Response(
                    {"error": "Company is required for weekly recurring holidays"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # Now pass the modified data to serializer
        serializer = self.get_serializer(data=data)
        
        try:
            serializer.is_valid(raise_exception=True)
        except Exception as e:
            return Response(
                {
                    "error": "Validation failed", 
                    "details": serializer.errors,
                    "received_data": data
                },
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Create the holiday record
        try:
            holiday = serializer.save()
            print(f"DEBUG: Holiday created successfully: {holiday.id}")  # Debug log
        except Exception as e:
            print(f"DEBUG: Error saving holiday: {str(e)}")  # Debug log
            return Response(
                {"error": f"Failed to save holiday: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
        # Log create operation
        try:
            self.create_log(
                request=request, 
                action='CREATE', 
                model_name='Holiday', 
                record_id=holiday.id,
                changes=data
            )
        except Exception as e:
            print(f"DEBUG: Error creating log: {str(e)}")  # Debug log
            # Don't fail the request if logging fails
        
        headers = self.get_success_headers(serializer.data)
        
        # Return the created holiday with additional information
        response_data = serializer.data
        
        # Add additional context for weekly holidays
        if holiday.is_recurring_weekly and holiday.non_working_days:
            try:
                days_list = [day.strip().capitalize() for day in holiday.non_working_days.split(',')]
                response_data['non_working_days_display'] = ', '.join(days_list)
                response_data['message'] = "Holiday created successfully with non-working days auto-populated from company settings"
            except Exception as e:
                print(f"DEBUG: Error formatting non_working_days_display: {str(e)}")  # Debug log
                # Continue without the display formatting
        
        print(f"DEBUG: Returning response: {response_data}")  # Debug log
        return Response(response_data, status=status.HTTP_201_CREATED, headers=headers)
        
    @require_permission(['holiday'],['update'])
    @action(detail=False, methods=['patch'], url_path='company/(?P<company_id>[^/.]+)/update-holiday/(?P<holiday_id>[^/.]+)')
    def update_holiday(self, request, company_id=None, holiday_id=None):
        """
        Update a specific holiday for a company using company_id and holiday_id.
        This endpoint allows for partial updates to holiday records with special handling
        for weekly recurring holidays.
        """
        try:
            # Get the holiday instance filtered by both company_id and holiday_id
            instance = Holiday.objects.get(id=holiday_id, company_id=company_id)
        except Holiday.DoesNotExist:
            return Response(
                {"error": f"Holiday with ID {holiday_id} not found for company {company_id}"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Store old data for logging
        old_data = HolidaySerializer(instance).data
        
        # Handle the special case of switching to weekly recurring
        data = request.data.copy()
        
        # Handle date format conversion if needed
        if 'date' in data and data['date']:
            try:
                # Try to parse the date in various formats
                date_formats = ['%Y-%m-%d', '%d-%m-%Y', '%d-%m-%y']
                date_parsed = None
                
                for fmt in date_formats:
                    try:
                        date_parsed = datetime.datetime.strptime(data['date'], fmt).date()
                        break
                    except ValueError:
                        continue
                        
                if date_parsed:
                    data['date'] = date_parsed.strftime('%Y-%m-%d')  # Convert to YYYY-MM-DD
                else:
                    return Response(
                        {"error": "Invalid date format. Try YYYY-MM-DD or DD-MM-YYYY"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except Exception as e:
                return Response(
                    {"error": f"Date parsing error: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # Handle end_date format conversion
        if 'end_date' in data and data['end_date']:
            try:
                # Try to parse the date in various formats
                date_formats = ['%Y-%m-%d', '%d-%m-%Y', '%d-%m-%y']
                date_parsed = None
                
                for fmt in date_formats:
                    try:
                        date_parsed = datetime.datetime.strptime(data['end_date'], fmt).date()
                        break
                    except ValueError:
                        continue
                        
                if date_parsed:
                    data['end_date'] = date_parsed.strftime('%Y-%m-%d')  # Convert to YYYY-MM-DD
                else:
                    return Response(
                        {"error": "Invalid end_date format. Try YYYY-MM-DD or DD-MM-YYYY"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except Exception as e:
                return Response(
                    {"error": f"End date parsing error: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # Clean up empty date fields for weekly holidays
        if data.get('is_recurring_weekly'):
            # For weekly holidays, date and end_date are not required
            if data.get('date') == '':
                data['date'] = None
            if data.get('end_date') == '':
                data['end_date'] = None
                
        if data.get('is_recurring_weekly') and not data.get('non_working_days') and instance.company:
            # Try to auto-populate non_working_days from company settings
            try:
                settings = instance.company.attendance_settings
                all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                
                # Convert working_days to a list and LOWERCASE them
                if isinstance(settings.working_days, list):
                    working_days = [day.lower().strip() for day in settings.working_days]
                elif isinstance(settings.working_days, str):
                    working_days = [day.lower().strip() for day in settings.working_days.split(',') if day.strip()]
                else:
                    # Handle other iterable types
                    try:
                        working_days = [day.lower().strip() for day in settings.working_days]
                    except (TypeError, AttributeError):
                        return Response(
                            {"error": "Invalid working_days format in company settings"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Validate working_days contains valid day names
                valid_working_days = [day for day in working_days if day in all_days]
                
                if not valid_working_days:
                    return Response(
                        {"error": "No valid working days found in company settings. Please check company configuration."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Set non-working days as days not in working_days
                non_working = [day for day in all_days if day not in valid_working_days]
                
                if non_working:
                    data['non_working_days'] = ','.join(non_working)
                else:
                    return Response(
                        {"error": "No non-working days available. All days are marked as working days in company settings."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except AttributeError:
                return Response(
                    {"error": "Company attendance settings not found. Please configure company working days first."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except Exception as e:
                return Response(
                    {"error": f"Could not auto-populate non-working days: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # If switching from weekly to another type, clear non_working_days
        if instance.is_recurring_weekly and data.get('is_recurring_weekly') == False:
            data['non_working_days'] = None
        
        serializer = self.get_serializer(instance, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        
        # Perform the update
        serializer.save()
        
        # Log update operation
        changes = {
            'old': old_data,
            'new': serializer.data,
            'company_id': company_id,
            'holiday_id': holiday_id
        }
        self.create_log(
            request=request, 
            action='UPDATE', 
            model_name='Holiday', 
            record_id=instance.id,
            changes=changes
        )
        
        if getattr(instance, '_prefetched_objects_cache', None):
            # If 'prefetch_related' has been applied to a queryset, we need to
            # forcibly invalidate the prefetch cache on the instance.
            instance._prefetched_objects_cache = {}
        
        # Add some helpful details to the response
        response_data = serializer.data
        response_data['company_id'] = company_id
        
        if instance.is_recurring_weekly and instance.non_working_days:
            days_list = [day.strip().capitalize() for day in instance.non_working_days.split(',')]
            response_data['non_working_days_display'] = ', '.join(days_list)
            if 'non_working_days' in data:
                response_data['message'] = "Holiday updated with specified non-working days"
            else:
                response_data['message'] = "Holiday updated with auto-populated non-working days"
                
        return Response(response_data)
        
    @require_permission(['holiday'],['delete'])
    @action(detail=False, methods=['delete'], url_path='company/(?P<company_id>[^/.]+)/delete-holiday/(?P<holiday_id>[^/.]+)')
    def delete_holiday_by_company_id(self, request, company_id=None, holiday_id=None):
        """
        Delete a specific holiday for a company using URL parameters.
        """
        try:
            # Get the holiday instance filtered by both company_id and holiday_id
            instance = Holiday.objects.get(id=holiday_id, company_id=company_id)
        except Holiday.DoesNotExist:
            return Response(
                {"error": f"Holiday with ID {holiday_id} not found for company {company_id}"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Store data for logging before deletion
        old_data = HolidaySerializer(instance).data
        
        # Delete the holiday
        instance.delete()
        
        # Log delete operation
        self.create_log(
            request=request, 
            action='DELETE', 
            model_name='Holiday', 
            record_id=old_data.get('id'),
            changes={
                'deleted_holiday': old_data,
                'company_id': company_id,
                'holiday_id': holiday_id
            }
        )
        
        return Response(
            {
                "message": f"Holiday '{old_data.get('name')}' deleted successfully",
                "deleted_holiday_id": holiday_id,
                "company_id": company_id
            },
            status=status.HTTP_200_OK
        )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['delete'], url_path='company/(?P<company_id>[^/.]+)/delete-all-holidays')
    def delete_all_holidays(self, request, company_id=None):
        """
        Delete all holidays for a specific company.
        This will remove all holiday records associated with the given company.
        """
        try:
            # Verify company exists
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            return Response(
                {"error": f"Company with ID {company_id} not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get all holidays for the company
        holidays = Holiday.objects.filter(company_id=company_id)
        
        if not holidays.exists():
            return Response(
                {
                    "message": f"No holidays found for company {company_id}",
                    "company_id": company_id,
                    "deleted_count": 0
                },
                status=status.HTTP_200_OK
            )
        
        # Store data for logging before deletion
        holidays_data = []
        for holiday in holidays:
            holidays_data.append(HolidaySerializer(holiday).data)
        
        # Count holidays before deletion
        holiday_count = holidays.count()
        
        # Delete all holidays for the company
        holidays.delete()
        
        # Log delete operation
        self.create_log(
            request=request, 
            action='DELETE_ALL', 
            model_name='Holiday', 
            record_id=None,
            changes={
                'deleted_holidays': holidays_data,
                'company_id': company_id,
                'deleted_count': holiday_count,
                'company_name': company.name if hasattr(company, 'name') else 'Unknown'
            }
        )
        
        return Response(
            {
                "message": f"Successfully deleted {holiday_count} holidays for company '{company.name if hasattr(company, 'name') else company_id}'",
                "company_id": company_id,
                "deleted_count": holiday_count,
                "deleted_holidays": holidays_data
            },
            status=status.HTTP_200_OK
    )      
    
    @require_permission(['analytics','employee-leave','hr-leave-requests'],['view'])
    @action(detail=False, methods=['get'], url_path='company/(?P<company_id>[^/.]+)/holidays')
    def get_company_holidays(self, request, company_id=None):
        """
        Get all holidays for a specific company with pagination and filtering.
        """
        try:
            # Verify company exists
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            return Response(
                {"error": f"Company with ID {company_id} not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Base queryset for the specific company
        queryset = Holiday.objects.filter(company_id=company_id)
        
        # Apply filters (same as above)
        location_id = request.query_params.get('location_id')
        if location_id:
            queryset = queryset.filter(location_id=location_id)
        
        holiday_type = request.query_params.get('type')
        if holiday_type:
            if holiday_type.lower() == 'weekly':
                queryset = queryset.filter(is_recurring_weekly=True)
            elif holiday_type.lower() == 'monthly':
                queryset = queryset.filter(is_recurring_monthly=True)
            elif holiday_type.lower() == 'yearly':
                queryset = queryset.filter(is_recurring_yearly=True)
            elif holiday_type.lower() == 'non_recurring':
                queryset = queryset.filter(
                    is_recurring_weekly=False,
                    is_recurring_monthly=False,
                    is_recurring_yearly=False
                )
        
        # Date range filtering
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date and end_date:
            try:
                from django.db.models import Q
                queryset = queryset.filter(
                    Q(date__range=[start_date, end_date]) |
                    Q(end_date__range=[start_date, end_date]) |
                    Q(date__lte=start_date, end_date__gte=end_date)
                )
            except ValueError:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # Search by name
        name = request.query_params.get('name')
        if name:
            queryset = queryset.filter(name__icontains=name)
        
        # Order by date and name
        queryset = queryset.order_by('-date', 'name')
        
        # Log the operation
        self.create_log(
            request=request, 
            action='VIEW', 
            model_name='Holiday',
            changes={
                'company_id': company_id,
                'filters_applied': {
                    'location_id': location_id,
                    'type': holiday_type,
                    'start_date': start_date,
                    'end_date': end_date,
                    'name': name
                },
                'total_results': queryset.count()
            }
        )
        
        # Apply pagination
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            
            # Add summary to paginated response
            summary = {
                'total_holidays': queryset.count(),
                'weekly_recurring': queryset.filter(is_recurring_weekly=True).count(),
                'monthly_recurring': queryset.filter(is_recurring_monthly=True).count(),
                'yearly_recurring': queryset.filter(is_recurring_yearly=True).count(),
                'non_recurring': queryset.filter(
                    is_recurring_weekly=False,
                    is_recurring_monthly=False,
                    is_recurring_yearly=False
                ).count()
            }
            
            # Get paginated response and add custom data
            paginated_response = self.get_paginated_response(serializer.data)
            paginated_response.data['company_id'] = company_id
            paginated_response.data['company_name'] = company.name if hasattr(company, 'name') else 'Unknown'
            paginated_response.data['summary'] = summary
            
            return paginated_response

        # If no pagination
        serializer = self.get_serializer(queryset, many=True)
        
        summary = {
            'total_holidays': queryset.count(),
            'weekly_recurring': queryset.filter(is_recurring_weekly=True).count(),
            'monthly_recurring': queryset.filter(is_recurring_monthly=True).count(),
            'yearly_recurring': queryset.filter(is_recurring_yearly=True).count(),
            'non_recurring': queryset.filter(
                is_recurring_weekly=False,
                is_recurring_monthly=False,
                is_recurring_yearly=False
            ).count()
        }
        
        return Response({
            'company_id': company_id,
            'company_name': company.name if hasattr(company, 'name') else 'Unknown',
            'summary': summary,
            'holidays': serializer.data
        })
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_path='company/(?P<company_id>[^/.]+)/weekly-holidays')
    def get_company_weekly_holidays(self, request, company_id=None):
        """
        Get all weekly recurring holidays for a specific company
        """
        try:
            # Verify company exists
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            return Response(
                {"error": f"Company with ID {company_id} not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get weekly recurring holidays for the specific company
        queryset = Holiday.objects.filter(
            company_id=company_id,
            is_recurring_weekly=True
        )
        
        # Additional filtering options
        location_id = request.query_params.get('location_id')
        if location_id:
            queryset = queryset.filter(location_id=location_id)
        
        name = request.query_params.get('name')
        if name:
            queryset = queryset.filter(name__icontains=name)
        
        # Order by name
        queryset = queryset.order_by('name')
        
        serializer = self.get_serializer(queryset, many=True)
        
        # Log action
        self.create_log(
            request=request, 
            action='VIEW', 
            model_name='Holiday', 
            changes={
                "type": "weekly",
                "company_id": company_id,
                "total_results": queryset.count()
            }
        )
        
        return Response({
            'company_id': company_id,
            'company_name': company.name if hasattr(company, 'name') else 'Unknown',
            'holiday_type': 'weekly_recurring',
            'total_count': queryset.count(),
            'holidays': serializer.data
        })

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_path='company/(?P<company_id>[^/.]+)/monthly-holidays')
    def get_company_monthly_holidays(self, request, company_id=None):
        """
        Get all monthly recurring holidays for a specific company
        """
        try:
            # Verify company exists
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            return Response(
                {"error": f"Company with ID {company_id} not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get monthly recurring holidays for the specific company
        queryset = Holiday.objects.filter(
            company_id=company_id,
            is_recurring_monthly=True
        )
        
        # Additional filtering options
        location_id = request.query_params.get('location_id')
        if location_id:
            queryset = queryset.filter(location_id=location_id)
        
        name = request.query_params.get('name')
        if name:
            queryset = queryset.filter(name__icontains=name)
        
        # Filter by specific day of month
        day_of_month = request.query_params.get('day')
        if day_of_month:
            queryset = queryset.filter(date__day=day_of_month)
        
        # Order by date (day of month) and name
        queryset = queryset.order_by('date__day', 'name')
        
        serializer = self.get_serializer(queryset, many=True)
        
        # Log action
        self.create_log(
            request=request, 
            action='VIEW', 
            model_name='Holiday', 
            changes={
                "type": "monthly",
                "company_id": company_id,
                "total_results": queryset.count()
            }
        )
        
        return Response({
            'company_id': company_id,
            'company_name': company.name if hasattr(company, 'name') else 'Unknown',
            'holiday_type': 'monthly_recurring',
            'total_count': queryset.count(),
            'holidays': serializer.data
        })

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_path='company/(?P<company_id>[^/.]+)/yearly-holidays')
    def get_company_yearly_holidays(self, request, company_id=None):
        """
        Get all yearly recurring holidays for a specific company
        """
        try:
            # Verify company exists
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            return Response(
                {"error": f"Company with ID {company_id} not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get yearly recurring holidays for the specific company
        queryset = Holiday.objects.filter(
            company_id=company_id,
            is_recurring_yearly=True
        )
        
        # Additional filtering options
        location_id = request.query_params.get('location_id')
        if location_id:
            queryset = queryset.filter(location_id=location_id)
        
        name = request.query_params.get('name')
        if name:
            queryset = queryset.filter(name__icontains=name)
        
        # Filter by specific month
        month = request.query_params.get('month')
        if month:
            queryset = queryset.filter(date__month=month)
        
        # Filter by date range (for yearly holidays in specific date range)
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date and end_date:
            try:
                from django.db.models import Q
                queryset = queryset.filter(
                    Q(date__month__gte=start_date.split('-')[1], date__day__gte=start_date.split('-')[2]) &
                    Q(date__month__lte=end_date.split('-')[1], date__day__lte=end_date.split('-')[2])
                )
            except (ValueError, IndexError):
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # Order by date (month and day) and name
        queryset = queryset.order_by('date__month', 'date__day', 'name')
        
        serializer = self.get_serializer(queryset, many=True)
        
        # Log action
        self.create_log(
            request=request, 
            action='VIEW', 
            model_name='Holiday', 
            changes={
                "type": "yearly",
                "company_id": company_id,
                "total_results": queryset.count()
            }
        )
        
        return Response({
            'company_id': company_id,
            'company_name': company.name if hasattr(company, 'name') else 'Unknown',
            'holiday_type': 'yearly_recurring',
            'total_count': queryset.count(),
            'holidays': serializer.data
        })
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'], url_path='check-date')
    def check_date(self, request):
        """
        Check if a specific date is a holiday for a company
        """
        company_id = request.data.get('company_id')
        location_id = request.data.get('location_id')
        date_str = request.data.get('date')
        location = None
        
        if not company_id or not date_str:
            return Response(
                {"error": "company_id and date are required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if location_id:
            location = CompanyLocation.objects.filter(pk=location_id).first()
            
        try:
            check_date = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
            company = Company.objects.get(id=company_id)
            
            is_off = Holiday.is_date_off(company, check_date,location)
            
            # Log action
            self.create_log(
                request=request, 
                action='VIEW', 
                model_name='Holiday',
                changes={"company_id": company_id, "date": date_str, "is_holiday": is_off}
            )
            
            return Response({
                "date": date_str,
                "is_holiday": is_off,
                "company_id": company_id
            })
            
        except ValueError:
            return Response(
                {"error": "Invalid date format. Use YYYY-MM-DD"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        except Company.DoesNotExist:
            return Response(
                {"error": "Company not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    
class EmployeeSpecificHolidayViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def utils(self,request):

        try:
            employee_utils_func = EmployeeSpecificHolidayUtil(request)
            fetched_utils = employee_utils_func.fetch_utils()
            return Response(fetched_utils,status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({'error':f'Error while fetching employee specific holidays utils. {e}'})
        
    @action(detail=False,methods=['get'],url_path='fetch-employee-specific-holidays')
    def fetch_employee_specific_holidays(self,request):
        try:
            employee_utils_func = EmployeeSpecificHolidayUtil(request)
            fetched_data = employee_utils_func.fetch_all_employee_specific_holidays()
            return Response(fetched_data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error':f'Error while fetching employee specific holidays. {e}'})
    
    @action(detail=False,methods=['post'],url_path='create-employee-specific-holidays')
    def create_employee_specific_holiday(self,request):
        try:
            employee_utils_func = EmployeeSpecificHolidayUtil(request)
            created_data = employee_utils_func.create_employee_specific_holidays()
            return Response(created_data,status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error':f'Error while creating employee specific holidays. {e}'})
    
    @action(detail=True,methods=['put'],url_path='update-employee-specific-holidays')
    def update_employee_specific_holiday(self,request,pk=None):
        try:
            employee_utils_func = EmployeeSpecificHolidayUtil(request)
            updated_data = employee_utils_func.update_employee_specific_holidays(pk)
            return Response(updated_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error while updating employee specific holidays. {e}'})
    
    @action(detail=True,methods=['delete'],url_path='delete-employee-specific-holidays')
    def delete_employee_specific_holiday(self,request,pk=None):
        try:
            employee_utils_func = EmployeeSpecificHolidayUtil(request)
            deleted = employee_utils_func.delete_employee_specific_holidays(pk)
            return Response(deleted,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error while deleting employee specific holidays. {e}'})
    
    @action(detail=False,methods=['post'],url_path='bulk-update')
    def bulk_update(self,request):
        try:
            employee_utils_func = EmployeeSpecificHolidayUtil(request)
            bulk_update = employee_utils_func.bulk_update_employee_specific_holidays()
            return Response(bulk_update,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error while bulk updating employee specific holidays. {e}'})
    
