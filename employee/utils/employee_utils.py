from django.contrib.auth import get_user_model
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from rest_framework import status

class EmployeeUtils:

    def __init__(self,request):
        self.request = request
    
    def create_user_account(self):
        try:
            employee_id = self.request.data.get('employee_id')
            company_id = self.request.data.get('company_id')
            reset_password = self.request.data.get('reset_password',False)

            if not employee_id or not company_id:
                return {'error':'Company Id or Employee Id must be provided'},status.HTTP_400_BAD_REQUEST
            
            User = get_user_model()
            company = Company.objects.get(pk=company_id)
            employee = EmployeeBasicInformation.objects.filter(employee_company=company,employee_id=employee_id).first()
            username = employee.employee_id.strip()
            password = f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"

            user = User.objects.filter(employee_profile_id=employee.employee_id).first()
            if user:
                if reset_password:
                    user.username = username
                    user.is_verified = True
                    user.is_active = True
                    user.is_blocked = False
                    user.set_password(password)
                    user.save()
                    message = f"Updated user for employee: {username}"
                else:
                    message = f"Already Exists"
            else:
                user = User(username=username,employee_profile=employee,is_verified=True,is_active=True,is_blocked=False)
                user.set_password(password)
                user.save()
                message = f"Created new user for employee: {username}"

            return {'success':message},status.HTTP_201_CREATED
            
        except Exception as e:
            return {'error':f'Error creating user account for employee id: {employee_id}'}

    @staticmethod    
    def create_user_account_static(employee_id,company_id):
        try:

            if not employee_id or not company_id:
                return {'error':'Company Id or Employee Id must be provided'},status.HTTP_400_BAD_REQUEST
            
            User = get_user_model()
            company = Company.objects.get(pk=company_id)
            employee = EmployeeBasicInformation.objects.filter(employee_company=company,employee_id=employee_id).first()
            username = employee.employee_id.strip()
            password = f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"

            user = User.objects.filter(employee_profile_id=employee.employee_id).first()
            if user:
                user.username = username
                user.is_verified = True
                user.is_active = True
                user.is_blocked = False
                user.set_password(password)
                user.save()
                message = f"Updated user for employee: {username}"
            else:
                user = User(username=username,employee_profile=employee,is_verified=True,is_active=True,is_blocked=False)
                user.set_password(password)
                user.save()
                message = f"Created new user for employee: {username}"

            return {'success':message},status.HTTP_201_CREATED
            
        except Exception as e:
            return {'error':f'Error creating user account for employee id: {employee_id}'}