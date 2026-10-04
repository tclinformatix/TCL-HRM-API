from django.db.models import Sum
from rest_framework import serializers
from ..models import MessFoodingCredited, MessFoodingDebited
from .mess_fooding_header_serializer import MessFoodingHeaderListSerializer
from .mess_fooding_credited_serializer import MessFoodingCreditedListSerializer
from employee.serializers import EmployeeBasicInformationListSerializer


class MessFoodingDebitedListSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    pay_period_name = serializers.CharField(source='mess_fooding_header.pay_period.period_name', read_only=True)

    class Meta:
        model = MessFoodingDebited
        fields = ['pk', 'employee_name', 'employee_id_display', 'pay_period_name', 'date', 'amount']
    

class MessFoodingDebitedDetailSerializer(serializers.ModelSerializer):
    employee_information = serializers.SerializerMethodField()
    mess_fooding_header_information = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_finalize = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingDebited
        fields = ['pk', 'employee_information', 'mess_fooding_header_information', 'date', 'amount',
                  'can_submit', 'can_edit', 'can_delete', 'can_finalize']

    def _header_status(self, obj):
        # The header FK is nullable on this model.
        return getattr(obj.mess_fooding_header, 'status', None)

    def get_can_submit(self, obj):
        return self._header_status(obj) == 'DRAFT'

    def get_can_edit(self, obj):
        return self._header_status(obj) == 'DRAFT'

    def get_can_delete(self, obj):
        return self._header_status(obj) == 'DRAFT'

    def get_can_finalize(self, obj):
        return self._header_status(obj) == 'SUBMITTED'

    def get_employee_information(self, obj):
        return EmployeeBasicInformationListSerializer(obj.employee).data

    def get_mess_fooding_header_information(self, obj):
        return MessFoodingHeaderListSerializer(obj.mess_fooding_header).data


class MessFoodingDebitedCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFoodingDebited
        fields = ['mess_fooding_header', 'employee', 'date', 'amount']

    def validate_mess_fooding_header(self, value):
        if not value:
            raise serializers.ValidationError("Mess Fooding Header is required")
        return value

    def validate_employee(self, value):
        if not value:
            raise serializers.ValidationError("Employee is required")
        return value

    def validate_date(self, value):
        if not value:
            raise serializers.ValidationError("Date is required")
        return value

    def validate_amount(self, value):
        if value is None:
            raise serializers.ValidationError("Amount is required")
        if value < 0:
            raise serializers.ValidationError("Amount cannot be negative")
        return value

    def validate(self, attrs):
        mess_fooding_header = attrs['mess_fooding_header']
        employee = attrs['employee']
        date = attrs['date']
        pay_period = mess_fooding_header.pay_period

        if mess_fooding_header.status != 'DRAFT':
            raise serializers.ValidationError(
                f"Mess Fooding Header is '{mess_fooding_header.status}' and cannot be edited."
            )

        if employee.employee_company_id != mess_fooding_header.mess_fooding.company_id:
            raise serializers.ValidationError("Employee does not belong to the mess fooding's company")

        if pay_period.status != 'OPEN':
            raise serializers.ValidationError(
                f"Pay period '{pay_period.period_name}' is not OPEN. Collection entries can only be added to an OPEN pay period."
            )

        if not (pay_period.start_date <= date <= pay_period.end_date):
            raise serializers.ValidationError(
                f"Date {date} is not within the pay period '{pay_period.period_name}' "
                f"({pay_period.start_date} to {pay_period.end_date})."
            )

        if MessFoodingDebited.objects.filter(
            mess_fooding_header=mess_fooding_header,
            employee=employee,
            date=date
        ).exists():
            raise serializers.ValidationError(
                "A collection entry for this employee under this header and date already exists."
            )

        total_credited = MessFoodingCredited.objects.filter(
            mess_fooding_header=mess_fooding_header
        ).aggregate(total=Sum('amount'))['total'] or 0

        total_debited = MessFoodingDebited.objects.filter(
            mess_fooding_header=mess_fooding_header
        ).aggregate(total=Sum('amount'))['total'] or 0

        new_amount = attrs['amount']
        if total_debited + new_amount > total_credited:
            remaining = total_credited - total_debited
            raise serializers.ValidationError(
                f"Adding {new_amount} would exceed the total disbursement amount of {total_credited} "
                f"for pay period '{pay_period.period_name}'. Remaining budget: {remaining}."
            )

        return attrs


class MessFoodingDebitedUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFoodingDebited
        fields = ['date', 'amount']

    def validate_date(self, value):
        if not value:
            raise serializers.ValidationError("Date is required")
        return value

    def validate_amount(self, value):
        if value is None:
            raise serializers.ValidationError("Amount is required")
        if value < 0:
            raise serializers.ValidationError("Amount cannot be negative")
        return value

    def validate(self, attrs):
        mess_fooding_header = self.instance.mess_fooding_header
        date = attrs.get('date', self.instance.date)
        pay_period = mess_fooding_header.pay_period

        if mess_fooding_header.status != 'DRAFT':
            raise serializers.ValidationError(
                f"Mess Fooding Header is '{mess_fooding_header.status}' and cannot be edited."
            )

        if pay_period.status != 'OPEN':
            raise serializers.ValidationError(
                f"Pay period '{pay_period.period_name}' is not OPEN. Collection entries can only be updated in an OPEN pay period."
            )

        if not (pay_period.start_date <= date <= pay_period.end_date):
            raise serializers.ValidationError(
                f"Date {date} is not within the pay period '{pay_period.period_name}' "
                f"({pay_period.start_date} to {pay_period.end_date})."
            )

        total_credited = MessFoodingCredited.objects.filter(
            mess_fooding_header=mess_fooding_header
        ).aggregate(total=Sum('amount'))['total'] or 0

        total_debited = MessFoodingDebited.objects.filter(
            mess_fooding_header=mess_fooding_header
        ).exclude(pk=self.instance.pk).aggregate(total=Sum('amount'))['total'] or 0

        new_amount = attrs.get('amount', self.instance.amount)
        if total_debited + new_amount > total_credited:
            remaining = total_credited - total_debited
            raise serializers.ValidationError(
                f"Updating to {new_amount} would exceed the total disbursement amount of {total_credited} "
                f"for pay period '{pay_period.period_name}'. Remaining budget: {remaining}."
            )

        return attrs
