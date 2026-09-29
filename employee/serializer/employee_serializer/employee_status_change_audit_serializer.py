"""Read-only serializers for the employment status change history."""

from rest_framework import serializers

from ...models import EmployeeStatusChangeAudit


class EmployeeStatusChangeAuditListSerializer(serializers.ModelSerializer):
    """One status transition, ready to render as a history row."""

    employee_id = serializers.CharField(source='employee.employee_id', read_only=True)
    employee_full_name = serializers.SerializerMethodField()
    changed_by_employee_id = serializers.CharField(
        source='changed_by_employee.employee_id', read_only=True
    )
    changed_by_display = serializers.SerializerMethodField()
    description = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeStatusChangeAudit
        fields = [
            'id',
            'employee_id',
            'employee_full_name',
            'old_status',
            'new_status',
            'old_status_date',
            'new_status_date',
            'changed_by_employee_id',
            'changed_by_name',
            'changed_by_display',
            'changed_at',
            'description',
        ]

    def get_employee_full_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_changed_by_display(self, obj):
        """The actor's current name, falling back to the snapshot taken at the time."""
        if obj.changed_by_employee:
            return obj.changed_by_employee.employee_full_name()
        return obj.changed_by_name or 'System'

    def get_description(self, obj):
        old_status = obj.old_status or 'N/A'
        text = f"Status changed from {old_status} to {obj.new_status}"
        if obj.new_status_date:
            text += f", effective {obj.new_status_date}"
        elif obj.old_status_date:
            text += f", clearing the previous {old_status} date of {obj.old_status_date}"
        return text
