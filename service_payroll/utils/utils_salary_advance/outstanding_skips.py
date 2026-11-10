"""
Carried-forward deductions left out of the projected net pay an advance is capped against.

An advance may not exceed what its recovery period's salary is projected to pay, and that
projection normally has the employee's arrears off it. HR may leave any of them out, which
raises the limit. **This only changes the limit.** Payroll collects arrears exactly as it
always does, and if that leaves the salary short of the advance, the unpaid part of the
advance becomes a new outstanding like any other shortfall.

A category can hold several debts: the same "Outstanding Advance Recovery" raised by two
periods, or by two advances in one period. So one skip names one item:

    ``(payroll_run_pk, key, source)``

``payroll_run_pk`` is the run that raised the arrear, ``key`` its entry in
``OutstandingDeductions.outstanding``, and ``source`` which advance or loan within that key
(``outstanding.source_token``; blank for the part with no balance behind it, which is all of
a tax or mess fooding arrear).

Saved on the advance (``SalaryAdvance.skipped_outstandings``) because submission and approval
re-run the same limit check.
"""

from contextvars import ContextVar

#: ``{(employee_pk, pay_period_pk): {(run_pk, key, source), ...}}``. Set only by the advance
#: headroom around its projection, so a real payroll run never sees a skip.
SKIP_OVERRIDES = ContextVar('salary_advance_outstanding_skip_overrides', default=None)


def projection_skips(employee, pay_period):
    """The items the projection running right now leaves out; empty for a real run."""
    return (SKIP_OVERRIDES.get() or {}).get((employee.pk, pay_period.pk), frozenset())


def from_saved(items):
    """The stored ``[{run, key, source}]`` -> ``{(run_pk, key, source), ...}``."""
    return {(item['run'], item['key'], item['source']) for item in items or []}


def to_saved(skips):
    """``{(run_pk, key, source), ...}`` -> the stored ``[{run, key, source}]``."""
    return [{'run': run, 'key': key, 'source': source} for run, key, source in sorted(skips)]


def saved_skips(advance_pk):
    """``{(run_pk, key, source), ...}`` saved on one advance."""
    from service_payroll.models import SalaryAdvance

    return from_saved(SalaryAdvance.objects.filter(pk=advance_pk).values_list(
        'skipped_outstandings', flat=True).first())


def parse(raw):
    """``[{run, key, source}]`` (or a JSON string of it) -> ``{(run_pk, key, source), ...}``.

    Shape only; whether each is actually owed is :func:`validate`'s job.
    """
    import json

    from rest_framework.exceptions import ValidationError

    invalid = ValidationError({'outstanding_skips': 'Each outstanding skip needs a run and a key.'})
    if raw in (None, ''):
        return set()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValidationError({'outstanding_skips': 'Outstanding skips are not valid JSON.'})
    if not isinstance(raw, list):
        raise ValidationError({'outstanding_skips': 'Outstanding skips must be a list.'})
    result = set()
    for item in raw:
        try:
            token = (int(item['run']), item['key'], item.get('source') or '')
        except (KeyError, TypeError, ValueError, AttributeError):
            raise invalid
        if not isinstance(token[1], str) or not isinstance(token[2], str):
            raise invalid
        result.add(token)
    return result


def validate(employee, pay_period, skips):
    """Those of ``skips`` this employee actually owes going into ``pay_period``.

    Anything else is dropped rather than refused: a skip saved on a draft stops being owed
    when the arrear is paid, and that must not stop the advance being edited.
    """
    from service_payroll.models import OutstandingDeductions
    from service_payroll.utils.utils_payroll.calculation import outstanding

    if not skips or employee is None or pay_period is None:
        return set()
    owed = {
        (row.payroll_run_id, key, source)
        for row in outstanding.arrears_rows(OutstandingDeductions, employee,
                                            employee.employee_company, pay_period)
        for key in (row.outstanding or {})
        for source in outstanding.key_items(row, key)
    }
    return set(skips) & owed
