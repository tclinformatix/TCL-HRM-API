"""Stored-file helpers must work without a filesystem path.

Production keeps media in a private R2 bucket, where ``FieldFile.path`` raises
``NotImplementedError``. ``BucketFieldFile`` below behaves the same way (over
``InMemoryStorage``), so it stands in for the bucket: anything that passes here does not depend on local
disk.
"""
from io import BytesIO
from types import SimpleNamespace

from django.core.files.base import ContentFile
from django.core.files.storage import InMemoryStorage
from django.db.models import FileField
from django.db.models.fields.files import FieldFile
from django.test import SimpleTestCase
from openpyxl.drawing.image import Image as XLImage
from PIL import Image as PILImage
from reportlab.platypus import Image

from report_engine.branding import company_logo_file, company_logo_path, company_logo_stream
from utils.storage_helpers import delete_field_file, field_file_exists, read_field_file


class BucketFieldFile(FieldFile):
    """A stored file with no local path, as on S3/R2 (``S3Storage.path`` raises)."""

    @property
    def path(self):
        raise NotImplementedError("This backend doesn't support absolute paths.")


def _png_bytes():
    buffer = BytesIO()
    PILImage.new('RGB', (4, 4), 'red').save(buffer, format='PNG')
    return buffer.getvalue()


def _field_file(storage, name, data=None):
    if data is not None:
        name = storage.save(name, ContentFile(data))
    return BucketFieldFile(instance=None, field=FileField(storage=storage), name=name)


class StorageHelperTests(SimpleTestCase):
    def setUp(self):
        self.storage = InMemoryStorage()

    def test_path_is_unavailable_on_this_backend(self):
        stored = _field_file(self.storage, 'company/logos/a.png', b'x')
        with self.assertRaises(NotImplementedError):
            stored.path

    def test_exists(self):
        self.assertTrue(field_file_exists(_field_file(self.storage, 'a.pdf', b'x')))
        self.assertFalse(field_file_exists(_field_file(self.storage, 'missing.pdf')))
        self.assertFalse(field_file_exists(_field_file(self.storage, '')))
        self.assertFalse(field_file_exists(None))

    def test_delete_removes_the_object_and_never_raises(self):
        stored = _field_file(self.storage, 'emloyee_documents/x.pdf', b'x')
        delete_field_file(stored)
        self.assertFalse(self.storage.exists(stored.name))
        delete_field_file(stored)  # already gone
        delete_field_file(_field_file(self.storage, ''))
        delete_field_file(None)

    def test_read_returns_fresh_buffers(self):
        stored = _field_file(self.storage, 'a.bin', b'payload')
        first, second = read_field_file(stored), read_field_file(stored)
        self.assertEqual(first.read(), b'payload')
        self.assertEqual(second.read(), b'payload')
        self.assertIsNone(read_field_file(_field_file(self.storage, 'missing.bin')))
        self.assertIsNone(read_field_file(None))

    def test_report_libraries_accept_the_buffer(self):
        stored = _field_file(self.storage, 'company/logos/a.png', _png_bytes())
        Image(read_field_file(stored), width=10, height=10)
        XLImage(read_field_file(stored))


class BrandingTests(SimpleTestCase):
    def setUp(self):
        self.storage = InMemoryStorage()

    def _company(self, **fields):
        values = {name: _field_file(self.storage, '') for name in ('logo', 'big_logo', 'small_logo')}
        values.update(fields)
        return SimpleNamespace(**values)

    def test_first_stored_logo_variant_is_used(self):
        small = _field_file(self.storage, 'company/logos/small.png', _png_bytes())
        company = self._company(logo=_field_file(self.storage, 'company/logos/gone.png'), small_logo=small)
        self.assertEqual(company_logo_file(company).name, small.name)
        self.assertEqual(company_logo_stream(company).read(), _png_bytes())

    def test_no_logo(self):
        self.assertIsNone(company_logo_file(None))
        self.assertIsNone(company_logo_stream(self._company()))

    def test_path_is_none_on_object_storage(self):
        company = self._company(logo=_field_file(self.storage, 'company/logos/a.png', _png_bytes()))
        self.assertIsNone(company_logo_path(company))
