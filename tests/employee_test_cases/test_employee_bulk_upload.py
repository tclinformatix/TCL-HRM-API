"""
Employee bulk upload: the company Employee ID prefix rule and the audit trail
each row leaves behind once its onboarding request is approved.
"""
from unittest import mock

from django.test import TestCase

from audit.models import CRUDLog
from bulk_operations.constants import BulkJobKind, BulkJobStatus
from bulk_operations.jobs import build_context
from bulk_operations.models import BulkUploadJob
from bulk_operations.spec import RowErrors
from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from employee.bulk_upload.specs.employee_basic import employee_bulk_spec
from employee.models import (
    EmployeeBasicInformation, EmployeeNationalityInformation, EmployeeOnboardingRequest,
)
from employee.utils.utils_employee_onboarding.utils_signatory_handler import handler


class EmployeeBulkUploadTest(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Bulk Co', short_name='BC', employee_id_prefix='BLK')
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ', location_id_prefix=1,
            address_line1='1 St', city='Dhaka', country='BD',
        )
        self.department = CompanyDepartment.objects.create(company=self.company, name='IT', location=self.location)
        self.designation = Designation.objects.create(company=self.company, title='Engineer')
        self.job = BulkUploadJob.objects.create(
            feature='add-employee', spec_key=employee_bulk_spec.key, kind=BulkJobKind.UPLOAD,
            upload_format='xlsx', company=self.company, original_filename='staff.xlsx',
            status=BulkJobStatus.COMMITTING,
        )
        self.ctx = build_context(self.job)

    def row(self, **overrides):
        row = {
            'employee_id': 'BLK001',
            'first_name': 'Jane',
            'last_name': 'Doe',
            'department': 'IT',
            'designation': 'Engineer',
            'appointment_location': 'HQ',
            'working_location': 'HQ',
            'hiring_date': '2024-01-15',
            'joining_date': '2024-01-20',
        }
        row.update(overrides)
        return row

    def upload(self, row):
        """Commit a row and approve the request it files, if it files one."""
        result, _label = employee_bulk_spec.commit_row(self.ctx, row)
        if isinstance(result, EmployeeOnboardingRequest):
            with mock.patch(
                'signatory_bridge.client.ERPSignatoryClient.get_signatory_details',
                return_value={'success': True, 'data': {}},
            ):
                handler.on_approved(str(result.pk), {})
        return result

    def validate(self, row):
        errors = RowErrors()
        employee_bulk_spec.validate_row(self.ctx, row, errors)
        return errors

    # ── Prefix ───────────────────────────────────────────────────────────────

    def test_employee_id_without_company_prefix_is_rejected(self):
        errors = self.validate(self.row(employee_id='EMP001'))
        self.assertIn('employee_id', [e['field'] for e in errors])

    def test_bare_prefix_is_rejected(self):
        errors = self.validate(self.row(employee_id='BLK'))
        self.assertIn('employee_id', [e['field'] for e in errors])

    def test_prefixed_employee_id_passes_prefix_check(self):
        errors = self.validate(self.row())
        self.assertNotIn('employee_id', [e['field'] for e in errors], errors)

    def test_commit_refuses_unprefixed_employee_id(self):
        with self.assertRaises(ValueError):
            employee_bulk_spec.commit_row(self.ctx, self.row(employee_id='EMP001'))
        self.assertFalse(EmployeeBasicInformation.objects.filter(employee_id='EMP001').exists())

    def test_no_prefix_configured_skips_check(self):
        self.company.employee_id_prefix = ''
        self.company.save()
        self.ctx = build_context(BulkUploadJob.objects.get(pk=self.job.pk))
        errors = self.validate(self.row(employee_id='ANY001'))
        self.assertNotIn('employee_id', [e['field'] for e in errors], errors)

    # ── Excel template ───────────────────────────────────────────────────────

    def template(self):
        from io import BytesIO

        from openpyxl import load_workbook

        from bulk_operations.templates_engine.xlsx_builder import build_xlsx_template

        return load_workbook(BytesIO(build_xlsx_template(employee_bulk_spec, self.ctx)))['Template']

    def test_template_columns_and_rows_are_resizable(self):
        # LibreOffice refuses any resize on a protected sheet, so the data
        # sheet is left unprotected and its headers guarded by validation.
        sheet = self.template()
        self.assertFalse(sheet.protection.sheet)
        guards = [dv for dv in sheet.data_validations.dataValidation if dv.formula1 == 'FALSE()']
        self.assertEqual(len(guards), 1)
        self.assertEqual(guards[0].errorStyle, 'stop')
        self.assertTrue(any(str(r).startswith('A1:') and str(r).endswith('4') for r in guards[0].sqref.ranges))

    def test_template_highlights_employee_id_without_prefix(self):
        sheet = self.template()
        formulas = [
            formula
            for cf_range in sheet.conditional_formatting
            if str(cf_range.sqref) == 'A5:A1000'
            for rule in cf_range.rules
            for formula in rule.formula
        ]
        self.assertTrue(any('EXACT(LEFT(A5,3),"BLK")' in f for f in formulas), formulas)
        self.assertTrue(any('COUNTIF($A$5:$A$1000,A5)>1' in f for f in formulas), formulas)

        typed = [dv for dv in sheet.data_validations.dataValidation if 'A5:A1000' in str(dv.sqref)]
        self.assertEqual(len(typed), 1)
        self.assertEqual(typed[0].type, 'custom')
        self.assertIn('BLK', typed[0].error)

    def test_template_without_prefix_has_no_prefix_rule(self):
        self.company.employee_id_prefix = ''
        self.company.save()
        self.ctx = build_context(BulkUploadJob.objects.get(pk=self.job.pk))
        sheet = self.template()
        formulas = [f for cf in sheet.conditional_formatting for r in cf.rules for f in r.formula]
        self.assertFalse(any('EXACT(' in f for f in formulas))

    # ── Audit ────────────────────────────────────────────────────────────────

    def basic_logs(self, action):
        return CRUDLog.objects.filter(
            model_name='EmployeeBasicInformation', record_id='BLK001', action=action,
        )

    def test_create_is_audited_with_bulk_job(self):
        request_obj = self.upload(self.row())

        submitted = CRUDLog.objects.get(
            model_name='EmployeeOnboardingRequest', record_id=str(request_obj.pk), action='CREATE')
        self.assertIn('staff.xlsx', submitted.operation)
        self.assertEqual(request_obj.bulk_job, self.job)
        log = self.basic_logs('CREATE').get()
        self.assertIn(f'onboarding request #{request_obj.pk}', log.operation)
        self.assertEqual(log.changes['employee_id'], 'BLK001')

    def test_update_is_audited_with_field_diff(self):
        self.upload(self.row())
        self.upload(self.row(first_name='Janet'))

        log = self.basic_logs('UPDATE').get()
        self.assertEqual(
            log.changes['employee_first_name'], {'old': 'Jane', 'new': 'Janet'},
        )

    def test_unchanged_reupload_writes_no_update_entry(self):
        self.upload(self.row())
        self.upload(self.row())
        self.assertFalse(self.basic_logs('UPDATE').exists())

    def test_contact_block_is_audited_under_employee_id(self):
        self.upload(self.row(
            personal_contact='01700000000', personal_email='jane@example.com',
            present_address='Dhaka', permanent_address='Dhaka',
        ))
        self.assertTrue(CRUDLog.objects.filter(
            model_name='EmployeeContactInformation', record_id='BLK001', action='CREATE',
        ).exists())

    # ── Nationality ──────────────────────────────────────────────────────────

    def test_nationality_block_is_created_and_updated(self):
        self.upload(self.row(nationality='indian', passport_number='a1234567'))
        info = EmployeeNationalityInformation.objects.get(employee_id__employee_id='BLK001')
        self.assertEqual(info.employee_nationality, 'Indian')
        self.assertEqual(info.employee_passport_number, 'A1234567')

        self.upload(self.row(national_id='1234567890'))
        info.refresh_from_db()
        self.assertEqual(info.employee_national_id, '1234567890')
        self.assertEqual(info.employee_nationality, 'Indian')
        self.assertTrue(CRUDLog.objects.filter(
            model_name='EmployeeNationalityInformation', record_id='BLK001', action='UPDATE',
        ).exists())

    def test_blank_nationality_section_creates_nothing(self):
        self.upload(self.row())
        self.assertFalse(EmployeeNationalityInformation.objects.exists())

    def test_nationality_without_identity_document_is_rejected(self):
        self.upload(self.row())
        errors = self.validate(self.row(nationality='Bangladeshi'))
        self.assertIn('employee_national_id', [e['field'] for e in errors], errors)

    def test_id_and_phone_columns_are_text_formatted(self):
        sheet = self.template()
        headers = {sheet.cell(row=4, column=i).value: i for i in range(1, sheet.max_column + 1)}
        for header in ('National ID', 'Passport Number', 'SSN', 'Personal Contact', 'Account Number'):
            self.assertEqual(sheet.cell(row=5, column=headers[header]).number_format, '@', header)

    def test_numeric_national_id_cell_is_read_as_digits(self):
        column = employee_bulk_spec.column('national_id')
        self.assertEqual(column.coerce(1234567890.0), '1234567890')
        self.assertEqual(column.coerce(1234567890), '1234567890')
        self.assertEqual(column.coerce(12.5), '12.5')

    def test_unknown_nationality_is_rejected(self):
        errors = self.validate(self.row(nationality='Martian', ssn='123'))
        self.assertIn('nationality', [e['field'] for e in errors])
