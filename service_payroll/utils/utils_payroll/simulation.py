"""
Payroll run simulation: what a run would pay, without creating a payroll.

The payroll calculation is not a pure function. It writes as it goes — the record and its
system-generated mirror, line items, ``TaxDetails``, carried-forward arrears — and it pays
down existing ``OutstandingDeductions`` rows in place. A second "read-only" calculation path
would have to duplicate all of that and would drift from the real one the first time either
changed.

So a simulation runs the real thing: a throwaway DRAFT ``PayrollRun`` is created and
calculated by ``PayrollUtils.calculate_payroll_run`` inside a transaction, the resulting
records are serialized exactly as the record sheet serializes them, and the transaction is
then rolled back by raising out of it. Nothing it wrote is ever committed or visible to
another connection. The only lasting trace is that Postgres sequences advance, so the next
real run's id may skip a few numbers.

Saving a simulation re-runs it on the server rather than accepting figures from the client,
and writes only ``PayrollRunSimulation`` / ``PayrollRunSimulationRecord`` — tables nothing in
the payroll pipeline reads.
"""
import json
from decimal import Decimal

from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.db.models import Q
from rest_framework.exceptions import ValidationError

from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    PayPeriod, PayrollRecord, PayrollRun, PayrollRunSimulation, PayrollRunSimulationRecord,
)
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from .payroll_location import RECORD_SNAPSHOT_SELECT

#: The options ``calculate_payroll_run`` reads off the request, and the defaults the
#: Calculate modal sends. Kept here so a saved simulation records what it was run with.
OPTION_DEFAULTS = {
    'include_overtime': True,
    'include_bonuses': True,
    'include_loans': True,
    'include_advances': True,
    'allowance_taxable': False,
    'overtime_taxable': False,
    'bonus_taxable': False,
    'override_rebate_requirement': False,
    'apply_rebate_for_employees': [],
    'skip_loan_for_employee': False,
    'skip_loans_for_employees': [],
}

#: Serializer fields that name the throwaway run or its rows, which never existed.
TRANSIENT_RECORD_FIELDS = ('payroll_run', 'created_at', 'updated_at')


class _Discard(Exception):
    """Raised out of the simulation's atomic block to roll it back, carrying the result."""

    def __init__(self, result):
        super().__init__('payroll simulation rolled back')
        self.result = result


class _OptionsRequest:
    """The caller's request, with ``data`` replaced by the calculation options alone."""

    def __init__(self, request, data):
        self._request = request
        self.data = data

    def __getattr__(self, name):
        return getattr(self._request, name)


def _json_safe(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def _id_list(raw):
    """Accept a list, a single value, or a comma-separated string."""
    if raw in (None, ''):
        return []
    if not isinstance(raw, (list, tuple)):
        raw = [raw]
    ids = []
    for value in raw:
        for part in str(value).split(','):
            part = part.strip()
            if part:
                ids.append(part)
    return ids


class PayrollSimulationUtils:

    def __init__(self, request):
        self.request = request

    # ── Inputs ────────────────────────────────────────────────────────────────

    def _resolve_inputs(self):
        data = self.request.data
        company_id = data.get('company')
        if not company_id:
            raise ValidationError({'company': 'Company is required.'})
        PrivateUserData.can_action(self.request, company_id)
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError({'company': 'Company not found.'})

        pay_period = PayPeriod.objects.filter(pk=data.get('pay_period'), company=company).first() \
            if data.get('pay_period') else None
        if pay_period is None:
            raise ValidationError({'pay_period': 'Select a pay period of this company.'})

        location_ids = _id_list(data.get('location'))
        locations = list(CompanyLocation.objects.filter(pk__in=location_ids, company=company))
        if not locations:
            raise ValidationError({'location': 'Select at least one location.'})

        employee_ids = _id_list(data.get('employees'))
        if not employee_ids:
            raise ValidationError({'employees': 'Select at least one employee to simulate.'})
        employees = list(EmployeeBasicInformation.objects.filter(
            employee_id__in=employee_ids, employee_company=company,
        ))
        found = {employee.employee_id for employee in employees}
        missing = [employee_id for employee_id in employee_ids if employee_id not in found]
        if missing:
            raise ValidationError({'employees': [f'{employee_id} is not an employee of this company.'
                                                 for employee_id in missing]})

        options = {key: data.get(key, default) for key, default in OPTION_DEFAULTS.items()}
        return company, pay_period, locations, employees, options

    # ── Calculation ───────────────────────────────────────────────────────────

    def _calculate(self, company, pay_period, locations, employees, options):
        """Run the real calculation and return its result. Always rolled back."""
        # Imported here: utils_payroll imports half the payroll app, and this module is
        # imported by the viewset at load time.
        from .utils_payroll import PayrollUtils
        from .deductions import ordering
        from service_payroll.serializers import PayrollRecordSerializer

        try:
            with transaction.atomic():
                # The same refusal Create Run applies: someone already paid for this period
                # by another run would be paid twice, so they are not simulated either.
                PayrollUtils._assert_employees_eligible(pay_period, employees)

                run = PayrollRun.objects.create(
                    company=company,
                    pay_period=pay_period,
                    run_name='[simulation]',
                    status='DRAFT',
                )
                run.location.set(locations)
                run.employees.set(employees)

                calculator = PayrollUtils(_OptionsRequest(self.request, options))
                _, summary, _, _ = calculator.calculate_payroll_run(run.pk)

                queryset = (
                    PayrollRecord.objects
                    .filter(payroll_run=run)
                    .select_related('employee', 'employee__employee_working_location',
                                    *RECORD_SNAPSHOT_SELECT)
                    .order_by('employee__employee_id')
                )
                context = {'deduction_order': ordering.deduction_column_order(run)}
                records = _json_safe(PayrollRecordSerializer(queryset, many=True, context=context).data)
                for record in records:
                    for field in TRANSIENT_RECORD_FIELDS:
                        record.pop(field, None)

                raise _Discard({
                    'summary': {
                        'total_employees': summary['total_employees'],
                        'total_gross_pay': str(summary['total_gross_pay']),
                        'total_earned_gross': str(summary['total_earned_gross']),
                        'total_deductions': str(summary['total_deductions']),
                        'total_net_pay': str(summary['total_net_pay']),
                    },
                    'errors': list(summary['calculation_errors']),
                    'warnings': list(summary['calculation_warnings']),
                    'records': records,
                })
        except _Discard as discarded:
            return discarded.result

    def _header(self, company, pay_period, locations, employees, options):
        return {
            'company': company.pk,
            'pay_period': {
                'id': pay_period.pk,
                'name': pay_period.period_name,
                'start_date': pay_period.start_date,
                'end_date': pay_period.end_date,
            },
            'locations': [{'id': location.pk, 'name': location.name} for location in locations],
            'employee_ids': [employee.employee_id for employee in employees],
            'options': options,
        }

    def simulate(self):
        inputs = self._resolve_inputs()
        return _json_safe({**self._header(*inputs), **self._calculate(*inputs)})

    # ── Saved simulations ─────────────────────────────────────────────────────

    @transaction.atomic
    def save(self):
        name = (self.request.data.get('name') or '').strip()
        if not name:
            raise ValidationError({'name': 'Give the simulation a name.'})
        notes = (self.request.data.get('notes') or '').strip()

        company, pay_period, locations, employees, options = self._resolve_inputs()
        if PayrollRunSimulation.objects.filter(company=company, pay_period=pay_period, name=name).exists():
            raise ValidationError({'name': f'A simulation named "{name}" already exists for this pay period.'})

        result = self._calculate(company, pay_period, locations, employees, options)

        try:
            simulation = PayrollRunSimulation.objects.create(
                company=company,
                pay_period=pay_period,
                name=name,
                notes=notes,
                options=_json_safe(options),
                employee_ids=[employee.employee_id for employee in employees],
                total_employees=result['summary']['total_employees'],
                total_gross_pay=Decimal(result['summary']['total_gross_pay']),
                total_earned_gross=Decimal(result['summary']['total_earned_gross']),
                total_deductions=Decimal(result['summary']['total_deductions']),
                total_net_pay=Decimal(result['summary']['total_net_pay']),
                errors=result['errors'],
                warnings=result['warnings'],
                created_by_id=self._acting_employee_id(),
            )
        except IntegrityError:
            raise ValidationError({'name': f'A simulation named "{name}" already exists for this pay period.'})
        simulation.location.set(locations)

        employees_by_code = {employee.employee_id: employee for employee in employees}
        PayrollRunSimulationRecord.objects.bulk_create([
            PayrollRunSimulationRecord(
                simulation=simulation,
                employee=employees_by_code.get(record.get('employee_id_display')),
                gross_salary=Decimal(str(record.get('gross_salary') or 0)),
                total_deductions=Decimal(str(record.get('total_deductions') or 0)),
                net_salary=Decimal(str(record.get('net_salary') or 0)),
                data=record,
            )
            for record in result['records']
        ])

        # Figures can move between the Simulate the user looked at and this Save, if an
        # input (attendance, a loan, a salary) changed in between. Say so rather than
        # silently storing different numbers from the ones on screen.
        expected = self.request.data.get('expected_total_net_pay')
        totals_changed = expected not in (None, '') and \
            Decimal(str(expected)) != simulation.total_net_pay
        return simulation, totals_changed

    def _acting_employee_id(self):
        username = getattr(self.request.user, 'username', None)
        if username and EmployeeBasicInformation.objects.filter(pk=username).exists():
            return username
        return None

    def _queryset(self):
        companies, _ = PrivateUserData._get_user_company_and_location(self.request)
        return (
            PayrollRunSimulation.objects
            .filter(company__in=companies)
            .select_related('pay_period', 'created_by')
            .prefetch_related('location')
        )

    @staticmethod
    def _summary_row(simulation):
        created_by = simulation.created_by
        return {
            'id': simulation.pk,
            'name': simulation.name,
            'notes': simulation.notes,
            'company': simulation.company_id,
            'pay_period': {
                'id': simulation.pay_period_id,
                'name': simulation.pay_period.period_name,
                'start_date': simulation.pay_period.start_date,
                'end_date': simulation.pay_period.end_date,
            },
            'locations': [{'id': location.pk, 'name': location.name}
                          for location in simulation.location.all()],
            'summary': {
                'total_employees': simulation.total_employees,
                'total_gross_pay': simulation.total_gross_pay,
                'total_earned_gross': simulation.total_earned_gross,
                'total_deductions': simulation.total_deductions,
                'total_net_pay': simulation.total_net_pay,
            },
            'error_count': len(simulation.errors or []),
            'warning_count': len(simulation.warnings or []),
            'created_by': created_by.employee_full_name() if created_by else None,
            'created_at': simulation.created_at,
        }

    def list(self):
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError({'company_id': 'Company is required.'})
        PrivateUserData.can_action(self.request, company_id)

        queryset = self._queryset().filter(company_id=company_id)
        if params.get('pay_period_id'):
            queryset = queryset.filter(pay_period_id=params.get('pay_period_id'))
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(Q(name__icontains=search) | Q(notes__icontains=search))

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        return paginator.get_paginated_response(
            _json_safe([self._summary_row(simulation) for simulation in page]))

    def _get(self, pk):
        simulation = self._queryset().filter(pk=pk).first()
        if simulation is None:
            raise ValidationError({'error': 'Simulation not found.'})
        PrivateUserData.can_action(self.request, simulation.company_id)
        return simulation

    def detail(self, pk):
        simulation = self._get(pk)
        return _json_safe({
            **self._summary_row(simulation),
            'options': simulation.options,
            'employee_ids': simulation.employee_ids,
            'errors': simulation.errors,
            'warnings': simulation.warnings,
            'records': list(simulation.records.values_list('data', flat=True)),
        })

    def delete(self, pk):
        simulation = self._get(pk)
        name = simulation.name
        simulation.delete()
        return name
