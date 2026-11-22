"""
Company scoping for the loan and salary-advance reports, declared once.

Before this module, the same question was answered two different ways: the loan
reporting viewset scoped by ``loan_type__company_id`` while the loan report
builder scoped by ``employee__employee_company_id``. Those disagree the moment an
employee holds a loan of another company's loan type — one of them silently
returns the wrong rows, and there is no way to tell from a report which.

The lookups live in one table here, and :func:`validate_company_lookups` proves
every one of them resolves against live model metadata. A test calls it, so a
model change breaks the test rather than a report.

**A loan belongs to the company that employs the borrower.** The loan type's
company is which company *offers* the product; the employee's company is who
carries the exposure and runs the payroll that recovers it. Every report here is
about exposure and recovery, so the employee's company is the correct route.
"""

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import Q

from ...models import (
    AdvanceRecovery, BankAdvice, EmergencyAdvancePayout, EmployeeLoan, LoanRepayment,
    LoanSignatoryApprovalLayer, LoanType, PayPeriod, PayrollRecord, PayrollRun,
    SalaryAdvance,
)

#: A model whose own ``company`` FK is the answer.
DIRECT = ('company',)


def via(relation, lookups=DIRECT):
    """Prefix each of ``lookups`` with ``relation`` — 'loan' + 'employee__employee_company'."""
    return tuple(f'{relation}__{lookup}' for lookup in lookups)


EMPLOYEE = ('employee__employee_company',)

#: ``{model: (lookup, ...)}`` — the field path(s) from that model to its Company.
#: More than one entry means "any of these matching is in-company"; every report
#: that touches a model must find it here or :func:`company_lookups` raises.
COMPANY_LOOKUPS = {
    # Requests
    EmployeeLoan: EMPLOYEE,
    SalaryAdvance: EMPLOYEE,
    EmergencyAdvancePayout: EMPLOYEE,
    # Recovery ledgers
    LoanRepayment: via('loan', EMPLOYEE),
    AdvanceRecovery: via('advance', EMPLOYEE),
    # Approval chain
    LoanSignatoryApprovalLayer: via('loan', EMPLOYEE),
    # Configuration and payroll scaffolding
    LoanType: DIRECT,
    PayPeriod: DIRECT,
    PayrollRun: DIRECT,
    PayrollRecord: via('payroll_run', DIRECT),
    # An advice is raised for a company's own payroll run and carries the company
    # directly, so there is no ambiguity to resolve here — unlike a loan, whose type
    # and whose borrower can belong to different companies.
    BankAdvice: DIRECT,
}


def company_lookups(model):
    """The registered lookups for ``model``.

    Raises rather than guessing: an unregistered model means somebody added a
    report over data nobody has decided the company route for, and quietly
    returning unscoped rows would leak one company's payroll into another's
    report.
    """
    try:
        return COMPANY_LOOKUPS[model]
    except KeyError:
        raise ImproperlyConfigured(
            f'{model.__name__} has no company lookup registered in '
            f'service_payroll.reports.base.domain.COMPANY_LOOKUPS. Add one before '
            f'reporting over it.')


def company_q(model, company, prefix=''):
    """An OR-ed ``Q`` restricting ``model`` (optionally reached via ``prefix``) to ``company``."""
    if company is None:
        return Q()
    lookups = company_lookups(model)
    query = Q()
    for lookup in lookups:
        path = f'{prefix}{lookup}' if prefix else lookup
        query |= Q(**{path: company})
    return query


def scope_to_company(queryset, company):
    """Restrict ``queryset`` to ``company``. A ``None`` company means all-companies."""
    if company is None:
        return queryset
    return queryset.filter(company_q(queryset.model, company))


def scope_to_companies(queryset, companies):
    """Restrict ``queryset`` to any of ``companies`` — the all-companies report path.

    ``companies`` is what ``PrivateUserData`` resolved for this user, so an empty
    list means the user is scoped to nothing and must see nothing. Returning the
    unfiltered queryset there would be a permission hole, which is why the empty
    case is explicit rather than falling through to "no filter".
    """
    if companies is None:
        return queryset
    companies = list(companies)
    if not companies:
        return queryset.none()
    lookups = company_lookups(queryset.model)
    query = Q()
    for lookup in lookups:
        query |= Q(**{f'{lookup}__in': companies})
    return queryset.filter(query)


def _walk_lookup(model, lookup):
    """``(error, nullable_hop)`` for one lookup, walking live model metadata."""
    current = model
    nullable_hop = None
    for part in lookup.split('__'):
        try:
            field = current._meta.get_field(part)
        except FieldDoesNotExist:
            return f"'{part}' is not a field on {current.__name__}", nullable_hop
        if getattr(field, 'null', False):
            nullable_hop = f'{current.__name__}.{part}'
        related = getattr(field, 'related_model', None)
        if related is None:
            # A concrete field ends the walk; anything after it is a bug in the
            # lookup string itself.
            return (f"'{part}' on {current.__name__} is not a relation, so the "
                    f'lookup cannot continue past it'), nullable_hop
        current = related
    if current.__name__ != 'Company':
        return f'resolves to {current.__name__}, not Company', nullable_hop
    return None, nullable_hop


def validate_company_lookups():
    """
    Hard errors only: lookups that no longer resolve against live model metadata.

    A renamed or removed field turns every report over that model into a
    ``FieldError`` at query time, on a page nobody has a test for — so a test
    calls this and a model change breaks the test instead.

    Returns ``[(model_name, lookup, message)]``; empty means healthy.
    """
    errors = []
    for model, lookups in COMPANY_LOOKUPS.items():
        for lookup in lookups:
            error, _ = _walk_lookup(model, lookup)
            if error:
                errors.append((model.__name__, lookup, error))
    return errors


def company_lookup_warnings():
    """
    Routes whose *sole* path to Company passes through a nullable FK.

    These are not errors — the lookup resolves and the reports work. They are a
    standing note that rows with a null at that hop are invisible to every
    company-scoped report, silently, with no exception anywhere. HRM's
    ``EmployeeBasicInformation.employee_company`` is nullable, so an employee
    who has not been assigned to a company drops out of every loan and advance
    report; that is inherited behaviour (the reports being replaced scope the
    same way) and fixing it means making the field non-nullable in core HR, not
    changing a report.
    """
    warnings = []
    for model, lookups in COMPANY_LOOKUPS.items():
        if len(lookups) != 1:
            continue  # an alternative route can still find the row
        error, nullable_hop = _walk_lookup(model, lookups[0])
        if error or not nullable_hop:
            continue
        warnings.append((model.__name__, lookups[0],
                         f'sole company route passes through nullable {nullable_hop}; '
                         f'rows with a null there are invisible to every '
                         f'company-scoped report'))
    return warnings
