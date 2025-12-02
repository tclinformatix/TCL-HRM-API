from employee.models import EmployeeSpecificHoliday
from employee.serializers import EmployeeSpecificHolidaySerializer
from system_manager.utils import PrivateUserData
from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeBasicInformationSerializer
from business_company.models import Company,CompanyLocation,CompanyDepartment,Designation
from business_company.serializers import CompanySerializer,CompanyLocationSerializer,CompanyDepartmentSerializer,DesignationSerializer


class EmployeeSpecificHolidayUtil:

    def __init__(self,request):
        self.request = request

    def get_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(self.request)
    
    def fetch_utils(self):

        try:   
            companies,locations = self.get_allowed_data(self.request)
            company_ids = [com.id for com in companies]
            location_ids = [loc.id for loc in locations]
            employees = EmployeeBasicInformation.objects.filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
            employee_serailizer = EmployeeBasicInformationSerializer(employees,many=True)

            company = Company.objects.filter(id__in=company_ids)
            company_serializer = CompanySerializer(company,many=True)

            location = CompanyLocation.objects.filter(company__in=companies,id__in=location_ids).select_related('company')
            location_serializer = CompanyLocationSerializer(location,many=True)

            department = CompanyDepartment.objects.filter(company__in=companies,location__in=locations).select_related('company')
            department_serializer = CompanyDepartmentSerializer(department,many=True)

            designation = Designation.objects.filter(company__in=companies).select_related('company')
            designation_serializer = DesignationSerializer(designation,many=True)

            return {
                'employees':employee_serailizer.data,
                'companies':company_serializer.data,
                'locations':location_serializer.data,
                'departments':department_serializer.data,
                'designations':designation_serializer.data
            }


        except Exception as e:
            return {'error':f'Error fetching employee specific holiday utils: {e}'}
        
    def fetch_all_employee_specific_holidays(self):

        try:
            company_id = self.request.query_params.get('company_id',None)
            employee_id = self.request.query_params.get('employee_id',None)
            companies,locations = self.get_allowed_data(self.request)
            query_set = EmployeeSpecificHoliday.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related('employee').order_by('-pk')
            if company_id:
                company = Company.objects.get(pk=company_id)
                query_set = query_set.filter(employee__employee_company=company)
            if employee_id:
                query_set = query_set.filter(employee__employee_id=employee_id)
            
            serializer = EmployeeSpecificHolidaySerializer(query_set,many=True)
            return serializer.data

        except Exception as e:
            return {'error':f'Error fetching employee specific holiday: {e}'}
        
    def create_employee_specific_holidays(self):
        try:
            data = self.request.data
            serializer = EmployeeSpecificHolidaySerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                return serializer.data
            else:
                return {'error':serializer.errors}
        except Exception as e:
            return {'error':f'Error creating employee specific holiday: {e}'}
        
    def update_employee_specific_holidays(self,pk):
        try:
            data = self.request.data
            instance= EmployeeSpecificHoliday.objects.get(pk=pk)
            serializer = EmployeeSpecificHolidaySerializer(instance=instance,data=data,partial=True)
            if serializer.is_valid():
                serializer.save()
                return serializer.data
            else:
                return {'error':serializer.errors}
        except Exception as e:
            return {'error':f'Error updating employee specific holiday: {e}'}
    
    def delete_employee_specific_holidays(self,pk):
        try:
            instance= EmployeeSpecificHoliday.objects.get(pk=pk)
            instance.delete()
            return {'success':'deleted'}
        except Exception as e:
            return {'error':f'Error deleting employee specific holiday: {e}'}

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
                    existing_holiday = EmployeeSpecificHoliday.objects.filter(
                        employee_id=employee_id
                    ).first()
                    
                    if existing_holiday:
                        serializer = EmployeeSpecificHolidaySerializer(instance=existing_holiday,data=employee_data,partial=True)
                    else:
                        serializer = EmployeeSpecificHolidaySerializer(data=employee_data)
                    
                    if serializer.is_valid():
                        serializer.save()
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
            
        except Exception as e:
            return {'error': f'Error in bulk update: {str(e)}'}
        
    @staticmethod
    def remove_employee_with_specific_holiday(employee_list, attendance_date):

        day_name = attendance_date.strftime('%A').lower()
        employees_with_holiday_ids = EmployeeSpecificHoliday.objects.filter(
            employee__in=employee_list,
            holiday_days__contains=day_name
        ).values_list('employee_id', flat=True)
        if hasattr(employee_list, 'exclude'): 
            return employee_list.exclude(employee_id__in=employees_with_holiday_ids)
        else: 
            return [emp for emp in employee_list if emp.id not in employees_with_holiday_ids]
        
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
