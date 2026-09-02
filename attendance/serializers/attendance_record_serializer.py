from rest_framework import serializers
from business_company.serializers import *
from employee.models import EmployeeWorkSchedule,EmployeeBasicInformation
from decimal import Decimal
from rest_framework import serializers
from attendance.models import AttendanceRecord,AttendanceRegularizationRequest
from service_leave_management.models import LeaveRequest
from notification.utils.service import notification_service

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
    regularization_details = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()
    updated_by = serializers.SerializerMethodField()
    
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
            # Whether the raw punch data behind this row is known to be complete. A
            # record computed from a day that was never fetched still gets shown - a
            # missing row is worse than a hedged one - but it must not present itself
            # as certain, so the client can mark it.
            'data_confidence',
            'provisional_reason',
            'source_punch_count',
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
            'regularization_details'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_created_by(self,obj):
        if obj.created_by:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=obj.created_by.username)
            except:
                return {}
            return {
                'employee_id':employee.employee_id,
                'employee_full_name':employee.employee_full_name(),
                'employee_designation':employee.employee_designation.title if employee.employee_designation else None,
                'employee_department':employee.employee_department.name if employee.employee_department else None

            }
        return {}

    def get_updated_by(self,obj):
        if obj.updated_by:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=obj.created_by.username)
            except:
                return {}
            return {
                'employee_id':employee.employee_id,
                'employee_full_name':employee.employee_full_name(),
                'employee_designation':employee.employee_designation.title if employee.employee_designation else None,
                'employee_department':employee.employee_department.name if employee.employee_department else None

            }
        return {}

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
        """
        Break minutes for this employee's shift on this date.

        Goes through the shared shift resolver so manual entry and the BioTime sync
        agree about what shift someone is on. The previous inline lookup filtered
        ``effective_to__gte=date`` with no isnull branch, so an open-ended current
        schedule matched nothing and every such employee silently got the generic
        "60 minutes if over 6 hours" default instead of their shift's real break.
        """
        if not employee or not date:
            total_hours = total_minutes / 60
            return 60 if total_hours > 6 else 0

        try:
            from attendance.shift_resolver import resolve_window

            window = resolve_window(employee, date)
            if window.workshift is not None:
                return window.break_minutes
        except Exception as e:
            print(f"Error resolving break minutes: {e}")

        total_hours = total_minutes / 60
        return 60 if total_hours > 6 else 0

    def get_standard_work_hours(self, employee, date):
        """
        Contracted hours for this employee's shift on this date, net of the break.

        Uses the resolver's window, which handles all three shift shapes. The previous
        inline version handled overnight shifts but not 24-hour ones: for
        ``start_time == end_time`` it computed ``total_minutes = 0`` and returned 0
        standard hours, which made *every* hour worked on a 24-hour shift count as
        overtime.
        """
        try:
            from attendance.shift_resolver import resolve_window

            window = resolve_window(employee, date)
            if window.workshift is not None:
                return max(0.0, window.duration_hours - (window.break_minutes / 60))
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
    def get_regularization_details(self,obj):
        regularization_request = AttendanceRegularizationRequest.objects.filter(employee=obj.employee,attendance_record__date=obj.date,status='pending').first()
        if regularization_request:
            link = notification_service.generate_link(f'attendance/employee-regularization/{regularization_request.pk}?company={regularization_request.employee.employee_company.pk}')
            return {
                'applied_for_regularization':True,
                'link': link
            }
        return {
            'applied_for_regularization':False,
            'link':''
        }