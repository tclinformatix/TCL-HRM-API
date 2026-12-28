"""The supporting document HR attaches to a salary increment or an appraisal."""
import datetime as dt
import json
import shutil
import tempfile
from decimal import Decimal
from unittest import mock

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from salary_appraisal.models import SalaryAppraisal, SalaryIncrementRequest
from audit.models import CRUDLog

from .test_salary_appraisal import HR_APPRAISALS, MANAGEMENT, REQUESTS, SalaryAppraisalTestBase

MEDIA_ROOT = tempfile.mkdtemp(prefix='salary-appraisal-documents-')
SIGNED_URL = 'https://account.r2.cloudflarestorage.com/bucket/key.pdf?X-Amz-Signature=secret'


def document(name='review.pdf', content=b'%PDF-1.4 test'):
    return SimpleUploadedFile(name, content, content_type='application/pdf')


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class SupportingDocumentTestBase(SalaryAppraisalTestBase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.client_hr = self.client_for(self.hr_user)

    def assert_audit_has_no_url(self, model_name):
        logs = [json.dumps(log.changes, default=str) for log in CRUDLog.objects.filter(model_name=model_name)]
        self.assertTrue(any('review' in log for log in logs), 'the stored name is recorded')
        self.assertFalse([log for log in logs if '://' in log])


class DocumentFlow:
    """The behaviour both pages share."""

    base = model = folder = None

    def payload(self, **overrides):
        raise NotImplementedError

    def create(self, **overrides):
        return self.client_hr.post(f'{self.base}create/', self.payload(**overrides), format='multipart')

    def update(self, pk, payload, format='multipart'):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client_hr.patch(f'{self.base}{pk}/update/', payload, format=format)

    def created(self):
        response = self.create(document=document())
        self.assertEqual(response.status_code, 201, response.data)
        return self.model.objects.get(pk=response.data['id']), response

    def test_upload_on_create(self):
        record, response = self.created()
        self.assertTrue(record.document.name.startswith(f'salary_appraisal/{self.folder}/{self.subject.employee_id}/'))
        self.assertTrue(default_storage.exists(record.document.name))
        self.assertIn('/media_files/salary_appraisal/', response.data['document'])
        self.assertEqual(record.final_salary, Decimal('12345.67'))
        self.assertIsNone(record.effective_to)

    def test_the_document_is_optional(self):
        response = self.client_hr.post(f'{self.base}create/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIsNone(response.data['document'])

    def test_replacing_removes_the_old_file(self):
        record, _ = self.created()
        old = record.document.name
        response = self.update(record.pk, {'document': document('review2.pdf')})
        self.assertEqual(response.status_code, 200, response.data)
        record.refresh_from_db()
        self.assertNotEqual(record.document.name, old)
        self.assertTrue(default_storage.exists(record.document.name))
        self.assertFalse(default_storage.exists(old))
        self.assertEqual(record.final_salary, Decimal('12345.67'))

    def test_editing_without_a_file_keeps_it(self):
        record, _ = self.created()
        later = str(self.today + dt.timedelta(days=20))
        self.assertEqual(self.update(record.pk, {'effective_from': later}, 'json').status_code, 200)
        name = record.document.name
        record.refresh_from_db()
        self.assertEqual(record.document.name, name)
        self.assertTrue(default_storage.exists(name))

    def test_rejects_other_types_and_large_files(self):
        for bad in (document('sheet.xlsx'), document(content=b'x' * (10 * 1024 * 1024 + 1))):
            self.assertEqual(self.create(document=bad).status_code, 400, bad.name)
        self.assertFalse(self.model.objects.exists())

    def test_object_storage_links_are_returned_as_signed_and_never_logged(self):
        with mock.patch('django.core.files.storage.FileSystemStorage.url', return_value=SIGNED_URL):
            record, response = self.created()
            self.assertEqual(response.data['document'], SIGNED_URL)
            self.update(record.pk, {'effective_from': str(self.today + dt.timedelta(days=20))}, 'json')
        self.assert_audit_has_no_url(self.model.__name__)

    def test_deleting_a_draft_removes_its_file(self):
        record, _ = self.created()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client_hr.delete(f'{self.base}{record.pk}/delete/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(default_storage.exists(record.document.name))


class IncrementDocumentTest(DocumentFlow, SupportingDocumentTestBase):
    base, model, folder = MANAGEMENT, SalaryIncrementRequest, 'increment_requests'

    def payload(self, **overrides):
        payload = self.draft_payload(employee=self.subject.employee_id, final_salary='12345.67', **overrides)
        payload.pop('increment_percentage')
        return payload

    def test_the_employee_neither_sees_nor_sets_it(self):
        record, _ = self.created()
        name = record.document.name
        client = self.client_for(self.subject_user)
        details = client.get(f'{REQUESTS}{record.pk}/details/')
        self.assertEqual(details.status_code, 200, details.data)
        self.assertNotIn('document', details.data)

        response = client.patch(
            f'{REQUESTS}{record.pk}/update/', {'remarks': 'mine', 'document': document('own.pdf')}, format='multipart',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn('document', response.data)
        record.refresh_from_db()
        self.assertEqual((record.remarks, record.document.name), ('mine', name))

    def test_an_employee_cannot_attach_one_when_creating(self):
        response = self.client_for(self.subject_user).post(
            f'{REQUESTS}create/', self.draft_payload(document=document()), format='multipart',
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertFalse(SalaryIncrementRequest.objects.get(pk=response.data['id']).document)


class AppraisalDocumentTest(DocumentFlow, SupportingDocumentTestBase):
    base, model, folder = HR_APPRAISALS, SalaryAppraisal, 'appraisals'

    def payload(self, **overrides):
        return {
            'employee': self.subject.pk, 'action_type': 'salary_change', 'final_salary': '12345.67',
            'effective_from': str(self.today + dt.timedelta(days=10)), 'exclude': 'true', **overrides,
        }

    def test_multipart_keeps_the_exclude_choice(self):
        record, _ = self.created()
        self.assertIs(record.exclude_from_policy, True)
        self.update(record.pk, {'document': document('b.pdf'), 'exclude': 'false', 'effective_to': ''})
        record.refresh_from_db()
        self.assertIs(record.exclude_from_policy, False)
