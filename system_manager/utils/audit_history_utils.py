from collections import defaultdict

from django.utils.timezone import localtime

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
            "old_value": str(old_value),
            "new_value": str(new_value),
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
        changes_made = _format_changes(log_entry.changes)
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


def get_model_history(model_name, request, start_date=None, end_date=None, search=None):
    """
    Get audit history for ALL records logged under a given model_name,
    organized hierarchically by Year > Month > Day.

    Args:
        model_name: The model_name string used when logs were created
            (e.g. 'SalaryAdvanceSettings').
        request: DRF request, used for pagination (page/page_size query params).
        start_date: Optional start date filter (timestamp__gte).
        end_date: Optional end date filter (timestamp__lte).
        search: Optional free-text filter across action/operation/ip_address/record_id.

    Returns:
        Paginated response dict (see Pagination.get_paginated_response) whose
        'results' contain model_name, total_changes, total_records_affected
        and a hierarchical history dict.
    """
    from django.db.models import Q

    from system_manager.utils.pagination import Pagination

    queryset = CRUDLog.objects.filter(model_name=model_name)

    start_date = request.query_params.get("start_date")
    end_date = request.query_params.get("end_date")
    search = request.query_params.get("search")
    
    if start_date:
        queryset = queryset.filter(timestamp__gte=start_date)
    if end_date:
        queryset = queryset.filter(timestamp__lte=end_date)

    if search:
        search = search.strip()
        queryset = queryset.filter(
            Q(record_id__icontains=search) |
            Q(action__icontains=search) |
            Q(operation__icontains=search) |
            Q(ip_address__icontains=search) |
            Q(changes__icontains=search)
        )

    queryset = queryset.order_by('-timestamp')

    if not queryset.exists():
        return {
            "model_name": model_name,
            "total_changes": 0,
            "total_records_affected": 0,
            "history": {},
            "message": "No history available for this model",
        }

    total_records_affected = queryset.values_list('record_id', flat=True).distinct().count()

    paginator = Pagination()
    page = paginator.paginate_queryset(queryset, request)

    hierarchical_history = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))

    for log_entry in page:
        timestamp = localtime(log_entry.timestamp)

        year = str(timestamp.year)
        month = timestamp.strftime("%B")
        day = str(timestamp.day).zfill(2)

        changes_made = _format_changes(log_entry.changes)

        entry = {
            "id": str(log_entry.id),
            "record_id": log_entry.record_id,
            "time": timestamp.strftime("%H:%M:%S"),
            "timestamp": timestamp.isoformat(),
            "action": log_entry.action,
            "action_display": log_entry.get_action_display(),
            "performed_by": _performed_by(log_entry.user),
            "ip_address": log_entry.ip_address or "Unknown",
            "changes_made": changes_made,
            "changes_count": len(changes_made),
            "operation": log_entry.operation,
        }

        if log_entry.action == 'CREATE':
            entry["summary"] = f"Created {model_name}:{log_entry.record_id}"
        elif log_entry.action == 'DELETE':
            entry["summary"] = f"Deleted {model_name}:{log_entry.record_id}"
        elif log_entry.action == 'UPDATE':
            if changes_made:
                changed_fields = [c['field_name'] for c in changes_made]
                entry["summary"] = (
                    f"Updated {changed_fields[0]} for {model_name}:{log_entry.record_id}"
                    if len(changed_fields) == 1
                    else f"Updated {len(changed_fields)} fields for {model_name}:{log_entry.record_id}"
                )
            else:
                entry["summary"] = f"Updated {model_name}:{log_entry.record_id}"
        else:
            entry["summary"] = f"{log_entry.get_action_display()} {model_name}:{log_entry.record_id}"

        hierarchical_history[year][month][day].append(entry)

    response_data = {
        "model_name": model_name,
        "total_changes": paginator.page.paginator.count,
        "total_records_affected": total_records_affected,
        "history": {
            year: {month: dict(days) for month, days in months.items()}
            for year, months in hierarchical_history.items()
        },
    }

    return paginator.get_paginated_response(response_data)
