from rest_framework import serializers
from ..models import MessFoodingCredited
from .mess_fooding_header_serializer import MessFoodingHeaderListSerializer


class MessFoodingCreditedListSerializer(serializers.ModelSerializer):
    mess_fooding_company = serializers.CharField(source='mess_fooding_header.mess_fooding.company.name', read_only=True)
    mess_fooding_location = serializers.CharField(source='mess_fooding_header.mess_fooding.location.name', read_only=True)
    pay_period_name = serializers.CharField(source='mess_fooding_header.pay_period.period_name', read_only=True)
    header_status = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingCredited
        fields = ['pk', 'mess_fooding_company', 'mess_fooding_location', 'pay_period_name', 'date', 'amount','header_status']

    def get_header_status(self,obj):
        return obj.mess_fooding_header.get_status_display()


class MessFoodingCreditedDetailSerializer(serializers.ModelSerializer):
    mess_fooding_header_information = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingCredited
        fields = ['pk', 'mess_fooding_header_information', 'date', 'amount']

    def get_mess_fooding_header_information(self, obj):
        return MessFoodingHeaderListSerializer(obj.mess_fooding_header).data


class MessFoodingCreditedCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFoodingCredited
        fields = ['mess_fooding_header', 'date', 'amount']

    def validate_mess_fooding_header(self, value):
        if not value:
            raise serializers.ValidationError("Mess Fooding Header is required")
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
        date = attrs['date']
        pay_period = mess_fooding_header.pay_period

        if mess_fooding_header.status in ('SUBMITTED', 'FINALIZED'):
            raise serializers.ValidationError(
                f"Mess Fooding Header is '{mess_fooding_header.status}' and cannot be edited."
            )

        if pay_period.status != 'OPEN':
            raise serializers.ValidationError(
                f"Pay period '{pay_period.period_name}' is not OPEN. Credited entries can only be added to an OPEN pay period."
            )

        if not (pay_period.start_date <= date <= pay_period.end_date):
            raise serializers.ValidationError(
                f"Date {date} is not within the pay period '{pay_period.period_name}' "
                f"({pay_period.start_date} to {pay_period.end_date})."
            )

        if MessFoodingCredited.objects.filter(
            mess_fooding_header=mess_fooding_header,
            date=date
        ).exists():
            raise serializers.ValidationError(
                "A credited entry for this header and date already exists. You may update it."
            )
        return attrs


class MessFoodingCreditedUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFoodingCredited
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
        date = attrs.get('date', self.instance.date if self.instance else None)

        if mess_fooding_header.status in ('SUBMITTED', 'FINALIZED'):
            raise serializers.ValidationError(
                f"Mess Fooding Header is '{mess_fooding_header.status}' and cannot be edited."
            )

        if mess_fooding_header and date:
            pay_period = mess_fooding_header.pay_period

            if pay_period.status != 'OPEN':
                raise serializers.ValidationError(
                    f"Pay period '{pay_period.period_name}' is not OPEN. Credited entries can only be updated in an OPEN pay period."
                )

            if not (pay_period.start_date <= date <= pay_period.end_date):
                raise serializers.ValidationError(
                    f"Date {date} is not within the pay period '{pay_period.period_name}' "
                    f"({pay_period.start_date} to {pay_period.end_date})."
                )

        queryset = MessFoodingCredited.objects.filter(
            mess_fooding_header=mess_fooding_header,
            date=date
        )

        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)

        if queryset.exists():
            raise serializers.ValidationError(
                "A credited entry for this header and date already exists"
            )

        return attrs
