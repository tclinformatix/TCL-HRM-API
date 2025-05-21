from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from django.db.models import Q
from django.utils import timezone
import uuid
import datetime
from . serializers import HolidaySerializer
from . models import Holiday
from audit.models import CRUDLog
from . models import Company

class HolidayViewset(viewsets.ModelViewSet):
    """
    ViewSet for Holiday model providing CRUD operations and custom actions.
    All operations are logged for audit purposes.
    """
    queryset = Holiday.objects.all()
    serializer_class = HolidaySerializer
    permission_classes = [AllowAny]
    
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
    
    @action(detail=False,methods=['get'],url_path='get-holidays')
    def get_holidays(self, request):
        """
        List holidays with optional filtering
        """
        queryset = self.filter_queryset(self.get_queryset())
        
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
    
    @action(detail=False, methods=['post'], url_path='create-holidays')
    def create_holidays(self, request, *args, **kwargs):
        """
        Create a new holiday.
        This custom endpoint allows for holiday creation with auto-population of
        non-working days for weekly recurring holidays based on company settings.
        """
        # First check if we need to auto-populate non_working_days
        data = request.data.copy()  # Make a mutable copy
        
        # If weekly recurring but no non_working_days provided, auto-populate from company settings
        if data.get('is_recurring_weekly') and not data.get('non_working_days'):
            company_id = data.get('company')
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    settings = company.attendance_settings
                    all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                    
                    # Convert working_days to a list
                    if isinstance(settings.working_days, list):
                        working_days = settings.working_days
                    elif isinstance(settings.working_days, str):
                        working_days = [d.strip() for d in settings.working_days.split(',')]
                    else:
                        working_days = list(settings.working_days)
                    
                    # Set non-working days as days not in working_days
                    non_working = [day for day in all_days if day not in working_days]
                    
                    if non_working:
                        data['non_working_days'] = ','.join(non_working)
                    else:
                        return Response(
                            {"error": "No non-working days available in company settings"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                except Company.DoesNotExist:
                    return Response(
                        {"error": "Company not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                except Exception as e:
                    return Response(
                        {"error": f"Could not auto-populate non-working days: {str(e)}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
        
        # Now pass the modified data to serializer
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        
        # Create the holiday record
        holiday = serializer.save()
        
        # Log create operation
        self.create_log(
            request=request, 
            action='CREATE', 
            model_name='Holiday', 
            record_id=holiday.id,
            changes=data
        )
        
        headers = self.get_success_headers(serializer.data)
        
        # Return the created holiday with additional information
        response_data = serializer.data
        
        # Add additional context for weekly holidays
        if holiday.is_recurring_weekly and holiday.non_working_days:
            days_list = [day.strip().capitalize() for day in holiday.non_working_days.split(',')]
            response_data['non_working_days_display'] = ', '.join(days_list)
            response_data['message'] = "Holiday created successfully with non-working days auto-populated from company settings"
        
        return Response(response_data, status=status.HTTP_201_CREATED, headers=headers)
    
    @action(detail=True, methods=['patch'], url_path='update-holiday')
    def update_holiday(self, request, pk=None):
        """
        Update a specific holiday for a company.
        This endpoint allows for partial updates to holiday records with special handling
        for weekly recurring holidays.
        """
        instance = self.get_object()
        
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
                
        if data.get('is_recurring_weekly') and not data.get('non_working_days') and instance.company:
            # Try to auto-populate non_working_days from company settings
            try:
                settings = instance.company.attendance_settings
                all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                
                # Convert working_days to a list
                if isinstance(settings.working_days, list):
                    working_days = settings.working_days
                elif isinstance(settings.working_days, str):
                    working_days = [d.strip() for d in settings.working_days.split(',')]
                else:
                    working_days = list(settings.working_days)
                
                # Set non-working days as days not in working_days
                non_working = [day for day in all_days if day not in working_days]
                if non_working:
                    data['non_working_days'] = ','.join(non_working)
            except Exception as e:
                return Response(
                    {"error": f"Could not auto-populate non-working days: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # If switching from weekly to another type, clear non_working_days
        if instance.is_recurring_weekly and not data.get('is_recurring_weekly', True):
            data['non_working_days'] = None
        
        serializer = self.get_serializer(instance, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        
        # Log update operation
        changes = {
            'old': old_data,
            'new': serializer.data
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
        
        if instance.is_recurring_weekly and instance.non_working_days:
            days_list = [day.strip().capitalize() for day in instance.non_working_days.split(',')]
            response_data['non_working_days_display'] = ', '.join(days_list)
            if 'non_working_days' in data:
                response_data['message'] = "Holiday updated with specified non-working days"
            else:
                response_data['message'] = "Holiday updated with auto-populated non-working days"
                
        return Response(response_data)
    
    def destroy(self, request, *args, **kwargs):
        """
        Delete a holiday
        """
        instance = self.get_object()
        
        # Store data for logging
        old_data = HolidaySerializer(instance).data
        
        self.perform_destroy(instance)
        
        # Log delete operation
        self.create_log(
            request, 
            'delete', 
            'Holiday', 
            record_id=old_data.get('id'),
            changes=old_data
        )
        
        return Response(status=status.HTTP_204_NO_CONTENT)
    
    @action(detail=False, methods=['get'])
    def by_company(self, request):
        """
        Get all holidays for a specific company
        """
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {"error": "company_id is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
            
        holidays = Holiday.objects.filter(company_id=company_id)
        serializer = self.get_serializer(holidays, many=True)
        
        # Log action
        self.create_log(
            request, 
            'view', 
            'Holiday',
            changes={"company_id": company_id}
        )
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def weekly(self, request):
        """
        Get all weekly recurring holidays
        """
        company_id = request.query_params.get('company_id')
        queryset = Holiday.objects.filter(is_recurring_weekly=True)
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
            
        serializer = self.get_serializer(queryset, many=True)
        
        # Log action
        self.create_log(request, 'view', 'Holiday', changes={"type": "weekly"})
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def monthly(self, request):
        """
        Get all monthly recurring holidays
        """
        company_id = request.query_params.get('company_id')
        queryset = Holiday.objects.filter(is_recurring_monthly=True)
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
            
        serializer = self.get_serializer(queryset, many=True)
        
        # Log action
        self.create_log(request, 'view', 'Holiday', changes={"type": "monthly"})
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def yearly(self, request):
        """
        Get all yearly recurring holidays
        """
        company_id = request.query_params.get('company_id')
        queryset = Holiday.objects.filter(is_recurring_yearly=True)
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
            
        serializer = self.get_serializer(queryset, many=True)
        
        # Log action
        self.create_log(request, 'view', 'Holiday', changes={"type": "yearly"})
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def check_date(self, request):
        """
        Check if a specific date is a holiday for a company
        """
        company_id = request.query_params.get('company_id')
        date_str = request.query_params.get('date')
        
        if not company_id or not date_str:
            return Response(
                {"error": "company_id and date are required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
            
        try:
            check_date = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
            company = Company.objects.get(id=company_id)
            
            is_off = Holiday.is_date_off(company, check_date)
            
            # Log action
            self.create_log(
                request, 
                'view', 
                'Holiday',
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
    
    @action(detail=False, methods=['post'])
    def update_non_working_days(self, request):
        """
        Update non-working days for weekly recurring holidays
        """
        company_id = request.data.get('company_id')
        non_working_days = request.data.get('non_working_days')
        
        if not company_id or not non_working_days:
            return Response(
                {"error": "company_id and non_working_days are required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
            
        # Validate non_working_days format
        valid_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
        if isinstance(non_working_days, list):
            for day in non_working_days:
                if day.lower() not in valid_days:
                    return Response(
                        {"error": f"Invalid day: {day}. Must be one of {valid_days}"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            non_working_days_str = ','.join(non_working_days)
        elif isinstance(non_working_days, str):
            non_working_days_str = non_working_days
        else:
            return Response(
                {"error": "non_working_days must be a string or list"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
            
        try:
            # Update or create weekly recurring holiday
            holiday, created = Holiday.objects.update_or_create(
                company_id=company_id,
                is_recurring_weekly=True,
                defaults={
                    'name': 'Weekly Non-Working Days',
                    'non_working_days': non_working_days_str,
                    'recurring_weekly': 1
                }
            )
            
            # Log action
            action_type = 'create' if created else 'update'
            self.create_log(
                request, 
                action_type, 
                'Holiday',
                record_id=holiday.id,
                changes={"non_working_days": non_working_days_str}
            )
            
            serializer = self.get_serializer(holiday)
            return Response(serializer.data)
            
        except Exception as e:
            return Response(
                {"error": str(e)}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

