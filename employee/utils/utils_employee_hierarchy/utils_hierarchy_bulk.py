"""
Bulk manager assignment.

The endpoint this replaces called `get_or_create` and then assigned fields
directly, bypassing the serializer entirely. Three consequences, all of which
this module exists to remove:

  * it could write cycles the single-record endpoint rejected;
  * `get_or_create(employee_id=...)` matched an employee's FIRST row, so bulk
    editing an employee with three managers silently rewrote one of them and
    left the other two pointing at levels that no longer made sense;
  * a failed row left the successful ones committed, because the loop swallowed
    per-row exceptions inside a transaction it never rolled back.

Here every row goes through `EmployeeReportingHierarchySerializer` -- the same
validation as a single write -- and the whole batch is one transaction.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from employee.serializers import (
    BulkHierarchyAssignSerializer,
    EmployeeReportingHierarchySerializer,
)
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData

MODEL_NAME = 'EmployeeReportingHierarchy'


class HierarchyBulkUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request

    @transaction.atomic
    def bulk_assign(self):
        """
        Create or update many reporting lines at once, all or nothing.

        A row is matched on (employee, hierarchy_level) -- the natural key of an
        active reporting line -- so an employee's other levels are left alone.
        """
        payload = BulkHierarchyAssignSerializer(data=self.request.data)
        payload.is_valid(raise_exception=True)
        assignments = payload.validated_data['assignments']

        employees = {
            employee.employee_id: employee
            for employee in EmployeeBasicInformation.objects.filter(
                employee_id__in=[row['employee_id'] for row in assignments],
            ).select_related('employee_company')
        }
        PrivateUserData.can_action_bulk(
            self.request,
            {employee.employee_company_id for employee in employees.values()},
            message="One or more of these employees belongs to a company you cannot act on.",
        )

        results = []
        for index, row in enumerate(assignments, start=1):
            results.append(self._apply_row(index, row, employees))

        self.log_action(
            request=self.request, action='UPDATE', model_name=MODEL_NAME,
            record_id='bulk_assign',
            changes={'action': 'BULK_ASSIGN', 'row_count': len(results)},
        )

        created = sum(1 for row in results if row['created'])
        return {
            'success': (
                f"{created} reporting line(s) created, "
                f"{len(results) - created} updated."
            ),
            'assignments': results,
        }

    def _apply_row(self, index, row, employees):
        employee = employees[row['employee_id']]
        hierarchy_level = row.get('hierarchy_level', 1)
        manager_id = row.get('manager_id') or None

        existing = EmployeeReportingHierarchy.objects.filter(
            employee=employee, hierarchy_level=hierarchy_level, is_active=True,
        ).first()

        data = {
            'employee': employee.employee_id,
            'manager': manager_id,
            'hierarchy_level': hierarchy_level,
            'is_active': True,
            'is_primary': row.get('is_primary', False),
        }
        if row.get('effective_from'):
            data['effective_from'] = row['effective_from']

        serializer = EmployeeReportingHierarchySerializer(existing, data=data, partial=existing is not None)
        if not serializer.is_valid():
            # Prefixed with the row number so a 40-row upload says WHICH row is
            # wrong. The whole transaction rolls back on this.
            raise ValidationError({
                f'Row {index} ({employee.employee_id})': serializer.errors,
            })

        old_data = EmployeeReportingHierarchySerializer(existing).data if existing else None
        hierarchy = serializer.save(company=employee.employee_company)

        if existing is None:
            self.log_action(
                request=self.request, action='CREATE', model_name=MODEL_NAME,
                record_id=str(hierarchy.id),
                changes={'action': 'BULK_ASSIGN', **serializer.data},
            )
        else:
            self.log_action(
                request=self.request, action='UPDATE', model_name=MODEL_NAME,
                record_id=str(hierarchy.id),
                changes={'action': 'BULK_ASSIGN', **self._get_changes(old_data, serializer.data)},
            )

        return {
            'id': hierarchy.id,
            'employee_id': employee.employee_id,
            'manager_id': manager_id,
            'hierarchy_level': hierarchy_level,
            'created': existing is None,
        }

    @transaction.atomic
    def reassign_manager(self):
        """
        Move every active report of one manager to another -- the leaver workflow.

        Rewrites the reporting lines rather than deleting and recreating them, so
        the record ids that leave and payroll approvals were raised against stay
        stable.
        """
        from_manager_id = self.request.data.get('from_manager_id')
        to_manager_id = self.request.data.get('to_manager_id')

        if not from_manager_id:
            raise ValidationError("from_manager_id is required")

        from_manager = get_object_or_404(EmployeeBasicInformation, pk=from_manager_id)
        PrivateUserData.can_action(self.request, from_manager.employee_company_id)

        to_manager = None
        if to_manager_id:
            to_manager = get_object_or_404(EmployeeBasicInformation, pk=to_manager_id)
            PrivateUserData.can_action(self.request, to_manager.employee_company_id)
            if to_manager.employee_id == from_manager.employee_id:
                raise ValidationError("The new manager must be different from the current one.")

        rows = list(
            EmployeeReportingHierarchy.objects.filter(
                manager=from_manager, is_active=True,
            ).select_related('employee')
        )
        if not rows:
            raise ValidationError(
                f"{from_manager.employee_full_name()} has no active direct reports to reassign."
            )

        moved = []
        for row in rows:
            data = {
                'employee': row.employee.employee_id,
                'manager': to_manager.employee_id if to_manager else None,
                'hierarchy_level': row.hierarchy_level,
                'is_active': True,
                'is_primary': row.is_primary,
            }
            serializer = EmployeeReportingHierarchySerializer(row, data=data, partial=True)
            if not serializer.is_valid():
                raise ValidationError({
                    f'{row.employee.employee_id}': serializer.errors,
                })

            old_data = EmployeeReportingHierarchySerializer(row).data
            serializer.save()

            self.log_action(
                request=self.request, action='UPDATE', model_name=MODEL_NAME,
                record_id=str(row.id),
                changes={'action': 'REASSIGN_MANAGER',
                         **self._get_changes(old_data, serializer.data)},
            )
            moved.append(row.employee.employee_id)

        return {
            'success': (
                f"{len(moved)} reporting line(s) moved from "
                f"{from_manager.employee_full_name()} to "
                f"{to_manager.employee_full_name() if to_manager else 'no manager'}."
            ),
            'reassigned_employees': moved,
        }
