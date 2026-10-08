from rest_framework import serializers
import pytz
from attendance.models import AttendanceSettings,AttendanceRegularizationRequest
import logging

logger = logging.getLogger(__name__)

class AttendanceRegularizationRequestListSerializer(serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    attendance_details = serializers.SerializerMethodField()
    regularization_details = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    
    class Meta:
        model = AttendanceRegularizationRequest
        fields = ['id','employee_details','attendance_details','regularization_details',
                  'can_delete']
        
    def get_can_delete(self,obj):
        if obj.status == 'draft':
            return True
        return False

    def get_regularization_details(self,obj):
        company = obj.attendance_record.employee.employee_company
        attendace_settings = AttendanceSettings.objects.filter(company=company).first()
        return {
            'date':obj.date,
            'requested_check_in_time':obj.requested_check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.requested_check_in_time else None,
            'requested_check_out_time':obj.requested_check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.requested_check_out_time else None,
            'requested_status':obj.requested_status,
            'status':obj.status,
            'requested_leave_type':{
                'id': obj.requested_leave_type.id if obj.requested_leave_type else None,
                'leave_type': obj.requested_leave_type.leave_type if obj.requested_leave_type else None,
                'leave_days_per_year': getattr(obj.requested_leave_type, 'leave_days_per_year', 0)
            },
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
                'check_in_time':obj.attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.attendance_record.check_in_time else None,
                'check_out_time':obj.attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.attendance_record.check_out_time else None,
                'status':obj.attendance_record.status,
                'check_in_location':obj.attendance_record.check_in_location,
                'check_out_location':obj.attendance_record.check_out_location
            }
        return {}

class AttendanceRegularizationRequestDetailSerializer(serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    attendance_details = serializers.SerializerMethodField()
    regularization_details = serializers.SerializerMethodField()
    approval_details = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_hr_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = AttendanceRegularizationRequest
        fields = ['id','employee_details','attendance_details','regularization_details','approval_details',
                  'signatory_details','signatory_history',
                  'can_edit','can_hr_edit','can_delete','can_submit']

    def get_can_edit(self,obj):
        if obj.status == 'draft':
            return True
        return False

    def get_can_hr_edit(self,obj):
        if obj.status == 'draft':
            return True
        if obj.status == 'pending':
            return self._is_current_employee_signatory_turn(obj)
        return False

    def _erp_signatory_parts(self, obj):
        """
        This record's signatory details, history and (for a pending request) the
        caller's turn, in one ERP call instead of three. None if the bulk read failed,
        in which case each field makes its own call as before.
        """
        memo = getattr(self, '_erp_signatory_memo', None)
        if memo is None:
            memo = self._erp_signatory_memo = {}
        if obj.pk not in memo:
            from signatory_bridge.client import fetch_signatory_bulk
            request = self.context.get('request')
            employee_id = request.user.username if request and request.user.is_authenticated else None
            include = ['details', 'history']
            if employee_id and obj.status == 'pending':
                include.append('can_action')
            bulk = fetch_signatory_bulk(
                'attendance_regularization_request', [obj.pk], employee_id,
                self.context.get('all_false', False), include=include,
            )
            memo[obj.pk] = None if bulk is None else bulk.get(str(obj.pk), {})
        return memo[obj.pk]

    def _is_current_employee_signatory_turn(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        request = self.context.get('request')
        employee_id = request.user.username if request and request.user.is_authenticated else None
        if not employee_id:
            return False
        parts = self._erp_signatory_parts(obj)
        if parts is not None and 'can_action' in parts:
            return bool((parts.get('can_action') or {}).get('can_action'))
        try:
            result = ERPSignatoryClient().can_employee_action('attendance_regularization_request', obj.pk, employee_id)
        except ERPSignatoryError as e:
            logger.warning("ERP can-employee-action failed for attendance_regularization_request %s: %s", obj.pk, e)
            return False
        except Exception:
            logger.exception("Unexpected error checking signatory turn for attendance_regularization_request %s", obj.pk)
            return False
        return bool(result.get('can_action'))

    def get_can_delete(self,obj):
        if obj.status == 'draft':
            return True
        return False

    def get_can_submit(self,obj):
        if obj.status == 'draft':
            return True
        return False

    def get_regularization_details(self,obj):
        company = obj.attendance_record.employee.employee_company
        attendace_settings = AttendanceSettings.objects.filter(company=company).first()
        return {
            'date':obj.date,
            'requested_check_in_time':obj.requested_check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.requested_check_in_time else None,
            'requested_check_out_time':obj.requested_check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.requested_check_out_time else None,
            'requested_status':obj.requested_status,
            'status':obj.status,
            'reason':obj.reason,
            'requested_leave_type':{
                'id': obj.requested_leave_type.id if obj.requested_leave_type else None,
                'leave_type': obj.requested_leave_type.leave_type if obj.requested_leave_type else None,
                'leave_days_per_year': getattr(obj.requested_leave_type, 'leave_days_per_year', 0)
            },
            'created_at':obj.created_at,
            'updated_at':obj.updated_at,
        }

    def get_approval_details(self,obj):
        return {
            'approved_check_in_time':obj.approved_check_in_time,
            'approved_check_out_time':obj.approved_check_out_time,
            'approved_requested_status':obj.approved_requested_status,
            'reviewed_by':obj.reviewed_by.username if obj.reviewed_by else None,
            'reviewed_at':obj.reviewed_at,
            'reviewer_comments':obj.reviewer_comments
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
                'check_in_time':obj.attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.attendance_record.check_in_time else None,
                'check_out_time':obj.attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S') if obj.attendance_record.check_out_time else None,
                'status':obj.attendance_record.status,
                'check_in_location':obj.attendance_record.check_in_location,
                'check_out_location':obj.attendance_record.check_out_location
            }
        return {}

    def get_signatory_details(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get('details')
        request = self.context.get('request')
        all_false = self.context.get('all_false',False)
        employee_id = request.user.username if request and request.user.is_authenticated else None
        try:
            return ERPSignatoryClient().get_signatory_details('attendance_regularization_request', obj.pk, employee_id, all_false)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-details failed for attendance_regularization_request %s: %s", obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-details for attendance_regularization_request %s", obj.pk)
            return None

    def get_signatory_history(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get('history')
        try:
            return ERPSignatoryClient().get_signatory_history('attendance_regularization_request', obj.pk)
        except ERPSignatoryError as e:
            logger.warning("ERP signatory-history failed for attendance_regularization_request %s: %s", obj.pk, e)
            return None
        except Exception:
            logger.exception("Unexpected error fetching ERP signatory-history for attendance_regularization_request %s", obj.pk)
            return None


    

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
            return obj.attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S')
        else:
            return '--:--:--'
        
    def get_check_out_time(self,obj):
        company = obj.attendance_record.employee.employee_company
        attendace_settings = AttendanceSettings.objects.filter(company=company).first()
        if obj.attendance_record.check_out_time:
            return obj.attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone if attendace_settings else 'Asia/Dhaka')).strftime('%H:%M:%S')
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