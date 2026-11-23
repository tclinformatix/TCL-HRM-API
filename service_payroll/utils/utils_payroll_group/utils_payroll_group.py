"""
Payroll groups: named sets of employees to filter payroll screens by.

Read by the run records sheet (client-side filter on member ids) and the disbursement
workspace's To Pay / Paid lists (``payroll_group_id``). Nothing in calculation, accounting
or ``service_payroll/reports`` reads them, on purpose: a group is a working aid, not a
reporting dimension.

One group per employee (``PayrollGroupMember.employee`` is one-to-one). Adding someone who
is already in another group is refused with the conflicts listed, unless the caller says
``move_existing`` - the screen asks first, then resends.
"""
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from employee.models import EmployeeBasicInformation
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer

from ...models import PayrollGroup, PayrollGroupMember


def _employee_label(employee):
    return {
        'id': employee.pk,
        'employee_id': employee.employee_id,
        'name': employee.employee_full_name(),
    }


class PayrollGroupSerializer(serializers.ModelSerializer):
    company_details = serializers.SerializerMethodField()
    member_count = serializers.SerializerMethodField()
    members = serializers.SerializerMethodField()

    class Meta:
        model = PayrollGroup
        fields = ['id', 'company', 'company_details', 'name', 'description', 'is_active',
                  'member_count', 'members', 'created_at', 'updated_at']
        read_only_fields = fields

    def get_company_details(self, obj):
        return {'id': obj.company_id, 'name': obj.company.name,
                'short_name': obj.company.short_name}

    def get_member_count(self, obj):
        count = getattr(obj, 'member_total', None)
        return count if count is not None else obj.members.count()

    def get_members(self, obj):
        if not self.context.get('with_members'):
            return None
        return [_employee_label(m.employee)
                for m in obj.members.select_related('employee').order_by('employee__employee_id')]


class PayrollGroupWriteSerializer(serializers.Serializer):
    company = serializers.IntegerField(required=False)
    name = serializers.CharField(max_length=100, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)
    employee_ids = serializers.ListField(child=serializers.CharField(), required=False)
    move_existing = serializers.BooleanField(required=False, default=False)

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise ValidationError('Name is required.')
        return value


class PayrollGroupUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(request)

    # ── reads ────────────────────────────────────────────────────────────────
    def utils(self):
        builder = MetadataBuilder(self.request)
        if self.request.query_params.get('static', 'false') == 'true':
            builder.add_serializer('companies', self.companies, CompanyListSerializer)
        return builder.build()

    def _company_id(self, source):
        company_id = source.get('company_id') or source.get('company')
        if not company_id:
            raise ValidationError('Company ID is required')
        PrivateUserData.can_action(self.request, company_id)
        return company_id

    def fetch_all(self):
        params = self.request.query_params
        company_id = self._company_id(params)
        queryset = (PayrollGroup.objects.filter(company_id=company_id)
                    .select_related('company').annotate(member_total=Count('members'))
                    .order_by('name'))
        is_active = params.get('is_active')
        if is_active in ('true', 'false'):
            queryset = queryset.filter(is_active=is_active == 'true')
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) | Q(description__icontains=search)
                | Q(members__employee__employee_id__icontains=search)).distinct()
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        data = paginator.get_paginated_response(PayrollGroupSerializer(page, many=True).data)
        self.log_action(request=self.request, action='READ', model_name='PayrollGroup',
                        record_id='All')
        return data

    def detail(self, pk):
        group = get_object_or_404(PayrollGroup.objects.select_related('company'), pk=pk)
        PrivateUserData.can_action(self.request, group.company_id)
        return PayrollGroupSerializer(group, context={'with_members': True}).data

    def options(self):
        """Active groups with their member pks, for the payroll screens' group filter."""
        company_id = self._company_id(self.request.query_params)
        members = {}
        for group_id, employee_id in (PayrollGroupMember.objects
                                      .filter(group__company_id=company_id, group__is_active=True)
                                      .values_list('group_id', 'employee_id')):
            members.setdefault(group_id, []).append(employee_id)
        return [
            {'id': g.pk, 'name': g.name, 'employee_ids': members.get(g.pk, [])}
            for g in PayrollGroup.objects.filter(company_id=company_id, is_active=True).order_by('name')
        ]

    def employees(self):
        """The company's employees for the member picker, with the group each is in now.

        Scoped to the caller's locations, like every employee dropdown. Active employees by
        default; ``include_inactive=true`` lists the rest too.
        """
        params = self.request.query_params
        company_id = self._company_id(params)
        queryset = (EmployeeBasicInformation.objects
                    .filter(employee_company_id=company_id,
                            employee_working_location__in=self.locations)
                    .select_related('employee_working_location', 'employee_department',
                                    'payroll_group_membership__group')
                    .order_by('employee_id'))
        if params.get('include_inactive') != 'true':
            queryset = queryset.filter(employee_status='Active')
        rows = []
        for employee in queryset:
            membership = getattr(employee, 'payroll_group_membership', None)
            rows.append({
                **_employee_label(employee),
                'location': getattr(employee.employee_working_location, 'name', '') or '',
                'department': getattr(employee.employee_department, 'name', '') or '',
                'group': ({'id': membership.group_id, 'name': membership.group.name}
                          if membership else None),
            })
        return rows

    # ── writes ───────────────────────────────────────────────────────────────
    def _set_members(self, group, employee_ids, move_existing):
        employee_ids = list(dict.fromkeys(employee_ids))
        employees = list(EmployeeBasicInformation.objects.filter(pk__in=employee_ids))
        found = {e.pk for e in employees}
        missing = [pk for pk in employee_ids if pk not in found]
        if missing:
            raise ValidationError({'employee_ids': f'Unknown employee(s): {missing}'})
        foreign = [e.employee_id for e in employees if e.employee_company_id != group.company_id]
        if foreign:
            raise ValidationError({'employee_ids': f"Not in this group's company: {', '.join(foreign)}"})

        elsewhere = (PayrollGroupMember.objects.filter(employee_id__in=found)
                     .exclude(group=group).select_related('group', 'employee'))
        if elsewhere and not move_existing:
            raise ValidationError({
                'code': 'members_in_other_groups',
                'detail': 'Some employees already belong to another group. An employee can be '
                          'in one group only; confirm to move them here.',
                'conflicts': [
                    {**_employee_label(m.employee), 'group_id': m.group_id, 'group': m.group.name}
                    for m in elsewhere
                ],
            })
        moved = [m.employee.employee_id for m in elsewhere]
        PayrollGroupMember.objects.filter(employee_id__in=found).exclude(group=group).delete()
        PayrollGroupMember.objects.filter(group=group).exclude(employee_id__in=found).delete()
        have = set(PayrollGroupMember.objects.filter(group=group).values_list('employee_id', flat=True))
        PayrollGroupMember.objects.bulk_create(
            [PayrollGroupMember(group=group, employee_id=pk) for pk in employee_ids if pk not in have])
        return moved

    def _unique_name(self, company_id, name, exclude_pk=None):
        clash = PayrollGroup.objects.filter(company_id=company_id, name__iexact=name)
        if exclude_pk:
            clash = clash.exclude(pk=exclude_pk)
        if clash.exists():
            raise ValidationError({'name': f'A group named "{name}" already exists.'})

    @transaction.atomic
    def create(self):
        serializer = PayrollGroupWriteSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        company_id = self._company_id(data)
        if not data.get('name'):
            raise ValidationError({'name': 'Name is required.'})
        self._unique_name(company_id, data['name'])
        group = PayrollGroup.objects.create(
            company_id=company_id, name=data['name'],
            description=data.get('description', ''), is_active=data.get('is_active', True),
            created_by=getattr(self.request.user, 'employee_profile', None),
        )
        moved = self._set_members(group, data.get('employee_ids', []), data.get('move_existing', False))
        result = PayrollGroupSerializer(group, context={'with_members': True}).data
        self.log_action(request=self.request, action='CREATE', model_name='PayrollGroup',
                        record_id=group.pk, changes={**result, 'moved_from_other_groups': moved})
        return result

    @transaction.atomic
    def update(self, pk):
        group = get_object_or_404(PayrollGroup.objects.select_for_update(), pk=pk)
        PrivateUserData.can_action(self.request, group.company_id)
        serializer = PayrollGroupWriteSerializer(data=self.request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        if 'company' in data and int(data['company']) != group.company_id:
            raise ValidationError({'company': "A group's company cannot change."})
        if 'name' in data:
            self._unique_name(group.company_id, data['name'], exclude_pk=group.pk)
            group.name = data['name']
        for field in ('description', 'is_active'):
            if field in data:
                setattr(group, field, data[field])
        group.save()
        moved = []
        if 'employee_ids' in data:
            moved = self._set_members(group, data['employee_ids'], data.get('move_existing', False))
        result = PayrollGroupSerializer(group, context={'with_members': True}).data
        self.log_action(request=self.request, action='UPDATE', model_name='PayrollGroup',
                        record_id=group.pk, changes={**result, 'moved_from_other_groups': moved})
        return result

    @transaction.atomic
    def delete(self, pk):
        group = get_object_or_404(PayrollGroup, pk=pk)
        PrivateUserData.can_action(self.request, group.company_id)
        group.delete()
        self.log_action(request=self.request, action='DELETE', model_name='PayrollGroup',
                        record_id=pk)
        return {'detail': 'Payroll group deleted successfully.'}
