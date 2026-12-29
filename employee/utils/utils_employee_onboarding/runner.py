"""
Run an onboarding request's operations through the code that has always created and
changed employees (``EmployeeUtils`` and the Salary Structures page).

The same run serves three moments:

* on submission, as a trial that is rolled back: every existing validation applies at
  once, and the difference it made is what the approver is shown;
* before an approval is recorded, as a trial again: the world may have moved on;
* on approval, for real.
"""

import contextlib
import mimetypes
from base64 import b64decode
from contextvars import ContextVar

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models, transaction
from django.db.models.signals import pre_save
from django.http import Http404
from rest_framework.exceptions import ValidationError

from business_company.models import Company, CompanyLocation
from system_manager.utils.error_handler import flatten_error

from .sections import CREATE, DELETE, SALARY_PAGE_HANDLER, SECTIONS, describe_change, snapshot

# A trial must not upload anything. Rolling back undoes rows, not stored files.
_trial = ContextVar('employee_onboarding_trial', default=False)

# Stands in for a stored document in a trial, where only its presence matters: reading
# every scan back from object storage would outlast ERP's wait for the answer.
_PLACEHOLDER = b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=='
)


class OperationError(ValidationError):
    """A validation failure, with the section it came from."""

    def __init__(self, section, detail):
        super().__init__(detail)
        self.section = section


class OperationRequest:
    """
    What the employee utilities read from an HTTP request.

    Access was checked against the real request when the change was submitted, and the
    signatories have decided since, so this one is allowed everywhere. ``user`` is the
    submitter: the change is theirs in the audit log.
    """

    method = 'PATCH'

    def __init__(self, user, headline=None):
        self.user = user
        self.audit_operation = headline
        self.data = {}
        self.query_params = {}
        self.FILES = {}
        self.META = {}
        company_ids = list(Company.objects.values_list('id', flat=True))
        location_ids = list(CompanyLocation.objects.values_list('id', flat=True))
        # Where PrivateUserData keeps the scope it has worked out for a request.
        self._private_user_data_cache_False_True = (company_ids, location_ids)
        self._private_user_data_cache_False_False = ([], [])

    @staticmethod
    def build_absolute_uri(location=None):
        # Without the signature of a private-storage URL, which differs on every read
        # and would show up in the audit log as a change.
        return (location or '').split('?')[0]


def _skip_upload_in_trial(sender, instance, **kwargs):
    if not _trial.get():
        return
    for field in sender._meta.fields:
        if isinstance(field, models.FileField):
            stored = getattr(instance, field.name)
            if stored:
                stored._committed = True


def connect_trial_guard():
    for section in SECTIONS.values():
        if section.file_fields:
            pre_save.connect(
                _skip_upload_in_trial, sender=section.model,
                dispatch_uid=f'employee_onboarding_trial:{section.key}',
            )


@contextlib.contextmanager
def trial():
    """Everything done inside is undone, and no file is uploaded."""
    token = _trial.set(True)
    try:
        with transaction.atomic():
            yield
            transaction.set_rollback(True)
    finally:
        _trial.reset(token)


def placeholder_for(document):
    return SimpleUploadedFile(
        document.original_name, _PLACEHOLDER,
        content_type=mimetypes.guess_type(document.original_name)[0] or 'application/octet-stream',
    )


def stored_copy_of(document):
    with document.file.storage.open(document.file.name, 'rb') as handle:
        content = handle.read()
    return SimpleUploadedFile(
        document.original_name, content,
        content_type=document.content_type or 'application/octet-stream',
    )


def document_files(request_obj, build):
    """``{(operation index, field): uploaded file}`` from a request's stored documents."""
    return {
        (document.operation_index, document.field_name): build(document)
        for document in request_obj.documents.all()
    }


def _perform(request, item, employee_code):
    from employee.utils.utils_employee.employee_utils import EmployeeUtils

    section = SECTIONS[item['section']]
    action = item['action']
    if item.get('handler') == SALARY_PAGE_HANDLER:
        from service_payroll.utils.utils_employee_salary_structure.utils_employee_salary_structure import (
            EmployeeSalaryStructureUtils,
        )
        utils = EmployeeSalaryStructureUtils(request)
        if action == CREATE:
            return utils.create_salary_structure()
        return getattr(utils, f'{action}_salary_structure')(item['object_id'])

    method = getattr(EmployeeUtils(request), f'{action}_employee_{section.method}')
    if action == CREATE:
        return method()
    return method(item['object_id'] if section.keyed_by_record else employee_code)


def run_operations(operations, files, employee_code, user, headline=None):
    """
    Perform ``operations`` in order and return what each one changed.

    All or nothing. Files written by a run that then fails are removed again, because
    storage does not roll back.
    """
    request = OperationRequest(user, headline)
    changes, written = [], []
    try:
        with transaction.atomic():
            for item in operations:
                section = SECTIONS[item['section']]
                new_files = {
                    name: uploaded for (index, name), uploaded in files.items()
                    if index == item['index']
                }
                existing = section.find(employee_code, item['object_id'])
                before = snapshot(section, existing)
                label = section.label_of(existing)

                request.data = {
                    **item['data'], **new_files, section.employee_field: employee_code,
                }
                try:
                    result = _perform(request, item, employee_code)
                except ValidationError as error:
                    raise OperationError(section, error.detail)
                except DjangoValidationError as error:
                    raise OperationError(section, flatten_error(error))
                except Http404:
                    raise OperationError(
                        section, f'{section.label} no longer exists for employee {employee_code}.')

                object_id = item['object_id']
                if item['action'] == CREATE and section.keyed_by_record:
                    object_id = result['id']
                current = None if item['action'] == DELETE else section.find(employee_code, object_id)
                after = snapshot(section, current)
                if current is not None:
                    label = section.label_of(current) or label
                    written += [
                        (section.model._meta.get_field(name).storage, after[name]['value'])
                        for name in new_files if after[name]['value'] != before[name]['value']
                    ]
                change = describe_change(
                    section, {**item, 'new_files': tuple(new_files)}, before, after, label)
                change['index'] = item['index']
                changes.append(change)
    except Exception:
        if not _trial.get():
            for storage, name in written:
                with contextlib.suppress(Exception):
                    storage.delete(name)
        raise
    return changes


def try_operations(operations, files, employee_code, user):
    """What ``operations`` would change, without changing anything."""
    with trial():
        return run_operations(operations, files, employee_code, user)
