import logging

from business_company.models import CompanyDepartment, CompanyLocation, DepartmentType
from business_company.serializer.company_department_serializer import (
    CompanyDepartmentCreateSerializer,
)
from bulk_operations.registry import register_spec
from bulk_operations.utils.audit import log_bulk_action
from bulk_operations.spec import (
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)

logger = logging.getLogger(__name__)

FEATURE = 'company-department'


class CompanyDepartmentBulkUploadSpec(BulkUploadSpec):
    key = 'company-department'
    feature = FEATURE
    label = 'Department'
    description = 'Create company departments — one row per department.'

    instructions = (
        'Department Name, Department ID Prefix, and Department Type are required.',
        'Department ID Prefix must be a non-negative whole number (e.g. 0, 10, 20).',
        'Location, Parent Department, and Department Type can be chosen from dropdowns / references.',
        'Department Type accepts comma-separated types (e.g. "HR & Admin, Operations").',
        'Duplicate department names within the same company are not allowed.',
    )

    unique_within_file = (('name',),)

    columns = (
        ColumnSpec('name', 'Department Name', KIND_TEXT, required=True, width=28),
        ColumnSpec('department_id_prefix', 'ID Prefix', KIND_TEXT, required=True, width=16, default='0'),
        ColumnSpec('location', 'Location', KIND_LOOKUP, reference='locations', width=24),
        ColumnSpec('parent_department', 'Parent Department', KIND_LOOKUP, reference='parent_departments', width=24),
        ColumnSpec('department_type', 'Department Type', KIND_LOOKUP, required=True, reference='department_types', width=26),
        ColumnSpec('description', 'Description', KIND_TEXT, width=36),
    )

    references = (
        ReferenceSpec(
            'locations', 'Ref - Locations', columns=('name',),
            loader=lambda ctx: (
                {'name': loc.name}
                for loc in CompanyLocation.objects.filter(company=ctx.company).order_by('name')
            ),
        ),
        ReferenceSpec(
            'parent_departments', 'Ref - Parent Departments', columns=('name',),
            loader=lambda ctx: (
                {'name': d.name}
                for d in CompanyDepartment.objects.filter(company=ctx.company).order_by('name')
            ),
        ),
        ReferenceSpec(
            'department_types', 'Ref - Department Types', columns=('name',),
            loader=lambda ctx: (
                {'name': dt.department_type}
                for dt in DepartmentType.objects.filter(company=ctx.company).order_by('department_type')
            ),
        ),
    )

    def sample_row(self, ctx):
        department_type = DepartmentType.objects.filter(company=ctx.company).order_by('department_type').first()
        return {
            'name': 'Software Engineering',
            'department_id_prefix': '10',
            'department_type': department_type.department_type if department_type else '',
            'description': 'Product development and engineering team',
        }

    # ── Lookup helper caches ─────────────────────────────────────────────────

    def _lookup_map(self, ctx, cache_key, model, name_field):
        cache = ctx.cache.setdefault('_dept_lookup_maps', {})
        if cache_key not in cache:
            cache[cache_key] = {
                str(getattr(obj, name_field)).strip().lower(): obj
                for obj in model.objects.filter(company=ctx.company)
            }
        return cache[cache_key]

    def _resolve(self, ctx, row, errors):
        resolved = {
            'location': None,
            'parent_department': None,
            'department_type_ids': [],
        }

        # Location lookup
        loc_val = (row.get('location') or '').strip()
        if loc_val:
            locs = self._lookup_map(ctx, 'locations', CompanyLocation, 'name')
            match = locs.get(loc_val.lower())
            if not match:
                errors.add(f'Unknown location "{loc_val}".', 'location')
            else:
                resolved['location'] = match

        # Parent Department lookup
        parent_val = (row.get('parent_department') or '').strip()
        if parent_val:
            parents = self._lookup_map(ctx, 'departments', CompanyDepartment, 'name')
            match = parents.get(parent_val.lower())
            if not match:
                errors.add(f'Unknown parent department "{parent_val}".', 'parent_department')
            else:
                resolved['parent_department'] = match

        # Department Type lookup (supports single or comma-separated)
        dt_val = (row.get('department_type') or '').strip()
        if dt_val:
            dt_map = self._lookup_map(ctx, 'department_types', DepartmentType, 'department_type')
            type_names = [t.strip() for t in dt_val.split(',') if t.strip()]
            for t_name in type_names:
                match = dt_map.get(t_name.lower())
                if not match:
                    errors.add(f'Unknown department type "{t_name}".', 'department_type')
                else:
                    resolved['department_type_ids'].append(match.pk)

        return resolved

    def validate_row(self, ctx, row, errors):
        name = (row.get('name') or '').strip()
        if not name:
            errors.add('Department Name is required.', 'name')
            return row

        prefix = str(row.get('department_id_prefix') or '').strip()
        if not prefix:
            errors.add('Department ID prefix is required.', 'department_id_prefix')
        elif not prefix.isdigit():
            errors.add('Department ID prefix must be a non-negative integer.', 'department_id_prefix')

        existing = CompanyDepartment.objects.filter(company=ctx.company, name__iexact=name).first()
        if existing:
            errors.add(f'A department with name "{name}" already exists in this company.', 'name')

        resolved = self._resolve(ctx, row, errors)
        if not errors and not resolved['department_type_ids']:
            errors.add('Department Type is required.', 'department_type')
        if errors:
            return row

        payload = {
            'company': ctx.company.pk if ctx.company else None,
            'name': name,
            'department_id_prefix': prefix or '0',
            'location': resolved['location'].pk if resolved['location'] else None,
            'parent_department': resolved['parent_department'].pk if resolved['parent_department'] else None,
            'department_type': resolved['department_type_ids'],
            'description': row.get('description') or '',
        }

        serializer = CompanyDepartmentCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)

        return row

    def commit_row(self, ctx, normalized):
        name = (normalized.get('name') or '').strip()
        prefix = str(normalized.get('department_id_prefix') or '0').strip()
        if not prefix:
            prefix = '0'

        from bulk_operations.spec import RowErrors
        errors = RowErrors()
        resolved = self._resolve(ctx, normalized, errors)
        if not errors and not resolved['department_type_ids']:
            errors.add('Department Type is required.', 'department_type')
        if errors:
            raise ValueError('; '.join(e['message'] for e in errors))

        payload = {
            'company': ctx.company.pk,
            'name': name,
            'department_id_prefix': prefix,
            'location': resolved['location'].pk if resolved['location'] else None,
            'parent_department': resolved['parent_department'].pk if resolved['parent_department'] else None,
            'department_type': resolved['department_type_ids'],
            'description': normalized.get('description') or '',
        }

        serializer = CompanyDepartmentCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        if ctx.job is not None:
            log_bulk_action(ctx.job, 'CREATE', instance, changes=dict(serializer.data), record_id=instance.pk)
        return instance, instance.name


department_bulk_spec = register_spec(CompanyDepartmentBulkUploadSpec())
