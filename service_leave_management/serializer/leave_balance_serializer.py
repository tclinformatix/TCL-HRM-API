from rest_framework import serializers

from ..models import EmployeeLeaveBalance


class EmployeeLeaveBalanceListSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    leave_policy = serializers.SerializerMethodField()
    available_balance = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeLeaveBalance
        fields = [
            'id',
            'employee',
            'leave_policy',
            'year',
            'total_used_days',
            'carry_forward_balance',
            'leave_balance',
            'available_balance',
            'created_at',
        ]

    def get_employee(self, obj):
        if obj.employee:
            return {
                'employee_id': obj.employee.employee_id,
                'employee_full_name': obj.employee.employee_full_name(),
                'employee_designation': obj.employee.employee_designation.title if obj.employee.employee_designation else None,
                'employee_department': obj.employee.employee_department.name if obj.employee.employee_department else None,
            }
        return {}

    def get_leave_policy(self, obj):
        if obj.leave_policy:
            return {
                'id': obj.leave_policy.id,
                'leave_type': obj.leave_policy.leave_type,
                'is_active': obj.leave_policy.is_active,
            }
        return {}

    def get_available_balance(self, obj):
        return obj.get_available_balance()


class EmployeeLeaveBalanceDetailSerializer(serializers.ModelSerializer):
    company_id = serializers.IntegerField(source='leave_policy.company.id', read_only=True)
    employee = serializers.SerializerMethodField()
    leave_policy = serializers.SerializerMethodField()
    available_balance = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeLeaveBalance
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'leave_balance')

    def get_employee(self, obj):
        if obj.employee:
            return {
                'employee_id': obj.employee.employee_id,
                'employee_full_name': obj.employee.employee_full_name(),
                'employee_designation': obj.employee.employee_designation.title if obj.employee.employee_designation else None,
                'employee_department': obj.employee.employee_department.name if obj.employee.employee_department else None,
            }
        return {}

    def get_leave_policy(self, obj):
        if obj.leave_policy:
            return {
                'id': obj.leave_policy.id,
                'leave_type': obj.leave_policy.leave_type,
                'leave_days_per_year': obj.leave_policy.leave_days_per_year,
                'max_carry_forward_days': obj.leave_policy.max_carry_forward_days,
                'include_earned_leave': obj.leave_policy.include_earned_leave,
                'is_special_leave': obj.leave_policy.is_special_leave,
                'is_active': obj.leave_policy.is_active,
            }
        return {}

    def get_available_balance(self, obj):
        return obj.get_available_balance()


class EmployeeLeaveBalanceCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeLeaveBalance
        fields = [
            'employee',
            'leave_policy',
            'year',
            'total_used_days',
            'carry_forward_balance',
        ]

    def validate(self, attrs):
        employee = attrs.get('employee')
        leave_policy = attrs.get('leave_policy')
        year = attrs.get('year')
        if EmployeeLeaveBalance.objects.filter(
            employee=employee, leave_policy=leave_policy, year=year
        ).exists():
            raise serializers.ValidationError(
                "A leave balance for this employee, leave policy and year already exists."
            )
        return attrs


class EmployeeLeaveBalanceUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeLeaveBalance
        fields = [
            'total_used_days',
            'carry_forward_balance',
        ]
