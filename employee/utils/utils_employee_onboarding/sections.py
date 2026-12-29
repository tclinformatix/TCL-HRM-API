"""
What an employee is made of, as far as an onboarding request is concerned.

One ``Section`` per block of the employee profile: which model holds it, which fields a
user may write, and which existing create/update/delete method performs the change. The
request itself never writes to these tables -- see ``runner.py``.
"""

import datetime
import os
from decimal import Decimal

from django.core.files.uploadedfile import UploadedFile
from django.db import models

from employee.models import (
    EmployeeBankInformation,
    EmployeeBasicInformation,
    EmployeeContactInformation,
    EmployeeEducationalInformation,
    EmployeeEmergencyContactInformation,
    EmployeeMedicalHistory,
    EmployeeNationalityInformation,
    EmployeePersonalInformation,
    EmployeePoliceCaseInformation,
    EmployeeWorkExperience,
    EmployeeWorkSchedule,
)
from employee.serializer import (
    EmployeeBankInformationCreateSerializer,
    EmployeeBasicInformationCreateSerializer,
    EmployeeContactInformationCreateSerializer,
    EmployeeEducationalInformationCreateSerializer,
    EmployeeEmergencyContactInformationCreateSerializer,
    EmployeeMedicalHistoryCreateSerializer,
    EmployeeNationalityInformationCreateSerializer,
    EmployeePersonalInformationCreateSerializer,
    EmployeePoliceCaseInformationCreateSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeWorkExperienceCreateSerializer,
    EmployeeWorkScheduleCreateSerializer,
)
from service_payroll.models import EmployeeSalaryStructure

CREATE, UPDATE, DELETE = 'create', 'update', 'delete'

# Handlers: which code performs the operation.
PROFILE_HANDLER = 'profile'
SALARY_PAGE_HANDLER = 'salary_page'


class Section:
    """
    ``method`` completes ``EmployeeUtils.<action>_employee_<method>``.

    ``employee_field`` is the model's link to the employee: some models call it
    ``employee_id`` and others ``employee``.

    ``keyed_by_record`` sections hold several rows per employee, so their update and
    delete name the row rather than the employee.
    """

    def __init__(self, key, label, model, serializer, method,
                 employee_field='employee_id', keyed_by_record=False):
        self.key = key
        self.label = label
        self.model = model
        self.method = method
        self.employee_field = employee_field
        self.keyed_by_record = keyed_by_record
        columns = {field.name for field in model._meta.get_fields()}
        writable = [
            name for name in serializer.Meta.fields if name not in ('id', 'employee_id', 'employee')
        ]
        self.fields = tuple(name for name in writable if name in columns)
        # Accepted by the serializer but not stored, e.g. "same as present address".
        self.inputs = tuple(name for name in writable if name not in columns)
        self.file_fields = tuple(
            name for name in self.fields
            if isinstance(model._meta.get_field(name), models.FileField)
        )

    def find(self, employee_code, object_id=None):
        """The stored row, or None."""
        if self.keyed_by_record:
            queryset = self.model.objects.filter(pk=object_id) if object_id else self.model.objects.none()
        else:
            queryset = self.model.objects.filter(**{self.employee_field: employee_code})
        return queryset.first()

    def clean(self, source):
        """
        Split ``source`` (form data or JSON) into ``(data, files)`` for this section.

        A form clears a date, number or choice by sending ''; those become None here,
        because the stored operation is plain JSON and no longer looks like a form.
        """
        data, files = {}, {}
        for name in self.fields:
            if name not in source:
                continue
            value = source[name]
            if isinstance(value, UploadedFile):
                files[name] = value
            elif value == '' and not isinstance(
                self.model._meta.get_field(name), (models.CharField, models.TextField)
            ):
                data[name] = None
            else:
                data[name] = value
        data.update({name: source[name] for name in self.inputs if name in source})
        return data, files

    def label_of(self, instance):
        """Which row of a several-rows section this is."""
        if isinstance(instance, EmployeeEmergencyContactInformation):
            return instance.employee_emergency_contact_name or ''
        return ''


SECTIONS = {
    section.key: section for section in (
        Section('basic_information', 'Basic Information', EmployeeBasicInformation,
                EmployeeBasicInformationCreateSerializer, 'basic_information'),
        Section('personal_information', 'Personal Information', EmployeePersonalInformation,
                EmployeePersonalInformationCreateSerializer, 'personal_information'),
        Section('contact_information', 'Contact Information', EmployeeContactInformation,
                EmployeeContactInformationCreateSerializer, 'contact_information'),
        Section('emergency_contact', 'Emergency Contact', EmployeeEmergencyContactInformation,
                EmployeeEmergencyContactInformationCreateSerializer,
                'emergency_contact_information', keyed_by_record=True),
        Section('educational_information', 'Educational Information', EmployeeEducationalInformation,
                EmployeeEducationalInformationCreateSerializer, 'educational_information'),
        Section('work_experience', 'Work Experience', EmployeeWorkExperience,
                EmployeeWorkExperienceCreateSerializer, 'work_experience'),
        Section('nationality_information', 'Nationality Information', EmployeeNationalityInformation,
                EmployeeNationalityInformationCreateSerializer, 'nationality_information'),
        Section('medical_history', 'Medical History', EmployeeMedicalHistory,
                EmployeeMedicalHistoryCreateSerializer, 'medical_history'),
        Section('police_case_information', 'Police Case Information', EmployeePoliceCaseInformation,
                EmployeePoliceCaseInformationCreateSerializer, 'police_case_information'),
        Section('bank_information', 'Bank Information', EmployeeBankInformation,
                EmployeeBankInformationCreateSerializer, 'bank_information'),
        Section('work_schedule', 'Work Schedule', EmployeeWorkSchedule,
                EmployeeWorkScheduleCreateSerializer, 'work_schedule',
                employee_field='employee', keyed_by_record=True),
        Section('salary_structure', 'Salary Structure', EmployeeSalaryStructure,
                EmployeeSalaryStructureCreateSerializer, 'salary_structure',
                employee_field='employee'),
    )
}


def operation(section_key, action, data=None, object_id=None, handler=PROFILE_HANDLER):
    return {
        'section': section_key,
        'handler': handler,
        'action': action,
        'object_id': object_id,
        'data': data or {},
    }


def number(operations):
    for index, item in enumerate(operations):
        item['index'] = index
    return operations


def pending_key(item):
    """
    What two pending requests may not both change.

    Adding a row to a several-rows section never collides with another add, so it has
    no key.
    """
    section = SECTIONS[item['section']]
    if not section.keyed_by_record:
        return section.key
    return None if item['action'] == CREATE else f"{section.key}:{item['object_id']}"


# ── The Add Employee form ────────────────────────────────────────────────────

# The form is one flat payload, so fields that share a model name are posted under
# their own names. {section: {model field: (form names, first present wins)}}
FORM_ALIASES = {
    'work_schedule': {
        'workshift': ('workshift', 'employee_workshift'),
        'effective_from': ('schedule_effective_from', 'effective_from'),
        'effective_to': ('schedule_effective_to',),
        'is_current': ('schedule_is_current', 'is_current'),
    },
    'salary_structure': {
        'remarks': ('salary_remarks', 'remarks'),
    },
}


def _section_source(section, form):
    aliases = FORM_ALIASES.get(section.key, {})
    source = {}
    for name in (*section.fields, *section.inputs):
        for form_name in aliases.get(name, (name,)):
            if form_name in form:
                source[name] = form[form_name]
                break
    return source


def operations_from_form(form, emergency_contacts):
    """
    The Add Employee payload as ordered create operations.

    Returns ``(operations, files)`` with files keyed by ``(operation index, field)``.
    """
    operations, files = [], {}

    def add(section, source):
        data, section_files = section.clean(source)
        index = len(operations)
        operations.append(operation(section.key, CREATE, data))
        for name, uploaded in section_files.items():
            files[(index, name)] = uploaded

    for section in SECTIONS.values():
        if section.key == 'emergency_contact':
            # No contact at all still runs the block, so the user is told one is needed.
            for contact in emergency_contacts or [_section_source(section, form)]:
                add(section, contact)
        else:
            add(section, _section_source(section, form))
    return number(operations), files


def form_from_operations(operations):
    """The reverse, to prefill the form when a rejected request is edited."""
    form, contacts = {}, []
    for item in operations:
        if item['action'] != CREATE:
            continue
        if item['section'] == 'emergency_contact':
            contacts.append(item['data'])
            continue
        aliases = FORM_ALIASES.get(item['section'], {})
        for name, value in item['data'].items():
            form[aliases.get(name, (name,))[0]] = value
    form['emergency_contacts'] = contacts
    return form


# ── Field values, comparable and readable ────────────────────────────────────

def field_label(field):
    label = str(field.verbose_name)
    return label if label[:1].isupper() else label.title()


def _comparable(value):
    if value in ('', None):
        return None
    if isinstance(value, Decimal):
        return format(value.normalize(), 'f')
    if isinstance(value, (datetime.date, datetime.time, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _name_of(related):
    for attribute in ('name', 'title', 'structure_name'):
        name = getattr(related, attribute, None)
        if name:
            return str(name)
    return str(related)


def snapshot(section, instance):
    """
    ``{field: {'value', 'display'}}`` for every field a user can write.

    ``value`` is what gets compared -- when working out what changed, and again before
    applying, to notice that someone changed it meanwhile. ``display`` is for reading.
    """
    values = {}
    for name in section.fields:
        if instance is None:
            values[name] = {'value': None, 'display': None}
            continue
        field = section.model._meta.get_field(name)
        if field.is_relation:
            related = getattr(instance, name)
            value = _comparable(related.pk) if related else None
            display = _name_of(related) if related else None
        elif isinstance(field, models.FileField):
            stored = getattr(instance, name)
            value = stored.name if stored else None
            display = os.path.basename(value) if value else None
        else:
            raw = getattr(instance, name)
            value = _comparable(raw)
            if value is None:
                display = None
            elif isinstance(raw, bool):
                display = 'Yes' if raw else 'No'
            elif field.choices:
                display = str(getattr(instance, f'get_{name}_display')())
            else:
                display = str(value)
        values[name] = {'value': value, 'display': display}
    return values


def describe_change(section, item, before, after, label=''):
    """One operation's entry in ``EmployeeOnboardingRequest.changes``."""
    fields = []
    for name in section.fields:
        old, new = before[name], after[name]
        if old['value'] == new['value'] and name not in item.get('new_files', ()):
            continue
        fields.append({
            'name': name,
            'label': field_label(section.model._meta.get_field(name)),
            'is_file': name in section.file_fields,
            'old': old,
            'new': new,
        })
    return {
        'section': section.key,
        'label': section.label,
        'action': item['action'],
        'object_id': item['object_id'],
        'object_label': label,
        'fields': fields,
    }


def without_blank_sections(changes):
    """
    ``changes`` of a new employee, less the steps that were skipped.

    Those still create a row, as they always have, but it holds nothing but the
    model's defaults and there is nothing in it for the signatories to read.
    """
    def is_blank(change):
        model = SECTIONS[change['section']].model
        for field in change['fields']:
            model_field = model._meta.get_field(field['name'])
            default = model_field.get_default() if model_field.has_default() else None
            if field['is_file'] or field['new']['value'] != _comparable(default):
                return False
        return True

    return [change for change in changes if not is_blank(change)]
