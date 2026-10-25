"""
Mess fooding as a payroll deduction.

Mess fooding is entered per location as a ``MessFoodingHeader`` for a pay period, with one
``MessFoodingDebited`` row per employee. Payroll turns the employee's total for the period
into a single deduction that replaces whatever fixed "Mess Fooding" amount their salary
structure or employee-deduction record configures — the real charge is what they actually
ate, not the standing figure.

Four things used to make the deduction silently vanish, which is what "in some cases it
doesn't fetch mess fooding" meant:

* **The header status moves underneath payroll.** Approving a run flips every FINALIZED
  header at its locations to COLLECTED. The calculation only matched FINALIZED, so a second
  run in the same pay period, or a recalculation of the same run after approval, found
  nothing. COLLECTED means "already carried into payroll" — exactly the state a re-run has
  to reproduce — so both are accepted here.
* **No company scoping.** The join matched on employee and pay period alone, so a charge
  from another company's sheet could land on the employee.
* **Location scoping on the sheet, not the employee.** Charges were then limited to sheets
  at the run's own locations. People eat at messes other than their own site's, so a Head
  Office employee fed at Ashulia was charged by no run at all: the Head Office run skipped
  the Ashulia sheet, and the Ashulia run does not hold the employee. An employee is charged
  for every chargeable sheet in the run's company and pay period, whichever location it
  belongs to. That cannot double-charge: an employee sits in only one run per pay period
  (``_validate_no_duplicate_employees_in_pay_period``), and each debited row is one meal.
* **A silent zero.** A header still in DRAFT at calculation time produced no deduction and
  no message anywhere. :func:`collect` reports that as a warning the run surfaces.

The deduction-type name is matched case-insensitively against :data:`DEDUCTION_NAME` rather
than compared with ``==`` in four separate places, where a stray space or a capitalisation
would have double-charged the employee: they would have paid both the configured amount and
the real one.
"""

from contextvars import ContextVar
from decimal import Decimal

from django.db.models import Sum

#: The deduction-type name that mess fooding replaces. Compared case-insensitively and
#: whitespace-insensitively; see :func:`is_mess_fooding_deduction`.
DEDUCTION_NAME = 'Mess Fooding'

#: Header states whose debited rows count towards payroll. FINALIZED is the state a header
#: reaches when it is ready to be charged; COLLECTED is the state payroll approval moves it
#: to afterwards. Excluding COLLECTED made every recalculation lose the deduction.
CHARGEABLE_HEADER_STATUSES = ('FINALIZED', 'COLLECTED')

#: ``{(employee_pk, pay_period_pk): Decimal}`` set only by the net pay projection, inside
#: its rolled-back transaction, to price a period whose sheet is not chargeable yet. Unset
#: everywhere else, so a real run always charges exactly the chargeable sheets.
PERIOD_OVERRIDES = ContextVar('mess_fooding_period_overrides', default=None)


def is_mess_fooding_deduction(name):
    """Whether a deduction-type name refers to mess fooding."""
    return str(name or '').strip().casefold() == DEDUCTION_NAME.casefold()


def _base_queryset(employee, payroll_run):
    """Debited rows for this employee, scoped to the run's company.

    Not scoped to the run's locations: the sheet's location is where the employee ate, not
    where they work, and the charge is theirs either way. See the module docstring.

    ``payroll_run`` may be ``None`` on the paths that only know a pay period; the employee's
    own company is used instead.
    """
    from mess_fooding.models import MessFoodingDebited

    queryset = MessFoodingDebited.objects.filter(
        employee=employee,
        mess_fooding_header__status__in=CHARGEABLE_HEADER_STATUSES,
    )

    company = getattr(payroll_run, 'company', None) or employee.employee_company
    if company is not None:
        queryset = queryset.filter(mess_fooding_header__mess_fooding__company=company)
    return queryset


def headers_charged_by_run(payroll_run, statuses=CHARGEABLE_HEADER_STATUSES):
    """Ids of the headers this run's employees are charged under, in its company and period.

    The one definition of "which sheets does this run collect" — approval, reversal and the
    collection backfill all ask it, so none of them can drift back to the run's locations
    while the calculation charges across them.
    """
    from mess_fooding.models import MessFoodingHeader

    return set(
        MessFoodingHeader.objects.filter(
            status__in=statuses,
            pay_period=payroll_run.pay_period,
            mess_fooding__company=payroll_run.company,
            mess_fooding_debited__employee__in=payroll_run.employees.all(),
        ).values_list('pk', flat=True)
    )


def amount_for_period(employee, pay_period, payroll_run=None):
    """What this employee owes for one pay period."""
    overrides = PERIOD_OVERRIDES.get()
    if overrides and (employee.pk, pay_period.pk) in overrides:
        return Decimal(overrides[(employee.pk, pay_period.pk)])
    total = (_base_queryset(employee, payroll_run)
             .filter(mess_fooding_header__pay_period=pay_period)
             .aggregate(total=Sum('amount'))['total'])
    return Decimal(total or '0.00')


def amount_for_fiscal_year(employee, fiscal_year_start, fiscal_year_end, payroll_run=None):
    """What this employee owes across a fiscal year, for the annual projection."""
    total = (_base_queryset(employee, payroll_run)
             .filter(mess_fooding_header__pay_period__start_date__gte=fiscal_year_start,
                     mess_fooding_header__pay_period__end_date__lte=fiscal_year_end)
             .aggregate(total=Sum('amount'))['total'])
    return Decimal(total or '0.00')


def unready_header_warning(payroll_run):
    """
    A message naming locations whose mess fooding is not chargeable yet, or ``None``.

    A header still in DRAFT or SUBMITTED when payroll calculates means nobody at that
    location is charged for their meals, and the run gives no sign of it. The run puts this
    in its calculation errors so the shortfall is visible before anyone approves it.
    """
    from django.db.models import Q
    from mess_fooding.models import MessFoodingHeader

    # The run's own sites, and any other site whose sheet charges one of its employees —
    # the second is where a cross-site charge would otherwise go missing without a word.
    unready = (MessFoodingHeader.objects
               .filter(pay_period=payroll_run.pay_period,
                       mess_fooding__company=payroll_run.company)
               .filter(Q(mess_fooding__location__in=payroll_run.location.all())
                       | Q(mess_fooding_debited__employee__in=payroll_run.employees.all()))
               .exclude(status__in=CHARGEABLE_HEADER_STATUSES)
               .select_related('mess_fooding__location')
               .distinct())

    names = sorted({header.mess_fooding.location.name for header in unready})
    if not names:
        return None
    return (
        f"Mess fooding was not deducted for {', '.join(names)}: the mess fooding sheet for "
        f"this pay period is not finalized yet."
    )
