"""Turns the HTTP requests that used to change an employee into onboarding requests."""

import json

from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from employee.models import EmployeeBasicInformation, EmployeeOnboardingRequest
from manage_permissions.manage_permission_decorators import check_user_permission
from service_payroll.models import EmployeeSalaryStructure
from system_manager.utils.private_user_data import PrivateUserData

from .runner import OperationError
from .sections import (
    CREATE,
    DELETE,
    PROFILE_HANDLER,
    SALARY_PAGE_HANDLER,
    SECTIONS,
    UPDATE,
    operation,
    operations_from_form,
)
from .service import explain, resubmit, submit

SENT_MESSAGE = 'Sent for approval. The change takes effect once it is approved.'


def _json_list(value, name):
    if value in (None, ''):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValidationError(f'`{name}` is not valid JSON.')
    if not isinstance(value, list):
        raise ValidationError(f'`{name}` must be a list.')
    return value


class OnboardingSubmission:

    def __init__(self, request):
        self.request = request

    def _response(self, request_obj, message=SENT_MESSAGE):
        return {
            'success': True,
            'message': message,
            'onboarding_request_id': request_obj.pk,
            'employee_id': request_obj.employee_code,
            'status': request_obj.status,
        }

    def _check_access(self, employee):
        PrivateUserData.can_action(
            self.request, employee.employee_company_id, employee.employee_working_location_id)

    def _submit(self, **kwargs):
        return self._response(submit(
            user=self.request.user, actor_request=self.request, **kwargs))

    # ── New employees ────────────────────────────────────────────────────────

    def _new_employee_operations(self):
        data = self.request.data
        PrivateUserData.can_action(
            self.request, data.get('employee_company'), data.get('employee_working_location'))
        contacts = _json_list(data.get('emergency_contacts'), 'emergency_contacts')
        return operations_from_form(data, contacts)

    @staticmethod
    def _tell_which_step(error):
        return ValidationError(explain(error))

    def create_employee(self):
        operations, files = self._new_employee_operations()
        try:
            return self._submit(
                source=EmployeeOnboardingRequest.SOURCE_ADD_EMPLOYEE,
                operations=operations, files=files,
                employee_code=self.request.data.get('employee_id'),
            )
        except OperationError as error:
            raise self._tell_which_step(error)

    def create_basic_information(self):
        """A new employee with nothing but the basic block."""
        data = self.request.data
        PrivateUserData.can_action(
            self.request, data.get('employee_company'), data.get('employee_working_location'))
        values, files = SECTIONS['basic_information'].clean(data)
        return self._submit(
            source=EmployeeOnboardingRequest.SOURCE_ADD_EMPLOYEE,
            operations=[operation('basic_information', CREATE, values)],
            files={(0, name): uploaded for name, uploaded in files.items()},
            employee_code=data.get('employee_id'),
        )

    def resubmit(self, pk):
        operations, files = self._new_employee_operations()
        try:
            request_obj = resubmit(
                pk, user=self.request.user, actor_request=self.request,
                employee_code=self.request.data.get('employee_id'),
                operations=operations, files=files,
                removed_documents=_json_list(
                    self.request.data.get('removed_documents'), 'removed_documents'),
            )
        except OperationError as error:
            raise self._tell_which_step(error)
        return self._response(request_obj, 'Resubmitted for approval.')

    # ── Existing employees ───────────────────────────────────────────────────

    def _employee(self, employee_code):
        if not employee_code:
            raise ValidationError({'employee_id': ['Employee ID is required.']})
        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_code)
        self._check_access(employee)
        return employee

    def _employee_of(self, section, action, pk):
        """The employee an endpoint is about: named in the URL, the payload or the row."""
        if action == CREATE:
            data = self.request.data
            return self._employee(data.get('employee_id') or data.get('employee'))
        if section.keyed_by_record:
            row = get_object_or_404(section.model, pk=pk)
            return self._employee(getattr(row, section.employee_field).employee_id)
        get_object_or_404(section.model, **{section.employee_field: pk})
        return self._employee(pk)

    def change(self, section_key, action, pk=None):
        """One block of the employee profile."""
        section = SECTIONS[section_key]
        employee = self._employee_of(section, action, pk)
        data, files = ({}, {}) if action == DELETE else section.clean(self.request.data)
        object_id = int(pk) if section.keyed_by_record and action != CREATE else None
        return self._submit(
            source=EmployeeOnboardingRequest.SOURCE_EMPLOYEE_PROFILE,
            operations=[operation(section_key, action, data, object_id, PROFILE_HANDLER)],
            files={(0, name): uploaded for name, uploaded in files.items()},
            employee=employee,
        )

    def change_salary_assignment(self, action, pk=None):
        """The Employee Salary Structures page, whose rows are keyed by assignment."""
        section = SECTIONS['salary_structure']
        if action == CREATE:
            employee = self._employee(self.request.data.get('employee'))
        else:
            assignment = get_object_or_404(EmployeeSalaryStructure.objects.select_related('employee'), pk=pk)
            employee = assignment.employee
            self._check_access(employee)
        data, files = ({}, {}) if action == DELETE else section.clean(self.request.data)
        return self._submit(
            source=EmployeeOnboardingRequest.SOURCE_SALARY_STRUCTURES,
            operations=[operation(
                section.key, action, data, None if action == CREATE else int(pk), SALARY_PAGE_HANDLER)],
            files={(0, name): uploaded for name, uploaded in files.items()},
            employee=employee,
        )

    def submit_changes(self):
        """
        Several blocks of one employee as a single request, for a tab that edits more
        than one. ``operations`` is a JSON list of ``{section, action, object_id, data}``
        and a file is posted as ``<operation index>.<field name>``.
        """
        employee = self._employee(self.request.data.get('employee_id'))
        operations, files = [], {}
        for index, item in enumerate(_json_list(self.request.data.get('operations'), 'operations')):
            section = SECTIONS.get(item.get('section')) if isinstance(item, dict) else None
            action = item.get('action') if section else None
            if section is None or action not in (CREATE, UPDATE, DELETE):
                raise ValidationError('Each operation needs a known `section` and `action`.')
            if section.key == 'basic_information' and action != UPDATE:
                raise ValidationError('Basic Information can only be updated here.')
            self._check_may(action)

            object_id = item.get('object_id') if section.keyed_by_record and action != CREATE else None
            if section.keyed_by_record and action != CREATE:
                row = get_object_or_404(section.model, pk=object_id)
                if getattr(row, section.employee_field).employee_id != employee.employee_id:
                    raise ValidationError(f'{section.label} does not belong to this employee.')

            source = dict(item.get('data') or {})
            for name in section.file_fields:
                uploaded = self.request.FILES.get(f'{index}.{name}')
                if uploaded is not None:
                    source[name] = uploaded
            data, section_files = ({}, {}) if action == DELETE else section.clean(source)
            operations.append(operation(section.key, action, data, object_id))
            files.update({(index, name): uploaded for name, uploaded in section_files.items()})
        if not operations:
            raise ValidationError('`operations` must be a non-empty list.')
        return self._submit(
            source=EmployeeOnboardingRequest.SOURCE_EMPLOYEE_PROFILE,
            operations=operations, files=files, employee=employee,
        )

    def _check_may(self, action):
        """The endpoint is guarded by `employee: update`; the other actions need their own."""
        user = self.request.user
        if action == UPDATE or user.is_superuser:
            return
        profile = getattr(user, 'employee_profile', None)
        if not check_user_permission(
                user, 'employee', action, getattr(profile, 'employee_company_id', None)):
            raise ValidationError(f'You do not have permission to {action} employee information.')
