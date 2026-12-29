import logging

from rest_framework import serializers

from employee.models import EmployeeOnboardingRequest
from employee.serializer.employee_serializer.base_serializer import FileURLMixin
from salary_appraisal.serializers.common import SignatoryReadMixin

logger = logging.getLogger(__name__)

# Must match TASK_TYPE in utils_employee_onboarding/service.py
SIGNATORY_TASK_TYPE = 'employee_onboarding'

_SUMMARY_FIELDS = [
    'id', 'request_type', 'source', 'source_display', 'status',
    'employee_code', 'employee_name', 'company',
    'sections', 'submitted_by_name', 'submitted_at', 'resubmitted_at',
    'is_sent', 'routing_error', 'apply_error',
]


class EmployeeOnboardingRequestListSerializer(serializers.ModelSerializer):

    source_display = serializers.CharField(source='get_source_display', read_only=True)
    sections = serializers.SerializerMethodField()
    is_sent = serializers.SerializerMethodField()
    awaiting_me = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeOnboardingRequest
        fields = [*_SUMMARY_FIELDS, 'awaiting_me']

    def get_sections(self, obj):
        return list(dict.fromkeys(change['label'] for change in obj.changes))

    def get_is_sent(self, obj):
        return obj.routed_at is not None

    def get_awaiting_me(self, obj):
        return obj.pk in self.context.get('awaiting_me', ())


class EmployeeOnboardingRequestDetailSerializer(FileURLMixin, SignatoryReadMixin,
                                                serializers.ModelSerializer):

    signatory_task_type = SIGNATORY_TASK_TYPE

    source_display = serializers.CharField(source='get_source_display', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True)
    working_location_name = serializers.CharField(
        source='working_location.name', read_only=True, default=None)
    sections = serializers.SerializerMethodField()
    is_sent = serializers.SerializerMethodField()
    employee_exists = serializers.SerializerMethodField()
    bulk_file_name = serializers.CharField(
        source='bulk_job.original_filename', read_only=True, default=None)
    changes = serializers.SerializerMethodField()
    form = serializers.SerializerMethodField()
    documents = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()
    can_resend = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeOnboardingRequest
        fields = [
            *_SUMMARY_FIELDS, 'company_name', 'working_location_name', 'employee_exists',
            'bulk_file_name', 'decided_by_name', 'decided_at', 'decision_comment',
            'changes', 'form', 'documents', 'can_resubmit', 'can_resend',
            'signatory_details', 'signatory_history',
        ]

    def signatory_status(self, obj):
        # Nothing to ask ERP about a request it never received.
        return obj.status if obj.routed_at else None

    def get_sections(self, obj):
        return list(dict.fromkeys(change['label'] for change in obj.changes))

    def get_is_sent(self, obj):
        return obj.routed_at is not None

    def get_employee_exists(self, obj):
        return obj.employee_id is not None

    def get_can_resubmit(self, obj):
        return (obj.request_type == EmployeeOnboardingRequest.TYPE_NEW
                and obj.status == EmployeeOnboardingRequest.STATUS_REJECTED)

    def get_can_resend(self, obj):
        return (obj.status == EmployeeOnboardingRequest.STATUS_PENDING
                and (obj.routed_at is None or bool(obj.apply_error)))

    def get_documents(self, obj):
        return [
            {
                'id': document.pk,
                'operation_index': document.operation_index,
                'field_name': document.field_name,
                'name': document.original_name,
                'url': self.build_file_url(document.file),
            }
            for document in obj.documents.all()
        ]

    def get_form(self, obj):
        """The Add Employee form's values, to edit a rejected request."""
        if not self.get_can_resubmit(obj):
            return None
        from employee.utils.utils_employee_onboarding.sections import form_from_operations
        return {'employee_id': obj.employee_code, **form_from_operations(obj.operations)}

    def get_changes(self, obj):
        """
        What was requested, field by field, with a link for every file. The stored
        values are the ones seen at submission, not today's.
        """
        documents = {
            (document['operation_index'], document['field_name']): document
            for document in self.get_documents(obj)
        }
        return [
            {
                **change,
                'fields': [
                    {
                        'name': field['name'],
                        'label': field['label'],
                        'is_file': field['is_file'],
                        'old': field['old']['display'],
                        'new': field['new']['display'],
                        **(self._file_links(obj, change, field, documents) if field['is_file'] else {}),
                    }
                    for field in change['fields']
                ],
            }
            for change in obj.changes
        ]

    def _file_links(self, obj, change, field, documents):
        document = documents.get((change['index'], field['name']))
        links = {
            'new_url': document['url'] if document else None,
            'new_name': document['name'] if document else None,
            'old_url': None,
        }
        stored_name = field['old']['value']
        # A replaced file is deleted once the change is applied.
        if stored_name and obj.status != EmployeeOnboardingRequest.STATUS_APPROVED:
            from employee.utils.utils_employee_onboarding.sections import SECTIONS
            section = SECTIONS[change['section']]
            current = section.find(obj.employee_code, change['object_id'])
            stored = getattr(current, field['name'], None) if current else None
            if stored and stored.name == stored_name:
                links['old_url'] = self.build_file_url(stored)
        return links
