from rest_framework import serializers

from ..models import LeaveRequestApproval
from .leave_management_serializer import LeaveRequestDocumentSerializer


class LeaveRequestApprovalSerializer(serializers.ModelSerializer):
    """One approval row, with the request it belongs to, as the approval queues show it."""
    signatory_layer_number = serializers.SerializerMethodField()
    signatory_name = serializers.SerializerMethodField()
    leave_request_details = serializers.SerializerMethodField()
    highest_layer_number = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequestApproval
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

    def get_signatory_layer_number(self, obj):
        """The layer number, or 'Department Head' for department head approvals."""
        if obj.signatory_layer:
            return obj.signatory_layer.signatory_layer
        elif obj.department_lead:
            return "Department Head"
        return None

    def get_signatory_name(self, obj):
        if obj.signatory_employee:
            return obj.signatory_employee.employee_full_name()
        elif obj.department_lead:
            return obj.department_lead.employee_full_name()
        elif obj.line_manager:
            return obj.line_manager.employee_full_name()
        elif obj.signatory_layer and obj.signatory_layer.signatory_department:
            return f"Department: {obj.signatory_layer.signatory_department.name}"
        return None

    def get_leave_request_details(self, obj):
        leave_request = obj.leave_request
        employee = leave_request.employee
        location = employee.employee_working_location
        documents = LeaveRequestDocumentSerializer(
            leave_request.leaverequestdocuments_set.all(),
            many=True,
            context={'request': self.context.get('request')},
        ).data

        return {
            "id": leave_request.id,
            "location_id": location.pk if location else None,
            "location_name": location.name if location else None,
            "employee_id": employee.employee_id,
            "employee_name": employee.employee_full_name(),
            "employee_designation": employee.employee_designation.title if employee.employee_designation else '',
            "leave_type": leave_request.leave_policy.leave_type,
            "start_date": leave_request.leave_start_date,
            "end_date": leave_request.leave_end_date,
            "days": leave_request.leave_days,
            "documents": documents,
            "reason": leave_request.leave_reason,
            "status": leave_request.status,
            "created_at": leave_request.created_at,
        }

    def get_highest_layer_number(self, obj):
        """The top layer of this request's own chain."""
        return obj.leave_request.highest_layer_number() if obj.leave_request else None
