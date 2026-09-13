"""
Reporting-hierarchy metadata, listing and CRUD.

Follows the module convention set by `attendance/utils/utils_overtime`: a class
constructed from the request, holding all the logic, raising rather than returning
error dicts, and auditing every action. The viewset above it is a thin adapter.

Every method that touches data calls `PrivateUserData.can_action` first. That is
not ceremony -- the endpoints this replaces never scoped by company at all, so any
user who could see one company's org chart could see all of them.
"""

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from employee.serializers import (
    EmployeeReportingHierarchyListSerializer,
    EmployeeReportingHierarchySerializer,
)
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.query_params import csv_params

MODEL_NAME = 'EmployeeReportingHierarchy'


class EmployeeHierarchyUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request

    # ------------------------------------------------------------------
    # helpers

    def _require_company(self):
        company_id = self.request.query_params.get('company_id') or self.request.data.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        PrivateUserData.can_action(self.request, company_id)
        return company_id

    @staticmethod
    def _scoped_queryset(company_id):
        """
        Reporting lines for one company, with everything the serializer reads
        already joined.

        The `company__isnull` arm keeps rows written before migration 0037
        backfilled the denormalised column visible.
        """
        return EmployeeReportingHierarchy.objects.filter(
            Q(company_id=company_id) |
            Q(company__isnull=True, employee__employee_company_id=company_id)
        ).select_related(
            'employee', 'employee__employee_department', 'employee__employee_designation',
            'manager', 'manager__employee_department', 'manager__employee_designation',
        )

    def _assert_in_scope(self, hierarchy):
        """A record's company must be one the caller may act on."""
        company_id = hierarchy.company_id or hierarchy.employee.employee_company_id
        PrivateUserData.can_action(
            self.request, company_id,
            message="You do not have permission to act on this reporting line.",
        )
        return company_id

    # ------------------------------------------------------------------
    # metadata

    def utils(self):
        """Pickers for the filter bar and the create/edit forms."""
        builder = MetadataBuilder(self.request)

        if self.request.query_params.get('static', 'false') == 'true':
            companies, _locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer('companies', companies, CompanyListSerializer)
            builder.add_choices('employee_status', EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
            builder.add_choices('relation_types', (
                ('primary', 'Primary line manager'),
                ('secondary', 'Secondary line manager'),
            ))
            return builder.build()

        builder.require_company()
        builder.add_location()
        builder.add_department()
        builder.add_designation()
        builder.add_employee(status=['Active'])

        data = builder.build()
        data['hierarchy_levels'] = sorted(
            self._scoped_queryset(builder.company_id)
            .values_list('hierarchy_level', flat=True).distinct()
        )
        return data

    # ------------------------------------------------------------------
    # reads

    def fetch_hierarchies(self):
        """Paginated, filtered list of reporting lines for one company."""
        company_id = self._require_company()
        params = self.request.query_params

        queryset = self._scoped_queryset(company_id)

        is_active = params.get('is_active')
        if is_active is not None and is_active != '':
            queryset = queryset.filter(is_active=str(is_active).lower() == 'true')

        is_primary = params.get('is_primary')
        if is_primary is not None and is_primary != '':
            queryset = queryset.filter(is_primary=str(is_primary).lower() == 'true')

        # Every filter below is multi-select in the UI: choosing three plants sends
        # `?location_id=20,19,1`. They are matched with `__in` for that reason --
        # equality against the raw string matched nothing at best, and raised on the
        # integer columns at worst, so a second selection emptied the list.
        if params.get('hierarchy_level'):
            queryset = queryset.filter(hierarchy_level__in=csv_params(params['hierarchy_level']))
        department_ids = csv_params(params.get('department_id'))
        if department_ids:
            queryset = queryset.filter(employee__employee_department_id__in=department_ids)
        location_ids = csv_params(params.get('location_id'))
        if location_ids:
            queryset = queryset.filter(
                Q(employee__employee_working_location_id__in=location_ids) |
                Q(employee__employee_appointment_location_id__in=location_ids)
            )
        designation_ids = csv_params(params.get('designation_id'))
        if designation_ids:
            queryset = queryset.filter(employee__employee_designation_id__in=designation_ids)
        if params.get('employee_id'):
            queryset = queryset.filter(employee__employee_id__in=csv_params(params['employee_id']))
        if params.get('manager_id'):
            queryset = queryset.filter(manager__employee_id__in=csv_params(params['manager_id']))
        if params.get('employee_status'):
            queryset = queryset.filter(employee__employee_status__in=csv_params(params['employee_status']))

        search = params.get('search')
        if search:
            queryset = queryset.filter(
                Q(employee__employee_id__icontains=search) |
                Q(employee__employee_first_name__icontains=search) |
                Q(employee__employee_last_name__icontains=search) |
                Q(manager__employee_id__icontains=search) |
                Q(manager__employee_first_name__icontains=search) |
                Q(manager__employee_last_name__icontains=search)
            )

        queryset = queryset.order_by('employee__employee_id', 'hierarchy_level')

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = EmployeeReportingHierarchyListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME,
            record_id=f'company_{company_id}',
        )
        return data

    def fetch_hierarchy(self, pk):
        hierarchy = get_object_or_404(
            EmployeeReportingHierarchy.objects.select_related(
                'employee', 'employee__employee_department', 'employee__employee_designation',
                'manager', 'manager__employee_department', 'manager__employee_designation',
            ),
            pk=pk,
        )
        self._assert_in_scope(hierarchy)

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id=pk,
        )
        return EmployeeReportingHierarchySerializer(hierarchy).data

    def fetch_by_employee(self):
        """
        Every reporting line for one employee.

        Returns all of them, ordered by level -- an employee with three managers has
        three lines and showing one would misrepresent their approval chain.
        """
        company_id = self._require_company()
        employee_id = self.request.query_params.get('employee_id')
        if not employee_id:
            # Checked BEFORE the lookup. The previous implementation fetched the
            # employee first and so answered a missing parameter with a 500.
            raise ValidationError("employee_id is required")

        queryset = self._scoped_queryset(company_id).filter(
            employee__employee_id=employee_id,
        ).order_by('hierarchy_level')

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME,
            record_id=f'employee_{employee_id}',
        )
        return EmployeeReportingHierarchySerializer(queryset, many=True).data

    def fetch_subordinates(self):
        """Direct reports of one manager."""
        company_id = self._require_company()
        manager_id = self.request.query_params.get('manager_id')
        if not manager_id:
            raise ValidationError("manager_id is required")

        queryset = self._scoped_queryset(company_id).filter(
            manager__employee_id=manager_id, is_active=True,
        ).order_by('employee__employee_id')

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME,
            record_id=f'subordinates_{manager_id}',
        )
        return EmployeeReportingHierarchyListSerializer(queryset, many=True).data

    def employees_by_level(self):
        """Reporting lines grouped by hierarchy level."""
        company_id = self._require_company()
        level = self.request.query_params.get('level')

        queryset = self._scoped_queryset(company_id).filter(is_active=True)
        if level:
            queryset = queryset.filter(hierarchy_level=level)

        grouped = {}
        for row in queryset.order_by('hierarchy_level', 'employee__employee_id'):
            grouped.setdefault(row.hierarchy_level, []).append({
                'employee_id': row.employee.employee_id,
                'employee_full_name': row.employee.employee_full_name(),
                'manager_id': row.manager.employee_id if row.manager else None,
                'manager_full_name': row.manager.employee_full_name() if row.manager else None,
                'is_primary': row.is_primary,
            })

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME,
            record_id=f'by_level_{level}' if level else 'by_level_all',
        )
        return grouped

    # ------------------------------------------------------------------
    # writes

    @transaction.atomic
    def create_hierarchy(self):
        serializer = EmployeeReportingHierarchySerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)

        employee = serializer.validated_data['employee']
        PrivateUserData.can_action(self.request, employee.employee_company_id)

        hierarchy = serializer.save(company=employee.employee_company)

        self.log_action(
            request=self.request, action='CREATE', model_name=MODEL_NAME,
            record_id=str(hierarchy.id), changes=serializer.data,
        )
        return EmployeeReportingHierarchySerializer(hierarchy).data

    @transaction.atomic
    def update_hierarchy(self, pk):
        hierarchy = get_object_or_404(EmployeeReportingHierarchy, pk=pk)
        self._assert_in_scope(hierarchy)

        old_data = EmployeeReportingHierarchySerializer(hierarchy).data
        serializer = EmployeeReportingHierarchySerializer(
            hierarchy, data=self.request.data, partial=True,
        )
        serializer.is_valid(raise_exception=True)

        employee = serializer.validated_data.get('employee', hierarchy.employee)
        PrivateUserData.can_action(self.request, employee.employee_company_id)

        serializer.save(company=employee.employee_company)
        new_data = serializer.data

        self.log_action(
            request=self.request, action='UPDATE', model_name=MODEL_NAME,
            record_id=str(pk), changes=self._get_changes(old_data, new_data),
        )
        return new_data

    @transaction.atomic
    def delete_hierarchy(self, pk):
        hierarchy = get_object_or_404(EmployeeReportingHierarchy, pk=pk)
        self._assert_in_scope(hierarchy)

        hierarchy_data = EmployeeReportingHierarchySerializer(hierarchy).data
        hierarchy.delete()

        self.log_action(
            request=self.request, action='DELETE', model_name=MODEL_NAME,
            record_id=str(pk), changes=hierarchy_data,
        )
        return {'success': 'Reporting line deleted successfully.'}

    @transaction.atomic
    def deactivate_hierarchy(self, pk):
        """
        Retire a reporting line without deleting it.

        Clears `is_primary` on the way out: a deactivated line is not anyone's
        manager of record, and leaving the flag set would block the next primary
        assignment on a constraint the user cannot see the cause of.
        """
        hierarchy = get_object_or_404(EmployeeReportingHierarchy, pk=pk)
        self._assert_in_scope(hierarchy)

        if not hierarchy.is_active:
            raise ValidationError("This reporting line is already inactive.")

        old_data = EmployeeReportingHierarchySerializer(hierarchy).data

        hierarchy.is_active = False
        hierarchy.is_primary = False
        if hierarchy.effective_to is None:
            hierarchy.effective_to = timezone.localdate()
        hierarchy.save()

        new_data = EmployeeReportingHierarchySerializer(hierarchy).data

        self.log_action(
            request=self.request, action='UPDATE', model_name=MODEL_NAME,
            record_id=str(hierarchy.id),
            changes={'action': 'DEACTIVATE', **self._get_changes(old_data, new_data)},
        )
        return {
            'success': 'Reporting line deactivated successfully.',
            'hierarchy_id': hierarchy.id,
        }
