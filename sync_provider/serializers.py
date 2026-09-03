from rest_framework import serializers
from business_company.models import Company, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation, EmployeeSkill, EmployeeWorkSchedule
from service_payroll.models import EmployeeSalaryStructure
from service_leave_management.models import LeaveRequest
from attendance.models import AttendanceRecord


class CountryToStringMixin:
    """
    Render django_countries' ``Country`` as a plain string.

    Sync payloads are stored as JSON in ``SyncOutbox``, and a ``Country`` instance is
    not JSON-serializable. Without this the outbox INSERT raises inside
    ``queue_sync_event``, which both loses the sync event and leaves the caller's
    transaction broken - every later query in that atomic block then fails.
    """

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        if representation.get('country') is not None:
            representation['country'] = str(representation['country'])
        return representation


class CompanySerializer(CountryToStringMixin, serializers.ModelSerializer):
    """
    Serialize Company data for sync
    Only include fields needed by ERP or that might be useful
    """
    class Meta:
        model = Company
        fields = [
            'id',  # This will be the reference_id in services
            'name',
            'legal_name',
            'trading_name',
            'short_name',
            'company_type',
            'status',
            'email',
            'phone',
            'website',
            'address_line1',
            'address_line2',
            'city',
            'state_province',
            'country',
            'postal_code',
            'created_at',
            'updated_at',
        ]


class CompanyImageSerializer(serializers.ModelSerializer):
    """
    Serialize Company Image data for sync
    """
    logo_url = serializers.SerializerMethodField()
    big_logo_url = serializers.SerializerMethodField()
    small_logo_url = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = ['logo_url','big_logo_url','small_logo_url']

    def get_logo_url(self,obj):
        request = self.context.get('request')
        if obj.logo and request:
            return request.build_absolute_uri(obj.logo.url)
        else:
            return None
        
    def get_big_logo_url(self,obj):
        request = self.context.get('request')
        if obj.big_logo and request:
            return request.build_absolute_uri(obj.big_logo.url)
        else:
            return None

    def get_small_logo_url(self,obj):
        request = self.context.get('request')
        if obj.small_logo and request:
            return request.build_absolute_uri(obj.small_logo.url)
        else:
            return None


class CompanyLocationSerializer(CountryToStringMixin, serializers.ModelSerializer):
    """
    Serialize CompanyLocation data for sync
    """
    company_id = serializers.IntegerField(source='company.id')
    company_name = serializers.CharField(source='company.name', read_only=True)
    
    class Meta:
        model = CompanyLocation
        fields = [
            'id',  # This will be the reference_id in services
            'company_id',
            'company_name',
            'name',
            'location_type',
            'location_code',
            'location_id_prefix',
            'city',
            'state_province',
            'country',
            'is_active',
            'created_at',
            'updated_at',
        ]


class EmployeeSerializer(serializers.ModelSerializer):
    """
    Serialize Employee data for sync
    """
    employee_full_name = serializers.SerializerMethodField()
    company_id = serializers.IntegerField(source='employee_company.id', allow_null=True)
    company_name = serializers.CharField(source='employee_company.name', read_only=True, allow_null=True)
    appointment_location_id = serializers.IntegerField(
        source='employee_appointment_location.id', 
        allow_null=True
    )
    working_location_id = serializers.IntegerField(
        source='employee_working_location.id',
        allow_null=True
    )
    # Payroll charges cost centres to this, falling back to working_location_id when unset
    # (see EmployeeBasicInformation.employee_salary_location) — the same fallback the payroll
    # engine uses to decide which run an employee belongs to. Without this field ERP had no
    # way to charge the same location HRM pays against.
    salary_location_id = serializers.IntegerField(
        source='employee_salary_location.id',
        allow_null=True
    )

    employee_department_id = serializers.IntegerField(
        source='employee_department.id',
        allow_null=True
    )
    employee_department_name = serializers.CharField(
        source='employee_department.name',
        allow_null=True
    )

    employee_designation_id = serializers.IntegerField(
        source='employee_designation.id',
        allow_null=True
    )
    employee_designation_title = serializers.CharField(
        source='employee_designation.title',
        allow_null=True
    )
    
    class Meta:
        model = EmployeeBasicInformation
        fields = [
            'employee_id',
            'employee_full_name',
            'employee_first_name',
            'employee_middle_name',
            'employee_last_name',
            'employee_status',
            'company_id',
            'company_name',
            'appointment_location_id',
            'working_location_id',
            'salary_location_id',
            'employee_hiring_date',
            'employee_joining_date',
            'employee_department_id',
            'employee_department_name',
            'employee_designation_id',
            'employee_designation_title'
        ]
    
    def get_employee_full_name(self, obj):
        """Use the model's method to get full name"""
        return obj.employee_full_name()


class EmployeeSkillSyncSerializer(serializers.ModelSerializer):
    """Serialize an employee skill for sync to ERP Resource Planning."""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    company_id = serializers.IntegerField(source='skill.company.id', allow_null=True, read_only=True)
    skill_code = serializers.CharField(source='skill.code', read_only=True)
    skill_name = serializers.CharField(source='skill.name', read_only=True)
    skill_category = serializers.CharField(source='skill.category', allow_null=True, read_only=True)

    class Meta:
        model = EmployeeSkill
        fields = [
            'employee_id', 'company_id', 'skill_code', 'skill_name', 'skill_category',
            'proficiency', 'proficiency_score', 'certified', 'certified_until',
        ]


class EmployeeSalarySyncSerializer(serializers.ModelSerializer):
    """Serialize an employee's effective salary/rate for sync to ERP."""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    company_id = serializers.IntegerField(source='employee.employee_company.id', allow_null=True, read_only=True)
    base_salary = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeSalaryStructure
        fields = [
            'employee_id', 'company_id', 'base_salary', 'custom_hourly_rate',
            'effective_from', 'effective_to', 'is_active',
        ]

    def get_base_salary(self, obj):
        amount = obj.salary_amount
        return str(amount) if amount is not None else None


class LeaveSyncSerializer(serializers.ModelSerializer):
    """Approved leave windows for sync to ERP availability."""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    company_id = serializers.IntegerField(source='employee.employee_company.id', allow_null=True, read_only=True)
    leave_type = serializers.CharField(source='leave_policy.leave_type', allow_null=True, read_only=True)

    class Meta:
        model = LeaveRequest
        fields = [
            'id', 'employee_id', 'company_id', 'leave_type',
            'leave_start_date', 'leave_end_date', 'leave_days', 'status',
        ]


class AttendanceSyncSerializer(serializers.ModelSerializer):
    """Attendance records for sync to ERP actual hours / availability."""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    company_id = serializers.IntegerField(source='employee.employee_company.id', allow_null=True, read_only=True)

    class Meta:
        model = AttendanceRecord
        fields = [
            'id', 'employee_id', 'company_id', 'date', 'status',
            'workhours', 'overtime_hours',
        ]


class HolidaySyncSerializer(serializers.ModelSerializer):
    """Company holidays for sync to ERP calendar module."""
    company_id = serializers.IntegerField(source='company.id', allow_null=True, read_only=True)

    class Meta:
        model = Holiday
        fields = [
            'id', 'company_id', 'name', 'date', 'end_date', 'description',
            'is_recurring_weekly', 'is_recurring_monthly', 'is_recurring_yearly',
            'recurring_weekly', 'recurring_monthly', 'recurring_yearly',
            'non_working_days',
        ]


class ShiftSyncSerializer(serializers.ModelSerializer):
    """Employee shift assignments for sync to ERP ResourceShift."""
    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    company_id = serializers.IntegerField(source='employee.employee_company.id', allow_null=True, read_only=True)
    shift_id = serializers.IntegerField(source='workshift.id', allow_null=True, read_only=True)
    shift_name = serializers.CharField(source='workshift.name', allow_null=True, read_only=True)
    start_time = serializers.TimeField(source='workshift.start_time', allow_null=True, read_only=True)
    end_time = serializers.TimeField(source='workshift.end_time', allow_null=True, read_only=True)
    is_night_shift = serializers.BooleanField(source='workshift.is_night_shift', allow_null=True, read_only=True)

    class Meta:
        model = EmployeeWorkSchedule
        fields = [
            'id', 'employee_id', 'company_id', 'shift_id', 'shift_name',
            'start_time', 'end_time', 'is_night_shift',
            'effective_from', 'effective_to', 'is_current',
        ]