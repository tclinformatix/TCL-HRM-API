import re
from datetime import datetime

from business_company.models import Company, CompanyLocation, CompanyDepartment
from employee.models import (
    EmployeeBasicInformation, EmployeePersonalInformation, EmployeeContactInformation,
    EmployeeEducationalInformation, EmployeeWorkExperience, EmployeeNationalityInformation,
    EmployeeMedicalHistory, EmployeePoliceCaseInformation, EmployeeBankInformation,
    EmployeeWorkSchedule, EmployeeEmergencyContactInformation,
)
from service_payroll.models import EmployeeSalaryStructure
from system_manager.utils.private_user_data import PrivateUserData
from employee.utils.employee_report_renderer import is_link_fmt

EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES = (
    ('employee_summary', 'Employee Summary'),
    ('employee_basic_information', 'Employee Basic Information'),
    ('employee_personal_information', 'Employee Personal Information'),
    ('employee_contact_information', 'Employee Contact Information'),
    ('employee_emergency_contact_information', 'Employee Emergency Contact Information'),
    ('employee_educational_information', 'Employee Educational Information'),
    ('employee_work_experience', 'Employee Work Experience'),
    ('employee_nationality_information', 'Employee Nationality Information'),
    ('employee_medical_history', 'Employee Medical History'),
    ('employee_police_case_information', 'Employee Police Case Information'),
    ('employee_bank_information', 'Employee Bank Information'),
    ('employee_work_schedule', 'Employee Work Schedule'),
    ('employee_salary_structure', 'Employee Salary Structure'),
    ('employee_custom', 'Custom Employee Report'),
)

CUSTOM_REPORT_TYPE = 'employee_custom'

# Landscape A4 fits roughly this many columns next to the fixed identifying
# ones (S/N, Employee ID, Name) before cells get too narrow to read.
MAX_CUSTOM_COLUMNS = 10


class EmployeeReportExport:
    """Builds a generic `report_data` dict (see employee_report_renderer.py)
    for one of the 12 employee report types, ready to hand to
    EmployeeReportPDFRenderer / EmployeeReportExcelRenderer."""

    def __init__(self, request):
        self.request = request

    # -- filtering --------------------------------------------------------

    @staticmethod
    def _split_ids(value):
        if not value:
            return None
        return [v for v in value.split(',') if v]

    RELATED_PREFETCHES = {
        'employee_summary': ['employeenationalityinformation', 'employeecontactinformation', 'employeebankinformation', 'salary_assignments'],
        'employee_personal_information': ['employeepersonalinformation'],
        'employee_contact_information': ['employeecontactinformation'],
        'employee_emergency_contact_information': ['employeeemergencycontactinformation_set'],
        'employee_educational_information': ['employeeeducationalinformation'],
        'employee_work_experience': ['employeeworkexperience'],
        'employee_nationality_information': ['employeenationalityinformation'],
        'employee_medical_history': ['employeemedicalhistory'],
        'employee_police_case_information': ['employeepolicecaseinformation'],
        'employee_bank_information': ['employeebankinformation'],
        'employee_work_schedule': ['employee_work_schedule'],
        'employee_salary_structure': ['salary_assignments'],
    }

    def get_queryset(self, report_types):
        request = self.request
        company_id = request.query_params.get('company_id')
        if not company_id:
            return {"error": "Company ID is required for export"}
        PrivateUserData.can_action(self.request,company_id)
        queryset = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id
        ).select_related(
            'employee_company', 'employee_department', 'employee_designation',
            'employee_appointment_location', 'employee_working_location', 'employee_salary_location',
        )

        related_needed = {
            related
            for report_type in report_types
            for related in self.RELATED_PREFETCHES.get(report_type, [])
        }
        if related_needed:
            queryset = queryset.prefetch_related(*related_needed)

        location_ids = self._split_ids(request.query_params.get('location_ids'))
        if location_ids:
            queryset = queryset.filter(employee_working_location__id__in=location_ids)

        department_ids = self._split_ids(request.query_params.get('department_ids'))
        if department_ids:
            queryset = queryset.filter(employee_department__id__in=department_ids)

        statuses = self._split_ids(request.query_params.get('statuses'))
        if statuses:
            queryset = queryset.filter(employee_status__in=statuses)

        hiring_start_date = request.query_params.get('hiring_start_date')
        if hiring_start_date:
            queryset = queryset.filter(employee_hiring_date__gte=hiring_start_date)

        hiring_end_date = request.query_params.get('hiring_end_date')
        if hiring_end_date:
            queryset = queryset.filter(employee_hiring_date__lte=hiring_end_date)

        return queryset.order_by('employee_id')

    # -- file/image field helper -------------------------------------------

    def _file_url(self, file_field):
        if not file_field:
            return ''
        try:
            return self.request.build_absolute_uri(file_field.url)
        except Exception:
            return ''

    def _current_salary_assignment(self, employee):
        assignments = list(employee.salary_assignments.all())
        active = [a for a in assignments if a.is_active]
        return (active or assignments or [None])[0]

    def _department_names(self, department_ids):
        if not department_ids:
            return 'All'
        names = list(CompanyDepartment.objects.filter(id__in=department_ids).values_list('name', flat=True))
        return ', '.join(names) if names else 'All'

    def _location_names(self, location_ids):
        if not location_ids:
            return 'All'
        locations = CompanyLocation.objects.filter(id__in=location_ids)
        names = [loc.short_name or loc.name for loc in locations]
        return ', '.join(names) if names else 'All'

    def _current_work_schedule(self, employee):
        schedules = list(employee.employee_work_schedule.all())
        current = [s for s in schedules if s.is_current]
        return (current or [None])[0]

    # -- per-type column specs ---------------------------------------------
    # column tuple: (label, width_inches, align, fmt)

    SUMMARY_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Name', 1.4, 'left', 'text'),
        ('Department', 1.1, 'left', 'text'),
        ('Designation', 1.1, 'left', 'text'),
        ('NID', 1.0, 'center', 'text'),
        ('Phone Number', 1.0, 'center', 'text'),
        ('Joining Date', 0.9, 'center', 'date'),
        ('Working Location', 1.2, 'left', 'text'),
        ('Salary', 0.9, 'right', 'number'),
        ('Bank Name', 1.0, 'left', 'text'),
        ('Account No.', 1.0, 'center', 'text'),
        ('Status', 0.8, 'center', 'text'),
    ]

    BASIC_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('First Name', 1.0, 'left', 'text'),
        ('Middle Name', 1.0, 'left', 'text'),
        ('Last Name', 1.0, 'left', 'text'),
        ('Company', 1.1, 'left', 'text'),
        ('Department', 1.1, 'left', 'text'),
        ('Designation', 1.1, 'left', 'text'),
        ('Appointment Location', 1.1, 'left', 'text'),
        ('Working Location', 1.1, 'left', 'text'),
        ('Salary Location', 1.1, 'left', 'text'),
        ('Status', 0.8, 'center', 'text'),
        ('Hiring Date', 0.9, 'center', 'date'),
        ('Joining Date', 0.9, 'center', 'date'),
        ('Termination Date', 0.9, 'center', 'date'),
        ('Resignation Date', 0.9, 'center', 'date'),
        ('Retired Date', 0.9, 'center', 'date'),
        ('Inactive Date', 0.9, 'center', 'date'),
        ('Photo', 1.2, 'center', 'link:Profile Photo'),
    ]

    PERSONAL_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Gender', 0.8, 'center', 'text'),
        ("Father's Name", 1.3, 'left', 'text'),
        ("Mother's Name", 1.3, 'left', 'text'),
        ('Marital Status', 1.0, 'center', 'text'),
        ('Spouse Name', 1.2, 'left', 'text'),
        ('Blood Group', 0.8, 'center', 'text'),
        ('Religion', 1.0, 'center', 'text'),
        ('Date of Birth', 0.9, 'center', 'date'),
    ]

    CONTACT_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Personal Contact No', 1.1, 'center', 'text'),
        ('Alternative Contact No', 1.1, 'center', 'text'),
        ('Office Contact No', 1.1, 'center', 'text'),
        ('Personal Email', 1.4, 'left', 'text'),
        ('Office Email', 1.4, 'left', 'text'),
        ('Present Address', 1.8, 'left', 'text'),
        ('Permanent Address', 1.8, 'left', 'text'),
    ]

    EMERGENCY_CONTACT_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Contact Name', 1.4, 'left', 'text'),
        ('Relationship', 1.0, 'center', 'text'),
        ('Contact No', 1.1, 'center', 'text'),
        ('Address', 1.8, 'left', 'text'),
    ]

    EDUCATIONAL_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Highest Achieved Degree', 1.2, 'center', 'text'),
        ('Highest Achieving Institution', 1.6, 'left', 'text'),
        ('JSC Certificate', 1.1, 'center', 'link:JSC Certificate'),
        ('PSC Certificate', 1.1, 'center', 'link:PSC Certificate'),
        ('SSC Certificate', 1.1, 'center', 'link:SSC Certificate'),
        ('HSC Certificate', 1.1, 'center', 'link:HSC Certificate'),
        ('Diploma Certificate', 1.1, 'center', 'link:Diploma Certificate'),
        ('Bachelor Certificate', 1.1, 'center', 'link:Bachelor Certificate'),
        ('Master Certificate', 1.1, 'center', 'link:Master Certificate'),
        ('PhD Certificate', 1.1, 'center', 'link:PhD Certificate'),
    ]

    WORK_EXPERIENCE_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Previous Organization Name', 1.6, 'left', 'text'),
        ('Previous Organization Designation', 1.4, 'left', 'text'),
        ('Previous Organization Joining Date', 1.1, 'center', 'date'),
        ('Previous Organization Leaving Date', 1.1, 'center', 'date'),
        ('Experience Certificate', 1.3, 'center', 'link:Experience Certificate'),
    ]

    NATIONALITY_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Nationality', 1.0, 'center', 'text'),
        ('National ID', 1.1, 'center', 'text'),
        ('National ID Scanned Copy', 1.3, 'center', 'link:National ID Scanned Copy'),
        ('Passport Number', 1.1, 'center', 'text'),
        ('Passport Scanned Copy', 1.3, 'center', 'link:Passport Scanned Copy'),
        ('SSN', 1.0, 'center', 'text'),
        ('Other Nationality Document', 1.3, 'center', 'link:Other Nationality Document'),
    ]

    MEDICAL_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Asthma History', 0.9, 'center', 'bool'),
        ('Diabetes History', 0.9, 'center', 'bool'),
        ('Heart Disease History', 1.0, 'center', 'bool'),
        ('Epilepsy History', 0.9, 'center', 'bool'),
        ('Kidney Disease History', 1.0, 'center', 'bool'),
        ('Blood Pressure History', 1.0, 'center', 'bool'),
        ('Allergy History', 2.0, 'left', 'text'),
    ]

    POLICE_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Police Case History', 1.1, 'center', 'bool'),
        ('Police Case Description', 3.0, 'left', 'text'),
    ]

    BANK_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Bank Name', 1.2, 'left', 'text'),
        ('Branch Name', 1.2, 'left', 'text'),
        ('Bank Address', 1.8, 'left', 'text'),
        ('Account Holder Name', 1.3, 'left', 'text'),
        ('Account No.', 1.1, 'center', 'text'),
        ('Account Type', 1.0, 'center', 'text'),
    ]

    WORK_SCHEDULE_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Work Shift', 1.3, 'left', 'text'),
        ('Effective From', 1.0, 'center', 'date'),
        ('Effective To', 1.0, 'center', 'date'),
        ('Is Current', 0.9, 'center', 'bool'),
    ]

    SALARY_STRUCTURE_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Structure Name', 1.4, 'left', 'text'),
        ('Salary Grade', 1.1, 'left', 'text'),
        ('Base Salary', 1.0, 'right', 'number'),
        ('Hourly Rate', 1.0, 'right', 'number'),
        ('Effective From', 1.0, 'center', 'date'),
        ('Effective To', 1.0, 'center', 'date'),
        ('Is Active', 0.8, 'center', 'bool'),
        ('Remarks', 1.8, 'left', 'text'),
    ]

    REPORT_TYPE_CONFIG = {
        'employee_summary': ('SUMMARY_COLUMNS', '_summary_row'),
        'employee_basic_information': ('BASIC_COLUMNS', '_basic_row'),
        'employee_personal_information': ('PERSONAL_COLUMNS', '_personal_row'),
        'employee_contact_information': ('CONTACT_COLUMNS', '_contact_row'),
        'employee_emergency_contact_information': ('EMERGENCY_CONTACT_COLUMNS', '_emergency_contact_row'),
        'employee_educational_information': ('EDUCATIONAL_COLUMNS', '_educational_row'),
        'employee_work_experience': ('WORK_EXPERIENCE_COLUMNS', '_work_experience_row'),
        'employee_nationality_information': ('NATIONALITY_COLUMNS', '_nationality_row'),
        'employee_medical_history': ('MEDICAL_COLUMNS', '_medical_row'),
        'employee_police_case_information': ('POLICE_COLUMNS', '_police_row'),
        'employee_bank_information': ('BANK_COLUMNS', '_bank_row'),
        'employee_work_schedule': ('WORK_SCHEDULE_COLUMNS', '_work_schedule_row'),
        'employee_salary_structure': ('SALARY_STRUCTURE_COLUMNS', '_salary_structure_row'),
    }

    # -- per-type row builders ----------------------------------------------
    # Each returns None to skip an employee that has no related record for
    # single-related (OneToOne) types, keeping the exported table free of
    # all-blank rows.

    def _summary_row(self, employee):
        nationality = getattr(employee, 'employeenationalityinformation', None)
        contact = getattr(employee, 'employeecontactinformation', None)
        bank = getattr(employee, 'employeebankinformation', None)
        salary_assignment = self._current_salary_assignment(employee)
        return [
            employee.employee_id,
            employee.employee_full_name(),
            employee.employee_department.name if employee.employee_department else '',
            employee.employee_designation.title if employee.employee_designation else '',
            nationality.employee_national_id if nationality else '',
            contact.employee_personal_contact_no if contact else '',
            employee.employee_joining_date,
            employee.employee_working_location.name if employee.employee_working_location else '',
            salary_assignment.salary_amount if salary_assignment else None,
            bank.bank_name if bank else '',
            bank.account_number if bank else '',
            employee.employee_status,
        ]

    def _basic_row(self, employee):
        return [
            employee.employee_id,
            employee.employee_first_name,
            employee.employee_middle_name,
            employee.employee_last_name,
            employee.employee_company.name if employee.employee_company else '',
            employee.employee_department.name if employee.employee_department else '',
            employee.employee_designation.title if employee.employee_designation else '',
            employee.employee_appointment_location.name if employee.employee_appointment_location else '',
            employee.employee_working_location.name if employee.employee_working_location else '',
            employee.employee_salary_location.name if employee.employee_salary_location else '',
            employee.employee_status,
            employee.employee_hiring_date,
            employee.employee_joining_date,
            employee.employee_termination_date,
            employee.employee_resigned_date,
            employee.employee_retired_date,
            employee.employee_inactive_date,
            self._file_url(employee.employee_photo),
        ]

    def _personal_row(self, employee):
        info = getattr(employee, 'employeepersonalinformation', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.get_employee_gender_display(),
            info.employee_fathers_name,
            info.employee_mothers_name,
            info.employee_marital_status,
            info.employee_spouse_name,
            info.employee_blood_group,
            info.employee_religion,
            info.employee_date_of_birth,
        ]

    def _contact_row(self, employee):
        info = getattr(employee, 'employeecontactinformation', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.employee_personal_contact_no,
            info.employee_alternative_contact_no,
            info.employee_office_contact_no,
            info.employee_personal_email,
            info.employee_office_email,
            info.employee_present_address,
            info.employee_permanent_address,
        ]

    def _emergency_contact_row(self, employee):
        contacts = list(employee.employeeemergencycontactinformation_set.all())
        if not contacts:
            return None
        return [
            employee.employee_id,
            '; '.join(c.employee_emergency_contact_name for c in contacts),
            '; '.join(c.employee_emergency_contact_relationship for c in contacts),
            '; '.join(c.employee_emergency_contact_no for c in contacts),
            '; '.join(c.employee_emergency_contact_address or '' for c in contacts),
        ]

    def _educational_row(self, employee):
        info = getattr(employee, 'employeeeducationalinformation', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.employee_highest_achieved_degree,
            info.employee_highest_achieving_institution_name,
            self._file_url(info.employee_jsc_certificate),
            self._file_url(info.employee_psc_certificate),
            self._file_url(info.employee_ssc_certificate),
            self._file_url(info.employee_hsc_certificate),
            self._file_url(info.employee_diploma_certificate),
            self._file_url(info.employee_bachelor_certificate),
            self._file_url(info.employee_master_certificate),
            self._file_url(info.employee_phd_certificate),
        ]

    def _work_experience_row(self, employee):
        info = getattr(employee, 'employeeworkexperience', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.employee_previous_organization_name,
            info.employee_previous_organization_designation,
            info.employee_previous_organization_joining_date,
            info.employee_previous_organization_leaving_date,
            self._file_url(info.employee_previous_organization_experience_certificate),
        ]

    def _nationality_row(self, employee):
        info = getattr(employee, 'employeenationalityinformation', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.employee_nationality,
            info.employee_national_id,
            self._file_url(info.employee_national_id_scanned_copy),
            info.employee_passport_number,
            self._file_url(info.employee_passport_scanned_copy),
            info.employe_ssn,
            self._file_url(info.employee_other_nationality_document),
        ]

    def _medical_row(self, employee):
        info = getattr(employee, 'employeemedicalhistory', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.asthma_history,
            info.diabetes_history,
            info.heart_disease_history,
            info.epilepsy_history,
            info.kidney_disease_history,
            info.blood_pressure_history,
            info.allergy_history,
        ]

    def _police_row(self, employee):
        info = getattr(employee, 'employeepolicecaseinformation', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.police_case_history,
            info.police_case_description,
        ]

    def _bank_row(self, employee):
        info = getattr(employee, 'employeebankinformation', None)
        if not info:
            return None
        return [
            employee.employee_id,
            info.bank_name,
            info.branch_name,
            info.bank_address,
            info.account_holder_name,
            info.account_number,
            info.account_type,
        ]

    def _work_schedule_row(self, employee):
        schedule = self._current_work_schedule(employee)
        if not schedule:
            return None
        return [
            employee.employee_id,
            schedule.workshift.name if schedule.workshift else '',
            schedule.effective_from,
            schedule.effective_to,
            schedule.is_current,
        ]

    def _salary_structure_row(self, employee):
        assignment = self._current_salary_assignment(employee)
        if not assignment:
            return None
        structure = assignment.salary_structure
        return [
            employee.employee_id,
            structure.structure_name if structure else '',
            structure.salary_grade.grade_name if structure and structure.salary_grade else '',
            assignment.custom_base_salary if assignment.custom_base_salary else (structure.base_salary if structure else None),
            assignment.custom_hourly_rate if assignment.custom_hourly_rate else (structure.hourly_rate if structure else None),
            assignment.effective_from,
            assignment.effective_to,
            assignment.is_active,
            assignment.remarks,
        ]

    # -- custom report --------------------------------------------------------
    # The user picks columns from any of the per-type specs above. Each spec
    # column at index i (i >= 2, past S/N and Employee ID) is the value at
    # row_builder(employee)[i - 1], so the existing row builders are reused
    # as-is and the custom report can never drift from the fixed reports.

    CUSTOM_FIXED_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Employee ID', 0.8, 'center', 'text'),
        ('Name', 1.4, 'left', 'text'),
    ]

    @staticmethod
    def _column_slug(label):
        return re.sub(r'[^a-z0-9]+', '_', label.lower().replace("'", '')).strip('_')

    CUSTOM_EXCLUDED_TYPES = {
        'employee_summary',
        CUSTOM_REPORT_TYPE,
        'employee_medical_history',
        'employee_police_case_information',
    }

    # Keyed by the column's slug in its fixed report.
    CUSTOM_EXCLUDED_COLUMNS = {
        # Covered by the fixed Name column.
        'employee_basic_information.first_name',
        'employee_basic_information.middle_name',
        'employee_basic_information.last_name',
        'employee_work_schedule.effective_from',
        'employee_work_schedule.effective_to',
        'employee_work_schedule.is_current',
        'employee_salary_structure.effective_from',
        'employee_salary_structure.effective_to',
        'employee_salary_structure.is_active',
        'employee_salary_structure.remarks',
    }

    # The salary row builder already resolves the custom override before
    # falling back to the structure's base salary, so this is simply "Salary".
    CUSTOM_LABEL_OVERRIDES = {
        'employee_salary_structure.base_salary': 'Salary',
    }

    @classmethod
    def custom_column_catalogue(cls):
        """{column_key: (report_type, row_index, column_spec)} for every
        selectable column, in display order. File/link columns (photo,
        certificates, scanned documents) are never offered."""
        catalogue = {}
        for report_type, _ in EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES:
            if report_type in cls.CUSTOM_EXCLUDED_TYPES:
                continue
            columns_attr, _ = cls.REPORT_TYPE_CONFIG[report_type]
            for index, column in enumerate(getattr(cls, columns_attr)):
                if index < 2 or is_link_fmt(column[3]):
                    continue
                key = f'{report_type}.{cls._column_slug(column[0])}'
                if key in cls.CUSTOM_EXCLUDED_COLUMNS:
                    continue
                if key in cls.CUSTOM_LABEL_OVERRIDES:
                    column = (cls.CUSTOM_LABEL_OVERRIDES[key],) + column[1:]
                    key = f'{report_type}.{cls._column_slug(column[0])}'
                catalogue[key] = (report_type, index - 1, column)
        return catalogue

    @classmethod
    def custom_column_options(cls):
        """Column picker metadata for the UI, grouped by employee table."""
        groups = {}
        for key, (report_type, _, column) in cls.custom_column_catalogue().items():
            groups.setdefault(report_type, []).append({'key': key, 'label': column[0]})
        labels = dict(EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES)
        return {
            'max_columns': MAX_CUSTOM_COLUMNS,
            'fixed_columns': [c[0] for c in cls.CUSTOM_FIXED_COLUMNS],
            'groups': [
                {'key': report_type, 'label': labels[report_type], 'columns': columns}
                for report_type, columns in groups.items()
            ],
        }

    def _selected_custom_columns(self):
        raw_values = self.request.query_params.getlist('columns') or self.request.query_params.getlist('columns[]')
        keys = []
        for value in raw_values:
            for key in str(value).split(','):
                key = key.strip()
                if key and key not in keys:
                    keys.append(key)

        if not keys:
            return {"error": "Select at least one column for the custom report"}
        if len(keys) > MAX_CUSTOM_COLUMNS:
            return {"error": f"A custom report can include at most {MAX_CUSTOM_COLUMNS} columns"}

        catalogue = self.custom_column_catalogue()
        invalid = [key for key in keys if key not in catalogue]
        if invalid:
            return {"error": f"Invalid columns: {', '.join(invalid)}"}
        return [catalogue[key] for key in keys]

    def _build_custom_rows(self, queryset, selected):
        row_builders = {
            report_type: getattr(self, self.REPORT_TYPE_CONFIG[report_type][1])
            for report_type, _, __ in selected
        }
        rows = []
        for idx, employee in enumerate(queryset, start=1):
            # Row builders return None when the employee has no related record;
            # the custom report keeps the employee and leaves those cells blank.
            built = {report_type: builder(employee) for report_type, builder in row_builders.items()}
            values = [
                built[report_type][row_index] if built[report_type] else None
                for report_type, row_index, _ in selected
            ]
            rows.append([idx, employee.employee_id, employee.employee_full_name()] + values)
        return rows

    # -- report assembly ------------------------------------------------------

    def build_report_data(self, report_type, export_format='pdf'):
        if report_type == CUSTOM_REPORT_TYPE:
            selected = self._selected_custom_columns()
            if isinstance(selected, dict):
                return selected
            queryset = self.get_queryset({rt for rt, _, __ in selected})
        else:
            queryset = self.get_queryset([report_type])
        if isinstance(queryset, dict):
            return queryset

        company = Company.objects.filter(pk=self.request.query_params.get('company_id')).first()
        report_type_label = dict(EMPLOYEE_EXPORT_REPORT_TYPE_CHOICES)[report_type]

        if report_type == CUSTOM_REPORT_TYPE:
            columns = self.CUSTOM_FIXED_COLUMNS + [column for _, __, column in selected]
            rows = self._build_custom_rows(queryset, selected)
        else:
            columns_attr, row_builder_name = self.REPORT_TYPE_CONFIG[report_type]
            columns = getattr(self, columns_attr)
            row_builder = getattr(self, row_builder_name)

            rows = []
            idx = 1
            for employee in queryset:
                row = row_builder(employee)
                if row is None:
                    continue
                rows.append([idx] + row)
                idx += 1

        request = self.request
        department_ids = self._split_ids(request.query_params.get('department_ids'))
        location_ids = self._split_ids(request.query_params.get('location_ids'))
        summary = [
            ('Company', company.name if company else '', 'text'),
            ('Report Type', report_type_label, 'text'),
            ('Total Employees', len(rows), 'int'),
            ('Departments', self._department_names(department_ids), 'text'),
            ('Locations', self._location_names(location_ids), 'text'),
            ('Statuses', request.query_params.get('statuses') or 'All', 'text'),
            ('Hiring Date From', request.query_params.get('hiring_start_date') or 'All', 'text'),
            ('Hiring Date To', request.query_params.get('hiring_end_date') or 'All', 'text'),
            ('Generated On', datetime.now().strftime('%d %B, %Y %H:%M'), 'text'),
        ]

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        ext = 'xlsx' if export_format == 'excel' else 'pdf'

        return {
            'title': report_type_label if report_type == CUSTOM_REPORT_TYPE else f'{report_type_label} Report',
            'company': company,
            'summary': summary,
            'sections': [
                {'type': 'table', 'header': None, 'columns': columns, 'rows': rows},
            ],
            'filename': f'{company.name}_{report_type.capitalize()}_{timestamp}.{ext}',
        }
