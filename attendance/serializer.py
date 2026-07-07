from rest_framework import serializers
from business_company.serializers import *
from .models import *
from employee.models import EmployeeWorkSchedule
from decimal import Decimal
from rest_framework import serializers
from .models import AttendanceSettings, Company
import pytz
from service_leave_management.models import LeaveRequest
from notification.utils.service import notification_service

class AttendanceSettingsSerializer(serializers.ModelSerializer):
    """
    Serializer for the AttendanceSettings model with comprehensive validation.
    """
    company = serializers.PrimaryKeyRelatedField(
        queryset=Company.objects.all()
    )
    
    # Explicitly define these fields to handle MultiSelectField properly
    tracking_methods = serializers.MultipleChoiceField(choices=AttendanceSettings.TRACKING_METHOD_CHOICES)
    working_days = serializers.MultipleChoiceField(choices=AttendanceSettings.DAY_CHOICES)

    WORKING_DAYS_ORDER = [
        'saturday', 'sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday'
    ]
    
    class Meta:
        model = AttendanceSettings
        fields = [
            'id', 
            'company', 
            'tracking_methods', 
            'working_days', 
            'standard_work_hours',
            'overtime_enabled', 
            'geolocation_required',
            'strict_attendance',
            'auto_lock_enabled',
            'lock_day_of_month',
            'week_start_date',
            'created_at', 
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def validate_standard_work_hours(self, value):
        """Validate that standard work hours are within a reasonable range."""
        if value < 1 or value > 24:
            raise serializers.ValidationError("Standard work hours must be between 1 and 24.")
        return value
    
    def validate(self, data):
        """Additional validation for combined fields."""
        if 'working_days' in data and not data['working_days']:
            raise serializers.ValidationError("At least one working day must be selected.")
        if 'tracking_methods' in data and not data['tracking_methods']:
            raise serializers.ValidationError("At least one tracking method must be selected.")
        return data
    
    def to_representation(self, instance):
        rep = super().to_representation(instance)
        working_days_keys = rep.get('working_days', [])

        day_display_map = dict(AttendanceSettings.DAY_CHOICES)
        ordered_days = [day_display_map[k] for k in self.WORKING_DAYS_ORDER if k in working_days_keys]
        rep['working_days'] = ordered_days
        return rep
    

class WorkShiftSerializer(serializers.ModelSerializer):

    """
    Serializer for the WorkShift model with validation.
    """
    is_24_hour_shift = serializers.SerializerMethodField()
    class Meta:
        model = WorkShift
        fields = [
            'id',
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
            'repeat_late_schedule',
            'is_24_hour_shift',
            'created_at',
            'updated_at'
        ]

    def get_is_24_hour_shift(self, obj):
        return obj.is_24_hour_shift
        
    def validate(self, data):
        validated_data = super().validate(data)
        break_minutes = validated_data.get('break_duration_minutes')
        if break_minutes is not None and break_minutes < 0:
            raise serializers.ValidationError("Break duration cannot be negative")

        return validated_data

    def create(self, validated_data):
        companies = validated_data.pop('company', [])
        departments = validated_data.pop('department', [])
        locations = validated_data.pop('location', [])

        workshift = WorkShift.objects.create(**validated_data)
        workshift.company.set(companies)
        workshift.department.set(departments)
        workshift.location.set(locations)
        return workshift
    
class AttendanceRecordSerializer(serializers.ModelSerializer):
    """
    This serializer is for serializing and validating attendance record data
    """

    employee_name = serializers.SerializerMethodField(read_only=True)
    leave_id = serializers.SerializerMethodField(read_only=True)
    display_notes= serializers.SerializerMethodField()
    designation = serializers.CharField(source='employee.employee_designation.title', read_only=True)
    employee_department = serializers.CharField(source='employee.employee_department.name', read_only=True)
    employee_location = serializers.CharField(source='employee.employee_working_location.name', read_only=True)
    status = serializers.SerializerMethodField()
    leave_details = serializers.SerializerMethodField()
    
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
            'late_minutes',
            'workhours',
            'overtime_hours',
            'is_regularized',
            'notes',
            'display_notes',
            'manually_attendance_notes',
            'leave_id',
            'is_locked',
            'locked_at',
            'locked_by',
            'created_at',
            'updated_at',
            'created_by',
            'updated_by',
            'designation',
            'employee_department',
            'employee_location',
            'leave_details',
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_status(self,obj):
        return obj.status
    
    def get_employee_name(self, obj):
        """Get the employee's full name."""
        try:
            first_name = obj.employee.employee_first_name or ""
            middle_name = obj.employee.employee_middle_name or ""
            last_name = obj.employee.employee_last_name or ""
            
            if middle_name:
                full_name = f"{first_name} {middle_name} {last_name}".strip()
            else:
                full_name = f"{first_name} {last_name}".strip()
                
            return full_name if full_name else "Employee Name Not Available"
        except:
            return "Employee Name Not Available"
        
    def get_leave_id(self,obj):
        if LeaveRequest.objects.filter(employee=obj.employee,leave_start_date__lte = obj.date,leave_end_date__gte=obj.date,status='Approved').exists():
            return LeaveRequest.objects.filter(employee=obj.employee,leave_start_date__lte = obj.date,leave_end_date__gte=obj.date,status='Approved').first().leave_policy.pk
        else:
            return None
        
    def validate(self, data):
        """Validate data and calculate work hours with proper break handling."""
        
        # Validate check-in and check-out times
        if 'check_in_time' in data and 'check_out_time' in data:
            if data['check_in_time'] and data['check_out_time']:
                if data['check_in_time'] >= data['check_out_time']:
                    raise serializers.ValidationError("Check-out time must be after check-in time")
                
                # Calculate work hours WITH break time deduction
                employee = data.get('employee') or (self.instance.employee if self.instance else None)
                date = data.get('date') or (self.instance.date if self.instance else None)
                
                calculated_work_hours = self.calculate_work_hours_with_break(
                    data['check_in_time'], 
                    data['check_out_time'], 
                    employee, 
                    date
                )
                
                # Set work hours if not provided
                if 'workhours' not in data or data['workhours'] is None:
                    data['workhours'] = Decimal(str(calculated_work_hours))
                else:
                    # Validate provided work hours (allow 0.1 hour tolerance)
                    if abs(float(data['workhours']) - calculated_work_hours) > 0.1:
                        raise serializers.ValidationError(
                            f"Work hours ({data['workhours']}) should match calculated hours "
                            f"({calculated_work_hours}) based on check-in/check-out times with break deduction."
                        )
                
                # Calculate overtime
                if employee and date:
                    standard_hours = self.get_standard_work_hours(employee, date)
                    overtime = max(0, calculated_work_hours - standard_hours)
                    data['overtime_hours'] = Decimal(str(round(overtime, 2)))
        
        return data
    
    def calculate_work_hours_with_break(self, check_in_time, check_out_time, employee, date):
        """Calculate work hours with proper break time deduction."""
        
        # Calculate raw time difference
        time_diff = check_out_time - check_in_time
        total_minutes = int(time_diff.total_seconds() / 60)
        
        # Get break minutes from work schedule or use default
        break_minutes = self.get_break_minutes(employee, date, total_minutes)
        
        # Calculate net working hours
        net_working_minutes = max(0, total_minutes - break_minutes)
        work_hours = round(net_working_minutes / 60, 2)
        
        return work_hours
    
    def get_break_minutes(self, employee, date, total_minutes):
        """Get break minutes from work schedule or use default logic."""
        
        if not employee or not date:
            # Default logic
            total_hours = total_minutes / 60
            return 60 if total_hours > 6 else 0
        
        try:
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=date,
                effective_to__gte=date
            ).first()
            
            if work_schedule and work_schedule.workshift:
                return getattr(work_schedule.workshift, 'break_duration_minutes', 60)
            else:
                # Default logic
                total_hours = total_minutes / 60
                return 60 if total_hours > 6 else 0
                
        except Exception:
            # Fallback to default
            total_hours = total_minutes / 60
            return 60 if total_hours > 6 else 0


    def get_standard_work_hours(self, employee, date):
        """Get standard work hours for the employee's schedule based on the date."""
        try:
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                effective_from__lte=date,
                effective_to__gte=date,
                is_current=True
            ).first()
            
            if work_schedule and work_schedule.workshift:
                workshift = work_schedule.workshift
                
                start_time = workshift.start_time
                end_time = workshift.end_time
                
                # Calculate hours between start and end times
                start_minutes = start_time.hour * 60 + start_time.minute
                end_minutes = end_time.hour * 60 + end_time.minute
                
                # Handle overnight shifts
                if end_minutes < start_minutes:
                    end_minutes += 24 * 60
                
                total_minutes = end_minutes - start_minutes
                
                # Subtract break duration to get standard work hours
                standard_work_minutes = total_minutes - getattr(workshift, 'break_duration_minutes', 60)
                standard_hours = max(0, standard_work_minutes / 60)
                
                return standard_hours
        except Exception as e:
            print(f"Error calculating standard hours: {e}")
        
        # Fallback to 8 hours
        return 8.0
    
    def get_display_notes(self, obj):
        if not obj:
            return ""
        
        notes_parts = []
        
        if obj.manually_attendance_notes:        
            from employee.models import EmployeeBasicInformation
            try:
                created_by = obj.created_by.username
                created_by = EmployeeBasicInformation.objects.get(employee_id=created_by)
                created_by_id = created_by.employee_id
                name = created_by.employee_full_name()
            except:
                name = 'Admin'
                created_by_id = 'Super User'
            
            reason = obj.manually_attendance_notes
    
            notes_parts.append(f"Manually created by {name}({created_by_id}): {reason}")
        
        if obj.is_regularized:
            try:
                from employee.models import EmployeeBasicInformation
                regularization = AttendanceRegularizationRequest.objects.filter(
                    attendance_record=obj,
                    status='approved'
                ).first()
                
                if regularization:
                    reviewer_name = "Admin"
                    try:
                        if regularization.reviewed_by and hasattr(regularization.reviewed_by, 'employee_profile'):
                            employee = regularization.reviewed_by.employee_profile
                            reviewer_name = f"{employee.employee_full_name()} ({employee.employee_id})"
                        elif regularization.reviewed_by:
                            employee = EmployeeBasicInformation.objects.filter(
                                employee_id=regularization.reviewed_by.username
                            ).first()
                            if employee:
                                reviewer_name = f"{employee.employee_full_name()} ({employee.employee_id})"
                    except Exception as e:
                        pass
                    remarks = regularization.reviewer_comments or "Approved"
                    notes_parts.append(f"Regularized by {reviewer_name}: {remarks}")
            except Exception as e:
                pass
    
        notes_parts.append("Punches:")
        if obj.notes:
            cleaned_notes = obj.notes.replace(" +06", "")
            notes_parts.append(cleaned_notes)
        return "\n\n".join(notes_parts)
    
    def get_leave_details(self,obj):
        employee_leave = LeaveRequest.objects.filter(employee=obj.employee,leave_start_date__lte=obj.date,leave_end_date__gte=obj.date,status='Pending').first()
        if employee_leave:
            link = notification_service.generate_link(f'leave-management/hr-leave-requests?id={employee_leave.pk}')
            return {
                'applied_for_leave':True,
                'link': link
            }
        return {
            'applied_for_leave':False,
            'link':''
        }

class AttendanceRegularizationRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField(read_only=True)
    approval_status = serializers.SerializerMethodField(read_only=True)
    check_in_time = serializers.SerializerMethodField(read_only=True)
    check_out_time = serializers.SerializerMethodField(read_only=True)
    requested_leave_type = serializers.SerializerMethodField(read_only=True)
    attendance_record = serializers.SerializerMethodField(read_only=True)
    
    class Meta:
        model = AttendanceRegularizationRequest
        fields = [
            'id',
            'attendance_record',
            'employee',
            'employee_name',
            'date',
            'check_in_time',
            'check_out_time',
            'requested_check_in_time',
            'requested_check_out_time',

            'requested_leave_type',

            'approved_check_in_time',
            'approved_check_out_time',
            'approved_requested_status',

            'reason',
            'status',
            'approval_status',
            'reviewed_at',
            'reviewer_comments',
            'requested_status',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'reviewed_at']

    def get_check_in_time(self,obj):
        company = obj.attendance_record.employee.employee_company
        attendace_settings = AttendanceSettings.objects.filter(company=company).first()
        if obj.attendance_record.check_in_time:
            return obj.attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S')
        else:
            return '--:--:--'
        
    def get_check_out_time(self,obj):
        company = obj.attendance_record.employee.employee_company
        attendace_settings = AttendanceSettings.objects.filter(company=company).first()
        if obj.attendance_record.check_out_time:
            return obj.attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S')
        else:
            return '--:--:--'
    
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
    
    def get_attendance_record(self, obj):
        """
        Return attendance record details needed by frontend.
        """
        return {
            'id': obj.attendance_record.id,
            'status': obj.attendance_record.status,
            'check_in_time': obj.attendance_record.check_in_time.isoformat() if obj.attendance_record.check_in_time else None,
            'check_out_time': obj.attendance_record.check_out_time.isoformat() if obj.attendance_record.check_out_time else None
        }
    def get_requested_leave_type(self, obj):
        """
        Return complete leave policy information if requested_leave_type exists.
        """
        if obj.requested_leave_type:
            return {
                'id': obj.requested_leave_type.id,
                'leave_type': obj.requested_leave_type.leave_type,
                'leave_days_per_year': getattr(obj.requested_leave_type, 'leave_days_per_year', 0)
            }
        return None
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