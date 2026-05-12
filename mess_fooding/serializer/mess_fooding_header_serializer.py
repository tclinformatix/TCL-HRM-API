from rest_framework import serializers
from ..models import MessFoodingHeader
from .mess_fooding_serializer import MessFoodingListSerializer
from service_payroll.serializers import PayPeriodListSerializer


class MessFoodingHeaderListSerializer(serializers.ModelSerializer):
    mess_fooding_company = serializers.CharField(source='mess_fooding.company.name', read_only=True)
    mess_fooding_location = serializers.CharField(source='mess_fooding.location.name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    status = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingHeader
        fields = ['pk', 'mess_fooding_company', 'mess_fooding_location', 'pay_period_name','status']

    def get_status(self,obj):
        return obj.get_status_display()


class MessFoodingHeaderDetailSerializer(serializers.ModelSerializer):
    mess_fooding_information = serializers.SerializerMethodField()
    pay_period_information = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingHeader
        fields = ['pk', 'mess_fooding_information', 'pay_period_information','status']

    def get_mess_fooding_information(self, obj):
        return MessFoodingListSerializer(obj.mess_fooding).data

    def get_pay_period_information(self, obj):
        return PayPeriodListSerializer(obj.pay_period).data
    
    def get_status(self,obj):
        return obj.get_status_display()


class MessFoodingHeaderCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFoodingHeader
        fields = ['mess_fooding', 'pay_period']

    def validate_mess_fooding(self, value):
        if not value:
            raise serializers.ValidationError("Mess Fooding is required")
        return value

    def validate_pay_period(self, value):
        if not value:
            raise serializers.ValidationError("Pay Period is required")
        return value

    def validate(self, attrs):
        if MessFoodingHeader.objects.filter(
            mess_fooding=attrs['mess_fooding'],
            pay_period=attrs['pay_period']
        ).exists():
            raise serializers.ValidationError(
                "Mess Fooding Header for this mess fooding and pay period already exists"
            )
        return attrs


class MessFoodingHeaderUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFoodingHeader
        fields = ['mess_fooding', 'pay_period']

    def validate_mess_fooding(self, value):
        if not value:
            raise serializers.ValidationError("Mess Fooding is required")
        return value

    def validate_pay_period(self, value):
        if not value:
            raise serializers.ValidationError("Pay Period is required")
        return value

    def validate(self, attrs):
        if self.instance and self.instance.status in ('SUBMITTED', 'FINALIZED'):
            raise serializers.ValidationError(
                f"Mess Fooding Header is '{self.instance.status}' and cannot be edited."
            )

        mess_fooding = attrs.get('mess_fooding')
        pay_period = attrs.get('pay_period')

        queryset = MessFoodingHeader.objects.filter(
            mess_fooding=mess_fooding,
            pay_period=pay_period
        )

        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)

        if queryset.exists():
            raise serializers.ValidationError(
                "Mess Fooding Header for this mess fooding and pay period already exists"
            )

        return attrs
