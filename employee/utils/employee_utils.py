import io
from django.contrib.auth import get_user_model
from employee.models import (EmployeeBasicInformation,EmployeeEducationalInformation,EmployeeWorkExperience,EmployeeNationalityInformation,
    EmployeePersonalInformation,EmployeeContactInformation,EmployeeMedicalHistory,
    EmployeePoliceCaseInformation,EmployeeBankInformation,EmployeeWorkSchedule,
    EmployeeStatusChangeAudit)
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
from system_manager.utils.error_handler import flatten_error
from django.http import HttpResponse
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
from utils.date_conversion import DateConversion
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
from service_payroll.models import EmployeeSalaryStructure, SalaryStructure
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
from system_manager.utils.name_search import NameSearch
from system_manager.utils.fuzzy_search import FuzzySearch
from system_manager.utils.pagination import Pagination

class EmployeeUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def employee_basic_info_utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        department = self.request.query_params.get("department","false")
        designation = self.request.query_params.get("designation","false")
        location = self.request.query_params.get("location","false")
        export_type = self.request.query_params.get("export_type","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
            builder.add_choices("status",EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST)
        if department == "true":
            builder.add_department()
        if designation == "true":
            builder.add_designation()
        if location == "true":
            builder.add_location()
        if export_type == "true":
            builder.add_choices("export_report_types", EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES)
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
                employee_company__id=company_id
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
            if search:
                queryset = NameSearch.annotate(queryset)
                queryset = queryset.filter(NameSearch.build_q(search)|
                            Q(employee_id__icontains = search)|
                            Q(employee_working_location__name__icontains = search)|
                            Q(employee_department__name__icontains = search)|
                            Q(employee_designation__title__icontains = search)|
                            Q(employee_status__icontains=search))
                if not queryset.exists():
                    # Exact/icontains search found nothing — fall back to
                    # trigram fuzzy matching to tolerate typos in the name.
                    fuzzy = FuzzySearch(
                        fields=[
                            'employee_first_name',
                            'employee_middle_name',
                            'employee_last_name',
                        ],
                        extra_fields=[
                            'employee_id',
                            'employee_working_location__name',
                            'employee_department__name',
                            'employee_designation__title',
                        ],
                        threshold=0.3,
                    )
                    queryset = fuzzy.apply(
                        EmployeeBasicInformation.objects.filter(
                            employee_company__id=company_id
                        ).select_related(
                            'employee_department',
                            'employee_designation',
                            'employee_working_location',
                            'employeecontactinformation',
                        ),
                        search,
                    )
                    if statuses:
                        queryset = queryset.filter(employee_status__in=statuses)
                    if location_ids:
                        queryset = queryset.filter(employee_working_location__id__in=location_ids)
                    if department_ids:
                        queryset = queryset.filter(employee_department__id__in=department_ids)
                    if designation_ids:
                        queryset = queryset.filter(employee_designation__id__in=designation_ids)

            paginator = Pagination()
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

    @transaction.atomic
    def create_employee_basic_information(self):
        try:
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
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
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
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=pk)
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
                    'employee_id__employee_department',
                    'employee_id__employee_designation',
                ),
                employee_id=pk
            )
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
            personal_information = get_object_or_404(EmployeePersonalInformation, employee_id=pk)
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
            personal_information = get_object_or_404(EmployeePersonalInformation, employee_id=pk)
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


    # ------------------------------- Bulk Employee Add -------------------------------
    # Downloads an Excel template with in-cell dropdowns (human-readable values, not
    # DB codes) and processes a completed template row by row. Each row runs in its
    # own savepoint so one bad row doesn't roll back the rows around it, and it goes
    # through the same Create/Update serializers as the single-employee endpoints so
    # validation rules stay in one place. Re-uploading a file whose Employee ID
    # already exists updates that employee instead of creating a duplicate.

    BULK_TEMPLATE_SHEET_NAME = 'Employee Bulk Add'
    BULK_TEMPLATE_LISTS_SHEET_NAME = 'Lists'

    BULK_TEMPLATE_HEADERS = [
        'S/N', 'Employee ID*', 'First Name*', 'Middle Name', 'Last Name',
        'Department*', 'Designation*', 'Appointment Location*', 'Working Location*',
        'Hiring Date* (YYYY-MM-DD)', 'Joining Date* (YYYY-MM-DD)',
        'Gender', "Father's Name", "Mother's Name", 'Marital Status', 'Spouse Name',
        'Blood Group', 'Religion', 'Date of Birth (YYYY-MM-DD)',
        'Personal Contact', 'Alternative Contact', 'Office Contact',
        'Personal Email', 'Office Email', 'Present Address', 'Permanent Address',
        'Bank Name', 'Branch Name', 'Bank Address', 'Account Holder Name',
        'Account Number', 'Account Type',
        'Salary Structure', 'Effective From (YYYY-MM-DD)',
        'Custom Base Salary', 'Custom Hourly Rate',
    ]

    @staticmethod
    def _reverse_choice_map(choices):
        """{'human label': 'stored_code'}, matched case-insensitively on the label."""
        return {label.strip().lower(): code for code, label in choices}

    def bulk_employee_template(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            company = get_object_or_404(Company, pk=company_id)

            departments = list(
                CompanyDepartment.objects.filter(company=company).order_by('name').values_list('name', flat=True)
            )
            designations = list(
                Designation.objects.filter(company=company).order_by('title').values_list('title', flat=True)
            )
            locations = list(
                CompanyLocation.objects.filter(company=company).order_by('name').values_list('name', flat=True)
            )
            salary_structures = list(
                SalaryStructure.objects.filter(company=company, is_active=True)
                .order_by('structure_name').values_list('structure_name', flat=True)
            )
            gender_labels = [label for _, label in EmployeePersonalInformation.GENDER_CHOICE_LIST]
            marital_labels = [label for _, label in EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST]
            blood_group_labels = [label for _, label in EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST]
            religion_labels = [label for _, label in EmployeePersonalInformation.RELIGION_LIST]
            account_type_labels = [label for _, label in EmployeeBankInformation.ACCOUNT_TYPE]

            wb = Workbook()
            ws = wb.active
            ws.title = self.BULK_TEMPLATE_SHEET_NAME
            ws.append(self.BULK_TEMPLATE_HEADERS)

            header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            header_font = Font(bold=True, color="FFFFFF")
            for cell in ws[1]:
                cell.fill = header_fill
                cell.font = header_font
            ws.freeze_panes = 'A2'
            ws.column_dimensions['A'].width = 6
            for col_idx in range(2, len(self.BULK_TEMPLATE_HEADERS) + 1):
                ws.column_dimensions[get_column_letter(col_idx)].width = 24

            ws.append([
                '1', 'EMP001', 'John', 'Michael', 'Doe',
                departments[0] if departments else '', designations[0] if designations else '',
                locations[0] if locations else '', locations[0] if locations else '',
                '2024-01-15', '2024-01-20',
                'Male', 'John Doe Sr.', 'Jane Doe', 'Single', '',
                'A+', 'Islam', '1990-01-15',
                '+1234567890', '', '', 'john.doe@email.com', '',
                '123 Main St, City', '456 Home St, City',
                '', '', '', '', '', '',
                '', '', '', '',
            ])

            for instruction_row in [
                [],
                ['INSTRUCTIONS'],
                ["Fields marked with * are always required."],
                ["Dates must be in YYYY-MM-DD format."],
                ["Pick Department / Designation / Location / Account Type / Salary Structure etc. from each cell's dropdown."],
                ["If Employee ID already exists it will be UPDATED; otherwise a new employee is CREATED."],
                ["Personal Information: leave the whole section blank, or fill Father's Name, Mother's Name and Date of Birth together."],
                ["Contact Information: leave the whole section blank, or fill Personal Contact, Personal Email, Present Address and Permanent Address together."],
                ["Bank Information: leave the whole section blank, or fill Bank Name, Branch Name, Account Holder Name and Account Number together."],
                ["Salary Structure: leave blank, or pick a structure and set Effective From; Custom Base Salary and Custom Hourly Rate are optional and mutually exclusive."],
                ["Default password for a newly created employee: {company_prefix}@{employee_id}"],
            ]:
                ws.append(instruction_row)

            ws_lists = wb.create_sheet(self.BULK_TEMPLATE_LISTS_SHEET_NAME)
            ws_lists.sheet_state = 'hidden'

            list_columns = {
                'A': departments,
                'B': designations,
                'C': locations,
                'D': gender_labels,
                'E': marital_labels,
                'F': blood_group_labels,
                'G': religion_labels,
                'H': account_type_labels,
                'I': salary_structures,
            }
            for col_letter, values in list_columns.items():
                for offset, value in enumerate(values, start=1):
                    ws_lists[f'{col_letter}{offset}'] = value

            def add_dropdown(column_letter, list_column_letter, values):
                if not values:
                    return
                dv = DataValidation(
                    type='list',
                    formula1=(
                        f"={self.BULK_TEMPLATE_LISTS_SHEET_NAME}!"
                        f"${list_column_letter}$1:${list_column_letter}${len(values)}"
                    ),
                    allow_blank=True,
                )
                dv.error = 'Please choose a value from the dropdown list.'
                dv.errorTitle = 'Invalid entry'
                ws.add_data_validation(dv)
                dv.add(f'{column_letter}2:{column_letter}1000')

            add_dropdown('F', 'A', departments)
            add_dropdown('G', 'B', designations)
            add_dropdown('H', 'C', locations)
            add_dropdown('I', 'C', locations)
            add_dropdown('L', 'D', gender_labels)
            add_dropdown('O', 'E', marital_labels)
            add_dropdown('Q', 'F', blood_group_labels)
            add_dropdown('R', 'G', religion_labels)
            add_dropdown('AF', 'H', account_type_labels)
            add_dropdown('AG', 'I', salary_structures)

            output = io.BytesIO()
            wb.save(output)
            output.seek(0)

            filename = f"{company.name.replace(' ', '_')}_bulk_employee_template.xlsx"
            response = HttpResponse(
                output,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'

            self.log_action(
                request=self.request,
                action='DOWNLOAD',
                model_name='EmployeeBasicInformation',
                record_id=company_id,
            )
            return response
        except Exception:
            raise

    def _bulk_row_text(self, row, index):
        value = row[index] if index < len(row) else None
        if value in (None, ''):
            return None
        return str(value).strip() or None

    def _bulk_row_date(self, row, index, label, required=False):
        raw = row[index] if index < len(row) else None
        if raw in (None, ''):
            if required:
                raise ValidationError(f"{label} is required.")
            return None
        try:
            return DateConversion.convert_to_date(raw)
        except (ValueError, TypeError):
            raise ValidationError(f"Invalid {label} format. Use YYYY-MM-DD.")

    def _bulk_row_choice(self, row, index, choice_map, label):
        raw = self._bulk_row_text(row, index)
        if raw is None:
            return None
        code = choice_map.get(raw.lower())
        if code is None:
            raise ValidationError(f"Invalid {label} '{raw}'.")
        return code

    def _bulk_row_lookup(self, row, index, mapping, label):
        raw = self._bulk_row_text(row, index)
        if raw is None:
            return None
        match = mapping.get(raw.lower())
        if match is None:
            raise ValidationError(f"{label} '{raw}' not found for this company.")
        return match

    def _process_bulk_employee_row(self, row, company, reference_data):
        departments, designations, locations, salary_structures_by_name, choice_maps = reference_data
        text = lambda index: self._bulk_row_text(row, index)
        date = lambda index, label, required=False: self._bulk_row_date(row, index, label, required)
        choice = lambda index, key, label: self._bulk_row_choice(row, index, choice_maps[key], label)
        lookup = lambda index, mapping, label: self._bulk_row_lookup(row, index, mapping, label)

        employee_id = text(1)
        if not employee_id:
            raise ValidationError("Employee ID is required.")

        department = lookup(5, departments, 'Department')
        designation = lookup(6, designations, 'Designation')
        appointment_location = lookup(7, locations, 'Appointment Location')
        working_location = lookup(8, locations, 'Working Location')
        if not all([department, designation, appointment_location, working_location]):
            raise ValidationError(
                "Department, Designation, Appointment Location and Working Location are required."
            )

        basic_payload = {
            'employee_id': employee_id,
            'employee_first_name': text(2),
            'employee_middle_name': text(3),
            'employee_last_name': text(4),
            'employee_company': company.pk,
            'employee_department': department.pk,
            'employee_designation': designation.pk,
            'employee_appointment_location': appointment_location.pk,
            'employee_working_location': working_location.pk,
            'employee_hiring_date': date(9, 'Hiring Date', required=True),
            'employee_joining_date': date(10, 'Joining Date', required=True),
        }

        existing_employee = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
        is_create = existing_employee is None

        if is_create:
            employee_serializer = EmployeeBasicInformationCreateSerializer(
                data=basic_payload, context={'request': self.request}
            )
        else:
            employee_serializer = EmployeeBasicInformationUpdateSerializer(
                existing_employee, data=basic_payload, partial=True, context={'request': self.request}
            )
        employee_serializer.is_valid(raise_exception=True)
        employee = employee_serializer.save()

        if is_create:
            self._provision_new_employee(employee)

        # ---- Personal information (conditional block: fill any, then the core three are required) ----
        personal_payload = {
            'employee_id': employee.employee_id,
            'employee_gender': choice(11, 'gender', 'Gender'),
            'employee_fathers_name': text(12),
            'employee_mothers_name': text(13),
            'employee_marital_status': choice(14, 'marital_status', 'Marital Status'),
            'employee_spouse_name': text(15),
            'employee_blood_group': choice(16, 'blood_group', 'Blood Group'),
            'employee_religion': choice(17, 'religion', 'Religion'),
            'employee_date_of_birth': date(18, 'Date of Birth'),
        }
        if any(v for k, v in personal_payload.items() if k != 'employee_id'):
            existing_personal = EmployeePersonalInformation.objects.filter(employee_id=employee).first()
            if existing_personal is None:
                personal_serializer = EmployeePersonalInformationCreateSerializer(
                    data=personal_payload, context={'request': self.request}
                )
            else:
                personal_serializer = EmployeePersonalInformationUpdateSerializer(
                    existing_personal, data=personal_payload, partial=True, context={'request': self.request}
                )
            personal_serializer.is_valid(raise_exception=True)
            personal_serializer.save()

        # ---- Contact information (conditional block) ----
        contact_payload = {
            'employee_id': employee.employee_id,
            'employee_personal_contact_no': text(19),
            'employee_alternative_contact_no': text(20),
            'employee_office_contact_no': text(21),
            'employee_personal_email': text(22),
            'employee_office_email': text(23),
            'employee_present_address': text(24),
            'employee_permanent_address': text(25),
        }
        if any(v for k, v in contact_payload.items() if k != 'employee_id'):
            existing_contact = EmployeeContactInformation.objects.filter(employee_id=employee).first()
            if existing_contact is None:
                contact_serializer = EmployeeContactInformationCreateSerializer(
                    data=contact_payload, context={'request': self.request}
                )
            else:
                contact_serializer = EmployeeContactInformationUpdateSerializer(
                    existing_contact, data=contact_payload, partial=True, context={'request': self.request}
                )
            contact_serializer.is_valid(raise_exception=True)
            contact_serializer.save()

        # ---- Bank information (conditional block) ----
        bank_payload = {
            'employee_id': employee.employee_id,
            'bank_name': text(26),
            'branch_name': text(27),
            'bank_address': text(28),
            'account_holder_name': text(29),
            'account_number': text(30),
            'account_type': choice(31, 'account_type', 'Account Type'),
        }
        if any(v for k, v in bank_payload.items() if k != 'employee_id'):
            existing_bank = EmployeeBankInformation.objects.filter(employee_id=employee).first()
            if existing_bank is None:
                bank_serializer = EmployeeBankInformationCreateSerializer(
                    data=bank_payload, context={'request': self.request}
                )
            else:
                bank_serializer = EmployeeBankInformationUpdateSerializer(
                    existing_bank, data=bank_payload, partial=True, context={'request': self.request}
                )
            bank_serializer.is_valid(raise_exception=True)
            bank_serializer.save()

        # ---- Salary structure (conditional block) ----
        salary_structure_name = text(32)
        if salary_structure_name:
            matches = salary_structures_by_name.get(salary_structure_name.lower())
            if not matches:
                raise ValidationError(f"Salary Structure '{salary_structure_name}' not found for this company.")
            if len(matches) > 1:
                raise ValidationError(
                    f"Salary Structure name '{salary_structure_name}' matches more than one active structure; "
                    f"ask an admin to rename them uniquely."
                )
            salary_payload = {
                'employee': employee.pk,
                'salary_structure': matches[0].pk,
                'effective_from': date(33, 'Effective From', required=True),
                'custom_base_salary': row[34] if len(row) > 34 and row[34] not in (None, '') else None,
                'custom_hourly_rate': row[35] if len(row) > 35 and row[35] not in (None, '') else None,
                'is_active': True,
            }
            existing_salary = EmployeeSalaryStructure.objects.filter(employee=employee).first()
            if existing_salary is None:
                salary_serializer = EmployeeSalaryStructureCreateSerializer(
                    data=salary_payload, context={'request': self.request}
                )
            else:
                salary_serializer = EmployeeSalaryStructureUpdateSerializer(
                    existing_salary, data=salary_payload, partial=True, context={'request': self.request}
                )
            salary_serializer.is_valid(raise_exception=True)
            salary_serializer.save()

        return 'created' if is_create else 'updated'

    @transaction.atomic
    def bulk_upload_employees(self):
        try:
            company_id = self.request.data.get('company_id')
            file_obj = self.request.FILES.get('file')
            if not company_id:
                raise ValidationError("Company ID is required")
            if not file_obj:
                raise ValidationError("Excel file is required")

            company = get_object_or_404(Company, pk=company_id)

            try:
                wb = load_workbook(filename=io.BytesIO(file_obj.read()), data_only=True)
            except Exception:
                raise ValidationError("Could not read the uploaded file. Please upload a valid .xlsx file.")

            if self.BULK_TEMPLATE_SHEET_NAME not in wb.sheetnames:
                raise ValidationError(
                    f"Sheet '{self.BULK_TEMPLATE_SHEET_NAME}' not found. Use the downloaded template."
                )
            ws = wb[self.BULK_TEMPLATE_SHEET_NAME]

            reference_data = (
                {d.name.strip().lower(): d for d in CompanyDepartment.objects.filter(company=company)},
                {d.title.strip().lower(): d for d in Designation.objects.filter(company=company)},
                {l.name.strip().lower(): l for l in CompanyLocation.objects.filter(company=company)},
                self._salary_structures_by_name(company),
                {
                    'gender': self._reverse_choice_map(EmployeePersonalInformation.GENDER_CHOICE_LIST),
                    'marital_status': self._reverse_choice_map(EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST),
                    'blood_group': self._reverse_choice_map(EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST),
                    'religion': self._reverse_choice_map(EmployeePersonalInformation.RELIGION_LIST),
                    'account_type': self._reverse_choice_map(EmployeeBankInformation.ACCOUNT_TYPE),
                },
            )

            results = []
            created_count = 0
            updated_count = 0
            failed_count = 0

            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                if not row or row[1] in (None, ''):
                    continue

                employee_id = str(row[1]).strip()
                savepoint = transaction.savepoint()
                try:
                    row_status = self._process_bulk_employee_row(row, company, reference_data)
                    transaction.savepoint_commit(savepoint)
                    results.append({'row': index, 'employee_id': employee_id, 'status': row_status})
                    if row_status == 'created':
                        created_count += 1
                    else:
                        updated_count += 1
                except Exception as row_error:
                    transaction.savepoint_rollback(savepoint)
                    failed_count += 1
                    results.append({
                        'row': index,
                        'employee_id': employee_id,
                        'status': 'failed',
                        'error': flatten_error(row_error),
                    })

            self.log_action(
                request=self.request,
                action='CREATE_UPDATE',
                model_name='EmployeeBasicInformation',
                record_id=company_id,
                changes={'created': created_count, 'updated': updated_count, 'failed': failed_count}
            )

            return {
                'summary': {
                    'total_rows': len(results),
                    'created': created_count,
                    'updated': updated_count,
                    'failed': failed_count,
                },
                'results': results,
            }
        except Exception:
            raise

    @staticmethod
    def _salary_structures_by_name(company):
        structures_by_name = {}
        for structure in SalaryStructure.objects.filter(company=company, is_active=True):
            structures_by_name.setdefault(structure.structure_name.strip().lower(), []).append(structure)
        return structures_by_name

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