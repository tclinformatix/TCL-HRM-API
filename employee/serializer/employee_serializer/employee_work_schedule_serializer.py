from datetime import date

from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from ...models import EmployeeWorkSchedule
from .base_serializer import EmployeeSummaryMixin, WriteValidationMixin


class EmployeeWorkScheduleListSerializer(serializers.ModelSerializer):

    employee_full_name = serializers.SerializerMethodField()
    workshift_name = serializers.CharField(source='workshift.name', read_only=True)

    class Meta:
        model = EmployeeWorkSchedule
        fields = [
            'id',
            'employee',
            'employee_full_name',
            'workshift',
            'workshift_name',
            'effective_from',
            'effective_to',
            'is_current',
        ]

    def get_employee_full_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None


class EmployeeWorkScheduleDetailSerializer(EmployeeSummaryMixin,
                                           serializers.ModelSerializer):

    employee_details = serializers.SerializerMethodField()
    workshift_details = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeWorkSchedule
        fields = [
            'id',
            'employee',
            'employee_details',
            'workshift',
            'workshift_details',
            'effective_from',
            'effective_to',
            'is_current',
            'created_at',
            'updated_at',
        ]

    def get_employee_details(self, obj):
        return self.employee_summary(obj.employee)

    def get_workshift_details(self, obj):
        workshift = obj.workshift
        if not workshift:
            return None
        return {
            'id': workshift.id,
            'name': workshift.name,
            'start_time': workshift.start_time,
            'end_time': workshift.end_time,
            'break_duration_minutes': workshift.break_duration_minutes,
            'grace_period_minutes': workshift.grace_period_minutes,
            'flexible_hours': workshift.flexible_hours,
            'is_night_shift': workshift.is_night_shift,
        }


class EmployeeWorkScheduleWriteSerializer(WriteValidationMixin,
                                          serializers.ModelSerializer):

    class Meta:
        model = EmployeeWorkSchedule
        fields = [
            'id',
            'employee',
            'workshift',
            'effective_from',
            'effective_to',
            'is_current',
        ]

    def validate(self, data):
        self._validate_required_fields(data)
        self._validate_effective_period(data)
        self._validate_no_overlap(data)
        return data

    def _validate_required_fields(self, data):
        errors = {}
        if not self.resolve(data, 'workshift'):
            errors['workshift'] = [_("A work shift is required.")]
        if not self.resolve(data, 'effective_from'):
            errors['effective_from'] = [_("Effective from date is required.")]
        if errors:
            raise serializers.ValidationError(errors)

    def _validate_effective_period(self, data):
        effective_from = self.resolve(data, 'effective_from')
        effective_to = self.resolve(data, 'effective_to')

        self.require_ordered_dates(
            effective_from, effective_to, 'effective_to',
            "Effective to date cannot be earlier than the effective from date.",
        )

        # A schedule that has already ended cannot be the current one.
        if self.resolve(data, 'is_current') and effective_to and effective_to < date.today():
            raise serializers.ValidationError({
                'is_current': [
                    _("A schedule whose effective to date has passed cannot be marked as current.")
                ]
            })

    def _validate_no_overlap(self, data):
        """An employee cannot be on two schedules on the same day."""
        employee = self.resolve(data, 'employee')
        effective_from = self.resolve(data, 'effective_from')
        effective_to = self.resolve(data, 'effective_to')
        if not (employee and effective_from):
            return

        queryset = EmployeeWorkSchedule.objects.filter(employee=employee)
        if self.instance is not None:
            queryset = queryset.exclude(pk=self.instance.pk)

        # An existing row overlaps unless it ends before this one starts or
        # starts after this one ends. Null end dates run indefinitely.
        queryset = queryset.filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=effective_from)
        )
        if effective_to:
            queryset = queryset.filter(
                Q(effective_from__isnull=True) | Q(effective_from__lte=effective_to)
            )

        if queryset.exists():
            raise serializers.ValidationError({
                'effective_from': [
                    _("This period overlaps an existing work schedule for the employee.")
                ]
            })

    def _demote_other_current_schedules(self, employee, exclude_pk=None):
        queryset = EmployeeWorkSchedule.objects.filter(employee=employee, is_current=True)
        if exclude_pk is not None:
            queryset = queryset.exclude(pk=exclude_pk)
        queryset.update(is_current=False)


class EmployeeWorkScheduleCreateSerializer(EmployeeWorkScheduleWriteSerializer):

    @transaction.atomic
    def create(self, validated_data):
        instance = super().create(validated_data)
        if instance.is_current:
            self._demote_other_current_schedules(instance.employee, exclude_pk=instance.pk)
        return instance


class EmployeeWorkScheduleUpdateSerializer(EmployeeWorkScheduleWriteSerializer):

    class Meta(EmployeeWorkScheduleWriteSerializer.Meta):
        read_only_fields = ['employee']

    @transaction.atomic
    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)
        if instance.is_current:
            self._demote_other_current_schedules(instance.employee, exclude_pk=instance.pk)
        return instance
