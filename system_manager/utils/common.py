from employee.models import EmployeeBasicInformation
from business_company.models import Company
from authentication.models import HRMUser
from signatory_bridge.client import get_erp_company_uuid


class Common:

    def __init__(self,request):
        self.request = request

    def common_details(self):
        try:
            informations = {}
            hrm_user = HRMUser.objects.get(username=self.request.user.username)
            try:
                employee = EmployeeBasicInformation.objects.select_related('employee_company','employee_designation','employee_department').filter(employee_id=self.request.user.username).first()
                company = Company.objects.filter(id=employee.employee_company.id).first()

                informations['user'] = {
                    "id":hrm_user.id,
                    'is_superuser':hrm_user.is_superuser,
                    "full_name":employee.employee_full_name() if employee else hrm_user.username,
                    "employee_id":employee.employee_id if employee else "",
                    "profile_photo_url":self.request.build_absolute_uri(employee.employee_photo.url) if employee and employee.employee_photo else "",
                    "designation": employee.employee_designation.title if employee else "",
                    "email": "",
                    "designation_id":employee.employee_designation.pk if employee else "",
                    "department_id":employee.employee_department.pk if employee else "",
                    "appointment_location_id":employee.employee_appointment_location.pk if employee else "",
                    "working_location_id":employee.employee_working_location.pk if employee else ""
                }
                informations['company']={
                    "id":company.pk,
                    "company_uuid":get_erp_company_uuid(company.pk),
                    "name":company.name,
                    "short_name":company.short_name,
                    "logo":self.request.build_absolute_uri(company.logo.url) if company.logo else "",
                    "big_logo":self.request.build_absolute_uri(company.big_logo.url) if company.big_logo else "",
                    "small_logo":self.request.build_absolute_uri(company.small_logo.url) if company.small_logo else "",
                    "favicon":self.request.build_absolute_uri(company.favicon.url) if company.favicon else "",

                }
            except Exception:
                # superuser
                return {
                    'username':hrm_user.username,
                    'is_superuser':hrm_user.is_superuser
                }

            return informations
        except Exception:
            raise