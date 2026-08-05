from rest_framework import serializers
import pytz
from attendance.models import AttendanceSettings,AttendanceRegularizationRequest

class AttendanceRegularizationRequestListSerializer(serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    attendance_details = serializers.SerializerMethodField()
    regularization_details = serializers.SerializerMethodField()
    class Meta:
        model = AttendanceRegularizationRequest
        fields = ['id','employee_details','attendance_details','regularization_details']

    def get_regularization_details(self,obj):
        company = obj.attendance_record.employee.employee_company
        attendace_settings = AttendanceSettings.objects.filter(company=company).first()
        return {
            'date':obj.date,
            'requested_check_in_time':obj.requested_check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S'),
            'requested_check_out_time':obj.requested_check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S'),
            'status':obj.status,
            'requested_leave_type':obj.requested_leave_type,
            'created_at':obj.created_at
        }

    def get_employee_details(self,obj):
        if obj.employee:
            return {
                'employee_id':obj.employee.employee_id,
                'employee_full_name':obj.employee.employee_full_name(),
                'employee_designation':obj.employee.employee_designation.title if obj.employee.employee_designation else None,
                'employee_department':obj.employee.employee_department.name if obj.employee.employee_department else None
            }
        return None

    def get_attendance_details(self,obj):
        if obj.attendance_record:
            company = obj.attendance_record.employee.employee_company
            attendace_settings = AttendanceSettings.objects.filter(company=company).first()
            return {
                'date':obj.attendance_record.date,
                'check_in_time':obj.attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S'),
                'check_out_time':obj.attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S'),\
                'status':obj.attendance_record.status,
                'check_in_location':obj.attendance_record.check_in_location,
                'check_out_location':obj.attendance_record.check_out_location
            }
        return {}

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