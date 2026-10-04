from decimal import Decimal, InvalidOperation
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Count, Q
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from system_manager.utils.error_handler import flatten_error
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from ...models import SalaryStructure, SalaryGrade, EmployeeSalaryStructure
from ...utils.utils_workhours import get_working_hours_per_month
from ...serializers import (
    _money,
    payroll_total,
    structure_type_payroll_amount,
    SalaryStructureListSerializer,
    SalaryStructureDetailSerializer,
    SalaryStructureCreateSerializer,
    SalaryStructureUpdateSerializer,
    SalaryStructureAssignEmployeesSerializer,
    SalaryStructureRemoveEmployeesSerializer,
    EmployeeSalaryStructureListSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeSalaryStructureUpdateSerializer,
)


def _positive_decimal(value, field):
    if value in (None, ''):
        return None
    try:
        value = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError({field: "A valid number is required."})
    if value <= 0:
        raise ValidationError({field: "Must be greater than zero."})
    return value


def salary_structure_breakdown(structure, base_salary=None, hourly_rate=None, working_hours=None):
    """Monthly salary of a structure with its active allowances and deductions.

    Priced exactly as the payroll run prices a structure's own types (see
    ``structure_type_payroll_amount``), with totals rounded like payroll's.
    ``base_salary`` or ``hourly_rate`` replaces the structure's own pay to preview
    a custom salary.
    """
    if base_salary is None and hourly_rate is None:
        base_salary, hourly_rate = structure.base_salary, structure.hourly_rate
    if base_salary:
        salary_type, monthly_salary = 'BASE_SALARY', Decimal(base_salary)
    else:
        if working_hours is None:
            working_hours = get_working_hours_per_month(structure.company)
        salary_type, monthly_salary = 'HOURLY_RATE', Decimal(working_hours) * Decimal(hourly_rate or 0)

    allowances = [
        {
            'type_id': allowance.id,
            'name': allowance.allowance_name,
            'code': allowance.allowance_code,
            'calculation_type': allowance.calculation_type,
            'rate': _money(allowance.default_amount),
            'is_taxable': allowance.is_taxable,
            'amount': _money(structure_type_payroll_amount(allowance, monthly_salary)),
        }
        # Filtered in Python so a prefetched queryset is reused rather than re-queried.
        for allowance in structure.allowances.all() if allowance.is_active
    ]
    deductions = [
        {
            'type_id': deduction.id,
            'name': deduction.deduction_name,
            'code': deduction.deduction_code,
            'category': deduction.category,
            'calculation_type': deduction.calculation_type,
            'rate': _money(deduction.default_amount),
            'amount': _money(structure_type_payroll_amount(deduction, monthly_salary)),
        }
        for deduction in structure.deductions.all() if deduction.is_active
    ]

    total_allowances = payroll_total(allowances)
    total_deductions = payroll_total(deductions)
    gross_salary = monthly_salary + total_allowances
    return {
        'salary_type': salary_type,
        'base_salary': _money(base_salary) if base_salary else None,
        'hourly_rate': _money(hourly_rate) if not base_salary and hourly_rate else None,
        'monthly_salary': _money(monthly_salary),
        'allowances': allowances,
        'deductions': deductions,
        'totals': {
            'total_allowances': _money(total_allowances),
            'total_deductions': _money(total_deductions),
            'gross_salary': _money(gross_salary),
            'net_salary': _money(gross_salary - total_deductions),
        },
    }


class SalaryStructureUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        salary_grade = self.request.query_params.get("salary_grade", "false")
        allowance_type = self.request.query_params.get("allowance_type", "false")
        deduction_type = self.request.query_params.get("deduction_type", "false")
        employee = self.request.query_params.get("employee", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
        if salary_grade == "true":
            builder.require_company()
            builder.add_queryset(
                key="salary_grade",
                queryset=SalaryGrade.objects.filter(company__id=builder.company_id, is_active=True),
                values=["id", "grade_name", "grade_code", "min_salary", "max_salary"],
                search=self.request.query_params.get("salary_grade_search"),
                search_fields=["grade_name", "grade_code"],
                limit=20
            )
        if allowance_type == "true":
            builder.add_allowance_type()
        if deduction_type == "true":
            builder.add_deduction_type()
        if employee == "true":
            builder.add_employee(status=['Active'])
        return builder.build()

    def _get_salary_structure(self, pk, lock=False):
        queryset = SalaryStructure.objects.select_related('company', 'salary_grade')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        salary_structure = get_object_or_404(queryset, pk=pk)
        PrivateUserData.can_action(self.request, salary_structure.company_id)
        return salary_structure

    def _check_employee_access(self, employee):
        PrivateUserData.can_action(
            self.request,
            employee.employee_company_id,
            employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'"
        )

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            is_active = self.request.query_params.get("is_active")
            salary_grade_id = self.request.query_params.get("salary_grade_id")
            salary_type = self.request.query_params.get("salary_type")
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = SalaryStructure.objects.filter(company_id=company_id).select_related(
                'salary_grade'
            ).annotate(
                allowances_count=Count('allowances', distinct=True),
                deductions_count=Count('deductions', distinct=True),
                employees_count=Count('employeesalarystructure', distinct=True),
            ).order_by("-created_at")

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if salary_grade_id:
                queryset = queryset.filter(salary_grade_id=salary_grade_id)
            if salary_type == "BASE_SALARY":
                queryset = queryset.filter(base_salary__isnull=False)
            elif salary_type == "HOURLY_RATE":
                queryset = queryset.filter(hourly_rate__isnull=False)
            if search:
                queryset = queryset.filter(
                    Q(structure_name__icontains=search) | Q(salary_grade__grade_name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = SalaryStructureListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='SalaryStructure',
                record_id='All'
            )
            return data
        except Exception:
            raise

    def details(self, pk):
        try:
            return SalaryStructureDetailSerializer(self._get_salary_structure(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = SalaryStructureCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            salary_structure = serializer.save()
            data = SalaryStructureDetailSerializer(salary_structure).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='SalaryStructure',
                record_id=salary_structure.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self, pk):
        try:
            salary_structure = self._get_salary_structure(pk, lock=True)
            old_data = SalaryStructureDetailSerializer(salary_structure).data
            serializer = SalaryStructureUpdateSerializer(salary_structure, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            salary_structure = serializer.save()
            new_data = SalaryStructureDetailSerializer(salary_structure).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='SalaryStructure',
                record_id=pk,
                changes=self._get_changes(old_data, new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self, pk):
        try:
            salary_structure = self._get_salary_structure(pk, lock=True)
            # Assignments cascade with the structure, which would silently unassign every employee on it.
            assigned = salary_structure.employeesalarystructure_set.count()
            if assigned:
                raise ValidationError(
                    f"Salary structure is assigned to {assigned} employee(s). Remove them from it before deleting."
                )
            salary_structure_data = SalaryStructureDetailSerializer(salary_structure).data
            salary_structure.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='SalaryStructure',
                record_id=pk,
                changes=salary_structure_data
            )
            return {"detail": "Salary structure deleted successfully."}
        except Exception:
            raise

    @transaction.atomic
    def clone(self, pk):
        """Copy a structure, optionally into another company; any field in the body overrides the source.

        Grades, allowances and deductions are company-scoped, so a copy into another
        company starts without them unless the body supplies that company's own.
        """
        try:
            source = self._get_salary_structure(pk)
            max_name_length = SalaryStructure._meta.get_field('structure_name').max_length
            data = {
                'company': source.company_id,
                'structure_name': f"{source.structure_name} (Copy)"[:max_name_length],
                'salary_grade': source.salary_grade_id,
                'base_salary': source.base_salary,
                'hourly_rate': source.hourly_rate,
                'allowances': list(source.allowances.values_list('id', flat=True)),
                'deductions': list(source.deductions.values_list('id', flat=True)),
                'is_active': source.is_active,
                'description': source.description,
            }
            if str(self.request.data.get('company', source.company_id)) != str(source.company_id):
                data.update({'salary_grade': None, 'allowances': [], 'deductions': []})
            data.update(self.request.data.items())
            if str(data['company']) != str(source.company_id):
                PrivateUserData.can_action(self.request, data['company'])

            serializer = SalaryStructureCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            salary_structure = serializer.save()
            result = SalaryStructureDetailSerializer(salary_structure).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='SalaryStructure',
                record_id=salary_structure.pk,
                changes={'cloned_from': source.pk, **result}
            )
            return result
        except Exception:
            raise

    def breakdown(self, pk):
        """Salary breakdown; `?base_salary=` or `?hourly_rate=` previews a custom salary."""
        try:
            structure = self._get_salary_structure(pk)
            base_salary = _positive_decimal(self.request.query_params.get('base_salary'), 'base_salary')
            hourly_rate = _positive_decimal(self.request.query_params.get('hourly_rate'), 'hourly_rate')
            if base_salary and hourly_rate:
                raise ValidationError("Provide either base_salary or hourly_rate, not both.")
            return {
                'structure_id': structure.id,
                'structure_name': structure.structure_name,
                'company_name': structure.company.name,
                'calculation_base': 'custom' if base_salary or hourly_rate else 'structure',
                'breakdown': salary_structure_breakdown(structure, base_salary, hourly_rate),
            }
        except Exception:
            raise

    def validate(self, pk):
        """Readiness check: errors block use of the structure, warnings are worth a look."""
        try:
            structure = self._get_salary_structure(pk)
            errors, warnings = [], []
            breakdown = salary_structure_breakdown(structure)
            monthly_salary = Decimal(breakdown['monthly_salary'])

            if monthly_salary <= 0:
                errors.append("Monthly salary is zero. Set a base salary, or working hours for an hourly rate.")
            if Decimal(breakdown['totals']['net_salary']) <= 0:
                errors.append("Net salary is zero or negative. Check the deductions.")
            if not structure.is_active:
                warnings.append("Structure is inactive and cannot be assigned to employees.")

            grade = structure.salary_grade
            if grade is not None:
                if not grade.is_active:
                    warnings.append(f"Salary grade '{grade.grade_name}' is inactive.")
                if not (grade.min_salary <= monthly_salary <= grade.max_salary):
                    errors.append(
                        f"Monthly salary {monthly_salary:.2f} is outside the grade range "
                        f"{grade.min_salary} - {grade.max_salary}."
                    )

            allowances = list(structure.allowances.all())
            deductions = list(structure.deductions.all())
            if not allowances:
                warnings.append("No allowances are defined for this structure.")
            if not deductions:
                warnings.append("No deductions are defined for this structure.")
            for label, items, name_attr in (('Allowance', allowances, 'allowance_name'),
                                            ('Deduction', deductions, 'deduction_name')):
                for item in items:
                    if not item.is_active:
                        warnings.append(f"{label} '{getattr(item, name_attr)}' is inactive and is left out of payroll.")

            missing_allowances = structure.company.allowance_types.filter(
                is_mandatory=True, is_active=True
            ).exclude(id__in=[a.id for a in allowances]).values_list('allowance_name', flat=True)
            missing_deductions = structure.company.deduction_types.filter(
                is_mandatory=True, is_active=True
            ).exclude(id__in=[d.id for d in deductions]).values_list('deduction_name', flat=True)
            if missing_allowances:
                warnings.append(f"Missing mandatory allowances: {', '.join(missing_allowances)}.")
            if missing_deductions:
                warnings.append(f"Missing mandatory deductions: {', '.join(missing_deductions)}.")

            return {
                'structure_id': structure.id,
                'structure_name': structure.structure_name,
                'is_valid': not errors,
                'errors': errors,
                'warnings': warnings,
            }
        except Exception:
            raise

    def _structures_with_types(self):
        from django.db.models import Prefetch
        from ...models import AllowanceType, DeductionType
        return SalaryStructure.objects.select_related('company', 'salary_grade').prefetch_related(
            Prefetch('allowances', queryset=AllowanceType.objects.all()),
            Prefetch('deductions', queryset=DeductionType.objects.all()),
        )

    def compare(self):
        """Breakdowns of two or more structures side by side; `base_salary` prices them all on one salary."""
        try:
            structure_ids = self.request.data.get('structures')
            if not isinstance(structure_ids, list):
                raise ValidationError({'structures': "A list of salary structure IDs is required."})
            if not all(str(i).isdigit() for i in structure_ids):
                raise ValidationError({'structures': "Salary structure IDs must be integers."})
            structure_ids = list(dict.fromkeys(int(i) for i in structure_ids))
            if len(structure_ids) < 2:
                raise ValidationError({'structures': "At least 2 salary structures are required for comparison."})
            base_salary = _positive_decimal(self.request.data.get('base_salary'), 'base_salary')

            structures = {s.id: s for s in self._structures_with_types().filter(id__in=structure_ids)}
            missing = [str(i) for i in structure_ids if i not in structures]
            if missing:
                raise ValidationError({'structures': f"Salary structures not found: {', '.join(missing)}."})

            comparison = []
            for structure_id in structure_ids:
                structure = structures[structure_id]
                PrivateUserData.can_action(self.request, structure.company_id)
                comparison.append({
                    'structure_id': structure.id,
                    'structure_name': structure.structure_name,
                    'company_name': structure.company.name,
                    'is_active': structure.is_active,
                    'breakdown': salary_structure_breakdown(structure, base_salary),
                })

            net = {item['structure_id']: Decimal(item['breakdown']['totals']['net_salary']) for item in comparison}
            highest = max(net, key=net.get)
            lowest = min(net, key=net.get)
            return {
                'base_salary_used': _money(base_salary) if base_salary else 'structure',
                'comparison': comparison,
                'summary': {
                    'highest_net_salary': {'structure_id': highest, 'net_salary': _money(net[highest])},
                    'lowest_net_salary': {'structure_id': lowest, 'net_salary': _money(net[lowest])},
                    'average_net_salary': _money(sum(net.values()) / len(net)),
                    'difference_highest_lowest': _money(net[highest] - net[lowest]),
                },
            }
        except Exception:
            raise

    def summary(self):
        """Every structure of a company with its gross/net pay, plus company-wide averages."""
        try:
            company_id = self.request.query_params.get("company_id")
            include_inactive = self.request.query_params.get("include_inactive", "false") == "true"
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)

            queryset = self._structures_with_types().filter(company_id=company_id).annotate(
                employees_count=Count('employeesalarystructure', distinct=True),
            ).order_by('structure_name')
            if not include_inactive:
                queryset = queryset.filter(is_active=True)

            structures, active_gross, active_net = [], [], []
            working_hours = None
            for structure in queryset:
                if structure.hourly_rate and working_hours is None:
                    working_hours = get_working_hours_per_month(structure.company)
                breakdown = salary_structure_breakdown(structure, working_hours=working_hours)
                totals = breakdown['totals']
                structures.append({
                    'id': structure.id,
                    'structure_name': structure.structure_name,
                    'salary_grade_name': structure.salary_grade.grade_name if structure.salary_grade else None,
                    'salary_type': breakdown['salary_type'],
                    'monthly_salary': breakdown['monthly_salary'],
                    'gross_salary': totals['gross_salary'],
                    'net_salary': totals['net_salary'],
                    'allowances_count': len(breakdown['allowances']),
                    'deductions_count': len(breakdown['deductions']),
                    'employees_count': structure.employees_count,
                    'is_active': structure.is_active,
                })
                if structure.is_active:
                    active_gross.append(Decimal(totals['gross_salary']))
                    active_net.append(Decimal(totals['net_salary']))

            active_count = len(active_net)
            return {
                'company_id': int(company_id),
                'structures': structures,
                'statistics': {
                    'total_structures': len(structures),
                    'active_structures': active_count,
                    'inactive_structures': len(structures) - active_count,
                    'average_gross_salary': _money(sum(active_gross) / active_count if active_count else 0),
                    'average_net_salary': _money(sum(active_net) / active_count if active_count else 0),
                },
            }
        except Exception:
            raise

    def fetch_employees(self, pk):
        """Employees assigned to the structure, paginated."""
        try:
            salary_structure = self._get_salary_structure(pk)
            is_active = self.request.query_params.get("is_active")
            search = self.request.query_params.get("search")

            queryset = EmployeeSalaryStructure.objects.select_related(
                'employee', 'salary_structure', 'salary_structure__company'
            ).filter(
                salary_structure=salary_structure,
                employee__employee_working_location__in=self.locations
            ).order_by('employee__employee_id')

            if is_active in ("true", "false"):
                queryset = queryset.filter(is_active=is_active == "true")
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(NameSearch.build_q(search) | Q(employee__employee_id__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeSalaryStructureListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'salary_structure_{pk}'
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def assign_employees(self, pk):
        """Assign employees to the structure; all or nothing.

        An employee holds a single assignment, so one who already has an assignment
        (on this or another structure) is moved onto this structure by updating it,
        and the custom salary is replaced by the one sent here. A list with a single
        employee assigns just that employee.
        """
        try:
            salary_structure = self._get_salary_structure(pk)
            request_serializer = SalaryStructureAssignEmployeesSerializer(data=self.request.data)
            request_serializer.is_valid(raise_exception=True)
            payload = request_serializer.validated_data
            employee_ids = payload['employees']

            # Lock the employees so a concurrent create cannot give one a second assignment.
            employees = {
                employee.employee_id: employee
                for employee in EmployeeBasicInformation.objects.select_for_update().filter(employee_id__in=employee_ids)
            }
            existing = {
                assignment.employee_id: assignment
                for assignment in EmployeeSalaryStructure.objects.select_for_update().filter(employee_id__in=employee_ids)
            }
            assignment_data = {
                'salary_structure': salary_structure.pk,
                'effective_from': payload['effective_from'],
                'effective_to': payload.get('effective_to'),
                'custom_base_salary': payload.get('custom_base_salary'),
                'custom_hourly_rate': payload.get('custom_hourly_rate'),
                'remarks': payload.get('remarks', ''),
                'is_active': True,
            }

            serializers_, errors = [], []
            for employee_id in employee_ids:
                employee = employees.get(employee_id)
                if employee is None:
                    errors.append({'employee': employee_id, 'errors': "Employee not found."})
                    continue
                try:
                    self._check_employee_access(employee)
                except Exception as e:
                    errors.append({'employee': employee_id, 'errors': flatten_error(e)})
                    continue

                assignment = existing.get(employee_id)
                if assignment is not None:
                    serializer = EmployeeSalaryStructureUpdateSerializer(assignment, data=assignment_data, partial=True)
                else:
                    serializer = EmployeeSalaryStructureCreateSerializer(data={**assignment_data, 'employee': employee_id})
                if not serializer.is_valid():
                    errors.append({'employee': employee_id, 'errors': flatten_error(serializer.errors)})
                    continue
                serializers_.append((serializer, assignment is not None))

            if errors:
                raise ValidationError({'details': errors})

            assigned, created_count = [], 0
            for serializer, is_update in serializers_:
                assigned.append(EmployeeSalaryStructureListSerializer(serializer.save()).data)
                created_count += not is_update

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='SalaryStructure',
                record_id=pk,
                changes={
                    'action': 'assign_employees',
                    'created_count': created_count,
                    'updated_count': len(assigned) - created_count,
                    'assignments': assigned,
                }
            )
            return {
                'message': f"Assigned {len(assigned)} employee(s) to '{salary_structure.structure_name}'",
                'created_count': created_count,
                'updated_count': len(assigned) - created_count,
                'assignments': assigned,
            }
        except Exception:
            raise

    @transaction.atomic
    def remove_employees(self, pk):
        """Remove employees from the structure; all or nothing.

        With ``effective_to`` each assignment is ended on that date and kept as
        inactive history, otherwise it is deleted. A list with a single employee
        removes just that employee.
        """
        try:
            salary_structure = self._get_salary_structure(pk)
            request_serializer = SalaryStructureRemoveEmployeesSerializer(data=self.request.data)
            request_serializer.is_valid(raise_exception=True)
            employee_ids = request_serializer.validated_data['employees']
            effective_to = request_serializer.validated_data.get('effective_to')

            assignments = {
                assignment.employee_id: assignment
                for assignment in EmployeeSalaryStructure.objects.select_for_update(of=('self',)).select_related(
                    'employee'
                ).filter(salary_structure=salary_structure, employee_id__in=employee_ids)
            }

            errors = []
            for employee_id in employee_ids:
                assignment = assignments.get(employee_id)
                if assignment is None:
                    errors.append({'employee': employee_id, 'errors': "Employee is not assigned to this salary structure."})
                    continue
                try:
                    self._check_employee_access(assignment.employee)
                except Exception as e:
                    errors.append({'employee': employee_id, 'errors': flatten_error(e)})
                    continue
                if effective_to and effective_to < assignment.effective_from:
                    errors.append({
                        'employee': employee_id,
                        'errors': f"Effective to date cannot be before effective from date ({assignment.effective_from})."
                    })

            if errors:
                raise ValidationError({'details': errors})

            removed = []
            for employee_id in employee_ids:
                assignment = assignments[employee_id]
                if effective_to:
                    assignment.effective_to = effective_to
                    assignment.is_active = False
                    assignment.save()
                else:
                    assignment.delete()
                removed.append({
                    'employee': employee_id,
                    'employee_full_name': assignment.employee.employee_full_name(),
                    'action': 'deactivated' if effective_to else 'deleted',
                })

            self.log_action(
                request=self.request,
                action='UPDATE' if effective_to else 'DELETE',
                model_name='SalaryStructure',
                record_id=pk,
                changes={
                    'action': 'remove_employees',
                    'effective_to': str(effective_to) if effective_to else None,
                    'removed': removed,
                }
            )
            return {
                'message': f"Removed {len(removed)} employee(s) from '{salary_structure.structure_name}'",
                'removed': removed,
            }
        except Exception:
            raise
