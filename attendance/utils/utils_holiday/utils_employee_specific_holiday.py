from employee.models import EmployeeSpecificHoliday
from employee.serializers import EmployeeSpecificHolidaySerializer
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.pagination import Pagination
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from employee.models import EmployeeBasicInformation
from system_manager.utils.name_search import NameSearch
from django.db.models import Q

class EmployeeSpecificHolidayUtil(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)
    
    def fetch_utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")
        department = self.request.query_params.get("department","false")
        designation = self.request.query_params.get("designation","false")
        employee = self.request.query_params.get("employee","false")

        if static == "true":
            builder.add_choices("day_choices",EmployeeSpecificHoliday.DAY_CHOICES)
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        if department == "true":
            builder.add_department()
        if designation == "true":
            builder.add_designation()
        if employee == "true":
            builder.add_employee(status=['Active'])
        
        return builder.build()
        
    def fetch_all_employee_specific_holidays(self):

        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            location_id = self.request.query_params.get("location_id")
            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            queryset = EmployeeSpecificHoliday.objects.filter(employee__employee_company__id=company_id,
                                                              employee__employee_working_location__in=self.locations).order_by('-pk')
            department_id = self.request.query_params.get("department_id")
            designation_id = self.request.query_params.get("designation_id")
            employee_id = self.request.query_params.get('employee_id')
            search = self.request.query_params.get('search')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if designation_id:
                queryset = queryset.filter(employee__employee_designation__id=designation_id)
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search) |
                    Q(employee__employee_id__icontains=search)|
                    Q(employee__employee_department__name=search)|
                    Q(employee__employee_designation__title=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeSpecificHolidaySerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeSpecificHoliday',
                record_id='all',
            )
            return data
        
        except Exception:
            raise
    @transaction.atomic  
    def create_employee_specific_holidays(self):
        try:
            data = self.request.data
            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=data.get("employee"))
            PrivateUserData.can_action(self.request,employee.employee_company.pk)
            serializer = EmployeeSpecificHolidaySerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save(created_by=EmployeeBasicInformation.objects.get(employee_id=self.request.user.username))
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeSpecificHoliday',
                record_id=str(instance.id),
                changes=serializer.data
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic  
    def update_employee_specific_holidays(self,pk):
        try:
            data = self.request.data
            instance= EmployeeSpecificHoliday.objects.select_related('employee','employee__employee_company').get(pk=pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            old_data = EmployeeSpecificHolidaySerializer(instance).data
            serializer = EmployeeSpecificHolidaySerializer(instance=instance,data=data,partial=True)
            serializer.is_valid(raise_exception=True)
            new_employee = serializer.validated_data.get('employee')
            if new_employee:
                PrivateUserData.can_action(self.request, new_employee.employee_company_id)
            serializer.save(updated_by=EmployeeBasicInformation.objects.get(employee_id=self.request.user.username))
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeSpecificHoliday',
                record_id=str(pk),
                changes=changes
                )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic  
    def delete_employee_specific_holidays(self,pk):
        try:
            instance= EmployeeSpecificHoliday.objects.select_related('employee','employee__employee_company').get(pk=pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            instance.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeSpecificholiday',
                record_id=str(pk)
            )
            return {'success':'deleted'}
        except Exception:
            raise

    @transaction.atomic  
    def bulk_update_employee_specific_holidays(self):
    
        try:
            data = self.request.data
            employees_data = data.get('employees', [])
            
            if not employees_data:
                return {'error': 'No employee data provided'}
            
            success_list = []
            error_list = []
            
            for employee_data in employees_data:
                employee_id = employee_data.get('employee')
                
                if not employee_id:
                    error_list.append({'data': employee_data,'error': 'Employee ID is required'})
                    continue
                
                try:
                    existing_holiday = EmployeeSpecificHoliday.objects.select_related('employee','employee__employee_company').filter(
                        employee_id=employee_id
                    ).first()
                    
                    if existing_holiday:
                        PrivateUserData.can_action(self.request,existing_holiday.employee.employee_company.pk)
                        serializer = EmployeeSpecificHolidaySerializer(instance=existing_holiday,data=employee_data,partial=True)
                    else:
                        employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=employee_id)
                        PrivateUserData.can_action(self.request,employee.employee_company.pk)
                        serializer = EmployeeSpecificHolidaySerializer(data=employee_data)
                    
                    if serializer.is_valid():
                        x = serializer.save()
                        self.log_action(
                            request=self.request,
                            action='CREATE',
                            model_name='EmployeeSpecificHoliday',
                            record_id=str(x.id),
                            changes=serializer.data
                        )
                        success_list.append({
                            'employee': employee_id,
                            'data': serializer.data,
                            'action': 'updated' if existing_holiday else 'created'
                        })
                    else:
                        error_list.append({
                            'employee': employee_id,
                            'errors': serializer.errors
                        })
                        
                except Exception as e:
                    error_list.append({
                        'employee': employee_id,
                        'error': str(e)
                    })
            
            return {
                'success': success_list,
                'errors': error_list,
                'total_processed': len(employees_data),
                'successful': len(success_list),
                'failed': len(error_list)
            }
            
        except Exception:
            raise
        
    @staticmethod
    def employee_has_specific_holiday(employee,attendance_date):

        day_name = attendance_date.strftime('%A').lower()
        employees_with_holiday = EmployeeSpecificHoliday.objects.filter(
            employee=employee,
            holiday_days__contains=day_name
        ).first()

        if employees_with_holiday:
            return True
        else:
            return False
