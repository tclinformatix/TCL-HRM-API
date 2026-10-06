from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from business_company.models import Holiday
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from business_company.models import Company
from ...serializers.holiday_serializer import HolidaySerializer,HolidayListSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
import datetime

class HolidayUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        return builder.build()


    def fetch_holidays(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            location_id = self.request.query_params.get("location_id")
            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)
            queryset = Holiday.objects.filter(
                Q(location__in=self.locations) | Q(location__isnull=True),
                company__id=company_id,
            ).order_by('-created_at')
            search = self.request.query_params.get("search")

            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = HolidayListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='Holiday',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            holiday = get_object_or_404(Holiday, id=pk)
            PrivateUserData.can_action(self.request,holiday.company.pk)
            return HolidaySerializer(holiday).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            data = self.request.data.copy() 
            PrivateUserData.can_action(self.request,data.get('company'))
            # Form posts send the string "false", which is truthy.
            if str(data.get('is_recurring_weekly')).lower() in ('false', '0', ''):
                data['is_recurring_weekly'] = False
            if data.get('is_recurring_weekly'):
                if data.get('date') == '':
                    data['date'] = None
                if data.get('end_date') == '':
                    data['end_date'] = None
            
            if data.get('is_recurring_weekly') and not data.get('non_working_days'):
                company_id = data.get('company')
                
                if company_id:
                    try:
                        company = Company.objects.get(id=company_id)
                        if not hasattr(company, 'attendance_settings'):
                            raise ValidationError("No Attendance Settings Configured for this company")
                        settings = company.attendance_settings
                        all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                        working_days = []
                        if isinstance(settings.working_days, list):
                            working_days = [day.lower().strip() for day in settings.working_days]
                        elif isinstance(settings.working_days, str):
                            working_days = [day.lower().strip() for day in settings.working_days.split(',') if day.strip()]
                        else:
                            try:
                                working_days = [day.lower().strip() for day in settings.working_days]
                            except (TypeError, AttributeError):
                                raise ValidationError("Invalid working_days format in company settings")

                        valid_working_days = [day for day in working_days if day in all_days]
                        if not valid_working_days:
                            raise ValidationError("No valid working days found in company settings. Please check company configuration.")

                        non_working = [day for day in all_days if day not in valid_working_days]
                        
                        if non_working:
                            data['non_working_days'] = ','.join(non_working)
                        else:
                            raise ValidationError("No non-working days available. All days are marked as working days in company settings.")

                    except Exception as e:
                        raise ValidationError(f"Could not auto-populate non-working days: {str(e)}")

                else:
                    raise ValidationError("Company is required for weekly recurring holidays")

            serializer = HolidaySerializer(data=data)
            serializer.is_valid(raise_exception=True)
            holiday = serializer.save(created_by_id=self.request.user.username)
            self.log_action(
                request=self.request, 
                action='CREATE', 
                model_name='Holiday', 
                record_id=holiday.id,
                changes=data
            )
            response_data = serializer.data
            if holiday.is_recurring_weekly and holiday.non_working_days:
                try:
                    days_list = [day.strip().capitalize() for day in holiday.non_working_days.split(',')]
                    response_data['non_working_days_display'] = ', '.join(days_list)
                    response_data['message'] = "Holiday created successfully with non-working days auto-populated from company settings"
                except Exception as e:
                    print(f"DEBUG: Error formatting non_working_days_display: {str(e)}")  # Debug log
                    # Continue without the display formatting
            return response_data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            holiday = get_object_or_404(Holiday, id=pk)
            PrivateUserData.can_action(self.request,holiday.company.pk)
            old_data = HolidaySerializer(holiday).data
            data = self.request.data.copy()
            if 'date' in data and data['date']:
                try:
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
                        raise ValidationError("Invalid date format. Try YYYY-MM-DD or DD-MM-YYYY")
                except Exception as e:
                    raise ValidationError(f"Date parsing error: {str(e)}")
            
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
                        raise ValidationError("Invalid end_date format. Try YYYY-MM-DD or DD-MM-YYYY")
                except Exception as e:
                    raise ValidationError(f"End date parsing error: {str(e)}")
            
            if str(data.get('is_recurring_weekly', True)).lower() in ('false', '0'):
                data['is_recurring_weekly'] = False
            if data.get('is_recurring_weekly'):
                # For weekly holidays, date and end_date are not required
                if data.get('date') == '':
                    data['date'] = None
                if data.get('end_date') == '':
                    data['end_date'] = None
                    
            if data.get('is_recurring_weekly') and not data.get('non_working_days') and holiday.company:
                # Try to auto-populate non_working_days from company settings
                try:
                    settings = holiday.company.attendance_settings
                    all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                    if isinstance(settings.working_days, list):
                        working_days = [day.lower().strip() for day in settings.working_days]
                    elif isinstance(settings.working_days, str):
                        working_days = [day.lower().strip() for day in settings.working_days.split(',') if day.strip()]
                    else:
                        # Handle other iterable types
                        try:
                            working_days = [day.lower().strip() for day in settings.working_days]
                        except (TypeError, AttributeError):
                            raise ValidationError("Invalid working_days format in company settings")
                    
                    valid_working_days = [day for day in working_days if day in all_days]
                    
                    if not valid_working_days:
                        raise ValidationError("No valid working days found in company settings. Please check company configuration.")
                    
                    non_working = [day for day in all_days if day not in valid_working_days]
                    
                    if non_working:
                        data['non_working_days'] = ','.join(non_working)
                    else:
                        raise ValidationError("No non-working days available. All days are marked as working days in company settings.")
                except Exception as e:
                    raise ValidationError(f"Could not auto-populate non-working days: {str(e)}")
            
            if holiday.is_recurring_weekly and str(data.get('is_recurring_weekly', True)).lower() in ('false', '0'):
                data['non_working_days'] = None
            
            serializer = HolidaySerializer(holiday, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            new_company = serializer.validated_data.get('company')
            if new_company:
                PrivateUserData.can_action(self.request, new_company.pk)
            serializer.save(updated_by_id=self.request.user.username)
            
            # Log update operation
            changes = {
                'old': old_data,
                'new': serializer.data
            }
            self.log_action(
                request=self.request, 
                action='UPDATE', 
                model_name='Holiday', 
                record_id=holiday.id,
                changes=changes
            )
            
            if getattr(holiday, '_prefetched_objects_cache', None):
                holiday._prefetched_objects_cache = {}
            response_data = serializer.data
            
            if holiday.is_recurring_weekly and holiday.non_working_days:
                days_list = [day.strip().capitalize() for day in holiday.non_working_days.split(',')]
                response_data['non_working_days_display'] = ', '.join(days_list)
                if 'non_working_days' in data:
                    response_data['message'] = "Holiday updated with specified non-working days"
                else:
                    response_data['message'] = "Holiday updated with auto-populated non-working days"
            return response_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            holiday = get_object_or_404(Holiday, id=pk)
            PrivateUserData.can_action(self.request,holiday.company.pk)
            old_data = HolidaySerializer(holiday).data
            holiday.delete()
            self.log_action(
                request=self.request, 
                action='DELETE', 
                model_name='Holiday', 
                record_id=old_data.get('id'),
                changes={
                    'deleted_holiday': old_data
                }
            )
            return {'successful':'Delete Successfully'}
                    
        except Exception:
            raise