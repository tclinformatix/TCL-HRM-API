from business_company.models import EmployeeIDCreationSettings

class EmployeeID:
    
    @staticmethod
    def get_preview_of_employee_id(settings,location,department=None):
        preview = settings.preview_format(location=location,department=department)
        return preview
    
    @staticmethod
    def generate_employee_id(settings, location, department=None):
        """
        Generate a new employee ID based on the provided settings and location.
        If department is provided, it will be included in the ID generation.
        """
        return settings.generate_employee_id(location=location, department=department)