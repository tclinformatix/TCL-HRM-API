from business_company.models import EmployeeIDCreationSettings,EmployeeIDHistory

class EmployeeID:
    
    def get_preview_of_employee_id_settings_by_location(settings,location):
        preview = settings.preview_format(location=location)
        return preview