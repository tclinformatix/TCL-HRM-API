import logging

from business_company.models import Designation
from business_company.serializer.company_designation_serializer import (
    CompanyDesignationCreateSerializer,
)
from bulk_operations.registry import register_spec
from bulk_operations.utils.audit import log_bulk_action
from bulk_operations.spec import (
    KIND_BOOL,
    KIND_INT,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
)

logger = logging.getLogger(__name__)

FEATURE = 'designation'


class DesignationBulkUploadSpec(BulkUploadSpec):
    key = 'designation'
    feature = FEATURE
    label = 'Designation'
    description = 'Create designations — one row per designation.'

    instructions = (
        'Title is required.',
        'Designation Weight should be a non-negative whole number (e.g. 0, 1, 2).',
        'Is Management and Is Executive accept Yes/No or True/False.',
        'If a designation with the same title already exists in the company, an error will be flagged.',
    )

    unique_within_file = (('title',),)

    columns = (
        ColumnSpec('title', 'Designation Title', KIND_TEXT, required=True, width=28),
        ColumnSpec('description', 'Description', KIND_TEXT, width=36),
        ColumnSpec('designation_weight', 'Weight', KIND_INT, width=16, default=0),
        ColumnSpec('is_management', 'Is Management', KIND_BOOL, width=16, default=False),
        ColumnSpec('is_executive', 'Is Executive', KIND_BOOL, width=16, default=False),
    )

    def sample_row(self, ctx):
        return {
            'title': 'Senior Software Engineer',
            'description': 'Responsible for core software development',
            'designation_weight': 10,
            'is_management': False,
            'is_executive': False,
        }

    def validate_row(self, ctx, row, errors):
        title = (row.get('title') or '').strip()
        if not title:
            errors.add('Designation Title is required.', 'title')
            return row

        weight = row.get('designation_weight')
        if weight is not None and weight < 0:
            errors.add('Designation weight must be a non-negative integer.', 'designation_weight')

        existing = Designation.objects.filter(company=ctx.company, title__iexact=title).first()
        if existing:
            errors.add(f'A designation with title "{title}" already exists in this company.', 'title')

        payload = {
            'company': ctx.company.pk if ctx.company else None,
            'title': title,
            'description': row.get('description') or '',
            'designation_weight': weight if weight is not None else 0,
            'is_management': bool(row.get('is_management', False)),
            'is_executive': bool(row.get('is_executive', False)),
        }

        serializer = CompanyDesignationCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)

        return row

    def commit_row(self, ctx, normalized):
        title = (normalized.get('title') or '').strip()
        weight = normalized.get('designation_weight')
        if weight is None:
            weight = 0

        payload = {
            'company': ctx.company.pk,
            'title': title,
            'description': normalized.get('description') or '',
            'designation_weight': weight,
            'is_management': bool(normalized.get('is_management', False)),
            'is_executive': bool(normalized.get('is_executive', False)),
        }

        serializer = CompanyDesignationCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        if ctx.job is not None:
            log_bulk_action(ctx.job, 'CREATE', instance, changes=dict(serializer.data), record_id=instance.pk)
        return instance, instance.title


designation_bulk_spec = register_spec(DesignationBulkUploadSpec())
