from employee.models import EmployeeBasicInformation
from business_company.models import Company
from authentication.models import HRMUser
from signatory_bridge.client import get_erp_company_uuid

from manage_permissions.cache import get_effective_set
from manage_permissions.models import Feature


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

    def _get_employee(self):
        """Current logged-in employee row, or None (e.g. a bare superuser)."""
        return (
            EmployeeBasicInformation.objects
            .select_related(
                'employee_company',
                'employee_designation',
                'employee_department',
                'employee_working_location',
                'employee_appointment_location',
            )
            .filter(employee_id=self.request.user.username)
            .first()
        )

    def _absolute_media_url(self, file_field):
        if not file_field:
            return ""
        try:
            return self.request.build_absolute_uri(file_field.url)
        except Exception:
            return ""

    def my_profile_details(self):
        """
        Dictionary describing the currently logged-in employee: identity,
        placement in the org, personal details, the company they work for,
        their contact information and their view permissions.
        """
        try:
            hrm_user = HRMUser.objects.get(username=self.request.user.username)
            employee = self._get_employee()

            if not employee:
                return {
                    "user_id": hrm_user.id,
                    "username": hrm_user.username,
                    "is_superuser": hrm_user.is_superuser,
                    "is_employee": False,
                }

            personal = getattr(employee, 'employeepersonalinformation', None)
            contact = getattr(employee, 'employeecontactinformation', None)
            company = employee.employee_company
            working_location = employee.employee_working_location
            department = employee.employee_department
            designation = employee.employee_designation

            profile = {
                "user_id": hrm_user.id,
                "is_superuser": hrm_user.is_superuser,
                "is_employee": True,

                "employee_id": employee.employee_id,
                "full_name": employee.employee_full_name(),
                "picture": self._absolute_media_url(employee.employee_photo),
                "employee_status": employee.employee_status,

                "working_location": {
                    "id": working_location.pk,
                    "name": working_location.name,
                } if working_location else None,
                "department": {
                    "id": department.pk,
                    "name": department.name,
                } if department else None,
                "designation": {
                    "id": designation.pk,
                    "title": designation.title,
                } if designation else None,

                "gender": personal.employee_gender if personal else None,
                "date_of_birth": personal.employee_date_of_birth if personal else None,
                "blood_group": personal.employee_blood_group if personal else None,

                "company": {
                    "id": company.pk,
                    "company_uuid": get_erp_company_uuid(company.pk),
                    "name": company.name,
                    "short_name": company.short_name,
                    "logo": self._absolute_media_url(company.logo),
                } if company else None,

                "contact_information": {
                    "personal_contact_no": contact.employee_personal_contact_no,
                    "alternative_contact_no": contact.employee_alternative_contact_no,
                    "office_contact_no": contact.employee_office_contact_no,
                    "personal_email": contact.employee_personal_email,
                    "office_email": contact.employee_office_email,
                    "present_address": contact.employee_present_address,
                    "permanent_address": contact.employee_permanent_address,
                } if contact else None,
            }

            return profile
        except Exception:
            raise

    def update_my_profile_picture(self, picture):
        """
        Replace the logged-in employee's profile picture. The previous file
        is removed from storage only after the new one is saved, so a failed
        upload never leaves the employee without a photo.
        """
        try:
            employee = self._get_employee()
            if not employee:
                return None

            old_photo_name = employee.employee_photo.name if employee.employee_photo else None
            storage = employee.employee_photo.storage

            employee.employee_photo = picture
            employee.save(update_fields=['employee_photo'])

            if old_photo_name and old_photo_name != employee.employee_photo.name and storage.exists(old_photo_name):
                storage.delete(old_photo_name)

            return {
                "employee_id": employee.employee_id,
                "picture": self._absolute_media_url(employee.employee_photo),
            }
        except Exception:
            raise

    def employee_permission_feature_and_view_list(self):
        """
        Dictionary of the features the currently logged-in employee has the
        `view` permission on. Keyed by feature slug -> human-readable label.
        """
        try:
            hrm_user = HRMUser.objects.get(username=self.request.user.username)
            employee = self._get_employee()
            company_id = (
                employee.employee_company_id
                if employee and employee.employee_company_id
                else None
            )

            effective = get_effective_set(hrm_user, company_id)

            view_feature_names = sorted(
                key.split(":", 1)[0]
                for key in effective
                if key.endswith(":view")
            )

            labels = dict(
                Feature.objects.filter(name__in=view_feature_names)
                .values_list('name', 'description')
            )

            return {
                name: (labels.get(name) or name)
                for name in view_feature_names
            }
        except Exception:
            raise
