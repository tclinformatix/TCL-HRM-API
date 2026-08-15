"""
Validation for application templates.

The block list is validated exhaustively on save rather than defensively at
render time: a template that reaches the database is guaranteed well formed, so
the renderer has no error paths for malformed input and an author finds out
about a mistake while they are still looking at the editor.
"""

from rest_framework import serializers

from ...models import ApplicationTemplate
from . import blocks as block_schema
from . import placeholders as placeholder_lib

#: Blocks whose text may carry placeholders — checked so an author is warned
#: about a typo'd key at save time, not when somebody prints the document.
PLACEHOLDER_FIELDS = {
    'ref_date': ['ref_format'],
    'recipient': ['text'],
    'subject': ['text'],
    'salutation': ['text'],
    'body': ['text'],
    'declaration': ['text'],
    'note': ['text'],
}

ALIGN_CHOICES = ('left', 'center', 'right')
MAX_HISTORY_LIMIT = 50
MAX_SPACER_HEIGHT = 200


class BlockListField(serializers.ListField):
    """Validates the whole ordered block list against :mod:`.blocks`."""

    def __init__(self, **kwargs):
        kwargs.setdefault('child', serializers.DictField())
        kwargs.setdefault('allow_empty', True)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        data = super().to_internal_value(data)
        module = self.parent.initial_data.get('module') if self.parent else None
        if not module and self.parent and self.parent.instance:
            module = self.parent.instance.module

        errors, seen, cleaned = [], set(), []
        for index, block in enumerate(data):
            position = f'Block {index + 1}'
            block_type = block.get('type')

            if block_type not in block_schema.BLOCK_SCHEMA:
                errors.append(f'{position}: unknown block type {block_type!r}.')
                continue

            if block_type in block_schema.SINGLETON_BLOCKS:
                if block_type in seen:
                    errors.append(
                        f'{position}: a template may contain only one '
                        f'{block_type!r} block.')
                    continue
                seen.add(block_type)

            # A loan template asking for advance_history is far more often a
            # copy-paste from the other module than a deliberate choice.
            if module and block_type in block_schema.MODULE_HISTORY_BLOCK.values():
                expected = block_schema.MODULE_HISTORY_BLOCK.get(module)
                if block_type != expected:
                    errors.append(
                        f'{position}: {block_type!r} does not belong on a '
                        f'{module} template; use {expected!r}.')
                    continue

            schema = block_schema.BLOCK_SCHEMA[block_type]
            unknown = set(block) - set(schema) - {'type'}
            if unknown:
                errors.append(
                    f'{position}: unknown field(s) {", ".join(sorted(unknown))}.')
                continue

            block_errors = self._validate_fields(position, block_type, block, schema, module)
            if block_errors:
                errors.extend(block_errors)
                continue

            cleaned.append(block_schema.normalise_block(block))

        if errors:
            raise serializers.ValidationError(errors)
        return cleaned

    def _validate_fields(self, position, block_type, block, schema, module):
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

        if block_type == 'letterhead' and block.get('align', 'center') not in ALIGN_CHOICES:
            errors.append(f"{position}: 'align' must be one of "
                          f"{', '.join(ALIGN_CHOICES)}.")

        if block_type in ('loan_history', 'advance_history'):
            limit = block.get('limit', 10)
            if not 1 <= limit <= MAX_HISTORY_LIMIT:
                errors.append(f"{position}: 'limit' must be between 1 and "
                              f"{MAX_HISTORY_LIMIT}.")

        if block_type == 'spacer':
            height = block.get('height', 12)
            if not 0 <= height <= MAX_SPACER_HEIGHT:
                errors.append(f"{position}: 'height' must be between 0 and "
                              f"{MAX_SPACER_HEIGHT} points.")

        if block_type == 'request_details' and module:
            allowed = {key for key, _ in
                       block_schema.REQUEST_DETAIL_FIELDS.get(module, [])}
            unknown = set(block.get('fields') or []) - allowed
            if unknown:
                errors.append(f"{position}: {', '.join(sorted(unknown))} "
                              f"is not a {module} request field.")

        if block_type == 'salary_context':
            allowed = {key for key, _ in block_schema.SALARY_CONTEXT_FIELDS}
            unknown = set(block.get('fields') or []) - allowed
            if unknown:
                errors.append(f"{position}: {', '.join(sorted(unknown))} "
                              f"is not a salary field.")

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


class ApplicationTemplateSerializer(serializers.ModelSerializer):
    blocks = BlockListField(required=False)
    module_display = serializers.CharField(source='get_module_display', read_only=True)
    company_name = serializers.CharField(source='company.name', read_only=True)
    block_count = serializers.SerializerMethodField()

    class Meta:
        model = ApplicationTemplate
        fields = [
            'id', 'company', 'company_name', 'module', 'module_display', 'name',
            'description', 'is_default', 'is_active', 'show_company_logo',
            'show_letterhead', 'accent_color', 'body_font_size', 'blocks',
            'block_count', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_block_count(self, obj):
        return len(obj.blocks or [])

    def validate_accent_color(self, value):
        if value and not (value.startswith('#') and len(value) == 7):
            raise serializers.ValidationError(
                "Accent colour must be a 7-character hex value such as '#4f46e5'.")
        return value

    def validate(self, attrs):
        company = attrs.get('company') or getattr(self.instance, 'company', None)
        module = attrs.get('module') or getattr(self.instance, 'module', None)
        name = attrs.get('name') or getattr(self.instance, 'name', None)

        clash = ApplicationTemplate.objects.filter(
            company=company, module=module, name=name)
        if self.instance:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(
                {'name': f"A {module} template named '{name}' already exists for "
                         f"this company."})
        return attrs

    def create(self, validated_data):
        # A brand-new template starts from the built-in blocks rather than empty:
        # an author editing a working document is a far better starting point
        # than an author assembling one from nothing.
        if not validated_data.get('blocks'):
            validated_data['blocks'] = block_schema.default_blocks(
                validated_data['module'])
        instance = super().create(validated_data)
        self._settle_default(instance)
        return instance

    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)
        self._settle_default(instance)
        return instance

    @staticmethod
    def _settle_default(instance):
        """One default per (company, module), enforced by demoting the others.

        The model's ``clean()`` raises on a clash, which is right for the admin;
        through the API a user setting a new default plainly means "this one
        instead", so the previous default is stepped down rather than the save
        being refused.
        """
        if not instance.is_default:
            return
        (ApplicationTemplate.objects
         .filter(company=instance.company, module=instance.module, is_default=True)
         .exclude(pk=instance.pk)
         .update(is_default=False))


class DraftTemplateSerializer(serializers.Serializer):
    """
    Validation for an *unsaved* template, used by the editor's live preview.

    The editor previews on every change, so previewing cannot go through save:
    that would write an audit-log entry per keystroke and would 400 on a name
    that clashes only because it is still half-typed. This validates exactly
    what the preview depends on — the module and the block list — through the
    same :class:`BlockListField` the real serializer uses, so a draft that
    previews cleanly is a draft that will save cleanly.
    """

    module = serializers.ChoiceField(
        choices=[choice[0] for choice in ApplicationTemplate.MODULE_CHOICES])
    blocks = BlockListField(required=False)
    accent_color = serializers.CharField(required=False, allow_blank=True)
    body_font_size = serializers.DecimalField(
        max_digits=3, decimal_places=1, required=False)
    show_company_logo = serializers.BooleanField(required=False)
    show_letterhead = serializers.BooleanField(required=False)
    name = serializers.CharField(required=False, allow_blank=True)

    def build(self, company):
        """An unsaved instance the renderer can read; never saved, never queried."""
        data = self.validated_data
        template = ApplicationTemplate(
            company=company,
            module=data['module'],
            name=data.get('name') or 'Draft',
            blocks=data.get('blocks') or [],
        )
        for field in ('accent_color', 'body_font_size',
                      'show_company_logo', 'show_letterhead'):
            if data.get(field) not in (None, ''):
                setattr(template, field, data[field])
        return template
