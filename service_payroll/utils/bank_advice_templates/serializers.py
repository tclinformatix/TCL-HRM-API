"""
Validation for bank advice templates and the advices rendered from them.

The block list is validated exhaustively on save rather than defensively at
render time: a template that reaches the database is guaranteed well formed, so
the renderer has no error paths for malformed input and an author finds out
about a mistake while they are still looking at the editor.
"""

from rest_framework import serializers

from report_engine.formatting import NUMBER_FORMATS

from ...models import BankAdvice, BankAdviceLine, BankAdviceTemplate
from . import blocks as block_schema
from . import placeholders as placeholder_lib

#: Blocks whose text may carry placeholders — checked so an author is warned
#: about a typo'd key at save time, not when somebody prints the letter.
PLACEHOLDER_FIELDS = {
    'recipient': ['text'],
    'subject': ['text'],
    'salutation': ['text'],
    'body': ['text'],
    'enclosure': ['text'],
    'note': ['text'],
    'schedule_table': ['heading'],
    'signatory_block': ['closing', 'company_line', 'name', 'designation'],
}

MAX_SPACER_HEIGHT = 200


class BlockListField(serializers.ListField):
    """Validates the whole ordered block list against :mod:`.blocks`."""

    def __init__(self, **kwargs):
        kwargs.setdefault('child', serializers.DictField())
        kwargs.setdefault('allow_empty', True)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        data = super().to_internal_value(data)

        errors, seen, cleaned = [], set(), []
        for index, block in enumerate(data):
            position = f'Block {index + 1}'
            block_type = block.get('type')

            if block_type not in block_schema.BLOCK_SCHEMA:
                errors.append(f'{position}: unknown block type {block_type!r}.')
                continue

            if block_type in block_schema.SINGLETON_BLOCKS:
                if block_type in seen:
                    errors.append(f'{position}: a template may contain only one '
                                  f'{block_type!r} block.')
                    continue
                seen.add(block_type)

            schema = block_schema.BLOCK_SCHEMA[block_type]
            unknown = set(block) - set(schema) - {'type'}
            if unknown:
                errors.append(
                    f'{position}: unknown field(s) {", ".join(sorted(unknown))}.')
                continue

            block_errors = self._validate_fields(position, block_type, block, schema)
            if block_errors:
                errors.extend(block_errors)
                continue

            cleaned.append(block_schema.normalise_block(block))

        if errors:
            raise serializers.ValidationError(errors)
        return cleaned

    def _validate_fields(self, position, block_type, block, schema):
        errors = []
        for key, (expected_type, _) in schema.items():
            if key not in block:
                continue
            value = block[key]
            if expected_type is bool and not isinstance(value, bool):
                errors.append(f'{position}: {key!r} must be true or false.')
            elif expected_type is int and not isinstance(value, int):
                errors.append(f'{position}: {key!r} must be a whole number.')
            elif expected_type is str and not isinstance(value, str):
                errors.append(f'{position}: {key!r} must be text.')
            elif expected_type is list and not isinstance(value, list):
                errors.append(f'{position}: {key!r} must be a list.')

        if errors:
            return errors

        if block_type == 'schedule_table':
            allowed = {key for key, _ in block_schema.SCHEDULE_COLUMNS}
            columns = block.get('columns')
            if columns is not None:
                unknown = [str(key) for key in columns if key not in allowed]
                if unknown:
                    errors.append(f"{position}: {', '.join(sorted(unknown))} "
                                  f"is not a schedule column.")
                elif not columns:
                    errors.append(f'{position}: the schedule needs at least one column.')
                elif len(set(columns)) != len(columns):
                    errors.append(f'{position}: the same column is listed twice.')

        if block_type == 'spacer':
            height = block.get('height', 12)
            if not 0 <= height <= MAX_SPACER_HEIGHT:
                errors.append(f"{position}: 'height' must be between 0 and "
                              f"{MAX_SPACER_HEIGHT} points.")

        for field in PLACEHOLDER_FIELDS.get(block_type, []):
            text = block.get(field)
            if not text:
                continue
            _, missing = placeholder_lib.resolve(text, {})
            if missing:
                errors.append(
                    f"{position}: unknown placeholder(s) "
                    f"{', '.join('{{' + key + '}}' for key in sorted(missing))}. "
                    f"They would render as empty text.")

        return errors


class BankAdviceTemplateSerializer(serializers.ModelSerializer):
    blocks = BlockListField(required=False)
    company_name = serializers.CharField(source='company.name', read_only=True)
    block_count = serializers.SerializerMethodField()

    class Meta:
        model = BankAdviceTemplate
        fields = [
            'id', 'company', 'company_name', 'name', 'description', 'is_default',
            'is_active', 'show_letterhead', 'accent_color', 'body_font_size',
            'number_format', 'blocks', 'block_count', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_block_count(self, obj):
        return len(obj.blocks or [])

    def validate_accent_color(self, value):
        if value and not (value.startswith('#') and len(value) == 7):
            raise serializers.ValidationError(
                "Accent colour must be a 7-character hex value such as '#1f4e79'.")
        return value

    def validate(self, attrs):
        company = attrs.get('company') or getattr(self.instance, 'company', None)
        name = attrs.get('name') or getattr(self.instance, 'name', None)

        clash = BankAdviceTemplate.objects.filter(company=company, name=name)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {'name': f"A bank advice template named '{name}' already exists "
                         f"for this company."})
        return attrs

    def create(self, validated_data):
        # A brand-new template starts from the reference letter rather than empty:
        # an author editing a working document is a far better starting point than
        # an author assembling one from nothing.
        if not validated_data.get('blocks'):
            validated_data['blocks'] = block_schema.default_blocks()
        instance = super().create(validated_data)
        self._settle_default(instance)
        return instance

    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)
        self._settle_default(instance)
        return instance

    @staticmethod
    def _settle_default(instance):
        """One default per company, enforced by demoting the others.

        The model's ``clean()`` raises on a clash, which is right for the admin;
        through the API a user setting a new default plainly means "this one
        instead", so the previous default is stepped down rather than the save
        being refused.
        """
        if not instance.is_default:
            return
        (BankAdviceTemplate.objects
         .filter(company=instance.company, is_default=True)
         .exclude(pk=instance.pk)
         .update(is_default=False))


class DraftBankAdviceTemplateSerializer(serializers.Serializer):
    """
    Validation for an *unsaved* template, used by the editor's live preview.

    The editor previews on every change, so previewing cannot go through save:
    that would write an audit-log entry per keystroke and would 400 on a name
    that clashes only because it is still half-typed. This validates exactly what
    the preview depends on — the block list and the presentation options —
    through the same :class:`BlockListField` the real serializer uses, so a draft
    that previews cleanly is a draft that will save cleanly.
    """

    blocks = BlockListField(required=False)
    accent_color = serializers.CharField(required=False, allow_blank=True)
    body_font_size = serializers.DecimalField(
        max_digits=3, decimal_places=1, required=False)
    show_letterhead = serializers.BooleanField(required=False)
    number_format = serializers.ChoiceField(choices=NUMBER_FORMATS, required=False)
    name = serializers.CharField(required=False, allow_blank=True)

    def build(self, company):
        """An unsaved instance the renderer can read; never saved, never queried."""
        data = self.validated_data
        template = BankAdviceTemplate(
            company=company,
            name=data.get('name') or 'Draft',
            blocks=data.get('blocks') or [],
        )
        for field in ('accent_color', 'body_font_size', 'show_letterhead',
                      'number_format'):
            if data.get(field) not in (None, ''):
                setattr(template, field, data[field])
        return template


class BankAdviceLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = BankAdviceLine
        fields = ['id', 'employee', 'serial', 'employee_name', 'employee_code',
                  'designation', 'account_number', 'project_code', 'amount',
                  'purpose', 'remarks']
        read_only_fields = ['id']


class BankAdviceSerializer(serializers.ModelSerializer):
    lines = serializers.SerializerMethodField()
    company_name = serializers.CharField(source='company.name', read_only=True)
    template_name = serializers.CharField(source='template.name', read_only=True)
    run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    pay_period_name = serializers.CharField(
        source='payroll_run.pay_period.period_name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    employee_count = serializers.IntegerField(read_only=True)
    location_names = serializers.SerializerMethodField()

    class Meta:
        model = BankAdvice
        fields = [
            'id', 'company', 'company_name', 'payroll_run', 'run_name',
            'pay_period_name', 'template', 'template_name', 'reference_no',
            'advice_date', 'bank_name', 'bank_short', 'branch_name', 'branch_city',
            'recipient_designation', 'company_account_no', 'erp_bank_account_id',
            'signatory_name', 'signatory_designation', 'purpose', 'locations',
            'location_names', 'total_amount', 'amount_in_words', 'status',
            'status_display', 'notes', 'disbursement_batch_seq', 'employee_count',
            'issued_at', 'lines', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'payroll_run', 'total_amount',
                            'amount_in_words', 'issued_at', 'disbursement_batch_seq',
                            'created_at', 'updated_at']
        # DRF derives a UniqueTogetherValidator from ``('company', 'reference_no')``
        # and refuses to build the serializer at all while `company` is read-only —
        # it has no value to check the pair against. Company is fixed at generation
        # and must stay read-only, so the pair is checked in `validate_reference_no`
        # against the instance's own company instead.
        validators = []

    def get_location_names(self, obj):
        return obj.location_names()

    def get_lines(self, obj):
        """The schedule, with how much of each line has been paid under this letter.

        ``remaining`` is what a batch paying this advice would pay now; a ``settled``
        line pays nothing more. Computed once for the advice, not per line.
        """
        from .generation import line_progress

        progress = line_progress(obj)
        rows = BankAdviceLineSerializer(obj.lines.all(), many=True).data
        for row in rows:
            entry = progress.get(row['employee'])
            if entry is None:
                continue
            row['amount_paid'] = str(entry['paid'])
            row['remaining'] = str(entry['remaining'])
            row['settled'] = entry['settled']
        return rows

    def validate_reference_no(self, value):
        reference = (value or '').strip()
        if not reference:
            raise serializers.ValidationError(
                'A bank advice needs a reference number — it is what the bank '
                'quotes back when it queries the letter.')
        company_id = getattr(self.instance, 'company_id', None)
        clash = BankAdvice.objects.filter(company_id=company_id,
                                          reference_no=reference)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                f"Reference number '{reference}' is already used by another advice "
                f"for this company.")
        return reference


class BankAdviceListSerializer(serializers.ModelSerializer):
    """The list page — everything but the schedule.

    A company generates one advice per location per month, so a year's listing is
    already hundreds of rows; serialising every employee line into each of them
    would make the list slower than the document it links to.
    """

    company_name = serializers.CharField(source='company.name', read_only=True)
    run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    pay_period_name = serializers.CharField(
        source='payroll_run.pay_period.period_name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    employee_count = serializers.SerializerMethodField()
    location_names = serializers.SerializerMethodField()

    class Meta:
        model = BankAdvice
        fields = ['id', 'company', 'company_name', 'payroll_run', 'run_name',
                  'pay_period_name', 'reference_no', 'advice_date', 'bank_name',
                  'branch_name', 'purpose', 'total_amount', 'status',
                  'status_display', 'employee_count', 'location_names',
                  'created_at']

    def get_employee_count(self, obj):
        # Annotated by the viewset's queryset; the property is the fallback for a
        # single instance serialised outside it.
        return getattr(obj, 'line_count', None) or obj.employee_count

    def get_location_names(self, obj):
        return obj.location_names()
