import calendar

from rest_framework import serializers

from employee.models import EmployeeBasicInformation
from ..models import CompanySalaryAppraisalSettings
from .common import company_details


class CompanySalaryAppraisalSettingsListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)
    skip_employees_count = serializers.SerializerMethodField()

    class Meta:
        model = CompanySalaryAppraisalSettings
        fields = [
            "id",
            "company",
            "company_name",
            "policy",
            "date",
            "month",
            "skip_employees_count",
        ]
        read_only_fields = fields

    def get_skip_employees_count(self, obj):
        return obj.skip_employees.count()


class CompanySalaryAppraisalSettingsDetailSerializer(serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()
    skip_employees_details = serializers.SerializerMethodField()

    class Meta:
        model = CompanySalaryAppraisalSettings
        fields = [
            "id",
            "company",
            "company_details",
            "policy",
            "date",
            "month",
            "skip_employees",
            "skip_employees_details",
        ]
        read_only_fields = fields

    def get_company_details(self, obj):
        return company_details(obj.company)

    def get_skip_employees_details(self, obj):
        return [
            {
                "employee_id": employee.employee_id,
                "employee_full_name": employee.employee_full_name(),
            }
            for employee in obj.skip_employees.all()
        ]


class CompanySalaryAppraisalSettingsCreateSerializer(serializers.ModelSerializer):
    """One settings row per company. ``date``/``month`` schedule the yearly auto-increment policy."""

    skip_employees = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=EmployeeBasicInformation.objects.all(),
        required=False,
    )

    class Meta:
        model = CompanySalaryAppraisalSettings
        fields = ["id", "company", "policy", "date", "month", "skip_employees"]
        read_only_fields = ["id"]

    def validate_policy(self, value):
        if value < 0:
            raise serializers.ValidationError("Policy value cannot be negative.")
        return value

    def validate_skip_employees(self, value):
        # The list replaces the stored one, and the M2M write drops repeats
        # silently — so a repeated employee would otherwise "succeed".
        seen, repeated = set(), []
        for employee in value:
            if employee.pk in seen and employee.employee_id not in repeated:
                repeated.append(employee.employee_id)
            seen.add(employee.pk)
        if repeated:
            raise serializers.ValidationError(
                f"Employees {', '.join(repeated)} are already in the exempted list."
            )
        return value

    def validate_company(self, value):
        if (
            CompanySalaryAppraisalSettings.objects.filter(company=value)
            .exclude(pk=getattr(self.instance, "pk", None))
            .exists()
        ):
            raise serializers.ValidationError(
                "Settings already exist for this company. Use update instead."
            )
        return value

    def validate(self, attrs):
        month = attrs.get("month", getattr(self.instance, "month", 1))
        day = attrs.get("date", getattr(self.instance, "date", 1))
        if not 1 <= month <= 12:
            raise serializers.ValidationError(
                {"month": "Month must be between 1 and 12."}
            )
        # The yearly task runs on this day; Feb 29 would only fire in leap years.
        last_day = calendar.monthrange(2023, month)[1]
        if not 1 <= day <= last_day:
            raise serializers.ValidationError(
                {
                    "date": f"Date must be between 1 and {last_day} for the selected month."
                }
            )

        company = attrs.get("company", getattr(self.instance, "company", None))
        outsiders = [
            employee.employee_id
            for employee in attrs.get("skip_employees", [])
            if company is not None and employee.employee_company_id != company.id
        ]
        if outsiders:
            raise serializers.ValidationError(
                {
                    "skip_employees": f"Employees {', '.join(outsiders)} do not belong to this company."
                }
            )
        return attrs

    def to_representation(self, instance):
        return CompanySalaryAppraisalSettingsDetailSerializer(
            instance, context=self.context
        ).data


class CompanySalaryAppraisalSettingsUpdateSerializer(
    CompanySalaryAppraisalSettingsCreateSerializer
):
    """The company is fixed once settings exist."""

    class Meta(CompanySalaryAppraisalSettingsCreateSerializer.Meta):
        read_only_fields = ["id", "company"]
