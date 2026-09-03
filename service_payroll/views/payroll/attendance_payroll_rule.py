"""
Configuring what a day of each attendance status is worth.

The rules themselves are documented on
:class:`~service_payroll.models.AttendancePayrollRule` and priced by
:mod:`service_payroll.utils.utils_payroll.attendance_rules`. This module is only the
HTTP surface:

    GET    payroll-settings/attendance-rules/?company_id=      the company's rules
    GET    payroll-settings/attendance-rules/utils/            selector metadata
    POST   payroll-settings/attendance-rules/create/
    PATCH  payroll-settings/attendance-rules/<pk>/update/
    DELETE payroll-settings/attendance-rules/<pk>/delete/
    GET    payroll-settings/attendance-rules/<pk>/history/
    GET    payroll-settings/attendance-rules/model-history/
    GET    payroll-settings/attendance-rules/preview/          dry run, no writes

**Gated on the existing ``payroll-settings`` feature**, deliberately. Attendance pay
policy is part of a company's payroll configuration and is edited by the same people
on the same page; a new feature key would need a matching entry in the frontend's
navigation tree before anybody could be granted it, and would appear as an orphan
feature until then.

**No signatory routing, by design.** Approval chains belong to ERP's signatory engine
and are driven through ``signatory_bridge``; a rule is configuration, not an
approvable document. The same reasoning is already recorded on
``module_settings_viewset`` — a second place claiming to configure approvals is how a
company ends up with two conflicting chains.
"""

import logging

from django.db import transaction
from django.db.models import Q
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from attendance.models import AttendanceStatus
from business_company.serializers import CompanyListSerializer
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData

from ...models import AttendancePayrollRule, PayPeriod, PayrollSettings
from ...serializers import AttendancePayrollRuleSerializer
from ...utils.utils_payroll import attendance_rules

logger = logging.getLogger(__name__)

LABEL = 'Attendance Payroll Rule'


class AttendancePayrollRuleViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    # ── helpers ─────────────────────────────────────────────────────────────
    def _handle(self, fn, label):
        try:
            return fn()
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error in %s: %s', label, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _record(self, pk):
        record = (AttendancePayrollRule.objects
                  .select_related('company', 'location', 'department', 'department__location')
                  .filter(pk=pk).first())
        if record is None:
            raise ValidationError(f'{LABEL} "{pk}" does not exist.')
        PrivateUserData.can_action(
            self.request, record.company_id,
            message="You do not have permission to manage this company's attendance rules.")
        return record

    @staticmethod
    def _mirror_to_payroll_settings(rule):
        """Write a company-wide late rule back onto ``PayrollSettings.late_*``.

        The four late columns predate this model and are still the write surface of
        the existing payroll settings page and its API, so the two must not diverge.
        The projection runs in both directions: ``signals.payroll_settings_saved``
        pushes the columns onto the rule, and this pushes the rule onto the columns.
        A thread-local guard in ``signals`` keeps the pair from bouncing.

        Location- and department-scoped late rules are never mirrored — they have no
        equivalent on ``PayrollSettings``, so writing one there would silently promote
        a single site's policy to the company default.
        """
        from ...signals import suspend_late_rule_mirror

        if rule.status != AttendanceStatus.LATE or rule.location_id or rule.department_id:
            return

        settings_row = PayrollSettings.objects.filter(company_id=rule.company_id).first()
        if settings_row is None:
            return

        settings_row.allow_late_penalty = bool(rule.is_active)
        settings_row.late_days_threshold = int(rule.occurrence_threshold or 1)
        settings_row.late_days_amount = rule.penalty_days
        settings_row.late_penalty_percentage = rule.penalty_percentage
        with suspend_late_rule_mirror():
            settings_row.save()

    # ── read ────────────────────────────────────────────────────────────────
    @require_permission(['payroll-settings'], ['view'])
    def utils(self, request):
        """Everything the rule form's selectors need."""
        def run():
            builder = MetadataBuilder(request)
            static = request.query_params.get('static', 'false')

            if static == 'true':
                companies, _ = PrivateUserData._get_user_company_and_location(request)
                builder.add_choices('status_choices', AttendancePayrollRule.RULE_STATUS_CHOICES)
                builder.add_choices('mode_choices', AttendancePayrollRule.MODE_CHOICES)
                builder.add_serializer('companies', companies, CompanyListSerializer)
            # Scope selectors for a narrower rule, and the two the preview needs. Each is
            # opt-in so the rule form does not pay for the preview's queries and vice
            # versa - the same shape every other utils endpoint uses.
            if request.query_params.get('location', 'false') == 'true':
                builder.add_location()
            if request.query_params.get('department', 'false') == 'true':
                builder.add_department()
            if request.query_params.get('employee', 'false') == 'true':
                builder.add_employee(status=['Active'])
            if request.query_params.get('pay_period', 'false') == 'true':
                builder.add_pay_period()

            return Response(builder.build(), status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{LABEL} utils')

    @require_permission(['payroll-settings'], ['view'])
    def fetch_company_rules(self, request):
        """
        Every rule for a company, newest effective date first.

        Not paginated: a company has one rule per status per scope, so the whole set
        is the page — and the page has to show them together to be readable, because
        a narrower rule only makes sense next to the one it overrides.
        """
        def run():
            company_id = request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("'company_id' is required.")
            PrivateUserData.can_action(request, company_id)

            queryset = (AttendancePayrollRule.objects
                        .select_related('company', 'location', 'department', 'department__location')
                        .filter(company_id=company_id))

            # Narrow to a scope when asked. `location_id=` with no value is the
            # company-wide scope, which is why these are two distinct parameters
            # rather than one optional filter.
            if request.query_params.get('location_id'):
                queryset = queryset.filter(location_id=request.query_params['location_id'])
            if request.query_params.get('department_id'):
                queryset = queryset.filter(department_id=request.query_params['department_id'])
            if request.query_params.get('status'):
                queryset = queryset.filter(status=request.query_params['status'])
            if request.query_params.get('is_active') in ('true', 'false'):
                queryset = queryset.filter(
                    is_active=request.query_params['is_active'] == 'true')

            # Free-text search over what the table actually displays: the status, the
            # scope, and the rule type. Words are ANDed and fields ORed within each
            # word, the same convention `MetadataBuilder.add_queryset` uses, so
            # "half ashulia" narrows instead of widening.
            #
            # Without this the search box was inert: `TableView` renders the rows it is
            # given and does no filtering of its own, so every other module's list
            # endpoint does the searching. This one accepted no `search` parameter and
            # the client dropped it, which looked like a broken box rather than a
            # missing feature.
            search = (request.query_params.get('search') or '').strip()
            if search:
                combined = Q()
                for word in search.split():
                    combined &= (
                        Q(status__icontains=word)
                        | Q(mode__icontains=word)
                        | Q(location__name__icontains=word)
                        | Q(department__name__icontains=word)
                        | Q(department__location__name__icontains=word)
                    )
                queryset = queryset.filter(combined)

            self.log_action(request=request, action='READ',
                            model_name='AttendancePayrollRule', record_id='all')
            return Response(
                AttendancePayrollRuleSerializer(queryset, many=True).data,
                status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{LABEL} fetch')

    @require_permission(['payroll-settings'], ['view'])
    def preview(self, request):
        """
        The attendance deductions an employee's rules would produce for a pay period.

        A dry run: it resolves the rules, prices them against the employee's real
        attendance counts, and returns the line items with their explanations and
        formulas. Nothing is written, and no payroll record is touched.

        This is the endpoint that makes a rule change reviewable. Without it the only
        way to find out what a new half-day rule does is to calculate a run and read
        the payslips.
        """
        def run():
            from employee.models import EmployeeBasicInformation
            from ...utils.utils_payroll.utils_payroll import PayrollUtils

            employee_id = request.query_params.get('employee_id')
            pay_period_id = request.query_params.get('pay_period_id')
            if not employee_id or not pay_period_id:
                raise ValidationError("'employee_id' and 'pay_period_id' are both required.")

            employee = (EmployeeBasicInformation.objects
                        .select_related('employee_company', 'employee_department',
                                        'employee_working_location', 'employee_salary_location')
                        .filter(employee_id=employee_id).first())
            if employee is None:
                raise ValidationError(f"No employee with id '{employee_id}'.")
            PrivateUserData.can_action(request, employee.employee_company_id)

            pay_period = PayPeriod.objects.filter(pk=pay_period_id).first()
            if pay_period is None:
                raise ValidationError(f"No pay period with id '{pay_period_id}'.")
            if pay_period.company_id != employee.employee_company_id:
                raise ValidationError("That pay period belongs to a different company.")

            working_data = PayrollUtils._calculate_working_data(employee, pay_period)
            location, department = attendance_rules.scope_for_employee(employee)
            rules = attendance_rules.resolve_rules(
                employee.employee_company, location, department, pay_period.start_date)

            structure = self._salary_structure_for(employee, pay_period)
            if structure is None:
                raise ValidationError(
                    "This employee has no salary structure covering that pay period, "
                    "so there is no daily wage to price the rules against.")

            daily_rate = self._daily_rate(employee, structure, pay_period)
            line_items = attendance_rules.build_attendance_line_items(
                daily_rate, working_data, rules, pay_period)

            return Response({
                'employee_id': employee.employee_id,
                'pay_period': pay_period.period_name,
                'daily_wage': str(daily_rate),
                'scope': {
                    'location': location.name if location else None,
                    'department': department.name if department else None,
                },
                'day_counts': attendance_rules.counts_for_rules(working_data),
                'rules_in_force': {
                    rule_status: AttendancePayrollRuleSerializer(rule).data
                    for rule_status, rule in rules.items()
                },
                'line_items': [
                    {**item, 'amount': str(item['amount'])} for item in line_items
                ],
                'total': str(sum((item['amount'] for item in line_items), 0)),
            }, status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{LABEL} preview')

    @staticmethod
    def _salary_structure_for(employee, pay_period):
        from ...utils.utils_payroll.employment_period import get_salary_structure_for_period
        return get_salary_structure_for_period(employee, pay_period)

    @staticmethod
    def _daily_rate(employee, structure, pay_period):
        """The same divisor the calculation uses, so a preview cannot disagree with a run."""
        from decimal import Decimal, ROUND_HALF_UP

        settings_row = PayrollSettings.objects.filter(
            company=employee.employee_company).first()
        if settings_row is not None and settings_row.use_fixed_30_days:
            divisor = 30
        else:
            divisor = (pay_period.end_date - pay_period.start_date).days + 1
        if divisor <= 0:
            return Decimal('0')
        return Decimal(structure.salary_amount / divisor).quantize(
            Decimal('1'), rounding=ROUND_HALF_UP)

    # ── write ───────────────────────────────────────────────────────────────
    @require_permission(['payroll-settings'], ['create'])
    def create_rule(self, request):
        def run():
            company_id = request.data.get('company')
            if not company_id:
                raise ValidationError("'company' is required.")
            PrivateUserData.can_action(request, company_id)

            with transaction.atomic():
                serializer = AttendancePayrollRuleSerializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                rule = serializer.save()
                self._mirror_to_payroll_settings(rule)

            self.log_action(request=request, action='CREATE',
                            model_name='AttendancePayrollRule',
                            record_id=str(rule.pk), changes=serializer.data)
            return Response(serializer.data, status=STATUS.HTTP_201_CREATED)
        return self._handle(run, f'{LABEL} create')

    @require_permission(['payroll-settings'], ['update'])
    def update_rule(self, request, pk=None):
        def run():
            record = self._record(pk)
            old_data = AttendancePayrollRuleSerializer(record).data

            with transaction.atomic():
                serializer = AttendancePayrollRuleSerializer(
                    record, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                rule = serializer.save()
                self._mirror_to_payroll_settings(rule)

            self.log_action(request=request, action='UPDATE',
                            model_name='AttendancePayrollRule', record_id=str(pk),
                            changes=self._get_changes(old_data, serializer.data))
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{LABEL} update')

    @require_permission(['payroll-settings'], ['delete'])
    def delete_rule(self, request, pk=None):
        def run():
            record = self._record(pk)
            # Deleting a company-wide rule makes the status free again, which is a
            # bigger change than it looks. Deactivating is the reversible way to say
            # the same thing, so say so rather than refusing.
            record.delete()
            self.log_action(request=request, action='DELETE',
                            model_name='AttendancePayrollRule', record_id=str(pk))
            return Response(
                {'success': 'Rule deleted. This status is now paid in full unless a '
                            'broader rule still covers it.'},
                status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{LABEL} delete')

    # ── audit ───────────────────────────────────────────────────────────────
    @require_permission(['payroll-settings'], ['audit-view'])
    def record_history(self, request, pk=None):
        def run():
            record = self._record(pk)
            return Response(
                get_instance_history(model_name='AttendancePayrollRule',
                                     record_id=record.pk, label=LABEL),
                status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{LABEL} history')

    @require_permission(['payroll-settings'], ['audit-view-model'])
    def model_history(self, request):
        return self._handle(
            lambda: Response(get_model_history(AttendancePayrollRule, request),
                             status=STATUS.HTTP_200_OK),
            f'{LABEL} model history')
