from django.db.models import Q
from django.core.exceptions import ValidationError
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.query_params import csv_int_params


class MetadataBuilder:
    def __init__(self, request):
        self.request = request
        self.user_companies,self.user_locations = PrivateUserData._get_user_company_and_location(self.request)
        self.location_ids = [loc.id for loc in self.user_locations]
        self.company_ids = [com.id for com in self.user_companies]
        self.company_id = None
        self.employee_id = None
        self.data = {}

    def add_choices(self, key, choices):
        self.data[key] = dict(choices)

    def add_serializer(self, key, queryset, serializer):
        self.data[key] = serializer(queryset, many=True).data

    def build(self):
        return self.data

    def add_queryset(
        self,
        key,
        queryset,
        values,
        search=None,
        search_fields=None,
        limit=20,
    ):
        if search and search_fields:
            combined = Q()
            for word in search.split():
                word_q = Q()
                for field in search_fields:
                    word_q |= Q(**{f"{field}__icontains": word})
                combined &= word_q
            queryset = queryset.filter(combined)

        page_param = f"{key}_page"
        try:
            page = int(self.request.query_params.get(page_param, 1))
        except (TypeError, ValueError):
            page = 1
        page = max(page, 1)

        count = queryset.count()
        offset = (page - 1) * limit
        results = list(queryset.values(*values)[offset:offset + limit])

        next_url = None
        if offset + limit < count:
            params = self.request.query_params.copy()
            params[page_param] = page + 1
            next_url = f"{self.request.build_absolute_uri(self.request.path)}?{params.urlencode()}"

        self.data[key] = {
            "count": count,
            "next": next_url,
            "results": results,
        }

    def require_company(self):
        self.company_id = self.request.query_params.get("company_id")
        if not self.company_id:
            raise ValidationError("Company ID is required.")
        if str(self.company_id) not in {str(c.id) for c in self.user_companies}:
            raise ValidationError("You do not have access to this company.")
        return self.company_id

    def required_employee(self):
        self.company_id = self.request.query_params.get("company_id")
        if not self.company_id:
            raise ValidationError("Company ID is required.")
        if str(self.company_id) not in {str(c.id) for c in self.user_companies}:
            raise ValidationError("You do not have access to this company.")
        self.employee_id = self.request.query_params.get("employee_id")
        if not self.employee_id:
            raise ValidationError("Employee ID is required.")
        return self.employee_id

    def require_location(self):
        self.location_id = self.request.query_params.get("location_id")
        if not self.location_id:
            raise ValidationError("Location ID is required.")
        if str(self.location_id) not in {str(loc_id) for loc_id in self.location_ids}:
            raise ValidationError("You do not have access to this location.")
        return self.location_id

    def get_employee(self):
        from employee.models import EmployeeBasicInformation
        username = self.request.user.username
        employee = EmployeeBasicInformation.objects.get(employee_id=username)
        return employee
    
    def add_location(self,key='locations'):
        from business_company.models import CompanyLocation
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=CompanyLocation.objects.filter(company__id=self.company_id,id__in=self.location_ids),
            values=["id","name","location_code"],
            search=self.request.query_params.get("location_search"),
            search_fields=["name","location_code"],
            limit=20
        )

    def add_transfer_location(self,key='locations',employee=None):
        """
        The company's locations an employee can be transferred to: every location
        except the one they currently work at. Not narrowed to the user's own
        location access, since an employee's target location lies outside it.
        """
        from business_company.models import CompanyLocation
        self.require_company()
        if employee is None:
            employee = self.get_employee()
        queryset = CompanyLocation.objects.filter(company__id=self.company_id)
        if employee.employee_working_location_id:
            queryset = queryset.exclude(id=employee.employee_working_location_id)
        self.add_queryset(
            key=key,
            queryset=queryset.order_by('name'),
            values=["id","name","location_code"],
            search=self.request.query_params.get("location_search"),
            search_fields=["name","location_code"],
            limit=20
        )

    def add_department(self,key="departments"):
        """
        The company's departments, for a picker.

        Returns the department's location alongside it, because a department name is
        not on its own an identifier: departments are per location, so one company
        here carries "Civil Engineering" seventeen times and "Store" nine times. A
        list of twenty rows reading `Store, Store, Store...` cannot be chosen from,
        and `department_code` — the only other field this used to return — is a uuid
        segment that means nothing to the person choosing.

        `location__name` is searchable for the same reason. `add_queryset` ANDs the
        search words and ORs the fields within each word, so "civil ashulia" narrows
        to Civil Engineering at Ashulia Plant rather than returning all seventeen.

        The extra keys are additive; the existing callers read `id` and `name` and
        are unaffected.
        """
        from business_company.models import CompanyDepartment
        self.require_company()
        # `location` is a nullable FK, and `location__in=[...]` never matches NULL, so
        # a department without one was excluded from every picker in the application -
        # silently, with no error, and with no way for the user to discover why. The
        # model deliberately allows it (see CompanyDepartment._generate_unique_department_code,
        # fixed specifically so such a department could be saved at all). A department
        # with no location is not scoped to one, and `require_company` above has already
        # restricted this to the user's own company, so including it exposes nothing new.
        queryset = CompanyDepartment.objects.filter(
            Q(location__in=self.user_locations) | Q(location__isnull=True),
            company__id=self.company_id,
        ).order_by('-created_at')
        # The location filter is multi-select in the UI (`?location_id=20,19,1`),
        # so it is matched with `__in` rather than equality.
        location_ids = csv_int_params(self.request.query_params.get("location_id"))
        if location_ids:
            queryset = queryset.filter(location__id__in=location_ids)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","name","department_code","location__id","location__name"],
            search=self.request.query_params.get("department_search"),
            search_fields=["name","department_code","location__name"],
            limit=20
        )

    def add_department_multiple_location(self,key="departments"):
        from business_company.models import CompanyDepartment
        self.require_company()
        queryset = CompanyDepartment.objects.filter(company__id=self.company_id,location__in=self.user_locations).order_by('-created_at')
        location_ids = csv_int_params(self.request.query_params.get("location_id"))
        if location_ids:
            queryset = queryset.filter(location__id__in=location_ids)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","name","department_code"],
            search=self.request.query_params.get("department_search"),
            search_fields=["name","department_code"],
            limit=20
        )

    def add_department_type(self, key="department_types"):
        from business_company.models import DepartmentType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=DepartmentType.objects.filter(company__id=self.company_id).order_by('-created_at'),
            values=["id", "department_type", "description"],
            search=self.request.query_params.get("department_type_search"),
            search_fields=["department_type", "description"],
            limit=20
        )

    def add_designation(self,key="designations"):
        from business_company.models import Designation
        self.require_company()
        queryset = Designation.objects.filter(company__id=self.company_id).order_by('-created_at')
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","title","designation_code"],
            search=self.request.query_params.get("designation_search"),
            search_fields=["title","designation_code"],
            limit=20
        )

    def add_employee(self,key="employees",status=[],limit=20,all=False,include_exited_in_period=False):
        """
        include_exited_in_period: when True and the request carries `pay_period_id`
        or `mess_fooding_header_id`, employees outside `status` (Resigned, Terminated,
        ...) are still returned if they were employed for at least one day of that
        pay period - e.g. someone who resigned on 30 October still shows up for
        October. Without a resolvable period it behaves exactly like the status filter.
        """
        from employee.models import EmployeeBasicInformation
        self.require_company()
        if all:
            queryset = EmployeeBasicInformation.objects.filter(employee_company__id=self.company_id)
        else:
            queryset = EmployeeBasicInformation.objects.filter(employee_company__id=self.company_id,employee_working_location__in=self.user_locations)
        if status != []:
            status_q = Q(employee_status__in=status)
            pay_periods = self._resolve_pay_periods() if include_exited_in_period else []
            if pay_periods:
                from service_payroll.utils.utils_payroll.employment_period import (
                    annotate_exit_date, employment_overlap_filter,
                )
                queryset = annotate_exit_date(queryset)
                overlap_q = Q()
                for pay_period in pay_periods:
                    overlap_q |= employment_overlap_filter(pay_period)
                status_q |= Q(exit_date__isnull=False) & overlap_q
            queryset = queryset.filter(status_q)
        # Both filters are multi-select in the UI (`?location_id=20,19,1`).
        location_ids = csv_int_params(self.request.query_params.get('location_id'))
        if location_ids:
            queryset = queryset.filter(employee_working_location__id__in=location_ids)
        department_ids = csv_int_params(self.request.query_params.get("department_id"))
        if department_ids:
            queryset = queryset.filter(employee_department__id__in=department_ids)
        self.add_queryset(
            key=key,
            queryset=queryset.distinct(),
            values=["employee_id","employee_first_name","employee_middle_name","employee_last_name",
                    "employee_department__name","employee_designation__title"],
            search=self.request.query_params.get("employee_search"),
            search_fields=["employee_id","employee_first_name","employee_middle_name","employee_last_name"],
            limit=limit
        )

    def _resolve_pay_periods(self):
        """Pay periods an exited employee may still be picked for, scoped to the company.

        `pay_period_id`, else `mess_fooding_header_id`'s period. With neither, every
        OPEN pay period - only OPEN periods accept new entries, so someone who left
        during one of them is still a valid pick.
        """
        from service_payroll.models import PayPeriod
        pay_period_id = self.request.query_params.get("pay_period_id")
        mess_fooding_header_id = self.request.query_params.get("mess_fooding_header_id")
        queryset = PayPeriod.objects.filter(company__id=self.company_id)
        try:
            if pay_period_id:
                return list(queryset.filter(id=int(pay_period_id)))
            if mess_fooding_header_id:
                return list(queryset.filter(mess_fooding_header__id=int(mess_fooding_header_id)))
        except (TypeError, ValueError):
            return []
        return list(queryset.filter(status='OPEN'))

    def add_leave(self,key='leave'):
        from service_leave_management.models import CompanyLeavePolicy
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=CompanyLeavePolicy.objects.filter(company__id=self.company_id,is_active=True),
            values=["id","leave_type"],
            search=self.request.query_params.get("leave_search"),
            search_fields=["leave_type"],
            limit=20
        )

    def add_employee_eligible_leave_policies(self,key="leave",limit=20,logged_in_employee=False,requested_employee=None):
        from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils
        if logged_in_employee:
            employee = self.get_employee()
        else:
            employee = requested_employee
        policies = ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(
            employee=employee,include_details=True
        )
        search = self.request.query_params.get("leave_search")
        if search:
            search = search.strip().lower()

            policies = [
                policy for policy in policies
                if any(
                    search in str(policy.get(field, "")).lower()
                    for field in [
                        "leave_type",
                        "terms_and_conditions",
                    ]
                )
            ]
        page_param = f"{key}_page"
        try:
            page = int(self.request.query_params.get(page_param, 1))
        except (TypeError, ValueError):
            page = 1

        page = max(page, 1)

        count = len(policies)

        offset = (page - 1) * limit
        results = policies[offset:offset + limit]

        next_url = None

        if offset + limit < count:
            params = self.request.query_params.copy()
            params[page_param] = page + 1

            next_url = (
                f"{self.request.build_absolute_uri(self.request.path)}"
                f"?{params.urlencode()}"
            )

        self.data[key] = {
            "count": count,
            "next": next_url,
            "results": results,
        }

    def add_pay_period(self,key="payperiods",all=True,employee_id=None):
        from service_payroll.models import PayPeriod, PayrollRun
        from django.db.models import OuterRef, Subquery
        from django.utils import timezone
        self.require_company()
        queryset = PayPeriod.objects.filter(company__id=self.company_id)
        values = ["id","period_name","start_date","end_date"]
        if not all:
            from employee.models import EmployeeBasicInformation
            from service_payroll.utils.utils_salary_advance.utils_advance_recovery_period import (
                company_recovery_cutoff, recovery_period_filter,
            )
            employee = (
                EmployeeBasicInformation.objects
                .filter(employee_id=employee_id, employee_company_id=self.company_id).first()
                if employee_id else None
            )
            if employee is not None:
                # The employee's own payroll decides, not the latest run anywhere in the
                # company — runs are per location. Same rule the serializer enforces.
                period_filter = recovery_period_filter(employee)
            else:
                last_processed_end_date = company_recovery_cutoff(self.company_id)
                if last_processed_end_date:
                    period_filter = Q(start_date__gt=last_processed_end_date)
                else:
                    today = timezone.now().date()
                    period_filter = Q(end_date__gte=today)
            if employee_id:
                # A period whose payroll is already approved (but not yet paid) for this
                # employee is listed too, carrying the run id: salary for it is already
                # computed, so the UI steers the employee to an early payout instead.
                approved_run = PayrollRun.objects.filter(
                    pay_period=OuterRef("pk"),
                    status="APPROVED",
                    payroll_records__employee__employee_id=employee_id,
                    payroll_records__is_paid=False,
                ).values("id")[:1]
                queryset = queryset.annotate(approved_payroll_run_id=Subquery(approved_run))
                period_filter |= Q(approved_payroll_run_id__isnull=False)
                values.append("approved_payroll_run_id")
            queryset = queryset.filter(period_filter)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=values,
            search=self.request.query_params.get("pay_period_search"),
            search_fields=["period_name"],
            limit=20
        )

    def add_loan_type(self,key="loan_types",active_only=False):
        from service_payroll.models import LoanType
        self.require_company()
        queryset = LoanType.objects.filter(company__id=self.company_id)
        if active_only:
            queryset = queryset.filter(is_active=True)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","loan_code","loan_name","max_loan_calculation_type","max_loan_amount","max_loan_percentage",
                    "interest_rate","interest_method","max_repayment_period_months","repayment_type"],
            search=self.request.query_params.get("loan_type_search"),
            search_fields=["loan_code","loan_name"],
            # Higher than the usual 20: the loan forms read max_loan_amount and
            # max_repayment_period_months off the *selected* option to warn before
            # submit. A type missing from this list leaves those undefined, which
            # silently disables the client-side ceiling warnings. A company's loan
            # types are a small, slow-moving set, so returning all of them is
            # cheaper than the class of bug truncation causes.
            limit=200
        )

    def add_payroll_settings(self,key="payroll_setting"):
        from service_payroll.models import PayrollSettings
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=PayrollSettings.objects.filter(company__id=self.company_id),
            values=["id","allow_late_penalty","late_days_amount","late_days_threshold","late_penalty_percentage","use_fixed_30_days"],
            search=self.request.query_params.get("payroll_setting_search"),
            search_fields=["late_days_amount"],
            limit=20
        )

    def add_attendance_payroll_rule(self,key="attendance_payroll_rule"):
        """The company's configured attendance pay rules, for a selector.

        Sibling of ``add_payroll_settings``: the four ``late_*`` columns that endpoint
        surfaces are the same late rule this one lists, projected onto
        ``PayrollSettings`` for the benefit of the existing settings page.
        """
        from service_payroll.models import AttendancePayrollRule
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=AttendancePayrollRule.objects.filter(company__id=self.company_id),
            values=["id","status","mode","pay_percentage","occurrence_threshold",
                    "penalty_days","penalty_percentage","effective_from","effective_to",
                    "is_active","location__name","department__name"],
            search=self.request.query_params.get("attendance_payroll_rule_search"),
            search_fields=["status"],
            # A company has one rule per status per scope, so the whole set is small and
            # the page needs all of it: a narrower rule is only readable next to the
            # broader one it overrides.
            limit=200
        )

    def add_payroll_run(self,key="payroll_run",status=[]):
        from service_payroll.models import PayrollRun
        self.require_company()
        queryset = PayrollRun.objects.filter(company__id=self.company_id,location__in=self.user_locations).distinct().order_by('-pay_period__start_date')
        if status:
            queryset = queryset.filter(status__in=status)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","pay_period__period_name","run_name"],
            search=self.request.query_params.get("payroll_run_search"),
            search_fields=["run_name"],
            limit=20
        )

    def add_overtime_type(self,key="overtime_type"):
        from service_payroll.models import OvertimeType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=OvertimeType.objects.filter(company__id=self.company_id),
            values=["id","overtime_name","overtime_code"],
            search=self.request.query_params.get("overtime_type_search"),
            search_fields=["overtime_name","overtime_code"],
            limit=20
        )

    def add_salary_structure(self,key="salary_structure"):
        from service_payroll.models import SalaryStructure
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=SalaryStructure.objects.filter(
                company__id=self.company_id, is_active=True
            ),
            values=["id","structure_name","base_salary","hourly_rate"],
            search=self.request.query_params.get("salary_structure_search"),
            search_fields=["structure_name"],
            limit=20
        )

    def add_employee_payperiods(self, key="employee_pay_period",employee_id=None):
        from service_payroll.models import PayrollRun, PayPeriod
        from employee.models import EmployeeBasicInformation

        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        pay_period_ids = (
            PayrollRun.objects
            .filter(employees=employee)
            .values_list("pay_period_id", flat=True)
            .distinct()
        )

        queryset = PayPeriod.objects.filter(
            id__in=pay_period_ids
        ).order_by("-start_date")

        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id", "period_name", "start_date", "end_date"],
            search=self.request.query_params.get("employee_pay_period_search"),
            search_fields=["period_name"],
            limit=20,
        )

    def add_workshift(self,key="workshift"):
        from employee.models import EmployeeWorkSchedule
        self.required_employee()
        self.add_queryset(
            key=key,
            queryset=EmployeeWorkSchedule.objects.filter(employee__employee_company__id=self.company_id,employee__employee_id=self.employee_id).distinct(),
            values=["id","workshift__name","workshift__start_time","workshift__end_time"],
            search=self.request.query_params.get("workshift_search"),
            search_fields=["workshift__name","workshift__start_time","workshift__end_time"],
            limit=20
        )

    def add_employee_approved_payroll_runs(self, key="payroll_run"):
        from service_payroll.models import PayrollRun
        from employee.models import EmployeeBasicInformation

        employee_id = self.request.user.username
        employee = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
        if not employee:
            self.add_queryset(key=key, queryset=PayrollRun.objects.none(),
                values=["id", "pay_period__period_name", "run_name"])
            return

        queryset = PayrollRun.objects.filter(
            company_id=employee.employee_company_id,
            status='APPROVED',
            employees__employee_id=employee_id,
            payroll_records__employee__employee_id=employee_id,
            payroll_records__is_paid=False,
        )
        queryset = queryset.distinct().order_by('-pay_period__start_date')
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=[
                "id",
                "pay_period__period_name",
                "run_name"
            ],
            search=self.request.query_params.get("payroll_run_search"),
            search_fields=["run_name"],
            limit=20
        )

    def add_employee_in_payroll_run(self, key="employee", is_paid=False):
        from service_payroll.models import PayrollRun, PayrollRecord
        self.require_company()
        payroll_run_id = self.request.query_params.get("payroll_run_id")
        if not payroll_run_id:
            raise ValidationError("Payroll Run ID is required.")
        payroll_run = PayrollRun.objects.filter(id=payroll_run_id).first()
        if not payroll_run:
            raise ValidationError("Payroll Run not found.")
        payroll_records = PayrollRecord.objects.filter(payroll_run=payroll_run).select_related("employee")
        queryset = payroll_records.values(
            "employee__employee_id",
            "employee__employee_first_name",
            "employee__employee_middle_name",
            "employee__employee_last_name"
        ).distinct()

        if is_paid:
            queryset = queryset.filter(is_paid=True)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=[
                "employee__employee_id",
                "employee__employee_first_name",
                "employee__employee_middle_name",
                "employee__employee_last_name",
            ],
            search=self.request.query_params.get("employee_search"),
            search_fields=[
                "employee__employee_id",
                "employee__employee_first_name",
                "employee__employee_middle_name",
                "employee__employee_last_name",
            ],
            limit=20
        )

    def add_company_group(self,key="company_group"):
        from business_company.models import CompanyGroup
        self.add_queryset(
            key=key,
            queryset=CompanyGroup.objects.all().order_by('-created_at'),
            values=["id","name"],
            search=self.request.query_params.get("company_group_search"),
            search_fields=["name"],
            limit=20
        )

    def add_industry(self,key="industry"):
        from business_company.models import Industry
        self.add_queryset(
            key=key,
            queryset=Industry.objects.all().order_by('-created_at'),
            values=["id","name"],
            search=self.request.query_params.get("industry_search"),
            search_fields=["name"],
            limit=20
        )

    def add_company(self,key="company"):
        from business_company.models import Company
        self.add_queryset(
            key=key,
            queryset=Company.objects.filter(pk__in=self.company_ids).order_by('-created_at'),
            values=["id","name","short_name"],
            search=self.request.query_params.get("company_search"),
            search_fields=["name","short_name"],
            limit=20
        )

    def add_company_resignation_policy_settings(self,key="resignation_policy"):
        from employee.models import CompanyResignationPolicySettings
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=CompanyResignationPolicySettings.objects.filter(company__id=self.company_id).order_by('-created_at'),
            values=["id","notice_period_name","notice_period_days"],
            search=self.request.query_params.get("resignation_policy_search"),
            search_fields=["notice_period_name","notice_period_days"],
            limit=20
        )

    def add_company_termination_policy_settings(self,key="termination_policy"):
        from employee.models import CompanyTerminationPolicySettings
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=CompanyTerminationPolicySettings.objects.filter(company__id=self.company_id).order_by('-created_at'),
            values=["id","notice_period_name","notice_period_days"],
            search=self.request.query_params.get("termination_policy_search"),
            search_fields=["notice_period_name","notice_period_days"],
            limit=20
        )

    def add_allowance_type(self,key="allowance_type"):
        from service_payroll.models import AllowanceType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=AllowanceType.objects.filter(company__id=self.company_id).order_by('-created_at'),
            values=["id","allowance_name","allowance_code"],
            search=self.request.query_params.get("allowance_type_search"),
            search_fields=["allowance_name","allowance_code"],
            limit=20
        )

    def add_deduction_type(self,key="deduction_type"):
        from service_payroll.models import DeductionType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=DeductionType.objects.filter(company__id=self.company_id).order_by('-created_at'),
            values=["id","deduction_name","deduction_code"],
            search=self.request.query_params.get("deduction_type_search"),
            search_fields=["deduction_name","deduction_code"],
            limit=20
        )

    def add_bonus_type(self,key="bonus_type"):
        from service_payroll.models import BonusType
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=BonusType.objects.filter(company__id=self.company_id,is_active=True).order_by('-created_at'),
            values=["id","bonus_name","bonus_code","calculation_type","default_amount","percentage"],
            search=self.request.query_params.get("bonus_type_search"),
            search_fields=["bonus_name","bonus_code"],
            limit=20
        )

    def add_mess_fooding(self,key="mess_fooding"):
        from mess_fooding.models import MessFooding
        self.require_company()
        self.add_queryset(
            key=key,
            queryset=MessFooding.objects.filter(company__id=self.company_id,location__in=self.user_locations).order_by('-created_at'),
            values=["id","company__name","location__name"],
            search=self.request.query_params.get("mess_fooding_search"),
            search_fields=["company__name","location__name"],
            limit=20
        )

    def add_mess_fooding_header(self,key="mess_fooding_header"):
        from mess_fooding.models import MessFoodingHeader
        self.require_company()
        mess_fooding_header_id = self.request.query_params.get("mess_fooding_header_id")
        pay_period_id = self.request.query_params.get("pay_period_id")
        queryset = MessFoodingHeader.objects.filter(mess_fooding__company__id=self.company_id,mess_fooding__location__in=self.user_locations).order_by('-created_at')
        if pay_period_id:
            queryset = queryset.filter(pay_period__id=pay_period_id)
        if mess_fooding_header_id:
            queryset = queryset.filter(id=mess_fooding_header_id)
        self.add_queryset(
            key=key,
            queryset=queryset,
            values=["id","mess_fooding__company__name","mess_fooding__location__name","status","pay_period__period_name"],
            search=self.request.query_params.get("mess_fooding_header_search"),
            search_fields=["mess_fooding__company__name","mess_fooding__location__name"],
            limit=20
        )

    def add_salary_grade(self,key="salary_grade"):
        from service_payroll.models import SalaryGrade
        self.require_company()
        self.add_queryset(
            key="salary_grade",
            queryset=SalaryGrade.objects.filter(company__id=self.company_id, is_active=True),
            values=["id", "grade_name", "grade_code", "min_salary", "max_salary"],
            search=self.request.query_params.get("salary_grade_search"),
            search_fields=["grade_name", "grade_code"],
            limit=20
        )