from rest_framework import serializers
from ..models import MessFoodingHeader
from ..util.mess_fooding_payroll_collection_util import collections_for_headers
from .mess_fooding_serializer import MessFoodingListSerializer
from service_payroll.serializers import PayPeriodListSerializer


class MessFoodingHeaderListSerializer(serializers.ModelSerializer):
    mess_fooding_company = serializers.CharField(source='mess_fooding.company.name', read_only=True)
    mess_fooding_location = serializers.CharField(source='mess_fooding.location.name', read_only=True)
    pay_period_name = serializers.CharField(source='pay_period.period_name', read_only=True)
    status = serializers.SerializerMethodField()
    payroll_collections = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingHeader
        fields = ['pk', 'mess_fooding_company', 'mess_fooding_location', 'pay_period_name',
                  'status', 'payroll_collections']

    def get_status(self,obj):
        return obj.get_status_display()

    def get_payroll_collections(self, obj):
        """What payroll withheld against this header, with the accrual voucher's status.

        Read out of a map the caller built for the whole page — one query for the collections
        and one for the vouchers, rather than two per row. A caller that does not supply it
        gets an empty list rather than a hidden N+1.
        """
        return (self.context.get('payroll_collections') or {}).get(obj.pk, [])


class MessFoodingHeaderTableSerializer(MessFoodingHeaderListSerializer):
    """
    A row of the Mess Fooding Management table: the header plus its money.

    The totals are read off annotations the list query adds (``with_totals``) — one query for
    the page rather than four per row — so this is only for that query's results; the nested
    uses of the list serializer stay cheap.

    ``net_balance`` is disbursed less collectable, the figure the header's own summary calls
    Net Balance.
    """
    total_disbursed = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    total_collectable = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    total_collected = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    net_balance = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_finalize = serializers.SerializerMethodField()

    class Meta(MessFoodingHeaderListSerializer.Meta):
        fields = MessFoodingHeaderListSerializer.Meta.fields + [
            'total_disbursed', 'total_collectable', 'total_collected', 'net_balance',
            'can_submit', 'can_finalize',
        ]

    def get_net_balance(self, obj):
        return f'{obj.total_disbursed - obj.total_collectable:.2f}'

    def get_can_submit(self, obj):
        return obj.status == 'DRAFT'

    def get_can_finalize(self, obj):
        return obj.status == 'SUBMITTED'


class MessFoodingHeaderDetailSerializer(serializers.ModelSerializer):
    mess_fooding_information = serializers.SerializerMethodField()
    pay_period_information = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    payroll_collections = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_finalize = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = MessFoodingHeader
        fields = ['pk', 'mess_fooding_information', 'pay_period_information','status',
                  'payroll_collections','can_submit','can_finalize',
                  'can_edit','can_delete']

    def get_mess_fooding_information(self, obj):
        return MessFoodingListSerializer(obj.mess_fooding).data

    def get_pay_period_information(self, obj):
        return PayPeriodListSerializer(obj.pay_period).data

    def get_status(self,obj):
        return obj.get_status_display()

    def get_payroll_collections(self, obj):
        """One header, so this resolves it directly rather than through page context."""
        return collections_for_headers([obj.pk]).get(obj.pk, [])

    def get_can_submit(self,obj):
        return obj.status == 'DRAFT'

    def get_can_edit(self,obj):
        return obj.status == 'DRAFT'

    def get_can_delete(self,obj):
        return obj.status == 'DRAFT'

    def get_can_finalize(self,obj):
        return obj.status == 'SUBMITTED'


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
        if attrs['pay_period'].company_id != attrs['mess_fooding'].company_id:
            raise serializers.ValidationError("Pay period does not belong to the mess fooding's company")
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
        if self.instance and self.instance.status != 'DRAFT':
            raise serializers.ValidationError(
                f"Mess Fooding Header is '{self.instance.status}' and cannot be edited."
            )

        # A partial update sends one of the two; the other is the instance's own.
        mess_fooding = attrs.get('mess_fooding', self.instance.mess_fooding if self.instance else None)
        pay_period = attrs.get('pay_period', self.instance.pay_period if self.instance else None)

        if mess_fooding and pay_period and pay_period.company_id != mess_fooding.company_id:
            raise serializers.ValidationError("Pay period does not belong to the mess fooding's company")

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
