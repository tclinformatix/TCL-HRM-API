from collections import defaultdict
import calendar
import json
from django.utils.timezone import localtime
from django.db.models import Q
from django.http import Http404
from django.db.models.functions import ExtractYear, ExtractMonth, ExtractDay
from audit.models import CRUDLog


def _performed_by(user):
    if user is None:
        return "System"
    employee_profile = getattr(user, 'employee_profile', None)
    if employee_profile is not None:
        return employee_profile.employee_full_name()
    return user.username


def _format_field_name(field_name):
    """'salary_advance_limit' -> 'Salary Advance Limit'"""
    return field_name.replace('_', ' ').title()


def _format_change_display(field_name, old_value, new_value):
    readable_field = _format_field_name(field_name)
    if old_value in (None, 'N/A'):
        return f"Set {readable_field} to {new_value}"
    if new_value in (None, 'N/A'):
        return f"Removed {readable_field} (was {old_value})"
    if str(old_value) == str(new_value):
        return f"No change to {readable_field}"
    return f"Changed {readable_field} from {old_value} to {new_value}"


def _format_changes(changes):
    changes_made = []
    if not changes:
        return changes_made
    for field_name, change_data in changes.items():
        if isinstance(change_data, dict):
            old_value = change_data.get('old', 'N/A')
            new_value = change_data.get('new', 'N/A')
        else:
            old_value = 'N/A'
            new_value = change_data
        changes_made.append({
            "field": field_name,
            "field_name": _format_field_name(field_name),
            "old_value": json.dumps(old_value),
            "new_value": json.dumps(new_value),
            "display": _format_change_display(field_name, old_value, new_value),
        })
    return changes_made


def get_instance_history(model_name, record_id, label=None):
    """
    Get the CRUDLog audit history for a single instance, identified by the
    same (model_name, record_id) pair passed to AuditLogMixin.log_action.

    Args:
        model_name: The model_name string used when the log was created
            (e.g. 'SalaryAdvanceSettings').
        record_id: The record's ID/PK.
        label: Human-readable label used in summaries. Defaults to model_name.

    Returns:
        dict with model_name, record_id, total_changes and history list
        (plus created_by/last_modified_by info when available).
    """
    label = label or model_name
    record_id = str(record_id)

    history_queryset = CRUDLog.objects.filter(
        model_name=model_name, record_id=record_id
    ).order_by('-timestamp')

    if not history_queryset.exists():
        return {
            "model_name": model_name,
            "record_id": record_id,
            "total_changes": 0,
            "message": f"No history available for this {label}",
            "history": [],
        }

    formatted_history = []
    for log_entry in history_queryset:
        changes_made = _normalise_changes(log_entry.changes)
        entry = {
            "id": str(log_entry.id),
            "timestamp": localtime(log_entry.timestamp).isoformat(),
            "action": log_entry.action,
            "action_type": log_entry.get_action_display(),
            "performed_by": _performed_by(log_entry.user),
            "description": log_entry.operation or log_entry.get_action_display(),
            "ip_address": log_entry.ip_address or "Unknown",
            "changes_made": changes_made,
            "changes_count": len(changes_made),
        }

        if log_entry.action == 'CREATE':
            entry["summary"] = f"{label} created"
        elif log_entry.action == 'DELETE':
            entry["summary"] = f"{label} deleted"
        elif log_entry.action == 'UPDATE':
            if changes_made:
                changed_fields = [c['field'] for c in changes_made]
                entry["summary"] = (
                    f"Updated {changed_fields[0]}" if len(changed_fields) == 1
                    else f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                )
            else:
                entry["summary"] = "Updated (no changes recorded)"
        else:
            entry["summary"] = log_entry.get_action_display()

        formatted_history.append(entry)

    creation_log = history_queryset.filter(action='CREATE').first()
    last_modification = history_queryset.exclude(action='CREATE').first()

    response_data = {
        "model_name": model_name,
        "record_id": record_id,
        "total_changes": history_queryset.count(),
        "history": formatted_history,
    }

    if creation_log:
        response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
        response_data["created_by"] = _performed_by(creation_log.user)

    if last_modification:
        response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
        response_data["last_modified_by"] = _performed_by(last_modification.user)

    return response_data

def _normalise_changes(changes):
    """
    Convert a CRUDLog.changes payload into the `changes_made` list the frontend
    renders, accepting either shape we write:

      {'field': {'old': x, 'new': y}}          — the generic AuditLogMixin
      {'field': value}                          — shorthand single values
      [{'field_name':…, 'old_value':…, …}]      — already-normalised entries
    """
    if not changes:
        return []

    if isinstance(changes, list):
        normalised = []
        for item in changes:
            if not isinstance(item, dict):
                continue
            field = item.get('field') or item.get('field_name') or ''
            old_value = item.get('old_value', 'N/A')
            new_value = item.get('new_value', 'N/A')
            normalised.append({
                "field": field,
                "field_name": item.get('field_name') or _format_field_name(field),
                "old_value": json.dumps(old_value),
                "new_value": json.dumps(new_value),
                "display": item.get('display') or _format_change_display(field, old_value, new_value),
            })
        return normalised

    if not isinstance(changes, dict):
        return []

    normalised = []
    for field_name, change_data in changes.items():
        if isinstance(change_data, dict) and ('old' in change_data or 'new' in change_data):
            old_value = change_data.get('old', 'N/A')
            new_value = change_data.get('new', 'N/A')
        else:
            old_value = 'N/A'
            new_value = change_data

        normalised.append({
            "field": field_name,
            "field_name": _format_field_name(field_name),
            "old_value": json.dumps(old_value),
            "new_value": json.dumps(new_value),
            "display": _format_change_display(field_name, old_value, new_value),
        })
    return normalised

def _entry_summary(log_entry, changes_made, label):
    """Headline shown on the collapsed history card."""
    # An explicit operation sentence always wins — the permission audit service
    # writes fully-formed ones like "Granted 'approve' on 'Requisition List'…".
    if log_entry.operation:
        return log_entry.operation

    action = log_entry.action
    if action == 'CREATE':
        return f"{label} created"
    if action == 'DELETE':
        return f"{label} deleted"
    if action == 'UPDATE':
        if not changes_made:
            return "Updated (no changes recorded)"
        fields = [c['field_name'] for c in changes_made]
        if len(fields) == 1:
            return f"Updated {fields[0]}"
        return f"Updated {len(fields)} fields: {', '.join(fields)}"
    return log_entry.get_action_display()


def _format_log_entry(log_entry, label):
    """Shared per-row formatter for both object and model history."""
    changes_made = _normalise_changes(log_entry.changes)
    timestamp = localtime(log_entry.timestamp)

    return {
        "id": str(log_entry.id),
        "record_id": log_entry.record_id,
        "object_display": log_entry.model_name,
        "time": timestamp.strftime("%H:%M:%S"),
        "timestamp": timestamp.isoformat(),
        "action": log_entry.action,
        "action_display": log_entry.get_action_display(),
        "action_type": log_entry.get_action_display(),
        "performed_by": log_entry.actor_label,
        "description": log_entry.operation or log_entry.get_action_display(),
        "operation": log_entry.operation,
        "ip_address": log_entry.ip_address or "Unknown",
        "changes_made": changes_made,
        "changes_count": len(changes_made),
        "summary": _entry_summary(log_entry, changes_made, label),
    }


def _group_by_day(log_entries, label):
    """Bucket log entries by day-of-month -> [{"date", "total_changes", "total_instances_affected", "history"}, ...]."""
    grouped = defaultdict(list)
    for log_entry in log_entries:
        grouped[localtime(log_entry.timestamp).day].append(log_entry)

    return [
        {
            "date": day,
            "total_changes": len(entries),
            "total_instances_affected": len({e.record_id for e in entries}),
            "history": [_format_log_entry(e, label) for e in entries],
        }
        for day, entries in sorted(grouped.items())
    ]


def _group_by_month(log_entries, label):
    """Bucket log entries by month -> [{"month", "month_name", "dates"}, ...], January -> December."""
    grouped = defaultdict(list)
    for log_entry in log_entries:
        grouped[localtime(log_entry.timestamp).month].append(log_entry)

    return [
        {
            "month": month,
            "month_name": calendar.month_name[month],
            "dates": _group_by_day(entries, label),
        }
        for month, entries in sorted(grouped.items())
    ]


def _group_by_year(log_entries, label):
    """Bucket log entries by year -> [{"year", "months"}, ...], newest year first."""
    grouped = defaultdict(list)
    for log_entry in log_entries:
        grouped[localtime(log_entry.timestamp).year].append(log_entry)

    return [
        {
            "year": str(year),
            "months": _group_by_month(entries, label),
        }
        for year, entries in sorted(grouped.items(), reverse=True)
    ]


class HistoryNotFound(Http404):
    """The record is not one the caller may see -- or does not exist. Deliberately the same."""


def _any_of(fields, values, allow_null=False):
    """``Q`` matching when any of ``fields`` is in ``values`` (or, optionally, is NULL)."""
    fields = (fields,) if isinstance(fields, str) else tuple(fields)
    condition = Q()
    for field in fields:
        condition |= Q(**{f"{field}__in": values})
        if allow_null:
            condition |= Q(**{f"{field}__isnull": True})
    return condition


def scoped_instance_history(request, model, record_id, model_name, label=None, *,
                            company=None, location=None, owner=None, lookup='pk'):
    """
    :func:`get_instance_history`, but only for a record inside the caller's grant.

    ``get_instance_history`` reads the audit log by ``(model_name, record_id)`` alone, and the
    log carries every changed field's old and new value. Served as-is, anyone holding a
    feature's ``audit-view`` could read the history of any company's records by walking ids.
    This resolves the record first, the way the module's own detail endpoints do, and raises
    :class:`HistoryNotFound` when it is not in scope.

    Args:
        model: the model, or its ``"app_label.ModelName"``, that ``record_id`` identifies.
        record_id: the URL ``pk`` -- matched against ``lookup`` on ``model``.
        model_name / label: passed through to :func:`get_instance_history`.
        company: field path(s) to the record's company; a tuple means any of them.
        location: field path(s) to the record's location. NULL passes, as a record with no
            location belongs to the whole company.
        owner: field path to an employee; the record must be the caller's own. For
            self-service endpoints.
        lookup: the field ``record_id`` names, where the module keys its URLs on something
            other than the primary key. A tuple means any of them -- for a module that logs
            the same record under its own pk and under its employee's code.

    A deleted record cannot be resolved, so its history is not served here; the module's
    model-history endpoint still lists the deletion.
    """
    from django.apps import apps
    from django.core.exceptions import ValidationError as DjangoValidationError
    from system_manager.utils.private_user_data import PrivateUserData

    if isinstance(model, str):
        model = apps.get_model(model)
    label = label or model_name

    condition = Q()
    if company or location:
        company_ids, location_ids = PrivateUserData._get_user_company_and_location(
            request, only_id=True)
        if company:
            condition &= _any_of(company, company_ids)
        if location:
            condition &= _any_of(location, location_ids, allow_null=True)
    if owner:
        employee = getattr(request.user, 'employee_profile', None)
        if employee is None:
            raise HistoryNotFound(f"No {label} with id {record_id} was found.")
        condition &= Q(**{owner: employee})

    found = False
    for field in ((lookup,) if isinstance(lookup, str) else tuple(lookup)):
        try:
            found = model._default_manager.filter(Q(**{field: record_id}) & condition).exists()
        except (ValueError, TypeError, DjangoValidationError):
            # An id of the wrong shape for this field -- not a match, so try the next one.
            continue
        if found:
            break
    if not found:
        raise HistoryNotFound(f"No {label} with id {record_id} was found.")

    return get_instance_history(model_name=model_name, record_id=record_id, label=label)


def get_model_history(model_class, request):
    """
    Drill-down audit history for ALL instances of a model, navigated one
    level at a time via query params on `request` instead of page-number
    pagination:

        1. No `year`                 -> years that have audit records, newest first.
        2. `year`                    -> months (January -> December) in that year
                                         that have audit records.
        3. `year` + `month`          -> dates (1 -> end of month) in that month
                                         that have audit records.
        4. `year` + `month` + `date` -> the actual audit log entries for that date.

    `search` (any level) filters the underlying log entries by actor, action,
    operation, record id and IP before the drill-down is applied. `start_date`/
    `end_date` (any level) bound the same rows by local calendar date, inclusive.

    `expand_all=true` (any level) skips the one-level-at-a-time navigation and
    eagerly nests every level below the one reached by `year`/`month`/`date`
    into the response (e.g. with no `year` it returns every year, each with
    all of its months, each with all of its dates and full log entries).

    Args:
        model_class: the Django model to report on.
        request: DRF request supplying query_params (search, start_date,
            end_date, year, month, date, expand_all).

    Returns:
        Dictionary shaped according to the drill-down level reached, always
        including "model_name", "model_type" and "level".
    """
    query_params = request.query_params
    search = query_params.get('search')
    start_date = query_params.get('start_date')
    end_date = query_params.get('end_date')
    year = query_params.get('year')
    month = query_params.get('month')
    date = query_params.get('date')
    expand_all = str(query_params.get('expand_all', '')).strip().lower() in ('1', 'true', 'yes')

    label = model_class._meta.verbose_name.title()
    model_type = model_class._meta.model_name

    queryset = CRUDLog.objects.filter(
        model_name=model_class.__name__
    ).select_related('user')

    # Inclusive of both endpoints, compared on the local calendar date so
    # end_date covers the whole day regardless of time-of-day.
    if start_date:
        queryset = queryset.filter(timestamp__date__gte=start_date)
    if end_date:
        queryset = queryset.filter(timestamp__date__lte=end_date)

    if search:
        search = search.strip()
        queryset = queryset.filter(
            Q(operation__icontains=search) |
            Q(user_display_name__icontains=search) |
            Q(user__username__icontains=search) |
            Q(record_id__icontains=search) |
            Q(ip_address__icontains=search) |
            Q(action__icontains=search)
        )

    if not queryset.exists():
        return {
            "model_name": label,
            "model_type": model_type,
            "level": "year",
            "years": [],
            "message": "No history available for this model",
        }

    # Level 1: no year given -> years with records, most recent first.
    if not year:
        if expand_all:
            return {
                "model_name": label,
                "model_type": model_type,
                "level": "year",
                "expand_all": True,
                "years": _group_by_year(queryset, label),
            }

        years = (
            queryset
            .annotate(year=ExtractYear('timestamp'))
            .order_by('-year')
            .values_list('year', flat=True)
            .distinct()
        )
        return {
            "model_name": label,
            "model_type": model_type,
            "level": "year",
            "years": [str(y) for y in years],
        }

    queryset = queryset.filter(timestamp__year=year)

    # Level 2: year given, no month -> months with records, Jan -> Dec.
    if not month:
        if expand_all:
            return {
                "model_name": label,
                "model_type": model_type,
                "level": "month",
                "expand_all": True,
                "year": year,
                "months": _group_by_month(queryset, label),
            }

        months = (
            queryset
            .annotate(month=ExtractMonth('timestamp'))
            .order_by('month')
            .values_list('month', flat=True)
            .distinct()
        )
        return {
            "model_name": label,
            "model_type": model_type,
            "level": "month",
            "year": year,
            "months": [
                {"month": m, "month_name": calendar.month_name[m]}
                for m in months
            ],
        }

    queryset = queryset.filter(timestamp__month=month)

    # Level 3: year + month given, no date -> dates with records, 1 -> end of month.
    if not date:
        if expand_all:
            return {
                "model_name": label,
                "model_type": model_type,
                "level": "date",
                "expand_all": True,
                "year": year,
                "month": month,
                "month_name": calendar.month_name[int(month)],
                "dates": _group_by_day(queryset, label),
            }

        dates = (
            queryset
            .annotate(date=ExtractDay('timestamp'))
            .order_by('date')
            .values_list('date', flat=True)
            .distinct()
        )
        return {
            "model_name": label,
            "model_type": model_type,
            "level": "date",
            "year": year,
            "month": month,
            "month_name": calendar.month_name[int(month)],
            "dates": list(dates),
        }

    # Level 4: year + month + date given -> the actual audit entries for that date.
    queryset = queryset.filter(timestamp__day=date).order_by('-timestamp')

    if not queryset.exists():
        return {
            "model_name": label,
            "model_type": model_type,
            "level": "audit",
            "year": year,
            "month": month,
            "date": date,
            "total_changes": 0,
            "total_instances_affected": 0,
            "history": [],
            "message": "No history available for this date",
        }

    affected_instances = {log_entry.record_id for log_entry in queryset}

    return {
        "model_name": label,
        "model_type": model_type,
        "level": "audit",
        "year": year,
        "month": month,
        "date": date,
        "total_changes": queryset.count(),
        "total_instances_affected": len(affected_instances),
        "history": [_format_log_entry(log_entry, label) for log_entry in queryset],
    }

# model name -> (app label, lookup from the model to its company)
_COMPANY_LOOKUPS = {
    'OvertimeRecord': ('service_payroll', 'employee__employee_company'),
    'WorkShift': ('attendance', 'company'),
    'AttendanceSettings': ('attendance', 'company'),
    'AttendanceRecord': ('attendance', 'employee__employee_company'),
    'OvertimeType': ('attendance', 'company'),
    'EmployeeSpecificHoliday': ('attendance', 'employee__employee_company'),
    'AttendanceRegularizationRequest': ('attendance', 'employee__employee_company'),
    'Holiday': ('business_company', 'company'),
}


def get_scoped_instance_history(request, model_name, record_id, label=None):
    """
    ``get_instance_history`` for a record the caller must be allowed to see: the
    record's company has to be one of the caller's. The audit log itself carries no
    company, so without this any (model, id) pair is readable by id alone.
    """
    from django.apps import apps
    from rest_framework.exceptions import ValidationError
    from system_manager.utils.private_user_data import PrivateUserData

    app_label, lookup = _COMPANY_LOOKUPS[model_name]
    model = apps.get_model(app_label, model_name)
    company_ids = {
        c for c in model.objects.filter(pk=record_id).values_list(lookup, flat=True) if c is not None
    }
    if not company_ids:
        raise ValidationError("Record not found")
    user_company_ids, _ = PrivateUserData._get_user_company_and_location(request=request, only_id=True)
    allowed = {str(c) for c in user_company_ids}
    if not any(str(c) in allowed for c in company_ids):
        raise ValidationError("You do not have permission for this company")
    return get_instance_history(model_name, record_id, label)