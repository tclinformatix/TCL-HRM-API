"""
Backend-neutral helpers for stored files (FileField / ImageField values).

Production keeps media in a private Cloudflare R2 bucket; every other
environment uses the local disk. On object storage ``FieldFile.path`` raises
``NotImplementedError``, so nothing outside this module should reach for
``.path``, ``os.path.exists`` or ``os.remove`` on an uploaded file. Use these
instead -- they behave the same on both backends.
"""

import logging
import os
from io import BytesIO

from django.db import transaction
from rest_framework import serializers

logger = logging.getLogger(__name__)


def field_file_exists(field_file):
    """True when the field has a file and the storage actually holds it."""
    if not field_file or not getattr(field_file, 'name', None):
        return False
    try:
        return field_file.storage.exists(field_file.name)
    except Exception:
        logger.warning('Could not check stored file %s', field_file.name, exc_info=True)
        return False


def delete_field_file(field_file):
    """Remove the stored object behind ``field_file``. Never raises.

    Only the stored bytes go; the model column is left alone, so call this
    before assigning a replacement or deleting the row.
    """
    name = getattr(field_file, 'name', None) if field_file else None
    if not name:
        return
    try:
        field_file.storage.delete(name)
    except Exception:
        logger.warning('Could not delete stored file %s', name, exc_info=True)


def delete_stored_file_on_commit(name, storage):
    """Remove a stored object once the transaction commits.

    Storage is not transactional: deleting straight away loses the file even when the
    change that made it redundant is rolled back.
    """
    if not name:
        return

    def remove():
        try:
            storage.delete(name)
        except Exception:
            logger.warning('Could not delete stored file %s', name, exc_info=True)

    transaction.on_commit(remove)


def delete_field_file_on_commit(field_file):
    """:func:`delete_field_file`, but only once the transaction commits."""
    name = getattr(field_file, 'name', None) if field_file else None
    if name:
        delete_stored_file_on_commit(name, field_file.storage)


DOCUMENT_EXTENSIONS = ('pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png')
DOCUMENT_MAX_SIZE = 10 * 1024 * 1024


def validate_supporting_document(value):
    if not value:
        return None
    extension = os.path.splitext(value.name)[1][1:].lower()
    if extension not in DOCUMENT_EXTENSIONS:
        raise serializers.ValidationError(f"Invalid file type. Allowed: {', '.join(DOCUMENT_EXTENSIONS)}.")
    if value.size > DOCUMENT_MAX_SIZE:
        raise serializers.ValidationError("Document cannot be larger than 10MB.")
    return value


def read_field_file(field_file):
    """The file's bytes as a fresh ``BytesIO``, or None if there is no file.

    ReportLab's ``Image`` and openpyxl's ``Image`` both accept a file-like
    object, so this replaces passing ``.path`` to them. Each call returns its
    own buffer because openpyxl keeps the stream open until the workbook saves.
    """
    if not field_file or not getattr(field_file, 'name', None):
        return None
    try:
        with field_file.storage.open(field_file.name, 'rb') as handle:
            return BytesIO(handle.read())
    except FileNotFoundError:
        return None
    except Exception:
        logger.warning('Could not read stored file %s', field_file.name, exc_info=True)
        return None
