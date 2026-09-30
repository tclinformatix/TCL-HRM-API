"""
Bulk upload spec: Employee.

Unlike a simple one-serializer-per-row spec, an employee row fans out to up
to six conditional sub-blocks — Basic Info (always), then Personal /
Nationality / Contact / Bank Info (each only if any of its fields are filled), then a
Salary Structure assignment (only if one is named). This mirrors what the
retired `EmployeeUtils._process_bulk_employee_row` used to do in one pass;
here the same logic is split across `validate_row` (checks every serializer
with `.is_valid()`, saves nothing) and `commit_row` (re-runs the same
branching and actually saves), which is what the two-phase upload/commit
flow requires.

Re-uploading a file whose Employee ID already exists updates that employee
instead of creating a duplicate — existing vs. new is decided per row by
looking the ID up in the database, exactly as before.
"""
import logging

from business_company.models import CompanyDepartment, CompanyLocation, Designation
from bulk_operations.registry import register_spec
from bulk_operations.utils.audit import bulk_changes, log_bulk_action
from bulk_operations.spec import (
    KIND_CHOICE,
    KIND_DATE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    CellRule,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)
from employee.models import (
    EmployeeBankInformation,
    EmployeeBasicInformation,
    EmployeeContactInformation,
    EmployeeNationalityInformation,
    EmployeePersonalInformation,
)
from employee.serializer import (
    EmployeeBankInformationCreateSerializer,
    EmployeeBankInformationUpdateSerializer,
    EmployeeBasicInformationCreateSerializer,
    EmployeeBasicInformationUpdateSerializer,
    EmployeeContactInformationCreateSerializer,
    EmployeeContactInformationUpdateSerializer,
    EmployeeNationalityInformationCreateSerializer,
    EmployeeNationalityInformationUpdateSerializer,
    EmployeePersonalInformationCreateSerializer,
    EmployeePersonalInformationUpdateSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeSalaryStructureUpdateSerializer,
)
from service_payroll.models import EmployeeSalaryStructure, SalaryStructure

logger = logging.getLogger(__name__)

FEATURE = 'employee'


def _reverse_choice_map(choices):
    """{'human label': 'stored_code'}, matched case-insensitively on the label."""
    return {str(label).strip().lower(): code for code, label in choices}


class EmployeeBulkUploadSpec(BulkUploadSpec):
    key = 'employee'
    feature = FEATURE
    label = 'Employee'
    description = 'Create or update employees — one row per employee.'

    instructions = (
        'Employee ID, Names, Department, Designation, both Locations and '
        'Hiring/Joining Date are required.',
        "Employee ID must start with the company's Employee ID prefix "
        '(see the sample row).',
        'If Employee ID already exists it will be UPDATED; otherwise a new '
        'employee is CREATED.',
        "Personal Information: leave the whole section blank, or fill any of "
        "its fields.",
        "Nationality Information: leave the whole section blank, or fill it "
        "with at least one of National ID, Passport Number or SSN.",
        "Contact Information: leave the whole section blank, or fill any of "
        "its fields.",
        "Bank Information: leave the whole section blank, or fill any of its "
        "fields.",
        'Salary Structure: leave blank, or pick a structure and set '
        'Effective From; Custom Base Salary and Custom Hourly Rate are optional.',
    )

    unique_within_file = (('employee_id',),)

    columns = (
        ColumnSpec('employee_id', 'Employee ID', KIND_TEXT, required=True, width=16),
        ColumnSpec('first_name', 'First Name', KIND_TEXT, required=True, width=20),
        ColumnSpec('middle_name', 'Middle Name', KIND_TEXT, width=20),
        ColumnSpec('last_name', 'Last Name', KIND_TEXT, width=20),
        ColumnSpec('department', 'Department', KIND_LOOKUP, required=True,
                   reference='departments', width=24),
        ColumnSpec('designation', 'Designation', KIND_LOOKUP, required=True,
                   reference='designations', width=24),
        ColumnSpec('appointment_location', 'Appointment Location', KIND_LOOKUP,
                   required=True, reference='locations', width=24),
        ColumnSpec('working_location', 'Working Location', KIND_LOOKUP,
                   required=True, reference='locations', width=24),
        ColumnSpec('hiring_date', 'Hiring Date', KIND_DATE, required=True, width=16),
        ColumnSpec('joining_date', 'Joining Date', KIND_DATE, required=True, width=16),
        ColumnSpec('gender', 'Gender', KIND_CHOICE, width=14,
                   choices=tuple(label for _code, label in EmployeePersonalInformation.GENDER_CHOICE_LIST)),
        ColumnSpec('fathers_name', "Father's Name", KIND_TEXT, width=22),
        ColumnSpec('mothers_name', "Mother's Name", KIND_TEXT, width=22),
        ColumnSpec('marital_status', 'Marital Status', KIND_CHOICE, width=16,
                   choices=tuple(label for _code, label in EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST)),
        ColumnSpec('spouse_name', 'Spouse Name', KIND_TEXT, width=22),
        ColumnSpec('blood_group', 'Blood Group', KIND_CHOICE, width=12,
                   choices=tuple(label for _code, label in EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST)),
        ColumnSpec('religion', 'Religion', KIND_CHOICE, width=14,
                   choices=tuple(label for _code, label in EmployeePersonalInformation.RELIGION_LIST)),
        ColumnSpec('date_of_birth', 'Date of Birth', KIND_DATE, width=16),
        ColumnSpec('nationality', 'Nationality', KIND_CHOICE, width=16,
                   choices=tuple(label for _code, label in EmployeeNationalityInformation.NATIONALITY_CHOICE_LIST)),
        # Long digit strings: formatted as Text ('@') so Excel neither rounds a
        # 17-digit National ID nor drops a phone number's leading zero.
        ColumnSpec('national_id', 'National ID', KIND_TEXT, width=20, number_format='@'),
        ColumnSpec('passport_number', 'Passport Number', KIND_TEXT, width=18, number_format='@'),
        ColumnSpec('ssn', 'SSN', KIND_TEXT, width=16, number_format='@'),
        ColumnSpec('personal_contact', 'Personal Contact', KIND_TEXT, width=18, number_format='@'),
        ColumnSpec('alternative_contact', 'Alternative Contact', KIND_TEXT, width=18, number_format='@'),
        ColumnSpec('office_contact', 'Office Contact', KIND_TEXT, width=18, number_format='@'),
        ColumnSpec('personal_email', 'Personal Email', KIND_TEXT, width=26),
        ColumnSpec('office_email', 'Office Email', KIND_TEXT, width=26),
        ColumnSpec('present_address', 'Present Address', KIND_TEXT, width=32),
        ColumnSpec('permanent_address', 'Permanent Address', KIND_TEXT, width=32),
        ColumnSpec('bank_name', 'Bank Name', KIND_TEXT, width=22),
        ColumnSpec('branch_name', 'Branch Name', KIND_TEXT, width=22),
        ColumnSpec('bank_address', 'Bank Address', KIND_TEXT, width=28),
        ColumnSpec('account_holder_name', 'Account Holder Name', KIND_TEXT, width=24),
        ColumnSpec('account_number', 'Account Number', KIND_TEXT, width=20, number_format='@'),
        ColumnSpec('account_type', 'Account Type', KIND_CHOICE, width=14,
                   choices=tuple(label for _code, label in EmployeeBankInformation.ACCOUNT_TYPE)),
        ColumnSpec('salary_structure', 'Salary Structure', KIND_LOOKUP,
                   reference='salary_structures', width=24),
        ColumnSpec('effective_from', 'Effective From', KIND_DATE, width=16),
        ColumnSpec('custom_base_salary', 'Custom Base Salary', KIND_DECIMAL, width=18),
        ColumnSpec('custom_hourly_rate', 'Custom Hourly Rate', KIND_DECIMAL, width=18),
    )

    references = (
        ReferenceSpec(
            'departments', 'Ref - Departments', columns=('name',),
            loader=lambda ctx: (
                {'name': d.name}
                for d in CompanyDepartment.objects.filter(company=ctx.company).order_by('name')
            ),
        ),
        ReferenceSpec(
            'designations', 'Ref - Designations', columns=('name',),
            loader=lambda ctx: (
                {'name': d.title}
                for d in Designation.objects.filter(company=ctx.company).order_by('title')
            ),
        ),
        ReferenceSpec(
            'locations', 'Ref - Locations', columns=('name',),
            loader=lambda ctx: (
                {'name': location.name}
                for location in CompanyLocation.objects.filter(company=ctx.company).order_by('name')
            ),
        ),
        ReferenceSpec(
            'salary_structures', 'Ref - Salary Structures', columns=('name',),
            loader=lambda ctx: (
                {'name': structure.structure_name}
                for structure in SalaryStructure.objects.filter(
                    company=ctx.company, is_active=True,
                ).order_by('structure_name')
            ),
        ),
    )

    def sample_row(self, ctx):
        return {
            'employee_id': f'{self._employee_id_prefix(ctx) or "EMP"}001',
            'first_name': 'John',
            'last_name': 'Doe',
            'hiring_date': '2024-01-15',
            'joining_date': '2024-01-20',
        }

    # ── Excel template: live red highlighting ────────────────────────────────
    # Each rule mirrors a check the server makes anyway (prefix, in-file
    # duplicates, the basic serializer's date order, the contact serializer's
    # email check, `_resolve`'s Effective From requirement) — the sheet just
    # flags it while the user is still typing.

    @staticmethod
    def _email_rule(key, header):
        return CellRule(
            key,
            f'AND(LEN({{{key}}})>0,OR(ISERROR(FIND("@",{{{key}}})),'
            f'ISERROR(FIND(".",{{{key}}},FIND("@",{{{key}}})+2)),'
            f'ISNUMBER(FIND(" ",TRIM({{{key}}})))))',
            f'{header} must be a valid email address, e.g. name@example.com.',
            title='Invalid email',
        )

    def cell_rules(self, ctx):
        rules = [
            CellRule(
                'employee_id',
                'AND(LEN({employee_id})>0,COUNTIF({employee_id_range},{employee_id})>1)',
                'Each Employee ID may appear only once in the file.',
                title='Duplicate Employee ID',
            ),
            CellRule(
                'joining_date',
                'AND(ISNUMBER({hiring_date}),ISNUMBER({joining_date}),'
                '{joining_date}<{hiring_date})',
                'Joining Date cannot be earlier than Hiring Date.',
                title='Joining before hiring',
            ),
            self._email_rule('personal_email', 'Personal Email'),
            self._email_rule('office_email', 'Office Email'),
            CellRule(
                'effective_from',
                'AND(LEN({salary_structure})>0,LEN({effective_from})=0)',
                'Effective From is required when a Salary Structure is chosen.',
                title='Effective From required',
                block_entry=False,
            ),
        ]
        prefix = self._employee_id_prefix(ctx)
        if prefix:
            literal = prefix.replace('"', '""')
            rules.insert(0, CellRule(
                'employee_id',
                f'AND(LEN({{employee_id}})>0,OR(LEN({{employee_id}})<={len(prefix)},'
                f'NOT(EXACT(LEFT({{employee_id}},{len(prefix)}),"{literal}"))))',
                f'Employee ID must start with "{prefix}" followed by the number, '
                f'e.g. {prefix}001.',
                title='Missing company prefix',
            ))
        return rules

    # ── Employee ID prefix ───────────────────────────────────────────────────

    @staticmethod
    def _employee_id_prefix(ctx):
        return (getattr(ctx.company, 'employee_id_prefix', '') or '').strip()

    def _check_employee_id_prefix(self, ctx, employee_id, errors):
        """The Employee ID must start with the company's `employee_id_prefix`."""
        prefix = self._employee_id_prefix(ctx)
        if not prefix or not employee_id:
            return
        employee_id = str(employee_id).strip()
        if not employee_id.startswith(prefix) or len(employee_id) == len(prefix):
            errors.add(
                f'Employee ID "{employee_id}" must start with the company '
                f'prefix "{prefix}" (e.g. {prefix}001).', 'employee_id',
            )

    # ── Lookup resolution, cached per job run via ctx.cache ──────────────────

    def _choice_maps(self):
        return {
            'gender': _reverse_choice_map(EmployeePersonalInformation.GENDER_CHOICE_LIST),
            'marital_status': _reverse_choice_map(EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST),
            'blood_group': _reverse_choice_map(EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST),
            'religion': _reverse_choice_map(EmployeePersonalInformation.RELIGION_LIST),
            'nationality': _reverse_choice_map(EmployeeNationalityInformation.NATIONALITY_CHOICE_LIST),
            'account_type': _reverse_choice_map(EmployeeBankInformation.ACCOUNT_TYPE),
        }

    def _lookup_map(self, ctx, cache_key, model, name_field):
        cache = ctx.cache.setdefault('_lookup_maps', {})
        if cache_key not in cache:
            cache[cache_key] = {
                str(getattr(obj, name_field)).strip().lower(): obj
                for obj in model.objects.filter(company=ctx.company)
            }
        return cache[cache_key]

    def _salary_structures_by_name(self, ctx):
        cache = ctx.cache.setdefault('_lookup_maps', {})
        if 'salary_structures' not in cache:
            structures = {}
            for structure in SalaryStructure.objects.filter(company=ctx.company, is_active=True):
                structures.setdefault(structure.structure_name.strip().lower(), []).append(structure)
            cache['salary_structures'] = structures
        return cache['salary_structures']

    def _resolve(self, ctx, normalized, errors):
        """
        Resolve every reference/choice value in `normalized` to the object or
        code it names. Appends to `errors` and keeps going so every problem
        in the row is reported at once.
        """
        departments = self._lookup_map(ctx, 'departments', CompanyDepartment, 'name')
        designations = self._lookup_map(ctx, 'designations', Designation, 'title')
        locations = self._lookup_map(ctx, 'locations', CompanyLocation, 'name')
        choice_maps = self._choice_maps()

        def lookup(key, mapping, label):
            value = normalized.get(key)
            if not value:
                return None
            match = mapping.get(str(value).strip().lower())
            if match is None:
                errors.add(f'{label} "{value}" not found for this company.', key)
            return match

        def choice(key, map_key, label):
            value = normalized.get(key)
            if not value:
                return None
            code = choice_maps[map_key].get(str(value).strip().lower())
            if code is None:
                errors.add(f'Invalid {label} "{value}".', key)
            return code

        resolved = {
            'department': lookup('department', departments, 'Department'),
            'designation': lookup('designation', designations, 'Designation'),
            'appointment_location': lookup('appointment_location', locations, 'Appointment Location'),
            'working_location': lookup('working_location', locations, 'Working Location'),
            'gender': choice('gender', 'gender', 'Gender'),
            'marital_status': choice('marital_status', 'marital_status', 'Marital Status'),
            'blood_group': choice('blood_group', 'blood_group', 'Blood Group'),
            'religion': choice('religion', 'religion', 'Religion'),
            'nationality': choice('nationality', 'nationality', 'Nationality'),
            'account_type': choice('account_type', 'account_type', 'Account Type'),
            'salary_structure': None,
        }

        salary_structure_name = normalized.get('salary_structure')
        if salary_structure_name:
            matches = self._salary_structures_by_name(ctx).get(
                str(salary_structure_name).strip().lower()
            )
            if not matches:
                errors.add(
                    f'Salary Structure "{salary_structure_name}" not found for '
                    f'this company.', 'salary_structure',
                )
            elif len(matches) > 1:
                errors.add(
                    f'Salary Structure name "{salary_structure_name}" matches '
                    f'more than one active structure; ask an admin to rename '
                    f'them uniquely.', 'salary_structure',
                )
            else:
                resolved['salary_structure'] = matches[0]
            if resolved['salary_structure'] and not normalized.get('effective_from'):
                errors.add(
                    'Effective From is required when a Salary Structure is chosen.',
                    'effective_from',
                )

        return resolved

    # ── Sub-block payload builders, shared by validate_row and commit_row ────

    def _basic_payload(self, ctx, normalized, resolved, employee_id):
        return {
            'employee_id': employee_id,
            'employee_first_name': normalized.get('first_name'),
            'employee_middle_name': normalized.get('middle_name'),
            'employee_last_name': normalized.get('last_name'),
            'employee_company': ctx.company_id,
            'employee_department': getattr(resolved['department'], 'pk', None),
            'employee_designation': getattr(resolved['designation'], 'pk', None),
            'employee_appointment_location': getattr(resolved['appointment_location'], 'pk', None),
            'employee_working_location': getattr(resolved['working_location'], 'pk', None),
            'employee_hiring_date': normalized.get('hiring_date'),
            'employee_joining_date': normalized.get('joining_date'),
        }

    @staticmethod
    def _personal_payload(employee_id, normalized, resolved):
        payload = {
            'employee_id': employee_id,
            'employee_gender': resolved['gender'],
            'employee_fathers_name': normalized.get('fathers_name'),
            'employee_mothers_name': normalized.get('mothers_name'),
            'employee_marital_status': resolved['marital_status'],
            'employee_spouse_name': normalized.get('spouse_name'),
            'employee_blood_group': resolved['blood_group'],
            'employee_religion': resolved['religion'],
            'employee_date_of_birth': normalized.get('date_of_birth'),
        }
        return payload if any(v for k, v in payload.items() if k != 'employee_id') else None

    @staticmethod
    def _nationality_payload(employee_id, normalized, resolved):
        payload = {
            'employee_id': employee_id,
            'employee_nationality': resolved['nationality'],
            'employee_national_id': normalized.get('national_id'),
            'employee_passport_number': normalized.get('passport_number'),
            'employe_ssn': normalized.get('ssn'),
        }
        if not any(v for k, v in payload.items() if k != 'employee_id'):
            return None
        if payload['employee_nationality'] is None:
            # Blank nationality falls back to the model default rather than
            # sending None, which the non-null field would reject.
            del payload['employee_nationality']
        return payload

    @staticmethod
    def _contact_payload(employee_id, normalized):
        payload = {
            'employee_id': employee_id,
            'employee_personal_contact_no': normalized.get('personal_contact'),
            'employee_alternative_contact_no': normalized.get('alternative_contact'),
            'employee_office_contact_no': normalized.get('office_contact'),
            'employee_personal_email': normalized.get('personal_email'),
            'employee_office_email': normalized.get('office_email'),
            'employee_present_address': normalized.get('present_address'),
            'employee_permanent_address': normalized.get('permanent_address'),
        }
        return payload if any(v for k, v in payload.items() if k != 'employee_id') else None

    @staticmethod
    def _bank_payload(employee_id, normalized, resolved):
        payload = {
            'employee_id': employee_id,
            'bank_name': normalized.get('bank_name'),
            'branch_name': normalized.get('branch_name'),
            'bank_address': normalized.get('bank_address'),
            'account_holder_name': normalized.get('account_holder_name'),
            'account_number': normalized.get('account_number'),
            'account_type': resolved['account_type'],
        }
        return payload if any(v for k, v in payload.items() if k != 'employee_id') else None

    @staticmethod
    def _salary_payload(employee_pk, normalized, resolved):
        if not resolved['salary_structure']:
            return None
        return {
            'employee': employee_pk,
            'salary_structure': resolved['salary_structure'].pk,
            'effective_from': normalized.get('effective_from'),
            'custom_base_salary': normalized.get('custom_base_salary'),
            'custom_hourly_rate': normalized.get('custom_hourly_rate'),
            'is_active': True,
        }

    # ── Validate (checks only, saves nothing) ────────────────────────────────

    def validate_row(self, ctx, row, errors):
        employee_id = row.get('employee_id')
        self._check_employee_id_prefix(ctx, employee_id, errors)
        resolved = self._resolve(ctx, row, errors)
        if errors:
            return row

        existing_employee = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()

        basic_payload = self._basic_payload(ctx, row, resolved, employee_id)
        if existing_employee is None:
            basic_serializer = EmployeeBasicInformationCreateSerializer(data=basic_payload)
        else:
            basic_serializer = EmployeeBasicInformationUpdateSerializer(
                existing_employee, data=basic_payload, partial=True,
            )
        if not basic_serializer.is_valid():
            errors.extend_from_serializer(basic_serializer.errors)

        # Personal/Nationality/Contact/Bank's `employee_id` is a FK to EmployeeBasicInformation,
        # which doesn't exist yet on create until commit_row saves it — so, like
        # the salary block below, only re-validate these here when updating an
        # existing employee. commit_row re-validates regardless, so a create-time
        # problem still surfaces, just later.
        if existing_employee:
            personal_payload = self._personal_payload(employee_id, row, resolved)
            if personal_payload:
                existing_personal = EmployeePersonalInformation.objects.filter(employee_id=existing_employee).first()
                if existing_personal is None:
                    personal_serializer = EmployeePersonalInformationCreateSerializer(data=personal_payload)
                else:
                    personal_serializer = EmployeePersonalInformationUpdateSerializer(
                        existing_personal, data=personal_payload, partial=True,
                    )
                if not personal_serializer.is_valid():
                    errors.extend_from_serializer(personal_serializer.errors)

            nationality_payload = self._nationality_payload(employee_id, row, resolved)
            if nationality_payload:
                existing_nationality = EmployeeNationalityInformation.objects.filter(employee_id=existing_employee).first()
                if existing_nationality is None:
                    nationality_serializer = EmployeeNationalityInformationCreateSerializer(data=nationality_payload)
                else:
                    nationality_serializer = EmployeeNationalityInformationUpdateSerializer(
                        existing_nationality, data=nationality_payload, partial=True,
                    )
                if not nationality_serializer.is_valid():
                    errors.extend_from_serializer(nationality_serializer.errors)

            contact_payload = self._contact_payload(employee_id, row)
            if contact_payload:
                existing_contact = EmployeeContactInformation.objects.filter(employee_id=existing_employee).first()
                if existing_contact is None:
                    contact_serializer = EmployeeContactInformationCreateSerializer(data=contact_payload)
                else:
                    contact_serializer = EmployeeContactInformationUpdateSerializer(
                        existing_contact, data=contact_payload, partial=True,
                    )
                if not contact_serializer.is_valid():
                    errors.extend_from_serializer(contact_serializer.errors)

            bank_payload = self._bank_payload(employee_id, row, resolved)
            if bank_payload:
                existing_bank = EmployeeBankInformation.objects.filter(employee_id=existing_employee).first()
                if existing_bank is None:
                    bank_serializer = EmployeeBankInformationCreateSerializer(data=bank_payload)
                else:
                    bank_serializer = EmployeeBankInformationUpdateSerializer(
                        existing_bank, data=bank_payload, partial=True,
                    )
                if not bank_serializer.is_valid():
                    errors.extend_from_serializer(bank_serializer.errors)

            salary_payload = self._salary_payload(existing_employee.pk, row, resolved)
            if salary_payload:
                existing_salary = EmployeeSalaryStructure.objects.filter(employee=existing_employee).first()
                if existing_salary is None:
                    salary_serializer = EmployeeSalaryStructureCreateSerializer(data=salary_payload)
                else:
                    salary_serializer = EmployeeSalaryStructureUpdateSerializer(
                        existing_salary, data=salary_payload, partial=True,
                    )
                if not salary_serializer.is_valid():
                    errors.extend_from_serializer(salary_serializer.errors)

        return row

    # ── Commit (re-runs the same branching, this time saving) ───────────────

    @staticmethod
    def _save_with_audit(ctx, serializer, existing, record_id=None):
        """
        Save a validated serializer and write the matching CREATE/UPDATE audit
        entry, tagged with the bulk job. Record IDs follow the single-employee
        endpoints (the Employee ID) so bulk changes show up in the same history.
        An update that changed nothing is not logged.
        """
        old_data = type(serializer)(existing).data if existing is not None else None
        obj = serializer.save()
        if ctx.job is None:
            return obj
        if existing is None:
            log_bulk_action(ctx.job, 'CREATE', obj, changes=dict(serializer.data), record_id=record_id)
        else:
            changes = bulk_changes(old_data, serializer.data)
            if changes:
                log_bulk_action(ctx.job, 'UPDATE', obj, changes=changes, record_id=record_id)
        return obj

    def commit_row(self, ctx, normalized):
        from employee.utils.utils_employee.employee_utils import EmployeeUtils

        employee_id = normalized.get('employee_id')
        resolution_errors = RowErrors()
        self._check_employee_id_prefix(ctx, employee_id, resolution_errors)
        resolved = self._resolve(ctx, normalized, resolution_errors)
        if resolution_errors:
            raise ValueError('; '.join(entry['message'] for entry in resolution_errors))

        existing_employee = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
        is_create = existing_employee is None

        basic_payload = self._basic_payload(ctx, normalized, resolved, employee_id)
        if is_create:
            basic_serializer = EmployeeBasicInformationCreateSerializer(data=basic_payload)
        else:
            basic_serializer = EmployeeBasicInformationUpdateSerializer(
                existing_employee, data=basic_payload, partial=True,
            )
        basic_serializer.is_valid(raise_exception=True)
        employee = self._save_with_audit(ctx, basic_serializer, existing_employee, employee_id)

        if is_create:
            EmployeeUtils._provision_new_employee(employee)

        personal_payload = self._personal_payload(employee_id, normalized, resolved)
        if personal_payload:
            existing_personal = EmployeePersonalInformation.objects.filter(employee_id=employee).first()
            if existing_personal is None:
                personal_serializer = EmployeePersonalInformationCreateSerializer(data=personal_payload)
            else:
                personal_serializer = EmployeePersonalInformationUpdateSerializer(
                    existing_personal, data=personal_payload, partial=True,
                )
            personal_serializer.is_valid(raise_exception=True)
            self._save_with_audit(ctx, personal_serializer, existing_personal, employee_id)

        nationality_payload = self._nationality_payload(employee_id, normalized, resolved)
        if nationality_payload:
            existing_nationality = EmployeeNationalityInformation.objects.filter(employee_id=employee).first()
            if existing_nationality is None:
                nationality_serializer = EmployeeNationalityInformationCreateSerializer(data=nationality_payload)
            else:
                nationality_serializer = EmployeeNationalityInformationUpdateSerializer(
                    existing_nationality, data=nationality_payload, partial=True,
                )
            nationality_serializer.is_valid(raise_exception=True)
            self._save_with_audit(ctx, nationality_serializer, existing_nationality, employee_id)

        contact_payload = self._contact_payload(employee_id, normalized)
        if contact_payload:
            existing_contact = EmployeeContactInformation.objects.filter(employee_id=employee).first()
            if existing_contact is None:
                contact_serializer = EmployeeContactInformationCreateSerializer(data=contact_payload)
            else:
                contact_serializer = EmployeeContactInformationUpdateSerializer(
                    existing_contact, data=contact_payload, partial=True,
                )
            contact_serializer.is_valid(raise_exception=True)
            self._save_with_audit(ctx, contact_serializer, existing_contact, employee_id)

        bank_payload = self._bank_payload(employee_id, normalized, resolved)
        if bank_payload:
            existing_bank = EmployeeBankInformation.objects.filter(employee_id=employee).first()
            if existing_bank is None:
                bank_serializer = EmployeeBankInformationCreateSerializer(data=bank_payload)
            else:
                bank_serializer = EmployeeBankInformationUpdateSerializer(
                    existing_bank, data=bank_payload, partial=True,
                )
            bank_serializer.is_valid(raise_exception=True)
            self._save_with_audit(ctx, bank_serializer, existing_bank, employee_id)

        salary_payload = self._salary_payload(employee.pk, normalized, resolved)
        if salary_payload:
            existing_salary = EmployeeSalaryStructure.objects.filter(employee=employee).first()
            if existing_salary is None:
                salary_serializer = EmployeeSalaryStructureCreateSerializer(data=salary_payload)
            else:
                salary_serializer = EmployeeSalaryStructureUpdateSerializer(
                    existing_salary, data=salary_payload, partial=True,
                )
            salary_serializer.is_valid(raise_exception=True)
            self._save_with_audit(ctx, salary_serializer, existing_salary)

        label = (
            employee.employee_full_name()
            if hasattr(employee, 'employee_full_name') else employee.employee_id
        )
        return employee, f'{label} ({employee.employee_id})'


employee_bulk_spec = register_spec(EmployeeBulkUploadSpec())
