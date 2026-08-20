"""
Mess fooding as a payroll deduction.

Mess fooding is entered per location as a ``MessFoodingHeader`` for a pay period, with one
``MessFoodingDebited`` row per employee. Payroll turns the employee's total for the period
into a single deduction that replaces whatever fixed "Mess Fooding" amount their salary
structure or employee-deduction record configures — the real charge is what they actually
ate, not the standing figure.

Three things used to make the deduction silently vanish, which is what "in some cases it
doesn't fetch mess fooding" meant:

* **The header status moves underneath payroll.** Approving a run flips every FINALIZED
  header at its locations to COLLECTED. The calculation only matched FINALIZED, so a second
  run in the same pay period, or a recalculation of the same run after approval, found
  nothing. COLLECTED means "already carried into payroll" — exactly the state a re-run has
  to reproduce — so both are accepted here.
* **No company or location scoping.** The join matched on employee and pay period alone, so
  an employee appearing under two ``MessFooding`` rows had both amounts summed.
* **A silent zero.** A header still in DRAFT at calculation time produced no deduction and
  no message anywhere. :func:`collect` reports that as a warning the run surfaces.

The deduction-type name is matched case-insensitively against :data:`DEDUCTION_NAME` rather
than compared with ``==`` in four separate places, where a stray space or a capitalisation
would have double-charged the employee: they would have paid both the configured amount and
the real one.
"""

from decimal import Decimal

from django.db.models import Sum

#: The deduction-type name that mess fooding replaces. Compared case-insensitively and
#: whitespace-insensitively; see :func:`is_mess_fooding_deduction`.
DEDUCTION_NAME = 'Mess Fooding'

#: Header states whose debited rows count towards payroll. FINALIZED is the state a header
#: reaches when it is ready to be charged; COLLECTED is the state payroll approval moves it
#: to afterwards. Excluding COLLECTED made every recalculation lose the deduction.
CHARGEABLE_HEADER_STATUSES = ('FINALIZED', 'COLLECTED')


def is_mess_fooding_deduction(name):
    """Whether a deduction-type name refers to mess fooding."""
    return str(name or '').strip().casefold() == DEDUCTION_NAME.casefold()


def _base_queryset(employee, payroll_run):
    """Debited rows for this employee, scoped to the run's own company and locations.

    ``payroll_run`` may be ``None`` on the paths that only know a pay period; the scoping is
    then limited to the employee's own company, which is still narrower than no scoping at
    all.
    """
    from mess_fooding.models import MessFoodingDebited

    queryset = MessFoodingDebited.objects.filter(
        employee=employee,
        mess_fooding_header__status__in=CHARGEABLE_HEADER_STATUSES,
    )

    company = getattr(payroll_run, 'company', None) or employee.employee_company
    if company is not None:
        queryset = queryset.filter(mess_fooding_header__mess_fooding__company=company)

    if payroll_run is not None:
        locations = list(payroll_run.location.all())
        if locations:
            queryset = queryset.filter(
                mess_fooding_header__mess_fooding__location__in=locations
            )
    return queryset


def amount_for_period(employee, pay_period, payroll_run=None):
    """What this employee owes for one pay period."""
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
    from mess_fooding.models import MessFoodingHeader

    locations = list(payroll_run.location.all())
    if not locations:
        return None

    unready = (MessFoodingHeader.objects
               .filter(pay_period=payroll_run.pay_period,
                       mess_fooding__company=payroll_run.company,
                       mess_fooding__location__in=locations)
               .exclude(status__in=CHARGEABLE_HEADER_STATUSES)
               .select_related('mess_fooding__location'))

    names = sorted({header.mess_fooding.location.name for header in unready})
    if not names:
        return None
    return (
        f"Mess fooding was not deducted for {', '.join(names)}: the mess fooding sheet for "
        f"this pay period is not finalized yet."
    )
