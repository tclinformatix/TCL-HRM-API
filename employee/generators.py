from employee.models import *
from django.db.models import Max
from django.db.models.functions import Substr, Cast
from django.db.models import IntegerField

class EmployeeIDGenerator:
    
    def generate_employee_id(company, company_location, custom_id=None):
        
        if custom_id:
            # If a custom ID is provided, validate it isn't already in use
            if EmployeeBasicInformation.objects.filter(employee_id=custom_id).exists():
                return False, f"Employee ID {custom_id} is already in use."
            return custom_id
        
        # get company prefix
        company_prefix = company.employee_id_prefix if company else ''
        
        # get location prefix
        location_prefix = company_location.location_id_prefix if company_location else ''
        
        # Form the prefix part of the employee ID
        id_prefix = f"{company_prefix}{location_prefix}"
        
        # Find the highest existing serial number for this prefix
        # Get all employee IDs that start with the prefix
        existing_ids = EmployeeBasicInformation.objects.filter(
            employee_id__startswith=id_prefix
        )
        
        if existing_ids.exists():
            # Extract the serial number parts from existing IDs
            # We need to calculate the length of the prefix to extract the serial number correctly
            prefix_length = len(id_prefix)
            
            # Get the highest serial number
            highest_serial = existing_ids.annotate(
                serial_num=Cast(Substr('employee_id', prefix_length + 1), IntegerField())
            ).aggregate(Max('serial_num'))['serial_num__max'] or 0
            
            # Increment for the new employee
            new_serial = highest_serial + 1
        else:
            # If no existing employees with this prefix, start at 1
            new_serial = 1
        
        # Format the serial number with leading zeros (3 digits)
        formatted_serial = f"{new_serial:03d}"
        
        # Create the complete employee ID
        employee_id = f"{id_prefix}{formatted_serial}"
        
        return employee_id
