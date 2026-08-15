"""
Canonical audit snapshot of an attendance record.

The de-regularization incident showed why this matters: when the BioTime sync
overwrote manually entered attendance, the only records that could be restored were
the ones whose ``CRUDLog`` entry happened to carry field *values*. Paths that logged
only ``{action, employee_id, date}`` - manual create, bulk update, Excel upload -
left nothing to recover from, so those rows had to be re-entered by hand.

Every audited write to an ``AttendanceRecord`` therefore stores a full snapshot under
the ``new_values`` key (and, for updates, the prior state under ``original_values``).
``attendance.repair.regularization_repair`` reads exactly these keys, so the fields
listed here are precisely the fields a future repair can put back. Keep the two in
step by importing ``ATTENDANCE_RESTORABLE_FIELDS`` rather than re-listing them.
"""

#: Fields that fully describe the recoverable state of an attendance record.
ATTENDANCE_RESTORABLE_FIELDS = (
    'status',
    'check_in_time',
    'check_out_time',
    'workhours',
    'overtime_hours',
    'notes',
    'manually_attendance_notes',
    'check_in_location',
    'check_out_location',
)

#: Extra context worth keeping but not used to restore values.
_CONTEXT_FIELDS = (
    'check_in_method',
    'check_out_method',
    'late_minutes',
    'is_regularized',
    'is_locked',
)


def attendance_snapshot(record, include_context=True):
    """
    Serialize an attendance record's recoverable state as JSON-safe primitives.

    ``str()`` matches the shape already written by the manual-attendance update
    endpoint, so historical log entries and new ones parse identically.
    """
    if record is None:
        return None

    snapshot = {field: _stringify(getattr(record, field, None)) for field in ATTENDANCE_RESTORABLE_FIELDS}

    if include_context:
        for field in _CONTEXT_FIELDS:
            snapshot[field] = _stringify(getattr(record, field, None))

    return snapshot


def _stringify(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value)
