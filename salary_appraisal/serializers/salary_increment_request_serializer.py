"""
Serializers for salary increment requests.

The approval chain runs on the ERP signatory engine (task type
``salary_increment_request``), so the detail serializer reads signatory state from
there the same way the resignation and termination serializers do.

Every final value is set while the request is a draft. The create serializer does not
take ``employee`` from the payload; pass the employee in the context instead:

    SalaryIncrementRequestCreateSerializer(
        data=request.data,
        context={'request': request, 'employee': employee, 'created_by_hr': False},
    )
"""

import logging
from datetime import date

from rest_framework import serializers

from business_company.models import CompanyDepartment, CompanyLocation, Designation
from employee.serializer.employee_serializer.base_serializer import EmployeeSummaryMixin
from service_payroll.models import SalaryStructure
from ..models import (
    CompanySalaryAppraisalSettings,
    OPEN_SALARY_INCREMENT_STATUSES,
    SalaryIncrementRequest,
)
from .common import (
    current_salary_assignment,
    designation_details,
    named_details,
    salary_structure_details,
    validate_final_fields_company,
)

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils/utils_signatory_handler.py
SIGNATORY_TASK_TYPE = "salary_increment_request"

EDITABLE_STATUSES = ("draft",)
MAX_INCREMENT_PERCENTAGE = 1000


class SalaryIncrementRequestListSerializer(
    EmployeeSummaryMixin, serializers.ModelSerializer
):
    employee_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    can_edit = serializers.SerializerMethodField()

    class Meta:
        model = SalaryIncrementRequest
        fields = [
            "id",
            "employee_details",
            "status",
            "status_display",
            "current_salary",
            "increment_percentage",
            "final_salary",
            "effective_from",
            "effective_to",
            "created_by_hr",
            "is_applied",
            "created_at",
            "can_edit",
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_can_edit(self, obj):
        return obj.status in EDITABLE_STATUSES


class SalaryIncrementRequestDetailSerializer(
    EmployeeSummaryMixin, serializers.ModelSerializer
):
    company_id = serializers.IntegerField(
        source="employee.employee_company_id", read_only=True
    )
    employee_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    current_designation_details = serializers.SerializerMethodField()
    current_salary_structure_details = serializers.SerializerMethodField()
    current_working_location_details = serializers.SerializerMethodField()
    current_department_details = serializers.SerializerMethodField()
    final_designation_details = serializers.SerializerMethodField()
    final_salary_structure_details = serializers.SerializerMethodField()
    final_working_location_details = serializers.SerializerMethodField()
    final_department_details = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()

    class Meta:
        model = SalaryIncrementRequest
        fields = [
            "id",
            "company_id",
            "employee_details",
            "status",
            "status_display",
            "created_by_hr",
            "current_salary",
            "increment_percentage",
            "final_increment",
            "final_salary",
            "current_designation_details",
            "current_salary_structure_details",
            "current_working_location_details",
            "current_department_details",
            "final_designation",
            "final_designation_details",
            "final_salary_structure",
            "final_salary_structure_details",
            "final_working_location",
            "final_working_location_details",
            "final_department",
            "final_department_details",
            "effective_from",
            "effective_to",
            "remarks",
            "is_applied",
            "applied_at",
            "created_at",
            "updated_at",
            "signatory_details",
            "signatory_history",
            "can_edit",
            "can_cancel",
            "can_submit",
        ]
        read_only_fields = fields

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    # The employee's present designation, structure, location and department, so the
    # reader can compare them with the finals. They are live, not a snapshot: once the
    # increment is applied they read the same as the finals.
    def get_current_designation_details(self, obj):
        return designation_details(obj.employee.employee_designation)

    def get_current_salary_structure_details(self, obj):
        assignment = current_salary_assignment(obj.employee)
        return salary_structure_details(
            assignment.salary_structure if assignment else None
        )

    def get_current_working_location_details(self, obj):
        return named_details(obj.employee.employee_working_location)

    def get_current_department_details(self, obj):
        return named_details(obj.employee.employee_department)

    def get_final_designation_details(self, obj):
        return designation_details(obj.final_designation)

    def get_final_salary_structure_details(self, obj):
        return salary_structure_details(obj.final_salary_structure)

    def get_final_working_location_details(self, obj):
        return named_details(obj.final_working_location)

    def get_final_department_details(self, obj):
        return named_details(obj.final_department)

    def get_can_edit(self, obj):
        return obj.status in EDITABLE_STATUSES

    def get_can_cancel(self, obj):
        # return obj.status in self.context.get('cancellable_statuses', EDITABLE_STATUSES)
        return False

    def get_can_submit(self, obj):
        return obj.status == "draft"

    def _requesting_employee_id(self):
        request = self.context.get("request")
        return (
            request.user.username if request and request.user.is_authenticated else None
        )

    def _erp_signatory_parts(self, obj):
        """
        This record's signatory details and history in one ERP call instead of two.
        None if the bulk read failed, in which case each field makes its own call.
        """
        memo = getattr(self, "_erp_signatory_memo", None)
        if memo is None:
            memo = self._erp_signatory_memo = {}
        if obj.pk not in memo:
            from signatory_bridge.client import fetch_signatory_bulk

            bulk = fetch_signatory_bulk(
                SIGNATORY_TASK_TYPE,
                [obj.pk],
                self._requesting_employee_id(),
                self.context.get("all_false", False),
                include=["details", "history"],
            )
            memo[obj.pk] = None if bulk is None else bulk.get(str(obj.pk), {})
        return memo[obj.pk]

    def get_signatory_details(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

        if obj.status == "draft":
            return None
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get("details")
        try:
            return ERPSignatoryClient().get_signatory_details(
                SIGNATORY_TASK_TYPE,
                obj.pk,
                self._requesting_employee_id(),
                self.context.get("all_false", False),
            )
        except ERPSignatoryError as e:
            logger.warning(
                "ERP signatory-details failed for %s %s: %s",
                SIGNATORY_TASK_TYPE,
                obj.pk,
                e,
            )
            return None
        except Exception:
            logger.exception(
                "Unexpected error fetching ERP signatory-details for %s %s",
                SIGNATORY_TASK_TYPE,
                obj.pk,
            )
            return None

    def get_signatory_history(self, obj):
        from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

        if obj.status == "draft":
            return None
        parts = self._erp_signatory_parts(obj)
        if parts is not None:
            return parts.get("history")
        try:
            return ERPSignatoryClient().get_signatory_history(
                SIGNATORY_TASK_TYPE, obj.pk
            )
        except ERPSignatoryError as e:
            logger.warning(
                "ERP signatory-history failed for %s %s: %s",
                SIGNATORY_TASK_TYPE,
                obj.pk,
                e,
            )
            return None
        except Exception:
            logger.exception(
                "Unexpected error fetching ERP signatory-history for %s %s",
                SIGNATORY_TASK_TYPE,
                obj.pk,
            )
            return None


class SalaryIncrementRequestWriteSerializer(serializers.ModelSerializer):
    """
    Shared validation for create/update. ``status``, ``current_salary``,
    ``final_increment`` and ``final_salary`` are server-owned: status moves through
    submit and the signatory handler, and the model works out the final salary from
    the current salary and the increment percentage on save.
    """

    final_designation = serializers.PrimaryKeyRelatedField(
        queryset=Designation.objects.all(), required=False, allow_null=True
    )
    final_salary_structure = serializers.PrimaryKeyRelatedField(
        queryset=SalaryStructure.objects.all(), required=False, allow_null=True
    )
    final_working_location = serializers.PrimaryKeyRelatedField(
        queryset=CompanyLocation.objects.all(), required=False, allow_null=True
    )
    final_department = serializers.PrimaryKeyRelatedField(
        queryset=CompanyDepartment.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = SalaryIncrementRequest
        fields = [
            "id",
            "increment_percentage",
            "final_designation",
            "final_salary_structure",
            "final_working_location",
            "final_department",
            "effective_from",
            "effective_to",
            "remarks",
        ]
        read_only_fields = ["id"]

    def _request_employee(self):
        if self.instance is not None:
            return self.instance.employee
        return self.context.get("employee")

    def validate_increment_percentage(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError(
                "Increment percentage must be greater than zero."
            )
        if value > MAX_INCREMENT_PERCENTAGE:
            raise serializers.ValidationError(
                f"Increment percentage cannot exceed {MAX_INCREMENT_PERCENTAGE}%."
            )
        return value

    def validate_effective_from(self, value):
        # Leaving an already-saved date untouched must not fail just because time passed.
        unchanged = self.instance is not None and value == self.instance.effective_from
        if value and value < date.today() and not unchanged:
            raise serializers.ValidationError("Effective from cannot be in the past.")
        return value

    def validate_remarks(self, value):
        if isinstance(value, str):
            value = value.strip()
        return value or None

    def validate(self, attrs):
        effective_from = attrs.get(
            "effective_from", getattr(self.instance, "effective_from", None)
        )
        effective_to = attrs.get(
            "effective_to", getattr(self.instance, "effective_to", None)
        )
        if effective_from and effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                {"effective_to": "Effective to cannot be before effective from."}
            )

        employee = self._request_employee()
        validate_final_fields_company(
            attrs, getattr(employee, "employee_company_id", None)
        )
        return attrs


class SalaryIncrementRequestCreateSerializer(SalaryIncrementRequestWriteSerializer):

    def validate(self, attrs):
        attrs = super().validate(attrs)
        employee = self._context_employee()
        if not employee.employee_company_id:
            raise serializers.ValidationError("Employee is not assigned to a company.")
        if employee.employee_status != "Active":
            raise serializers.ValidationError(
                f"Salary increments can only be requested for an active employee. Current status is '{employee.employee_status}'."
            )
        open_request = SalaryIncrementRequest.objects.filter(
            employee=employee,
            status__in=OPEN_SALARY_INCREMENT_STATUSES,
        ).first()
        if open_request:
            raise serializers.ValidationError(
                f"Employee already has a salary increment request in {open_request.get_status_display()} status."
            )
        settings = CompanySalaryAppraisalSettings.objects.filter(
            company_id=employee.employee_company_id
        ).first()
        if settings is None:
            raise serializers.ValidationError(
                "No salary appraisal settings found for the employee's company."
            )
        assignment = current_salary_assignment(employee)
        if assignment is None:
            raise serializers.ValidationError(
                "Employee has no active salary structure."
            )
        attrs["salary_increment_settings"] = settings
        attrs["current_salary"] = assignment.salary_amount
        return attrs

    def create(self, validated_data):
        employee = self._context_employee()
        validated_data["employee"] = employee
        validated_data["company_id"] = employee.employee_company_id
        validated_data["status"] = "draft"
        validated_data["created_by_hr"] = bool(self.context.get("created_by_hr", False))
        return super().create(validated_data)

    def _context_employee(self):
        employee = self.context.get("employee")
        if employee is None:
            raise serializers.ValidationError(
                "Current user does not have an employee instance."
            )
        return employee


class SalaryIncrementRequestUpdateSerializer(SalaryIncrementRequestWriteSerializer):

    def validate(self, attrs):
        if self.instance is not None and self.instance.status not in EDITABLE_STATUSES:
            raise serializers.ValidationError(
                f"Cannot update a salary increment request in {self.instance.get_status_display()} status. "
                f"Only draft requests can be updated."
            )
        return super().validate(attrs)
