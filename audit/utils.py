import calendar
import json
import logging

from audit.models import CRUDLog
from django.db.models import Q
from django.db.models.functions import ExtractYear, ExtractMonth, ExtractDay
from django.utils import timezone
from django.utils.timezone import localtime
from system_manager.utils.private_user_data import PrivateUserData
from django_countries.fields import Country
from decimal import Decimal
from datetime import date,datetime,time
from uuid import UUID
from django.core.files.base import File
from django.core.files.uploadedfile import InMemoryUploadedFile, TemporaryUploadedFile

logger = logging.getLogger(__name__)


def get_actor_display_name(user):
    """
    Build a stable label for whoever performed an action.

    Cached onto the log row because CRUDLog.user is SET_NULL — once the user is
    deleted the FK is the only other record of who did it, and it goes to NULL.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        return 'Anonymous'

    profile = getattr(user, 'employee_profile', None)
    if profile is not None:
        employee_id = getattr(profile, 'employee_id', None)
        first_name = getattr(profile, 'employee_first_name', '') or ''
        last_name = getattr(profile, 'employee_last_name', '') or ''
        full_name = f"{first_name} {last_name}".strip()
        if full_name and employee_id:
            return f"{full_name} ({employee_id})"
        if employee_id:
            return f"{user.username} ({employee_id})"

    return getattr(user, 'username', None) or str(user)


class AuditLogMixin:
    """
    Mixin to add audit logging functionality to ViewSets.
    Tracks all CRUD operations with user, timestamp, and change details.
    """

    def log_action(self, request, action, model_name, record_id, changes=None,operation=None):
        """
        Log CRUD action to audit trail

        Args:
            request: HTTP request object
            action: Action type ('CREATE', 'READ', 'UPDATE', 'DELETE')
            model_name: Name of the model being operated on
            record_id: ID or identifier of the record
            changes: Dictionary of changes made (for CREATE/UPDATE/DELETE)
            operation: Optional description of the operation performed
        """
        try:
            # Get user from request
            user = request.user if request.user.is_authenticated else None

            # Get IP address
            ip_address = PrivateUserData._get_client_ip(request)

            # Get user agent
            user_agent = request.META.get('HTTP_USER_AGENT', '')

            if changes:
                changes=self.make_json_serializable(changes)

            # Create audit log entry
            CRUDLog.objects.create(
                user=user,
                user_display_name=get_actor_display_name(user),
                action=action,
                model_name=model_name,
                record_id=str(record_id) if record_id is not None else None,
                timestamp=timezone.now(),
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes,
                operation=operation
            )
        except Exception:
            # Never fail the caller's operation because auditing failed — but this
            # must be visible in the logs, not printed into the void.
            logger.exception(
                "Failed to create audit log (action=%s model=%s record=%s)",
                action, model_name, record_id,
            )

    def make_json_serializable(self, data):
        """
        Recursively convert data to JSON serializable types.
        Handles all common Django data types that cause JSON serialization issues.
        """
        if data is None:
            return None

        if isinstance(data, dict):
            return {key: self.make_json_serializable(value) for key, value in data.items()}
        elif isinstance(data, (list, tuple)):
            return [self.make_json_serializable(item) for item in data]
        else:

            # Handle different data types
            if isinstance(data, Decimal):
                return str(data)
            elif isinstance(data, (date, datetime)):
                return data.isoformat()
            elif isinstance(data, time):
                return data.isoformat()
            elif isinstance(data, UUID):
                return str(data)
            elif isinstance(data, (InMemoryUploadedFile, TemporaryUploadedFile)):
                return {
                    'filename': data.name,
                    'size': data.size,
                    'content_type': data.content_type,
                    'file_uploaded': True
                }
            elif isinstance(data, File):
                return {
                    'filename': data.name if data.name else None,
                    'url': data.url if hasattr(data, 'url') and data else None,
                    'file_field': True
                }
            elif isinstance(data, Country):
                return str(data)
            elif hasattr(data, '__dict__') and hasattr(data, '_meta'):
                # Handle Django model instances
                return f"{data._meta.model_name}:{str(data)}"
            elif hasattr(data, '__dict__'):
                # Handle other objects with dict representation
                return str(data)
            else:
                # Try to JSON serialize, fallback to string if it fails
                try:
                    json.dumps(data)
                    return data
                except (TypeError, ValueError):
                    return str(data)

    def _get_changes(self, old_data, new_data):
        """
        Compare old and new data to identify changes

        Args:
            old_data: Dictionary of old field values
            new_data: Dictionary of new field values

        Returns:
            Dictionary containing changed fields with old and new values
        """
        changes = {}

        # Get all unique keys from both dictionaries
        all_keys = set(old_data.keys()) | set(new_data.keys())

        for key in all_keys:
            old_value = old_data.get(key)
            new_value = new_data.get(key)

            # Skip timestamp fields and ID fields for change tracking
            if key in ['created_at', 'updated_at', 'id']:
                continue

            # Compare values (handle None values)
            if old_value != new_value:
                changes[key] = {
                    'old': old_value,
                    'new': new_value
                }

        return changes if changes else None


# ---------------------------------------------------------------------------
# History builders
#
# These mirror `TCL ERP API/audit/utils.py` so the frontend's RecordHistoryModal
# / HistoryViewModal / HistoryRecordCard / ChangesTable consume an identical
# payload from either service. The only adaptation is the lookup: HRM's CRUDLog
# addresses rows by (model_name, record_id) rather than a Generic FK.
# ---------------------------------------------------------------------------

def _format_field_name(field_name):
    """'currency_code' -> 'Currency Code'"""
    return str(field_name).replace('_', ' ').title()


def _format_change_display(field_name, old_value, new_value):
    """Human-readable one-line description of a single field change."""
    readable_field = _format_field_name(field_name)

    if old_value == 'N/A':
        return f"Set {readable_field} to {new_value}"
    if new_value == 'N/A':
        return f"Removed {readable_field} (was {old_value})"
    if str(old_value) == str(new_value):
        return f"No change to {readable_field}"
    return f"Changed {readable_field} from {old_value} to {new_value}"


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
                "old_value": str(old_value),
                "new_value": str(new_value),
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
            "old_value": str(old_value),
            "new_value": str(new_value),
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


def logs_for_object(instance):
    """CRUDLog rows recorded against one model instance, newest first."""
    return CRUDLog.objects.filter(
        model_name=instance.__class__.__name__,
        record_id=str(instance.pk),
    ).select_related('user').order_by('-timestamp')


def build_identifier_fields(obj, exclude=None):
    """
    Auto-derive an identifier_fields map for get_object_audit_history by
    introspecting concrete fields, so callers don't hand-list them.

    Simple field  ->  {'name': 'name'}
    ForeignKey    ->  {'role_id': 'role.id', 'role_display': 'role.__str__'}

    The primary key is skipped; get_object_audit_history adds it separately.
    """
    from django.db.models import ForeignKey as FK

    exclude = set(exclude or [])
    result = {}

    for field in obj._meta.concrete_fields:
        if field.primary_key or field.name in exclude:
            continue
        if isinstance(field, FK):
            result[f'{field.name}_id'] = f'{field.name}.id'
            result[f'{field.name}_display'] = f'{field.name}.__str__'
        else:
            result[field.name] = field.name

    return result


def _resolve_field_path(obj, field_path):
    """
    Resolve a dotted path against an object: 'role.name' -> obj.role.name.
    The '__str__' sentinel calls str() at that point: 'role.__str__'.
    """
    value = obj
    for part in field_path.split('.'):
        if value is None:
            return None
        if part == '__str__':
            return str(value)
        value = getattr(value, part, None)
    return value


def get_object_audit_history(obj, identifier_fields=None, label=None):
    """
    Full audit trail for one model instance, in the shape RecordHistoryModal reads.

    Args:
        obj: model instance (the caller has already fetched/authorised it).
        identifier_fields: list of dotted paths, or {response_key: dotted_path}.
            Defaults to build_identifier_fields(obj).
        label: human label used in summaries; defaults to the model verbose name.

    Returns:
        {<model>_id, …identifiers, total_changes, history: [...],
         created_at/by, last_modified_at/by}
    """
    if label is None:
        label = obj._meta.verbose_name.title()

    model_label = obj._meta.model_name

    if identifier_fields is None:
        identifier_fields = build_identifier_fields(obj)
    if isinstance(identifier_fields, (list, tuple)):
        field_map = {fp.replace('.', '_'): fp for fp in identifier_fields}
    else:
        field_map = dict(identifier_fields)

    history_queryset = logs_for_object(obj)

    base_info = {f"{model_label}_id": str(obj.pk)}
    for response_key, field_path in field_map.items():
        value = _resolve_field_path(obj, field_path)
        # Keep the payload JSON-safe without dragging the whole mixin in here.
        base_info[response_key] = value if isinstance(
            value, (str, int, float, bool, type(None))
        ) else str(value)

    if not history_queryset.exists():
        return {
            **base_info,
            "total_changes": 0,
            "message": f"No history available for this {label}",
            "history": [],
        }

    formatted_history = [_format_log_entry(entry, label) for entry in history_queryset]

    creation_log = history_queryset.filter(action='CREATE').first()
    last_modification = history_queryset.exclude(action='CREATE').first()

    response_data = {
        **base_info,
        "total_changes": history_queryset.count(),
        "history": formatted_history,
    }

    if creation_log:
        response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
        response_data["created_by"] = creation_log.actor_label
        response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

    if last_modification:
        response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
        response_data["last_modified_by"] = last_modification.actor_label
        response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

    return response_data


def get_model_class_history(model_class, request):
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

    Args:
        model_class: the Django model to report on.
        request: DRF request supplying query_params (search, start_date,
            end_date, year, month, date).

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