from django.contrib.auth import get_user_model
from employee.models import (EmployeeBasicInformation,EmployeeEducationalInformation,EmployeeWorkExperience,EmployeeNationalityInformation,
    EmployeePersonalInformation,EmployeeContactInformation,EmployeeMedicalHistory,
    EmployeePoliceCaseInformation,EmployeeBankInformation,EmployeeWorkSchedule,
    EmployeeStatusChangeAudit,EmployeeEmergencyContactInformation)
from business_company.models import Company
from rest_framework import status
from employee.models import EmployeeBasicInformation
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from business_company.models import CompanyLocation,CompanyDepartment,Company,EmployeeIDCreationSettings,Designation
from system_manager.utils.audit_log import AuditLogMixin
from employee.serializer import (
    EmployeeBasicInformationListSerializer,
    EmployeeBasicInformationDetailSerializer,
    EmployeeBasicInformationCreateSerializer,
    EmployeeBasicInformationUpdateSerializer,
    EmployeePersonalInformationDetailSerializer,
    EmployeePersonalInformationCreateSerializer,
    EmployeePersonalInformationUpdateSerializer,
    EmployeeContactInformationDetailSerializer,
    EmployeeContactInformationCreateSerializer,
    EmployeeContactInformationUpdateSerializer,
    EmployeeEmergencyContactInformationListSerializer,
    EmployeeEmergencyContactInformationDetailSerializer,
    EmployeeEmergencyContactInformationCreateSerializer,
    EmployeeEmergencyContactInformationUpdateSerializer,
    EmployeeEducationalInformationDetailSerializer,
    EmployeeEducationalInformationCreateSerializer,
    EmployeeEducationalInformationUpdateSerializer,
    EmployeeWorkExperienceDetailSerializer,
    EmployeeWorkExperienceCreateSerializer,
    EmployeeWorkExperienceUpdateSerializer,
    EmployeeNationalityInformationDetailSerializer,
    EmployeeNationalityInformationCreateSerializer,
    EmployeeNationalityInformationUpdateSerializer,
    EmployeeMedicalHistoryDetailSerializer,
    EmployeeMedicalHistoryCreateSerializer,
    EmployeeMedicalHistoryUpdateSerializer,
    EmployeePoliceCaseInformationDetailSerializer,
    EmployeePoliceCaseInformationCreateSerializer,
    EmployeePoliceCaseInformationUpdateSerializer,
    EmployeeBankInformationDetailSerializer,
    EmployeeBankInformationCreateSerializer,
    EmployeeBankInformationUpdateSerializer,
    EmployeeWorkScheduleListSerializer,
    EmployeeWorkScheduleDetailSerializer,
    EmployeeWorkScheduleCreateSerializer,
    EmployeeWorkScheduleUpdateSerializer,
    EmployeeSalaryStructureDetailSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeSalaryStructureUpdateSerializer,
    EmployeeStatusChangeAuditListSerializer,
)
from service_payroll.models import EmployeeSalaryStructure
from employee.utils.employee_report_export import EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES, EmployeeReportExport
from employee.utils.employee_report_renderer import EmployeeReportPDFRenderer, EmployeeReportExcelRenderer
from employee.serializer.employee_basic_information_serializer import (
    EXIT_STATUS_DATE_FIELDS,
)
from employee.serializer.employee_educational_information_serializer import CERTIFICATE_FIELDS
from employee.serializer.employee_work_experience_serializer import (
    FILE_FIELDS as WORK_EXPERIENCE_FILE_FIELDS,
)
from employee.serializer.employee_nationality_information_serializer import (
    FILE_FIELDS as NATIONALITY_FILE_FIELDS,
)
from django.contrib.auth import get_user_model
from service_leave_management.models import CompanyLeavePolicy,EmployeeLeaveBalance
from django.utils import timezone
from django.db import transaction
import os
from authentication.models import HRMUser
from django.db.models import Q
from system_manager.utils.fuzzy_search import FuzzySearch
from system_manager.utils.pagination import Pagination

class EmployeeUtils(AuditLogMixin):

    # ── Employee list search configuration ───────────────────────────────────
    # `search_full_name` is the trigger-maintained column holding the whole
    # name as one string (employee migration 0039), not a runtime annotation:
    # it carries a GIN trigram index, so icontains runs off the index instead
    # of scanning. Matching the whole name rather than the separate first /
    # middle / last columns is also what lets "sohanur rahman" match a person
    # whose name is split across two of them.
    #
    # employee_id is deliberately NOT trigram-scored, unlike requisition_no in
    # the ERP. Requisition numbers start with a varying project code (JLB-…,
    # ST2-…) so similarity discriminates between them; every employee ID shares
    # the same company prefix, which makes the score meaningless — TCL8017
    # scores 0.750 against both its own typo TCL8018 and the unrelated TCL8013.
    # Scoring it turned a pasted ID into a 500-row result set.
    SEARCH_FUZZY_FIELDS = (
        'search_full_name',
    )
    # soundex codes of each name word, GIN-indexed. This is what finds "Tutan"
    # when the operator types "toton" — see the migration for why trigram
    # similarity cannot.
    SEARCH_PHONETIC_FIELD = 'search_phonetic'
    # Trigram threshold, used only by the zero-result fallback. Calibrated on
    # real rows: genuine misspellings bottom out around 0.43 ("Kabeer"→Kabir,
    # "rehman"→Rahman) while unrelated names top out around 0.40.
    SEARCH_FUZZY_THRESHOLD = 0.4
    # Literal-only fields: a near-miss on an ID, status, phone number or email
    # is noise, not a helpful guess — but they stay searchable so the operator
    # can combine them with a name ("toton dhaka", "rahim active").
    #
    # The contact table is left as a plain join: it is one-to-one and most
    # employees have no row, so the outer join short-circuits and the whole
    # group costs ~5ms per search at 50k employees.
    SEARCH_LITERAL_FIELDS = (
        'employee_id',
        'employee_status',
        'employeecontactinformation__employee_personal_contact_no',
        'employeecontactinformation__employee_office_contact_no',
        'employeecontactinformation__employee_personal_email',
        'employeecontactinformation__employee_office_email',
    )

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def employee_basic_info_utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        department = self.request.query_params.get("department","false")
        designation = self.request.query_params.get("designation","false")
        location = self.request.query_params.get("location","false")
        export_type = self.request.query_params.get("export_type","false")
        employee_pay_period = self.request.query_params.get("employee_pay_period","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
        if department == "true":
            builder.add_department_multiple_location()
        if designation == "true":
            builder.add_designation()
        if location == "true":
            builder.add_location()
        if export_type == "true":
            builder.add_choices("export_report_types", EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES)
        if employee_pay_period == "true":
            employee_id = self.request.query_params.get("employee_id")
            if not employee_id:
                raise ValidationError("Employee ID is required")
            builder.add_employee_payperiods(key="employee_pay_period",employee_id=employee_id)
        return builder.build()

    def export_report(self):
        report_type = self.request.query_params.get('report_type')
        if not report_type:
            raise ValidationError("report_type is required")
        if report_type not in dict(EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES):
            raise ValidationError(f"Invalid report_type. Must be one of: {', '.join(dict(EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES))}")

        export_format = self.request.query_params.get('export_format', 'pdf').lower()
        if export_format not in ('pdf', 'excel'):
            raise ValidationError("export_format must be 'pdf' or 'excel'")

        report_export = EmployeeReportExport(self.request)
        report_data = report_export.build_report_data(report_type, export_format)
        if isinstance(report_data, dict) and 'error' in report_data:
            raise ValidationError(report_data['error'])

        if export_format == 'excel':
            response = EmployeeReportExcelRenderer(self.request).build_excel_response(report_data)
        else:
            response = EmployeeReportPDFRenderer(self.request).build_pdf_response(report_data)

        self.log_action(
            request=self.request,
            action='EXPORT',
            model_name='EmployeeBasicInformation',
            record_id=report_type,
            changes={
                'format': export_format,
                'report_type': report_type,
                'filters': dict(self.request.query_params),
            }
        )
        return response

    def _get_list_param(self, name):
        raw_values = self.request.query_params.getlist(name) or self.request.query_params.getlist(f'{name}[]')
        if not raw_values:
            single_val = self.request.query_params.get(name) or self.request.query_params.get(f'{name}[]')
            if single_val:
                raw_values = [single_val]

        values = []
        for val in raw_values:
            if val:
                for part in str(val).split(','):
                    part_stripped = part.strip()
                    if part_stripped:
                        values.append(part_stripped)
        return values

    @staticmethod
    def _ranked(queryset):
        """Best match first, with employee_id as a stable tiebreaker."""
        return queryset.order_by('-_relevance', 'employee_id')

    @staticmethod
    def _search_related_fields():
        """
        Department / designation / location, matched through a subquery on the
        lookup table instead of an ILIKE against the joined row.

        These three were the most expensive part of the search: as join
        predicates they cost ~170ms of a ~350ms query at 50k employees,
        because every candidate row paid three string comparisons. As
        uncorrelated subqueries the lookup tables are scanned once — they hold
        tens of rows — and each employee row costs an integer probe.
        """
        return {
            'employee_working_location_id': (CompanyLocation.objects.all(), ('name',)),
            'employee_department_id': (CompanyDepartment.objects.all(), ('name',)),
            'employee_designation_id': (Designation.objects.all(), ('title',)),
        }

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            statuses = self._get_list_param('status')
            location_ids = self._get_list_param('location_id')
            department_ids = self._get_list_param('department_id')
            designation_ids = self._get_list_param('designation_id')
            search = self.request.query_params.get('search')

            queryset = EmployeeBasicInformation.objects.filter(
                employee_company__id=company_id,
                employee_working_location__in=self.locations
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location',
                'employeecontactinformation',
            ).order_by('employee_id')
            if statuses:
                queryset = queryset.filter(employee_status__in=statuses)
            if location_ids:
                queryset = queryset.filter(employee_working_location__id__in=location_ids)
            if department_ids:
                queryset = queryset.filter(employee_department__id__in=department_ids)
            if designation_ids:
                queryset = queryset.filter(employee_designation__id__in=designation_ids)
            fuzzy = None
            scoped_queryset = queryset
            if search:
                # Fuzzy search runs on top of the already-scoped queryset, so
                # the company/location visibility rules and the dropdown
                # filters above always still apply to what comes back.
                fuzzy = FuzzySearch(
                    fields=list(self.SEARCH_FUZZY_FIELDS),
                    extra_fields=list(self.SEARCH_LITERAL_FIELDS),
                    phonetic_field=self.SEARCH_PHONETIC_FIELD,
                    related_fields=self._search_related_fields(),
                    threshold=self.SEARCH_FUZZY_THRESHOLD,
                    exact_field='employee_id',
                    # Every searched relation is a forward FK or a reverse
                    # one-to-one, so no join can duplicate an employee row.
                    distinct=False,
                )
                queryset = fuzzy.apply(scoped_queryset, search)
                if fuzzy.relevance_applied:
                    # A query of only punctuation or whitespace has no tokens
                    # to match, so it leaves the list untouched and unranked.
                    queryset = self._ranked(queryset)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)

            if search and not page and fuzzy.has_fallback:
                # Nothing matched on the indexed pass. Only now is it worth the
                # sequential scan that trigram matching in a WHERE clause costs,
                # to catch the misspellings soundex can't — a wrong first letter
                # above all. The paginator's own count told us the set was
                # empty, so the fast path spends no extra query on this check.
                queryset = self._ranked(fuzzy.apply_fallback(scoped_queryset, search))
                page = paginator.paginate_queryset(queryset, self.request)

            serializer = EmployeeBasicInformationListSerializer(page, many=True,context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)
            
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeBasicInformation',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            employee = get_object_or_404(
                EmployeeBasicInformation.objects.select_related(
                    'employee_company',
                    'employee_department',
                    'employee_designation',
                    'employee_appointment_location',
                    'employee_working_location',
                    'employee_salary_location',
                ),
                employee_id=pk
            )
            PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location.pk)
            serializer = EmployeeBasicInformationDetailSerializer(employee,context={'request': self.request})
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeBasicInformation',
                record_id=pk
            )
            return serializer.data
        except Exception:
            raise

    def auto_generate_id(self):
        try:
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')

            if not company_id:
                raise ValidationError("Company ID is required")
            if not location_id:
                raise ValidationError("Location ID is required")
            PrivateUserData.can_action(self.request,company_id,location_id)
            company = get_object_or_404(Company,pk=company_id)
            settings = get_object_or_404(EmployeeIDCreationSettings, company=company)

            location = get_object_or_404(CompanyLocation, pk=location_id)
            department = None
            if department_id:
                department = get_object_or_404(CompanyDepartment, pk=department_id)

            new_employee_id = settings.generate_employee_id(location=location,department=department)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeIDCreationSettings',
                record_id=str(settings.id),
                changes={
                    'location_id': location.pk,
                    'department_id': department.pk if department else None,
                    'generated_employee_id': new_employee_id
                }
            )
            return {'employee_id': new_employee_id}
        except Exception:
            raise

    @staticmethod
    def _provision_new_employee(employee):
        """
        Side effects a brand-new employee always needs: a login user with the
        company's default password convention, and a leave balance row for
        every active company leave policy (excluding ones that already fold
        earned leave in). Shared by the single-employee create and the bulk
        upload so both stay in sync.
        """
        User = get_user_model()
        if not User.objects.filter(username=employee.employee_id).exists():
            user = User(
                username=employee.employee_id,
                employee_profile=employee,
                is_active=True,
                is_verified=True
            )
            pre_fix = employee.employee_company.employee_id_prefix
            user.set_password(f"{pre_fix}@{employee.employee_id}")
            user.save()

        # Day-one self-service access (workspace, leave, loans, payslips...).
        # Imported here: manage_permissions reaches back into employee models.
        from manage_permissions.utils.util_default_permissions import ensure_default_role
        ensure_default_role(User.objects.filter(username=employee.employee_id).first())

        company_leave_policies = CompanyLeavePolicy.objects.filter(
            company=employee.employee_company, is_active=True
        ).exclude(include_earned_leave=True)
        for policy in company_leave_policies:
            EmployeeLeaveBalance.objects.create(
                employee=employee,
                year=timezone.now().year,
                leave_policy=policy,
                total_used_days=0,
                leave_balance=policy.leave_days_per_year
            )

    def _run_creation_step(self, section, func, *args):
        """
        Run one sub-create of ``create_employee``, tagging any failure with the
        section it came from so the caller gets a message that says *what*
        failed, not just a bare DRF error blob.
        """
        try:
            return func(*args)
        except ValidationError as e:
            raise ValidationError({"section": section, "errors": e.detail})

    def _cleanup_orphaned_files(self, tracked_instances):
        """
        Delete files written to disk by steps that succeeded before a later
        step failed. DB changes already roll back via ``transaction.atomic``,
        but ``FileField.save()`` writes to storage outside that transaction,
        so those files would otherwise be left orphaned on disk.
        """
        for instance, file_fields in tracked_instances:
            self._remove_stored_files(instance, *file_fields)

    def _ensure_employee_reference(self, employee):
        """
        Work schedule and salary structure name their FK field ``employee``
        instead of ``employee_id`` (unlike every other block), so the shared
        request payload doesn't satisfy them automatically. Fill it in from
        the employee ``create_employee_basic_information`` just created,
        without touching the serializers themselves.
        """
        data = self.request.data
        if data.get('employee'):
            return
        if hasattr(data, '_mutable'):
            data._mutable = True
        data['employee'] = employee.employee_id
        if hasattr(data, '_mutable'):
            data._mutable = False

    def create_employee(self):
        tracked_file_instances = []
        company_id = self.request.data.get('employee_company')
        location_id = self.request.data.get('employee_working_location')
        PrivateUserData.can_action(self.request,company_id,location_id)
        try:
            with transaction.atomic():
                
                basic_info = self._run_creation_step(
                    "basic_information", self.create_employee_basic_information
                )
                employee = EmployeeBasicInformation.objects.get(
                    employee_id=basic_info["employee_id"]
                )
                tracked_file_instances.append((employee, ('employee_photo',)))

                self._run_creation_step(
                    "personal_information", self.create_employee_personal_information
                )
                self._run_creation_step(
                    "contact_information", self.create_employee_contact_information
                )
                self._run_creation_step(
                    "emergency_contact_information",
                    self.create_employee_emergency_contact_information,
                )

                self._run_creation_step(
                    "educational_information", self.create_employee_educational_information
                )
                educational_info = EmployeeEducationalInformation.objects.filter(
                    employee_id=employee
                ).first()
                tracked_file_instances.append((educational_info, CERTIFICATE_FIELDS))

                self._run_creation_step(
                    "work_experience", self.create_employee_work_experience
                )
                work_experience = EmployeeWorkExperience.objects.filter(
                    employee_id=employee
                ).first()
                tracked_file_instances.append((work_experience, WORK_EXPERIENCE_FILE_FIELDS))

                self._run_creation_step(
                    "nationality_information", self.create_employee_nationality_information
                )
                nationality_info = EmployeeNationalityInformation.objects.filter(
                    employee_id=employee
                ).first()
                tracked_file_instances.append((nationality_info, NATIONALITY_FILE_FIELDS))

                self._run_creation_step(
                    "medical_history", self.create_employee_medical_history
                )
                self._run_creation_step(
                    "police_case_information", self.create_employee_police_case_information
                )
                self._run_creation_step(
                    "bank_information", self.create_employee_bank_information
                )
                self._ensure_employee_reference(employee)
                self._run_creation_step(
                    "work_schedule", self.create_employee_work_schedule
                )
                self._run_creation_step(
                    "salary_structure", self.create_employee_salary_structure
                )

                return {
                    "success": True,
                    "message": "Employee created successfully",
                    "employee_id": basic_info["employee_id"],
                }

        except ValidationError as e:
            self._cleanup_orphaned_files(tracked_file_instances)
            detail = e.detail
            if isinstance(detail, dict) and "section" in detail and "errors" in detail:
                raise ValidationError({
                    "message": f"Employee creation failed at step '{detail['section']}'. All changes have been rolled back.",
                    "section": detail["section"],
                    "errors": detail["errors"],
                })
            raise ValidationError({
                "message": "Employee creation failed. All changes have been rolled back.",
                "errors": detail,
            })

        except Exception as e:
            self._cleanup_orphaned_files(tracked_file_instances)
            raise ValidationError({
                "message": "Employee creation failed. All changes have been rolled back.",
                "error": str(e),
            })

    @transaction.atomic
    def create_employee_basic_information(self):
        try:
            company_id = self.request.data.get('employee_company')
            location_id = self.request.data.get('employee_working_location')
            PrivateUserData.can_action(self.request,company_id,location_id)
            serializer = EmployeeBasicInformationCreateSerializer(data=self.request.data,context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            employee = serializer.save()
            self._provision_new_employee(employee)

            data = EmployeeBasicInformationDetailSerializer(
                employee,context={'request': self.request}
            ).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeBasicInformation',
                record_id=employee.employee_id,
                changes=data
            )
            return data
        except Exception:
            raise

    @staticmethod
    def _status_date(employee, employee_status):
        """
        The date an employee carries for a given status.

        Only the exit statuses (Resigned / Terminated / Retired) have one; every
        other status returns None.
        """
        date_field = EXIT_STATUS_DATE_FIELDS.get(employee_status)
        return getattr(employee, date_field, None) if date_field else None

    def _record_status_change(self, employee, old_status, old_status_date):
        """
        Write a status transition to the audit trail.

        Called after the employee has been saved, so ``employee`` already holds
        the new status and — for an exit status — the date that came with it.
        Nothing is written when the status did not move.
        """
        new_status = employee.employee_status
        if new_status == old_status:
            return None

        user = getattr(self.request, 'user', None)
        if user is not None and not getattr(user, 'is_authenticated', False):
            user = None
        changed_by_employee = getattr(user, 'employee_profile', None) if user else None

        if changed_by_employee:
            changed_by_name = changed_by_employee.employee_full_name()
        elif user:
            changed_by_name = user.username
        else:
            changed_by_name = 'System'

        return EmployeeStatusChangeAudit.objects.create(
            employee=employee,
            old_status=old_status,
            new_status=new_status,
            old_status_date=old_status_date,
            new_status_date=self._status_date(employee, new_status),
            changed_by=user,
            changed_by_employee=changed_by_employee,
            changed_by_name=changed_by_name,
        )

    def employee_status_change_history(self, employee_id=None):
        """
        Paginated status change history.

        Scoped to one employee when ``employee_id`` is given, otherwise across
        the company named by the ``company_id`` query parameter.
        """
        try:
            queryset = EmployeeStatusChangeAudit.objects.select_related(
                'employee',
                'changed_by',
                'changed_by_employee',
            )

            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            else:
                company_id = self.request.query_params.get('company_id')
                if not company_id:
                    raise ValidationError("Company ID is required")
                PrivateUserData.can_action(self.request,company_id)
                queryset = queryset.filter(employee__employee_company__id=company_id)

            old_status = self.request.query_params.get('old_status')
            new_status = self.request.query_params.get('new_status')
            changed_by = self.request.query_params.get('changed_by')
            date_from = self.request.query_params.get('date_from')
            date_to = self.request.query_params.get('date_to')
            search = self.request.query_params.get('search')

            if old_status:
                queryset = queryset.filter(old_status=old_status)
            if new_status:
                queryset = queryset.filter(new_status=new_status)
            if changed_by:
                queryset = queryset.filter(changed_by_employee__employee_id=changed_by)
            if date_from:
                queryset = queryset.filter(changed_at__date__gte=date_from)
            if date_to:
                queryset = queryset.filter(changed_at__date__lte=date_to)
            if search:
                queryset = queryset.filter(
                    Q(employee__employee_id__icontains=search)|
                    Q(employee__employee_first_name__icontains=search)|
                    Q(employee__employee_middle_name__icontains=search)|
                    Q(employee__employee_last_name__icontains=search)|
                    Q(old_status__icontains=search)|
                    Q(new_status__icontains=search)|
                    Q(changed_by_name__icontains=search)
                )

            queryset = queryset.order_by('-changed_at')

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeStatusChangeAuditListSerializer(
                page, many=True, context={'request': self.request}
            )
            data = paginator.get_paginated_response(serializer.data)

            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeStatusChangeAudit',
                record_id=employee_id or 'all'
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update_employee_basic_information(self,pk):
        try:
            employee = get_object_or_404(EmployeeBasicInformation.objects.select_related(
                    'employee_company',
                    'employee_working_location',
                ), employee_id=pk)
            PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location.pk)
            old_data = EmployeeBasicInformationDetailSerializer(employee,context={'request': self.request}).data

            # Read the status side of the record before the update overwrites it;
            # the exit date has to be captured here too, because moving out of an
            # exit status clears it.
            old_status = employee.employee_status
            old_status_date = self._status_date(employee, old_status)

            serializer = EmployeeBasicInformationUpdateSerializer(
                employee,
                data=self.request.data,
                partial=self.request.method == 'PATCH',
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            employee = serializer.save()

            self._record_status_change(employee, old_status, old_status_date)

            new_data = EmployeeBasicInformationDetailSerializer(
                employee,context={'request': self.request}
            ).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeBasicInformation',
                record_id=pk,
                changes=changes
            )
            return new_data
        except Exception:
            raise

    @staticmethod
    def _remove_stored_files(instance, *field_names):
        """Delete the files behind the given file fields, ignoring missing ones."""
        if not instance:
            return
        for field_name in field_names:
            file_field = getattr(instance, field_name, None)
            if not file_field:
                continue
            try:
                path = file_field.path
            except (ValueError, NotImplementedError):
                continue
            if os.path.isfile(path):
                try:
                    os.remove(path)
                except OSError:
                    pass

    @staticmethod
    def _snapshot_file_paths(instance, field_names):
        """Record where each file currently lives, before an update replaces it."""
        paths = {}
        if not instance:
            return paths
        for field_name in field_names:
            file_field = getattr(instance, field_name, None)
            if not file_field:
                continue
            try:
                paths[field_name] = file_field.path
            except (ValueError, NotImplementedError):
                continue
        return paths

    @staticmethod
    def _remove_replaced_files(instance, previous_paths):
        """Delete the files an update left orphaned (replaced or cleared)."""
        for field_name, previous_path in previous_paths.items():
            file_field = getattr(instance, field_name, None)
            current_path = None
            if file_field:
                try:
                    current_path = file_field.path
                except (ValueError, NotImplementedError):
                    current_path = None

            if current_path == previous_path:
                continue
            if os.path.isfile(previous_path):
                try:
                    os.remove(previous_path)
                except OSError:
                    pass

    @transaction.atomic
    def delete_employee_basic_information(self,pk):
        try:
            employee = get_object_or_404(EmployeeBasicInformation.objects.select_related(
                    'employee_company',
                    'employee_working_location',
                ), employee_id=pk)
            PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location.pk)
            employee_data = EmployeeBasicInformationDetailSerializer(employee,context={'request': self.request}).data

            self._remove_stored_files(employee, 'employee_photo')

            educational_info = EmployeeEducationalInformation.objects.filter(employee_id=employee).first()
            self._remove_stored_files(educational_info, *CERTIFICATE_FIELDS)

            work_experience = EmployeeWorkExperience.objects.filter(employee_id=employee).first()
            self._remove_stored_files(work_experience, *WORK_EXPERIENCE_FILE_FIELDS)

            nationality_info = EmployeeNationalityInformation.objects.filter(employee_id = employee).first()
            self._remove_stored_files(nationality_info, *NATIONALITY_FILE_FIELDS)

            try:
                hrm_user = HRMUser.objects.get(employee_profile=employee)
                hrm_user.delete()
            except:
                pass
            employee.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeBasicInformation',
                record_id=pk,
                changes=employee_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    # ----------------------------------------------------------------------------------------------------------------
    
    def employee_personal_information_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        if static == "true":
            builder.add_choices("gender_choice_list",EmployeePersonalInformation.GENDER_CHOICE_LIST)
            builder.add_choices("marital_choice",EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST)
            builder.add_choices("religion_choice",EmployeePersonalInformation.RELIGION_LIST)
            builder.add_choices("blood_group_choice",EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST)
        return builder.build()

    def employee_personal_information_details(self,pk):
        """Personal information of a single employee, looked up by employee id."""
        try:
            personal_information = get_object_or_404(
                EmployeePersonalInformation.objects.select_related(
                    'employee_id',
                    'employee_id__employee_company',
                    'employee_id__employee_working_location',
                ),
                employee_id=pk
            )
            PrivateUserData.can_action(self.request,personal_information.employee_id.employee_company.pk,personal_information.employee_id.employee_working_location.pk)
            serializer = EmployeePersonalInformationDetailSerializer(
                personal_information,context={'request': self.request}
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeePersonalInformation',
                record_id=pk
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def create_employee_personal_information(self):
        try:
            serializer = EmployeePersonalInformationCreateSerializer(
                data=self.request.data,context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            personal_information = serializer.save()

            data = EmployeePersonalInformationDetailSerializer(
                personal_information,context={'request': self.request}
            ).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeePersonalInformation',
                record_id=personal_information.employee_id_id,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update_employee_personal_information(self,pk):
        try:
            personal_information = get_object_or_404(EmployeePersonalInformation.objects.select_related(
                                'employee_id',
                                'employee_id__employee_company',
                                'employee_id__employee_working_location',
                            ), employee_id=pk)
            PrivateUserData.can_action(self.request,personal_information.employee_id.employee_company.pk,personal_information.employee_id.employee_working_location.pk)
            old_data = EmployeePersonalInformationDetailSerializer(
                personal_information,context={'request': self.request}
            ).data

            serializer = EmployeePersonalInformationUpdateSerializer(
                personal_information,
                data=self.request.data,
                partial=self.request.method == 'PATCH',
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            personal_information = serializer.save()

            new_data = EmployeePersonalInformationDetailSerializer(
                personal_information,context={'request': self.request}
            ).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeePersonalInformation',
                record_id=pk,
                changes=changes
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete_employee_personal_information(self,pk):
        try:
            personal_information = get_object_or_404(EmployeePersonalInformation.objects.select_related(
                                'employee_id',
                                'employee_id__employee_company',
                                'employee_id__employee_working_location',
                            ), employee_id=pk)
            PrivateUserData.can_action(self.request,personal_information.employee_id.employee_company.pk,personal_information.employee_id.employee_working_location.pk)
            personal_information_data = EmployeePersonalInformationDetailSerializer(
                personal_information,context={'request': self.request}
            ).data

            personal_information.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeePersonalInformation',
                record_id=pk,
                changes=personal_information_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    # -------------------------------------------------------------------------------------------------------
    # The blocks below all hang off a single employee. They share one shape:
    # details / create / update / delete, each keyed by the employee id, each
    # returning the block's Detail representation.
    # -------------------------------------------------------------------------------------------------------

    def _block_details(self, model, serializer_class, pk, related=()):
        """Read one employee's block."""
        try:
            queryset = model.objects.select_related(
                'employee_id',
                'employee_id__employee_department',
                'employee_id__employee_designation',
                *related
            )
            instance = get_object_or_404(queryset, employee_id=pk)
            serializer = serializer_class(instance,context={'request': self.request})
            self.log_action(
                request=self.request,
                action='READ',
                model_name=model.__name__,
                record_id=pk
            )
            return serializer.data
        except Exception:
            raise

    def _block_create(self, model, create_serializer_class, detail_serializer_class):
        """Create one employee's block and return its detail representation."""
        try:
            serializer = create_serializer_class(
                data=self.request.data,context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            data = detail_serializer_class(instance,context={'request': self.request}).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name=model.__name__,
                record_id=instance.employee_id_id,
                changes=data
            )
            return data
        except Exception:
            raise

    def _block_update(self, model, update_serializer_class, detail_serializer_class, pk,
                      file_fields=()):
        """
        Update one employee's block. Files the update replaces or clears are
        removed from storage once the new value is safely saved.
        """
        try:
            instance = get_object_or_404(model, employee_id=pk)
            old_data = detail_serializer_class(instance,context={'request': self.request}).data
            previous_file_paths = self._snapshot_file_paths(instance, file_fields)

            serializer = update_serializer_class(
                instance,
                data=self.request.data,
                partial=self.request.method == 'PATCH',
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            if previous_file_paths:
                transaction.on_commit(
                    lambda: self._remove_replaced_files(instance, previous_file_paths)
                )

            new_data = detail_serializer_class(instance,context={'request': self.request}).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name=model.__name__,
                record_id=pk,
                changes=changes
            )
            return new_data
        except Exception:
            raise

    def _block_delete(self, model, detail_serializer_class, pk, file_fields=()):
        """Delete one employee's block along with any documents it owns."""
        try:
            instance = get_object_or_404(model, employee_id=pk)
            instance_data = detail_serializer_class(instance,context={'request': self.request}).data

            if file_fields:
                self._remove_stored_files(instance, *file_fields)
            instance.delete()

            self.log_action(
                request=self.request,
                action='DELETE',
                model_name=model.__name__,
                record_id=pk,
                changes=instance_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    # ----------------------------- Contact Information -----------------------------

    def employee_contact_information_details(self,pk):
        return self._block_details(
            EmployeeContactInformation, EmployeeContactInformationDetailSerializer, pk
        )

    @transaction.atomic
    def create_employee_contact_information(self):
        return self._block_create(
            EmployeeContactInformation,
            EmployeeContactInformationCreateSerializer,
            EmployeeContactInformationDetailSerializer,
        )

    @transaction.atomic
    def update_employee_contact_information(self,pk):
        return self._block_update(
            EmployeeContactInformation,
            EmployeeContactInformationUpdateSerializer,
            EmployeeContactInformationDetailSerializer,
            pk,
        )

    @transaction.atomic
    def delete_employee_contact_information(self,pk):
        return self._block_delete(
            EmployeeContactInformation, EmployeeContactInformationDetailSerializer, pk
        )

    # ----------------------- Emergency Contact Information ---------------------------
    # An employee may have several emergency contacts, so unlike the blocks
    # above this one is not keyed one-to-one by employee id: ``list`` is keyed
    # by the employee id while detail/update/delete are keyed by the
    # contact's own id (same shape as work schedule below).

    def employee_emergency_contact_information_utils(self):
        builder = MetadataBuilder(self.request)

        if self.request.query_params.get("static","false") == "true":
            builder.add_choices(
                "emergency_contact_relationship_choice",
                EmployeeEmergencyContactInformation.RELATIONSHIP_CHOICE_LIST,
            )
        return builder.build()

    def employee_emergency_contact_information_list(self,employee_id):
        try:
            queryset = EmployeeEmergencyContactInformation.objects.filter(
                employee_id=employee_id
            ).select_related('employee_id').order_by('id')
            serializer = EmployeeEmergencyContactInformationListSerializer(
                queryset, many=True, context={'request': self.request}
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeEmergencyContactInformation',
                record_id=employee_id
            )
            return serializer.data
        except Exception:
            raise

    def employee_emergency_contact_information_details(self,pk):
        try:
            emergency_contact = get_object_or_404(
                EmployeeEmergencyContactInformation.objects.select_related('employee_id'),
                pk=pk
            )
            PrivateUserData.can_action(self.request,emergency_contact.employee_id.employee_company.pk,emergency_contact.employee_id.employee_working_location.pk)
            serializer = EmployeeEmergencyContactInformationDetailSerializer(
                emergency_contact,context={'request': self.request}
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeEmergencyContactInformation',
                record_id=str(pk)
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def create_employee_emergency_contact_information(self):
        return self._block_create(
            EmployeeEmergencyContactInformation,
            EmployeeEmergencyContactInformationCreateSerializer,
            EmployeeEmergencyContactInformationDetailSerializer,
        )

    @transaction.atomic
    def update_employee_emergency_contact_information(self,pk):
        try:
            emergency_contact = get_object_or_404(EmployeeEmergencyContactInformation, pk=pk)
            PrivateUserData.can_action(self.request,emergency_contact.employee_id.employee_company.pk,emergency_contact.employee_id.employee_working_location.pk)
            old_data = EmployeeEmergencyContactInformationDetailSerializer(
                emergency_contact,context={'request': self.request}
            ).data

            serializer = EmployeeEmergencyContactInformationUpdateSerializer(
                emergency_contact,
                data=self.request.data,
                partial=self.request.method == 'PATCH',
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            emergency_contact = serializer.save()

            new_data = EmployeeEmergencyContactInformationDetailSerializer(
                emergency_contact,context={'request': self.request}
            ).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeEmergencyContactInformation',
                record_id=str(pk),
                changes=changes
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete_employee_emergency_contact_information(self,pk):
        try:
            emergency_contact = get_object_or_404(EmployeeEmergencyContactInformation, pk=pk)
            PrivateUserData.can_action(self.request,emergency_contact.employee_id.employee_company.pk,emergency_contact.employee_id.employee_working_location.pk)
            emergency_contact_data = EmployeeEmergencyContactInformationDetailSerializer(
                emergency_contact,context={'request': self.request}
            ).data

            emergency_contact.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeEmergencyContactInformation',
                record_id=str(pk),
                changes=emergency_contact_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    # ---------------------------- Educational Information ---------------------------

    def employee_educational_information_utils(self):
        builder = MetadataBuilder(self.request)

        if self.request.query_params.get("static","false") == "true":
            builder.add_choices(
                "educational_qualification_choice",
                EmployeeEducationalInformation.EDUCATIONAL_QUALIFICATION_CHOICE_LIST,
            )
        return builder.build()

    def employee_educational_information_details(self,pk):
        return self._block_details(
            EmployeeEducationalInformation, EmployeeEducationalInformationDetailSerializer, pk
        )

    @transaction.atomic
    def create_employee_educational_information(self):
        return self._block_create(
            EmployeeEducationalInformation,
            EmployeeEducationalInformationCreateSerializer,
            EmployeeEducationalInformationDetailSerializer,
        )

    @transaction.atomic
    def update_employee_educational_information(self,pk):
        return self._block_update(
            EmployeeEducationalInformation,
            EmployeeEducationalInformationUpdateSerializer,
            EmployeeEducationalInformationDetailSerializer,
            pk,
            file_fields=CERTIFICATE_FIELDS,
        )

    @transaction.atomic
    def delete_employee_educational_information(self,pk):
        return self._block_delete(
            EmployeeEducationalInformation,
            EmployeeEducationalInformationDetailSerializer,
            pk,
            file_fields=CERTIFICATE_FIELDS,
        )

    # ------------------------------- Work Experience --------------------------------

    def employee_work_experience_details(self,pk):
        return self._block_details(
            EmployeeWorkExperience, EmployeeWorkExperienceDetailSerializer, pk
        )

    @transaction.atomic
    def create_employee_work_experience(self):
        return self._block_create(
            EmployeeWorkExperience,
            EmployeeWorkExperienceCreateSerializer,
            EmployeeWorkExperienceDetailSerializer,
        )

    @transaction.atomic
    def update_employee_work_experience(self,pk):
        return self._block_update(
            EmployeeWorkExperience,
            EmployeeWorkExperienceUpdateSerializer,
            EmployeeWorkExperienceDetailSerializer,
            pk,
            file_fields=WORK_EXPERIENCE_FILE_FIELDS,
        )

    @transaction.atomic
    def delete_employee_work_experience(self,pk):
        return self._block_delete(
            EmployeeWorkExperience,
            EmployeeWorkExperienceDetailSerializer,
            pk,
            file_fields=WORK_EXPERIENCE_FILE_FIELDS,
        )

    # ---------------------------- Nationality Information ---------------------------

    def employee_nationality_information_utils(self):
        builder = MetadataBuilder(self.request)

        if self.request.query_params.get("static","false") == "true":
            builder.add_choices(
                "nationality_choice",
                EmployeeNationalityInformation.NATIONALITY_CHOICE_LIST,
            )
        return builder.build()

    def employee_nationality_information_details(self,pk):
        return self._block_details(
            EmployeeNationalityInformation, EmployeeNationalityInformationDetailSerializer, pk
        )

    @transaction.atomic
    def create_employee_nationality_information(self):
        return self._block_create(
            EmployeeNationalityInformation,
            EmployeeNationalityInformationCreateSerializer,
            EmployeeNationalityInformationDetailSerializer,
        )

    @transaction.atomic
    def update_employee_nationality_information(self,pk):
        return self._block_update(
            EmployeeNationalityInformation,
            EmployeeNationalityInformationUpdateSerializer,
            EmployeeNationalityInformationDetailSerializer,
            pk,
            file_fields=NATIONALITY_FILE_FIELDS,
        )

    @transaction.atomic
    def delete_employee_nationality_information(self,pk):
        return self._block_delete(
            EmployeeNationalityInformation,
            EmployeeNationalityInformationDetailSerializer,
            pk,
            file_fields=NATIONALITY_FILE_FIELDS,
        )

    # ------------------------------- Medical History --------------------------------

    def employee_medical_history_details(self,pk):
        return self._block_details(
            EmployeeMedicalHistory,
            EmployeeMedicalHistoryDetailSerializer,
            pk,
            related=('employee_id__employeepersonalinformation',),
        )

    @transaction.atomic
    def create_employee_medical_history(self):
        return self._block_create(
            EmployeeMedicalHistory,
            EmployeeMedicalHistoryCreateSerializer,
            EmployeeMedicalHistoryDetailSerializer,
        )

    @transaction.atomic
    def update_employee_medical_history(self,pk):
        return self._block_update(
            EmployeeMedicalHistory,
            EmployeeMedicalHistoryUpdateSerializer,
            EmployeeMedicalHistoryDetailSerializer,
            pk,
        )

    @transaction.atomic
    def delete_employee_medical_history(self,pk):
        return self._block_delete(
            EmployeeMedicalHistory, EmployeeMedicalHistoryDetailSerializer, pk
        )

    # --------------------------- Police Case Information ----------------------------

    def employee_police_case_information_details(self,pk):
        return self._block_details(
            EmployeePoliceCaseInformation, EmployeePoliceCaseInformationDetailSerializer, pk
        )

    @transaction.atomic
    def create_employee_police_case_information(self):
        return self._block_create(
            EmployeePoliceCaseInformation,
            EmployeePoliceCaseInformationCreateSerializer,
            EmployeePoliceCaseInformationDetailSerializer,
        )

    @transaction.atomic
    def update_employee_police_case_information(self,pk):
        return self._block_update(
            EmployeePoliceCaseInformation,
            EmployeePoliceCaseInformationUpdateSerializer,
            EmployeePoliceCaseInformationDetailSerializer,
            pk,
        )

    @transaction.atomic
    def delete_employee_police_case_information(self,pk):
        return self._block_delete(
            EmployeePoliceCaseInformation, EmployeePoliceCaseInformationDetailSerializer, pk
        )

    # ------------------------------- Bank Information -------------------------------

    def employee_bank_information_utils(self):
        builder = MetadataBuilder(self.request)

        if self.request.query_params.get("static","false") == "true":
            builder.add_choices("account_type_choice",EmployeeBankInformation.ACCOUNT_TYPE)
        return builder.build()

    def employee_bank_information_details(self,pk):
        return self._block_details(
            EmployeeBankInformation, EmployeeBankInformationDetailSerializer, pk
        )

    @transaction.atomic
    def create_employee_bank_information(self):
        return self._block_create(
            EmployeeBankInformation,
            EmployeeBankInformationCreateSerializer,
            EmployeeBankInformationDetailSerializer,
        )

    @transaction.atomic
    def update_employee_bank_information(self,pk):
        return self._block_update(
            EmployeeBankInformation,
            EmployeeBankInformationUpdateSerializer,
            EmployeeBankInformationDetailSerializer,
            pk,
        )

    @transaction.atomic
    def delete_employee_bank_information(self,pk):
        return self._block_delete(
            EmployeeBankInformation, EmployeeBankInformationDetailSerializer, pk
        )

    # -------------------------------- Work Schedule ---------------------------------
    # Unlike the blocks above, an employee has many work schedules, so this one
    # is listed per employee and its detail/update/delete are keyed by the
    # schedule's own id rather than by the employee id.

    def employee_work_schedule_list(self,employee_id):
        try:
            queryset = EmployeeWorkSchedule.objects.filter(
                employee__employee_id=employee_id
            ).select_related('employee','workshift').order_by('-is_current','-effective_from').first()

            current_only = self.request.query_params.get('current_only','false')
            if current_only == "true":
                queryset = queryset.filter(is_current=True)

            serializer = EmployeeWorkScheduleListSerializer(
                queryset,context={'request': self.request}
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeWorkSchedule',
                record_id=employee_id
            )
            return serializer.data
        except Exception:
            raise

    def employee_work_schedule_details(self,employee_id):
        try:
            work_schedule = get_object_or_404(
                EmployeeWorkSchedule.objects.select_related(
                    'employee',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'workshift',
                ),
                employee__employee_id=employee_id
            )
            PrivateUserData.can_action(self.request,work_schedule.employee.employee_company.pk,work_schedule.employee.employee_working_location.pk)
            serializer = EmployeeWorkScheduleDetailSerializer(
                work_schedule,context={'request': self.request}
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeWorkSchedule',
                record_id=str(employee_id)
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def create_employee_work_schedule(self):
        try:
            serializer = EmployeeWorkScheduleCreateSerializer(
                data=self.request.data,context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            work_schedule = serializer.save()

            data = EmployeeWorkScheduleDetailSerializer(
                work_schedule,context={'request': self.request}
            ).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeWorkSchedule',
                record_id=str(work_schedule.pk),
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update_employee_work_schedule(self,pk):
        try:
            work_schedule = get_object_or_404(EmployeeWorkSchedule, pk=pk)
            PrivateUserData.can_action(self.request,work_schedule.employee.employee_company.pk,work_schedule.employee.employee_working_location.pk)
            old_data = EmployeeWorkScheduleDetailSerializer(
                work_schedule,context={'request': self.request}
            ).data

            serializer = EmployeeWorkScheduleUpdateSerializer(
                work_schedule,
                data=self.request.data,
                partial=self.request.method == 'PATCH',
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            work_schedule = serializer.save()

            new_data = EmployeeWorkScheduleDetailSerializer(
                work_schedule,context={'request': self.request}
            ).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeWorkSchedule',
                record_id=str(pk),
                changes=changes
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete_employee_work_schedule(self,pk):
        try:
            work_schedule = get_object_or_404(EmployeeWorkSchedule, pk=pk)
            PrivateUserData.can_action(self.request,work_schedule.employee.employee_company.pk,work_schedule.employee.employee_working_location.pk)
            work_schedule_data = EmployeeWorkScheduleDetailSerializer(
                work_schedule,context={'request': self.request}
            ).data

            work_schedule.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeWorkSchedule',
                record_id=str(pk),
                changes=work_schedule_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    # ----------------------------- Salary Structure ---------------------------------
    # One assignment per employee (enforced by EmployeeSalaryStructure.clean), so
    # this block is keyed by the employee id like the profile blocks above.

    def employee_salary_structure_utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        salary_structure = self.request.query_params.get("salary_structure","false")

        if static == "true":
            builder.add_choices(
                "salary_type_choice",
                (('BASE_SALARY','Base Salary'),('HOURLY_RATE','Hourly Rate')),
            )
        if salary_structure == "true":
            builder.add_salary_structure()
        return builder.build()

    def employee_salary_structure_details(self,pk):
        try:
            salary_structure = get_object_or_404(
                EmployeeSalaryStructure.objects.select_related(
                    'employee',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'employee__employee_company',
                    'salary_structure',
                    'salary_structure__company',
                    'salary_structure__salary_grade',
                ),
                employee__employee_id=pk
            )
            PrivateUserData.can_action(self.request,salary_structure.employee.employee_company.pk,salary_structure.employee.employee_working_location.pk)
            serializer = EmployeeSalaryStructureDetailSerializer(
                salary_structure,context={'request': self.request}
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=pk
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def create_employee_salary_structure(self):
        try:
            serializer = EmployeeSalaryStructureCreateSerializer(
                data=self.request.data,context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            salary_structure = serializer.save()

            data = EmployeeSalaryStructureDetailSerializer(
                salary_structure,context={'request': self.request}
            ).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeSalaryStructure',
                record_id=salary_structure.employee_id,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update_employee_salary_structure(self,pk):
        try:
            salary_structure = get_object_or_404(
                EmployeeSalaryStructure, employee__employee_id=pk
            )
            PrivateUserData.can_action(self.request,salary_structure.employee.employee_company.pk,salary_structure.employee.employee_working_location.pk)
            old_data = EmployeeSalaryStructureDetailSerializer(
                salary_structure,context={'request': self.request}
            ).data

            serializer = EmployeeSalaryStructureUpdateSerializer(
                salary_structure,
                data=self.request.data,
                partial=self.request.method == 'PATCH',
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            salary_structure = serializer.save()

            new_data = EmployeeSalaryStructureDetailSerializer(
                salary_structure,context={'request': self.request}
            ).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeSalaryStructure',
                record_id=pk,
                changes=changes
            )
            return new_data
        except Exception:
            raise


    def create_user_account(self):
        try:
            employee_id = self.request.data.get('employee_id')
            company_id = self.request.data.get('company_id')

            if not employee_id or not company_id:
                return {'error':'Company Id or Employee Id must be provided'},status.HTTP_400_BAD_REQUEST
            
            User = get_user_model()
            company = Company.objects.get(pk=company_id)
            employee = EmployeeBasicInformation.objects.filter(employee_company=company,employee_id=employee_id).first()
            username = employee.employee_id.strip()
            password = f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"

            user = User.objects.filter(employee_profile_id=employee.employee_id).first()
            if user:
                message = f"Already Exists"
            else:
                user = User(username=username,employee_profile=employee,is_verified=True,is_active=True,is_blocked=False)
                user.set_password(password)
                user.save()
                message = f"Created new user for employee: {username}"

            return {'success':message},status.HTTP_201_CREATED
            
        except Exception as e:
            return {'error':f'Error creating user account for employee id: {employee_id}'}

    @staticmethod    
    def create_user_account_static(employee_id,company_id):
        try:

            if not employee_id or not company_id:
                return {'error':'Company Id or Employee Id must be provided'},status.HTTP_400_BAD_REQUEST
            
            User = get_user_model()
            company = Company.objects.get(pk=company_id)
            employee = EmployeeBasicInformation.objects.filter(employee_company=company,employee_id=employee_id).first()
            username = employee.employee_id.strip()
            password = f"{employee.employee_company.employee_id_prefix}@{employee.employee_id}"

            user = User.objects.filter(employee_profile_id=employee.employee_id).first()
            if user:
                user.username = username
                user.is_verified = True
                user.is_active = True
                user.is_blocked = False
                user.set_password(password)
                user.save()
                message = f"Updated user for employee: {username}"
            else:
                user = User(username=username,employee_profile=employee,is_verified=True,is_active=True,is_blocked=False)
                user.set_password(password)
                user.save()
                message = f"Created new user for employee: {username}"

            return {'success':message},status.HTTP_201_CREATED

        except Exception as e:
            return {'error':f'Error creating user account for employee id: {employee_id}'}

    # ------------------------------------------------------------------
    # Reused payroll / attendance export endpoints
    #
    # These delegate to the existing inner logic that already backs the payroll
    # and attendance viewset endpoints, so the behaviour and response are
    # identical. They are exposed again on the employee viewset for a given
    # query param.
    # ------------------------------------------------------------------

    def export_payroll_doc(self):
        """Export an employee's payroll statement(s) - see PayrollRunViewSet.export_payroll_doc."""
        from service_payroll.views.payroll.payroll_run import PayrollRunViewSet
        viewset = PayrollRunViewSet()
        viewset.request = self.request
        return viewset._export_payroll_doc(self.request)

    def _attendance_viewset(self):
        from attendance.viewset.attendance_record_viewset import AttendanceRecordViewSet
        viewset = AttendanceRecordViewSet()
        viewset.request = self.request
        return viewset

    def employee_daily_report(self):
        return self._attendance_viewset()._employee_daily_report(self.request)

    def employee_weekly_report(self):
        return self._attendance_viewset()._employee_weekly_report(self.request)

    def employee_monthly_report(self):
        return self._attendance_viewset()._employee_monthly_report(self.request)

    def _attendance_export_utils(self):
        from attendance.utils.utils_attendance_record_export.utils_export_attendance_record import ExportAttendanceRecordUtils
        return ExportAttendanceRecordUtils(self.request)

    def employee_daily_pdf(self):
        return self._attendance_export_utils().export_employee_daily_attendance_pdf()

    def employee_daily_excel(self):
        return self._attendance_export_utils().export_employee_daily_attendance_excel()

    def employee_weekly_pdf(self):
        return self._attendance_export_utils().export_employee_weekly_attendance_pdf()

    def employee_weekly_excel(self):
        return self._attendance_export_utils().export_employee_weekly_attendance_excel()

    def employee_monthly_pdf(self):
        return self._attendance_export_utils().export_employee_monthly_attendance_pdf()

    def employee_monthly_excel(self):
        return self._attendance_export_utils().export_employee_monthly_attendance_excel()

    def employee_custom_range_pdf(self):
        return self._attendance_export_utils().export_employee_custom_range_attendance_pdf()

    def employee_custom_range_excel(self):
        return self._attendance_export_utils().export_employee_custom_range_attendance_excel()