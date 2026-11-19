from rest_framework import serializers

from ..models import EmployeeLeaveBalance, LeaveRequest


def validate_balance_figures(leave_policy, total_used_days, carry_forward_balance):
    """Guard the two fields an admin can set by hand.

    get_available_balance() -- and so every leave request check -- is derived from
    these, so an out-of-range value here silently grants or removes leave days.
    """
    if total_used_days < 0:
        raise serializers.ValidationError(
            {"total_used_days": "Total used days cannot be negative."}
        )
    if carry_forward_balance < 0:
        raise serializers.ValidationError(
            {"carry_forward_balance": "Carry forward balance cannot be negative."}
        )
    if carry_forward_balance > leave_policy.max_carry_forward_days:
        raise serializers.ValidationError(
            {"carry_forward_balance": (
                f"Carry forward balance cannot exceed the policy maximum of "
                f"{leave_policy.max_carry_forward_days} day(s)."
            )}
        )
    entitlement = leave_policy.leave_days_per_year + carry_forward_balance
    if total_used_days > entitlement:
        raise serializers.ValidationError(
            {"total_used_days": (
                f"Total used days cannot exceed the {entitlement} day(s) available "
                f"for this policy and year."
            )}
        )


def validate_earned_balance_figures(balance, total_used_days, carry_forward_balance):
    """Earned leave counterpart of validate_balance_figures.

    Earned leave has no yearly allowance or carry-forward maximum (both are 0 on the
    policy), so the checks above refused nearly every edit. Its balance is a running
    figure: used days move it as they change, and the accrual sets the carry forward
    from what was left last year. `balance` is None when the row is being created.
    """
    if total_used_days < 0:
        raise serializers.ValidationError(
            {"total_used_days": "Total used days cannot be negative."}
        )
    current_carry = balance.carry_forward_balance if balance else 0
    if carry_forward_balance != current_carry:
        raise serializers.ValidationError(
            {"carry_forward_balance": (
                "Earned leave carry forward comes from what was left last year and is set "
                "automatically. Correct last year's balance instead."
            )}
        )
    current_used = balance.total_used_days if balance else 0
    available = balance.leave_balance if balance else 0
    if total_used_days - current_used > available:
        raise serializers.ValidationError(
            {"total_used_days": (
                f"Total used days cannot exceed {current_used + max(0, available)} day(s): "
                f"only {max(0, available)} earned day(s) are left."
            )}
        )


class EmployeeLeaveBalanceListSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    leave_policy = serializers.SerializerMethodField()
    available_balance = serializers.SerializerMethodField()
    leave_balance = serializers.SerializerMethodField()
    pending_leave_days = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeLeaveBalance
        fields = [
            'id',
            'employee',
            'leave_policy',
            'year',
            'total_used_days',
            'carry_forward_balance',
            'pending_leave_days',
            'leave_balance',
            'pending_leave_days',
            'available_balance',
            'created_at',
        ]

    def get_leave_balance(self,obj):
        if obj.leave_policy.include_earned_leave:
            # Earned leave has no yearly allowance (leave_days_per_year is 0); its
            # total is what has been accrued so far, i.e. what is left plus what was used.
            return obj.get_available_balance() + obj.total_used_days
        return obj.leave_policy.leave_days_per_year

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

    def get_pending_leave_days(self, obj):
        return LeaveRequest.get_pending_days(obj.employee, obj.leave_policy, obj.year)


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
        total_used_days = attrs.get('total_used_days') or 0
        carry_forward_balance = attrs.get('carry_forward_balance') or 0
        if leave_policy.include_earned_leave:
            validate_earned_balance_figures(None, total_used_days, carry_forward_balance)
        else:
            validate_balance_figures(leave_policy, total_used_days, carry_forward_balance)
        return attrs


class EmployeeLeaveBalanceUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = EmployeeLeaveBalance
        fields = [
            'total_used_days',
            'carry_forward_balance',
        ]

    def validate(self, attrs):
        # Partial updates send only one of the two fields, so fall back to what the
        # row already holds for the other.
        total_used_days = attrs.get('total_used_days', self.instance.total_used_days)
        carry_forward_balance = attrs.get('carry_forward_balance', self.instance.carry_forward_balance)
        if self.instance.leave_policy.include_earned_leave:
            validate_earned_balance_figures(self.instance, total_used_days, carry_forward_balance)
        else:
            validate_balance_figures(self.instance.leave_policy, total_used_days, carry_forward_balance)
        return attrs
