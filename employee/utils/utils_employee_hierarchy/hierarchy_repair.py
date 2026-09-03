"""
The one implementation of "make the hierarchy table satisfy its own constraints".

Shared verbatim by the 0037 data migration and the `audit_hierarchy_integrity`
management command, so that what you inspect with `--dry-run` is exactly what the
migration will do -- not a second implementation that drifts from it.

Both callers pass the model class in (`apps.get_model(...)` from the migration, the
real class from the command) because a data migration must not import live models.
"""

from django.db.models import F
from django.utils import timezone

PLAN_KEYS = ('company_backfill', 'self_reporting', 'duplicate_level', 'duplicate_manager', 'primary')


def build_repair_plan(hierarchy_model):
    """
    Work out every row that has to change, without changing anything.

    Returns a dict keyed by `PLAN_KEYS`, each holding per-row dicts describing the
    intended change. The ordering below is load bearing rather than incidental:
    de-duplication runs before the primary pass, because which row survives
    de-duplication decides which row is eligible to become primary.
    """
    plan = {key: [] for key in PLAN_KEYS}

    # 1. Backfill the denormalised company from the employee.
    for row in hierarchy_model.objects.filter(company__isnull=True).select_related('employee'):
        company_id = row.employee.employee_company_id
        if company_id is not None:
            plan['company_backfill'].append({'id': row.id, 'company_id': company_id})

    # 2. Self-reporting rows. The check constraint is unconditional -- it applies to
    #    inactive rows too -- so deactivating alone would not satisfy it; the manager
    #    has to be cleared. The row is kept rather than deleted so that the fact it
    #    once existed stays visible.
    self_reporting_ids = set()
    for row in hierarchy_model.objects.filter(employee=F('manager')).values('id', 'employee_id'):
        plan['self_reporting'].append(row)
        self_reporting_ids.add(row['id'])

    # 3+4. Duplicate active rows. Lowest id wins: it is the earliest-created row and
    #      so the one other records are most likely to have been reasoned against.
    #      Everything after it is deactivated.
    active_rows = list(
        hierarchy_model.objects.filter(is_active=True).order_by('id').values(
            'id', 'employee_id', 'manager_id', 'hierarchy_level',
        )
    )

    seen_levels = set()
    seen_managers = set()
    deactivating = set(self_reporting_ids)

    for row in active_rows:
        if row['id'] in self_reporting_ids:
            continue

        level_key = (row['employee_id'], row['hierarchy_level'])
        if level_key in seen_levels:
            plan['duplicate_level'].append(row)
            deactivating.add(row['id'])
            continue
        seen_levels.add(level_key)

        if row['manager_id'] is not None:
            manager_key = (row['employee_id'], row['manager_id'])
            if manager_key in seen_managers:
                plan['duplicate_manager'].append(row)
                deactivating.add(row['id'])
                continue
            seen_managers.add(manager_key)

    # 5. Primary flag: among an employee's surviving active rows, the lowest level
    #    is the line manager of record. A row with no manager cannot be one.
    best_per_employee = {}
    for row in active_rows:
        if row['id'] in deactivating or row['manager_id'] is None:
            continue
        current = best_per_employee.get(row['employee_id'])
        if current is None or (row['hierarchy_level'], row['id']) < (current['hierarchy_level'], current['id']):
            best_per_employee[row['employee_id']] = row

    already_primary = set(
        hierarchy_model.objects.filter(is_active=True, is_primary=True).values_list('id', flat=True)
    )
    should_be_primary = {row['id'] for row in best_per_employee.values()}

    for row in best_per_employee.values():
        if row['id'] not in already_primary:
            plan['primary'].append({'id': row['id'], 'employee_id': row['employee_id'], 'set': True})
    for row_id in sorted(already_primary - should_be_primary):
        plan['primary'].append({'id': row_id, 'employee_id': None, 'set': False})

    return plan


def apply_repair_plan(hierarchy_model, plan, log_model=None):
    """
    Apply a plan from `build_repair_plan`, writing one audit row per deactivation
    when `log_model` is given, so the cleanup is answerable afterwards rather than
    silent.
    """
    audit_rows = []

    def note(record_id, operation, changes):
        if log_model is None:
            return
        audit_rows.append(log_model(
            user=None,
            user_display_name='System (hierarchy integrity repair)',
            action='UPDATE',
            operation=operation,
            model_name='EmployeeReportingHierarchy',
            record_id=str(record_id),
            timestamp=timezone.now(),
            changes=changes,
        ))

    for entry in plan['company_backfill']:
        hierarchy_model.objects.filter(id=entry['id']).update(company_id=entry['company_id'])

    for entry in plan['self_reporting']:
        hierarchy_model.objects.filter(id=entry['id']).update(manager=None, is_active=False)
        note(entry['id'], 'HIERARCHY_REPAIR_SELF_REPORTING', {
            'reason': 'Employee was recorded as their own manager',
            'is_active': [True, False],
        })

    for entry in plan['duplicate_level']:
        hierarchy_model.objects.filter(id=entry['id']).update(is_active=False)
        note(entry['id'], 'HIERARCHY_REPAIR_DUPLICATE_LEVEL', {
            'reason': (f"Duplicate active hierarchy_level {entry['hierarchy_level']} "
                       f"for employee {entry['employee_id']}"),
            'is_active': [True, False],
        })

    for entry in plan['duplicate_manager']:
        hierarchy_model.objects.filter(id=entry['id']).update(is_active=False)
        note(entry['id'], 'HIERARCHY_REPAIR_DUPLICATE_MANAGER', {
            'reason': (f"Duplicate active manager {entry['manager_id']} "
                       f"for employee {entry['employee_id']}"),
            'is_active': [True, False],
        })

    # Clear before setting. `uniq_active_primary_manager` allows one primary row
    # per employee, so moving the flag from one of an employee's rows to another
    # transiently violates it if the new one is set first. That does not show up
    # in migration 0037 -- the constraint does not exist yet at that point -- but
    # it does when `audit_hierarchy_integrity --apply` runs on a migrated database,
    # which is the case that matters operationally.
    for entry in plan['primary']:
        if not entry['set']:
            hierarchy_model.objects.filter(id=entry['id']).update(is_primary=False)
    for entry in plan['primary']:
        if entry['set']:
            hierarchy_model.objects.filter(id=entry['id']).update(is_primary=True)

    if log_model is not None and audit_rows:
        log_model.objects.bulk_create(audit_rows, batch_size=500)

    return plan


def summarise_plan(plan):
    """One count per category, for a command's stdout or a migration's log."""
    return {key: len(plan[key]) for key in PLAN_KEYS}
