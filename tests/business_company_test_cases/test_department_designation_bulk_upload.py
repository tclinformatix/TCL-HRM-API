"""
Department and Designation bulk upload: row validation, commit, and the audit
trail each committed row leaves behind.
"""
from django.test import TestCase

from audit.models import CRUDLog
from bulk_operations.constants import BulkJobKind, BulkJobStatus
from bulk_operations.jobs import build_context
from bulk_operations.models import BulkUploadJob
from bulk_operations.spec import RowErrors
from business_company.bulk_upload.specs.company_department import department_bulk_spec
from business_company.bulk_upload.specs.designation import designation_bulk_spec
from business_company.models import (
    Company,
    CompanyDepartment,
    CompanyLocation,
    DepartmentType,
    Designation,
)


def make_job(company, spec, filename):
    return BulkUploadJob.objects.create(
        feature=spec.feature, spec_key=spec.key, kind=BulkJobKind.UPLOAD,
        upload_format='xlsx', company=company, original_filename=filename,
        status=BulkJobStatus.COMMITTING,
    )


class DepartmentBulkUploadTest(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Bulk Co', short_name='BC')
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ', location_id_prefix=1,
            address_line1='1 St', city='Dhaka', country='BD',
        )
        self.ops = DepartmentType.objects.create(company=self.company, department_type='Operations')
        self.hr = DepartmentType.objects.create(company=self.company, department_type='HR & Admin')
        self.job = make_job(self.company, department_bulk_spec, 'departments.xlsx')
        self.ctx = build_context(self.job)

    def row(self, **overrides):
        row = {
            'name': 'Engineering',
            'department_id_prefix': '10',
            'location': 'HQ',
            'department_type': 'Operations',
            'description': 'Builds things',
        }
        row.update(overrides)
        return row

    def validate(self, row):
        errors = RowErrors()
        department_bulk_spec.validate_row(self.ctx, row, errors)
        return errors

    def fields(self, errors):
        return [e['field'] for e in errors]

    # ── Validation ───────────────────────────────────────────────────────────

    def test_valid_row_passes(self):
        errors = self.validate(self.row())
        self.assertFalse(errors, list(errors))

    def test_existing_name_is_rejected_case_insensitively(self):
        CompanyDepartment.objects.create(company=self.company, name='Engineering', location=self.location)
        errors = self.validate(self.row(name='engineering'))
        self.assertIn('name', self.fields(errors))

    def test_non_numeric_prefix_is_rejected(self):
        errors = self.validate(self.row(department_id_prefix='A1'))
        self.assertIn('department_id_prefix', self.fields(errors))

    def test_unknown_location_is_rejected(self):
        errors = self.validate(self.row(location='Nowhere'))
        self.assertIn('location', self.fields(errors))

    def test_unknown_department_type_is_rejected(self):
        errors = self.validate(self.row(department_type='Operations, Bogus'))
        self.assertIn('department_type', self.fields(errors))

    # ── Commit ───────────────────────────────────────────────────────────────

    def test_commit_creates_department_with_resolved_lookups(self):
        instance, label = department_bulk_spec.commit_row(
            self.ctx, self.row(department_type='Operations, hr & admin'),
        )
        self.assertEqual(label, 'Engineering')
        self.assertEqual(instance.company, self.company)
        self.assertEqual(instance.location, self.location)
        self.assertCountEqual(instance.department_type.all(), [self.ops, self.hr])

    def test_commit_resolves_parent_department(self):
        parent = CompanyDepartment.objects.create(company=self.company, name='Tech', location=self.location)
        instance, _ = department_bulk_spec.commit_row(self.ctx, self.row(parent_department='tech'))
        self.assertEqual(instance.parent_department, parent)

    def test_commit_refuses_unknown_department_type(self):
        with self.assertRaises(ValueError):
            department_bulk_spec.commit_row(self.ctx, self.row(department_type='Bogus'))
        self.assertFalse(CompanyDepartment.objects.filter(name='Engineering').exists())

    # ── Audit ────────────────────────────────────────────────────────────────

    def test_create_is_audited_with_bulk_job(self):
        instance, _ = department_bulk_spec.commit_row(self.ctx, self.row())

        log = CRUDLog.objects.filter(
            model_name='CompanyDepartment', record_id=str(instance.pk), action='CREATE',
        ).get()
        self.assertIn(str(self.job.pk), log.operation)
        self.assertIn('departments.xlsx', log.operation)
        self.assertEqual(log.changes['name'], 'Engineering')

    def test_commit_without_job_writes_no_audit_entry(self):
        self.ctx.job = None
        instance, _ = department_bulk_spec.commit_row(self.ctx, self.row())
        self.assertFalse(CRUDLog.objects.filter(
            model_name='CompanyDepartment', record_id=str(instance.pk),
        ).exists())


class DesignationBulkUploadTest(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name='Bulk Co', short_name='BC')
        self.job = make_job(self.company, designation_bulk_spec, 'designations.xlsx')
        self.ctx = build_context(self.job)

    def row(self, **overrides):
        row = {
            'title': 'Senior Engineer',
            'description': 'Writes code',
            'designation_weight': 5,
            'is_management': False,
            'is_executive': True,
        }
        row.update(overrides)
        return row

    def validate(self, row):
        errors = RowErrors()
        designation_bulk_spec.validate_row(self.ctx, row, errors)
        return errors

    def fields(self, errors):
        return [e['field'] for e in errors]

    # ── Validation ───────────────────────────────────────────────────────────

    def test_valid_row_passes(self):
        errors = self.validate(self.row())
        self.assertFalse(errors, list(errors))

    def test_existing_title_is_rejected_case_insensitively(self):
        Designation.objects.create(company=self.company, title='Senior Engineer')
        errors = self.validate(self.row(title='senior engineer'))
        self.assertIn('title', self.fields(errors))

    def test_negative_weight_is_rejected(self):
        errors = self.validate(self.row(designation_weight=-1))
        self.assertIn('designation_weight', self.fields(errors))

    # ── Commit ───────────────────────────────────────────────────────────────

    def test_commit_creates_designation(self):
        instance, label = designation_bulk_spec.commit_row(self.ctx, self.row())
        self.assertEqual(label, 'Senior Engineer')
        self.assertEqual(instance.company, self.company)
        self.assertEqual(instance.designation_weight, 5)
        self.assertTrue(instance.is_executive)
        self.assertFalse(instance.is_management)

    def test_commit_defaults_missing_weight_to_zero(self):
        instance, _ = designation_bulk_spec.commit_row(self.ctx, self.row(designation_weight=None))
        self.assertEqual(instance.designation_weight, 0)

    # ── Audit ────────────────────────────────────────────────────────────────

    def test_create_is_audited_with_bulk_job(self):
        instance, _ = designation_bulk_spec.commit_row(self.ctx, self.row())

        log = CRUDLog.objects.filter(
            model_name='Designation', record_id=str(instance.pk), action='CREATE',
        ).get()
        self.assertIn(str(self.job.pk), log.operation)
        self.assertIn('designations.xlsx', log.operation)
        self.assertEqual(log.changes['title'], 'Senior Engineer')

    def test_commit_without_job_writes_no_audit_entry(self):
        self.ctx.job = None
        instance, _ = designation_bulk_spec.commit_row(self.ctx, self.row())
        self.assertFalse(CRUDLog.objects.filter(
            model_name='Designation', record_id=str(instance.pk),
        ).exists())
