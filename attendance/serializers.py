from rest_framework import serializers
from business_company.serializers import *
from . models import *
from employee.models import EmployeeWorkSchedule
from decimal import Decimal

from rest_framework import serializers
from .models import AttendanceSettings, Company

class AttendanceSettingsSerializer(serializers.ModelSerializer):
    """
    Serializer for the AttendanceSettings model with comprehensive validation.
    """
    company = serializers.PrimaryKeyRelatedField(
        queryset=Company.objects.all(),
        write_only=True
    )
    
    # Explicitly define these fields to handle MultiSelectField properly
    tracking_methods = serializers.MultipleChoiceField(choices=AttendanceSettings.TRACKING_METHOD_CHOICES)
    working_days = serializers.MultipleChoiceField(choices=AttendanceSettings.DAY_CHOICES)
    
    class Meta:
        model = AttendanceSettings
        fields = [
            'id', 
            'company', 
            'tracking_methods', 
            'working_days', 
            'standard_work_hours',
            'grace_period_minutes', 
            'overtime_enabled', 
            'geolocation_required',
            'created_at', 
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def validate_standard_work_hours(self, value):
        """Validate that standard work hours are within a reasonable range."""
        if value < 1 or value > 24:
            raise serializers.ValidationError("Standard work hours must be between 1 and 24.")
        return value
    
    def validate_grace_period_minutes(self, value):
        """Validate that grace period is within allowed range."""
        if value < 0 or value > 120:
            raise serializers.ValidationError("Grace period must be between 0 and 120 minutes.")
        return value
    
    def validate(self, data):
        """Additional validation for combined fields."""
        if 'working_days' in data and not data['working_days']:
            raise serializers.ValidationError("At least one working day must be selected.")
        if 'tracking_methods' in data and not data['tracking_methods']:
            raise serializers.ValidationError("At least one tracking method must be selected.")
        return data
    

class WorkShiftSerializer(serializers.ModelSerializer):

    """
    Serializer for the WorkShift model with validation.
    """
    class Meta:
        model = WorkShift
        fields = [
            'company',
            'department',
            'location',
            'name',
            'start_time',
            'end_time',
            'break_duration_minutes',
            'flexible_hours',
            'grace_period_minutes',
            'is_night_shift',
            'created_at',
            'updated_at'
        ]
        
    def validate(self, data):
        """
        Validate the most critical WorkShift data constraints
        """
        if 'start_time' in data and 'end_time' in data:
            if data['start_time'] >= data['end_time']:
                raise serializers.ValidationError("End time must be after start time")
        if 'break_duration_minutes' in data and data['break_duration_minutes'] < 0:
            raise serializers.ValidationError("Break duration cannot be negative")
            
        if 'grace_period_minutes' in data and data['grace_period_minutes'] < 0:
            raise serializers.ValidationError("Grace period cannot be negative")
            
        return data
    
class AttendanceRecordSerializer(serializers.ModelSerializer):

    """
    This serializer is for serializing and validating attendance record data
    """

    employee_name = serializers.SerializerMethodField(read_only=True)
    
    class Meta:
        model = AttendanceRecord
        fields = [
            'id',
            'employee',
            'employee_name',
            'date',
            'check_in_time',
            'check_out_time',
            'status',
            'check_in_method',
            'check_out_method',
            'check_in_location',
            'check_out_location',
            'workhours',
            'overtime_hours',
            'is_regularized',
            'notes',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'overtime_hours']
    
    def get_employee_name(self, obj):
        """
        Get the employee's full name.
        """
        first_name = obj.employee.employee_first_name or ""
        middle_name = obj.employee.employee_middle_name or ""
        last_name = obj.employee.employee_last_name or ""
        
        if middle_name:
            full_name = f"{first_name} {middle_name} {last_name}".strip()
        else:
            full_name = f"{first_name} {last_name}".strip()
            
        return full_name if full_name else "Employee Name Not Available"
    
    def validate(self, data):
        """
        Validate data and calculate work hours and overtime.
        """
        # Validate check-in and check-out times
        if 'check_in_time' in data and 'check_out_time' in data:
            if data['check_in_time'] >= data['check_out_time']:
                raise serializers.ValidationError("Check-out time must be after check-in time")
            
            # Calculate work hours
            time_diff = (data['check_out_time'] - data['check_in_time']).total_seconds() / 3600
            work_hours = round(time_diff, 2)
            
            # Set work hours if not provided
            if 'workhours' not in data:
                data['workhours'] = Decimal(str(work_hours))
            # Or validate if provided
            elif abs(float(data['workhours']) - work_hours) > 0.01:
                raise serializers.ValidationError("Work hours should match the difference between check-in and check-out times")
            
            employee = data.get('employee') or self.instance.employee if self.instance else None
            date = data.get('date') or self.instance.date if self.instance else None
            
            if employee and date:
                standard_hours = self.get_standard_work_hours(employee, date)
                overtime = max(0, float(data['workhours']) - standard_hours)
                data['overtime_hours'] = Decimal(str(round(overtime, 2)))
        
        return data
    
    def get_standard_work_hours(self, employee, date):
        """
        Get standard work hours for the employee's schedule based on the date.
        """
        try:
            # Find the employee's work schedule for this date
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                effective_from__lte=date,
                effective_to__gte=date
            ).first()
            
            if work_schedule:
                workshift = work_schedule.workshift
                
                start_time = workshift.start_time
                end_time = workshift.end_time
                
                # Calculate hours between start and end times
                start_minutes = start_time.hour * 60 + start_time.minute
                end_minutes = end_time.hour * 60 + end_time.minute
                
                # Handle overnight shifts where end time is before start time
                if end_minutes < start_minutes:
                    end_minutes += 24 * 60  # Add 24 hours
                
                total_minutes = end_minutes - start_minutes
                
                # Subtract break duration
                total_minutes -= workshift.break_duration_minutes
                
                # Convert to hours
                standard_hours = total_minutes / 60
                
                return standard_hours
        except Exception as e:
            # Log the error
            print(f"Error calculating standard hours: {e}")
        
        # Fallback to default if no schedule found or error occurred
        return 0

class AttendanceRegularizationRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField(read_only=True)
    approval_status = serializers.SerializerMethodField(read_only=True)
    
    class Meta:
        model = AttendanceRegularizationRequest
        fields = [
            'id',
            'attendance_record',
            'employee',
            'employee_name',
            'date',
            'requested_check_in_time',
            'requested_check_out_time',
            'reason',
            'approval_status',
            'reviewed_at',
            'reviewer_comments',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'reviewed_at']
    
    def get_employee_name(self, obj):
        """
        Get the employee's full name.
        """
        first_name = obj.employee.employee_first_name or ""
        middle_name = obj.employee.employee_middle_name or ""
        last_name = obj.employee.employee_last_name or ""
        
        if middle_name:
            full_name = f"{first_name} {middle_name} {last_name}".strip()
        else:
            full_name = f"{first_name} {last_name}".strip()
            
        return full_name if full_name else "Employee Name Not Available"
    
    def get_approval_status(self, obj):
        """
        Determine approval status based on reviewer_comments.
        """
        if obj.reviewer_comments:
            return "Reviewed"
        return "Pending"
    
    def validate(self, data):
        """
        Validate the regularization request data.
        """
        # Validate check-in and check-out times
        if 'requested_check_in_time' in data and 'requested_check_out_time' in data:
            if data['requested_check_in_time'] >= data['requested_check_out_time']:
                raise serializers.ValidationError("Requested check-out time must be after check-in time")
        
        # Validate date matches check-in date
        if 'date' in data and 'requested_check_in_time' in data:
            if data['date'] != data['requested_check_in_time'].date():
                raise serializers.ValidationError("Date must match the date of requested check-in time")
        
        return data