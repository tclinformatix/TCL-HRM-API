import datetime
import math
from decimal import Decimal
from django.db.models import Sum, Count
from ...models import SalaryAdvance, AdvanceRecovery, PayPeriod, PayrollRun, PayrollSettings, EmployeeBasicInformation
from business_company.models import Company
from system_manager.utils.private_user_data import PrivateUserData
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    attach_period_vouchers,
)

# Derived, never restated. These were literals from before DISBURSED existed; migration 0099
# then moved every advance off PAID, so an advance actually being recovered matched neither
# list and the legacy advance reports went blank. See SalaryAdvance.PAID_STATUSES and
# reports/base/recovery.py, which share the fix.
ACTIVE_STATUSES = list(SalaryAdvance.PAID_STATUSES)
DISBURSED_STATUSES = ACTIVE_STATUSES + ['RECOVERED']
# Not disbursed yet, but still headed there — shown a projected recovery schedule.
PLANNED_STATUSES = ('DRAFT', 'PENDING', 'APPROVED')


class SalaryAdvanceStatistics:

    def __init__(self, request):
        self.request = request

    @staticmethod
    def get_current_pay_period(company):
        """
        "Current" pay period = the pay period right after the latest one whose
        PayrollRun has been PAID. Not calendar-date based: if March's payroll
        is paid, April is "current". Before any payroll has ever been paid,
        the earliest pay period is "current".
        """
        # APPROVED counts too: that is when the run's recoveries are posted, so a period
        # approved but not yet paid out is already behind us as far as balances go.
        latest_paid_run = PayrollRun.objects.filter(
            company=company, status__in=('APPROVED', 'PAID')
        ).select_related('pay_period').order_by('-pay_period__start_date').first()

        if latest_paid_run:
            return PayPeriod.objects.filter(
                company=company, start_date__gt=latest_paid_run.pay_period.start_date
            ).order_by('start_date').first()

        return PayPeriod.objects.filter(company=company).order_by('start_date').first()

    @staticmethod
    def _payroll_frequency(company):
        try:
            return PayrollSettings.objects.get(company=company).payroll_frequency
        except PayrollSettings.DoesNotExist:
            return 'MONTHLY'

    @staticmethod
    def _estimate_next_period(company, prev_end_date, frequency=None):
        """Project the next pay period's (name, start_date, end_date) from the
        company's payroll frequency when no real PayPeriod row exists yet for it.

        `frequency` is passed in by callers that project several periods in a
        row — it is a per-company setting, so re-reading it per projected period
        was pure repetition. See the same change on the loan side."""
        if frequency is None:
            frequency = SalaryAdvanceStatistics._payroll_frequency(company)

        start = prev_end_date + datetime.timedelta(days=1)

        if frequency == 'WEEKLY':
            end = start + datetime.timedelta(days=6)
            name = f"Week of {start.strftime('%d %b %Y')}"
        elif frequency == 'BI_WEEKLY':
            end = start + datetime.timedelta(days=13)
            name = f"Bi-Week of {start.strftime('%d %b %Y')}"
        else:
            start_day = start.day
            if start.month == 12:
                next_month_start = start.replace(year=start.year + 1, month=1, day=1)
            else:
                next_month_start = start.replace(month=start.month + 1, day=1)
            try:
                next_month_start = next_month_start.replace(day=start_day)
            except ValueError:
                pass
            end = next_month_start - datetime.timedelta(days=1)
            name = f"{start.strftime('%B %Y')}"

        return name, start, end

    @staticmethod
    def compute_advance_breakdown(advance, current_pay_period):
        paid_in_past_periods = Decimal('0.00')
        paid_in_current_period = Decimal('0.00')
        installments_paid = 0
        past_periods_by_id = {}

        for recovery in advance.recoveries.select_related('pay_period').order_by('recovery_date'):
            installments_paid += 1
            if current_pay_period and recovery.pay_period_id == current_pay_period.id:
                paid_in_current_period += recovery.amount_recovered
            else:
                paid_in_past_periods += recovery.amount_recovered
                key = recovery.pay_period_id or f'manual-{recovery.id}'
                if key not in past_periods_by_id:
                    past_periods_by_id[key] = {
                        'id': recovery.pay_period_id,
                        'name': recovery.pay_period.period_name if recovery.pay_period else 'Manual',
                        'amount_paid': Decimal('0.00'),
                    }
                past_periods_by_id[key]['amount_paid'] += recovery.amount_recovered

        past_periods_breakdown = list(past_periods_by_id.values())

        # Driven by the balance still owed, not by the installment counter. A
        # partially-recovered period still books one AdvanceRecovery row, so
        # `recovery_installments - installments_paid` reached 0 while money was
        # still outstanding (e.g. a single-installment 30,000 advance that only
        # recovered 24,000: the leftover 6,000 was never scheduled as due).
        # Deriving the count from the remaining balance rolls any under-recovery
        # into the next period(s) regardless of the original installment count.
        if advance.installment_amount and advance.installment_amount > 0:
            installments_remaining = math.ceil(
                advance.remaining_balance / advance.installment_amount
            )
        else:
            installments_remaining = 1 if advance.remaining_balance > 0 else 0

        # Mirrors the real payroll engine's eligibility check (recovery_start_period.start_date
        # <= pay_period.end_date, see PayrollUtils._calculate_monthly_advance_deduction) so the
        # breakdown doesn't show a period as "current" and due before recovery is actually allowed.
        recovery_start_period = advance.recovery_start_period
        is_recovery_eligible = (
            not recovery_start_period or current_pay_period is None
            or recovery_start_period.start_date <= current_pay_period.end_date
        )

        if (advance.status in ACTIVE_STATUSES and advance.remaining_balance > 0
                and paid_in_current_period <= 0 and installments_remaining > 0
                and is_recovery_eligible):
            due_in_current_period = min(advance.installment_amount, advance.remaining_balance)
            installments_remaining -= 1
        else:
            due_in_current_period = Decimal('0.00')

        remaining_after_current = advance.remaining_balance - due_in_current_period
        if remaining_after_current < 0:
            remaining_after_current = Decimal('0.00')

        # An advance not yet disbursed still has a planned schedule: nothing is due now,
        # so the whole balance falls from the current period (or the recovery start,
        # whichever is later) onwards — that month included.
        is_active = advance.status in ACTIVE_STATUSES
        is_planned = advance.status in PLANNED_STATUSES

        future_periods_breakdown = []
        remaining = remaining_after_current
        if (remaining > 0 and installments_remaining > 0 and current_pay_period
                and (is_active or is_planned)):
            future_period_qs = PayPeriod.objects.filter(company=advance.employee.employee_company)
            if is_active:
                future_period_qs = future_period_qs.filter(start_date__gt=current_pay_period.start_date)
            else:
                future_period_qs = future_period_qs.filter(start_date__gte=current_pay_period.start_date)
            if recovery_start_period:
                future_period_qs = future_period_qs.filter(
                    start_date__gte=recovery_start_period.start_date
                )
            real_future_periods = list(future_period_qs.order_by('start_date')[:installments_remaining])

            # Resolved once for the whole projection rather than inside the loop.
            frequency = SalaryAdvanceStatistics._payroll_frequency(advance.employee.employee_company)
            last_end_date = current_pay_period.end_date
            if is_planned:
                # The planned schedule includes the current period itself.
                last_end_date = current_pay_period.start_date - datetime.timedelta(days=1)
            if recovery_start_period:
                # Projected periods must not land before recovery is allowed to start.
                last_end_date = max(
                    last_end_date,
                    recovery_start_period.start_date - datetime.timedelta(days=1),
                )
            for index in range(1, installments_remaining + 1):
                if index <= len(real_future_periods):
                    period = real_future_periods[index - 1]
                    period_id, period_name = period.id, period.period_name
                    last_end_date = period.end_date
                    is_estimated = False
                else:
                    # No PayPeriod row exists yet this far ahead; project one from the
                    # company's payroll frequency so the borrower still sees a schedule.
                    period_name, _, period_end = SalaryAdvanceStatistics._estimate_next_period(
                        advance.employee.employee_company, last_end_date, frequency=frequency
                    )
                    period_id = None
                    last_end_date = period_end
                    is_estimated = True

                is_last_installment = index == installments_remaining
                amount_due = remaining if is_last_installment else min(advance.installment_amount, remaining)
                future_periods_breakdown.append({
                    'id': period_id,
                    'name': period_name,
                    'amount_due': amount_due,
                    'is_estimated': is_estimated,
                })
                remaining -= amount_due
                if remaining <= 0:
                    break

        return {
            'paid_in_past_periods': paid_in_past_periods,
            'past_periods_breakdown': past_periods_breakdown,
            'current_period': {
                'id': current_pay_period.id if current_pay_period else None,
                'name': current_pay_period.period_name if current_pay_period else None,
                'already_paid': paid_in_current_period,
                'due_amount': due_in_current_period,
                # Part of the schedule only once recovery has started, or when something
                # was actually collected in it — July must not show on an August advance.
                'in_schedule': current_pay_period is not None and (
                    paid_in_current_period > 0
                    or (advance.status in ACTIVE_STATUSES and is_recovery_eligible)
                ),
            },
            'remaining_in_future_periods': {
                'total': remaining_after_current,
                'unscheduled': remaining,
                'periods': future_periods_breakdown,
            },
        }

    def _employee_summary(self, employee):
        return {
            'employee_id': employee.employee_id,
            'employee_full_name': employee.employee_full_name(),
            # The FK column, not the relation — see the loan-side twin.
            'company_id': employee.employee_company_id,
            'department': employee.employee_department.name if employee.employee_department else None,
            'designation': employee.employee_designation.title if employee.employee_designation else None,
            'location': employee.employee_working_location.name if employee.employee_working_location else None
        }

    def _advance_summary(self, advance):
        return {
            'id': advance.id,
            'advance_amount': advance.advance_amount,
            'advance_date': advance.advance_date,
            'recovery_installments': advance.recovery_installments,
            'installment_amount': advance.installment_amount,
            'total_recovered': advance.total_recovered,
            'remaining_balance': advance.remaining_balance,
            'status': advance.status,
            'status_display': advance.get_status_display(),
            'reason': advance.reason,
        }

    def _combined_period_breakdown(self, breakdown):
        combined = []

        for period in breakdown['past_periods_breakdown']:
            combined.append({
                'pay_period_id': period['id'],
                'pay_period_name': period['name'],
                'status': 'past',
                'collected': period['amount_paid'],
                'due': Decimal('0.00'),
            })

        current = breakdown['current_period']
        if current['id'] is not None and current['in_schedule']:
            combined.append({
                'pay_period_id': current['id'],
                'pay_period_name': current['name'],
                'status': 'current',
                'collected': current['already_paid'],
                'due': current['due_amount'],
            })

        for period in breakdown['remaining_in_future_periods']['periods']:
            combined.append({
                'pay_period_id': period['id'],
                'pay_period_name': period['name'],
                'status': 'future',
                'collected': Decimal('0.00'),
                'due': period['amount_due'],
                'is_estimated': period.get('is_estimated', False),
            })

        # Which voucher recognised each recovery. An advance recovery has no voucher of its
        # own — it is a credit inside that month's payroll accrual — so the link is to the
        # accrual, and only for periods where something was actually collected.
        attach_period_vouchers(combined)
        return combined

    def company_stats(self, company_id, start_date=None, end_date=None, pay_period_id=None):
        pay_period_stats = None

        if pay_period_id:
            period = PayPeriod.objects.get(pk=pay_period_id, company_id=company_id)
            start_date, end_date = period.start_date, period.end_date
            pay_period_stats = self._pay_period_stats(period)

        advances = SalaryAdvance.objects.filter(
            employee__employee_company_id=company_id
        )
        recoveries = AdvanceRecovery.objects.filter(
            advance__employee__employee_company_id=company_id
        )

        date_filtered_advances = advances
        date_filtered_recoveries = recoveries

        if start_date:
            date_filtered_advances = date_filtered_advances.filter(
                advance_date__gte=start_date
            )
            date_filtered_recoveries = date_filtered_recoveries.filter(
                recovery_date__gte=start_date
            )

        if end_date:
            date_filtered_advances = date_filtered_advances.filter(
                advance_date__lte=end_date
            )
            date_filtered_recoveries = date_filtered_recoveries.filter(
                recovery_date__lte=end_date
            )

        total_advance_taken = date_filtered_advances.filter(
            status__in=DISBURSED_STATUSES
        ).aggregate(
            total=Sum("advance_amount")
        )["total"] or Decimal("0.00")

        total_recovered = date_filtered_recoveries.aggregate(
            total=Sum("amount_recovered")
        )["total"] or Decimal("0.00")

        total_outstanding = advances.filter(
            status__in=ACTIVE_STATUSES
        ).aggregate(
            total=Sum("remaining_balance")
        )["total"] or Decimal("0.00")

        status_breakdown = []
        status_counts = date_filtered_advances.values("status").annotate(
            count=Count("id"),
            amount=Sum("advance_amount")
        )

        counts_by_status = {row["status"]: row for row in status_counts}

        for status_code, status_label in SalaryAdvance.STATUS_CHOICES:
            row = counts_by_status.get(status_code)
            status_breakdown.append({
                "status": status_code,
                "label": status_label,
                "count": row["count"] if row else 0,
                "amount": row["amount"] if row else Decimal("0.00"),
            })

        return {
            "filters": {
                "company_id": company_id,
                "start_date": start_date,
                "end_date": end_date,
                "pay_period_id": pay_period_id,
            },
            "totals": {
                "total_advance_taken": total_advance_taken,
                "total_recovered": total_recovered,
                "total_outstanding": total_outstanding,
            },
            "status_breakdown": status_breakdown,
            "pay_period": pay_period_stats,   # Only populated when pay_period_id is provided
        }

    def employee_stats(self, advance_id, employee_id=None):
        """`employee_id` is optional — see EmployeeLoanStatistics.employee_stats
        for why. Enforced when supplied, derived from the advance otherwise."""
        advance_queryset = SalaryAdvance.objects.prefetch_related(
            'recoveries__pay_period'
        ).select_related(
            'employee__employee_company', 'employee__employee_department',
            'employee__employee_designation',
        )
        if employee_id:
            advance = advance_queryset.get(employee__employee_id=employee_id, id=advance_id)
        else:
            advance = advance_queryset.get(id=advance_id)

        employee = advance.employee
        PrivateUserData.can_action(self.request, employee.employee_company.pk)

        current_pay_period = self.get_current_pay_period(employee.employee_company)

        current_advance = self._advance_summary(advance)
        breakdown = self.compute_advance_breakdown(advance, current_pay_period)
        current_advance['period_breakdown'] = self._combined_period_breakdown(breakdown)

        # Every *other* advance this employee holds, not only the ones raised
        # earlier. See the same fix on the loan side: filtering by
        # `advance_date__lt` hid concurrent records, so the page could show an
        # employee as having no history while they held two other open advances.
        other_advances = SalaryAdvance.objects.filter(
            employee=employee
        ).exclude(id=advance_id).order_by('-advance_date')

        other_advances_list = [self._history_entry(other) for other in other_advances]

        return {
            'employee': self._employee_summary(employee),
            'current_advance': current_advance,
            'other_advances': other_advances_list,
            'summary': self._lifetime_summary(employee),
        }

    def employee_portfolio(self, employee):
        """Everything one employee needs about their own advances, in one call.

        Mirrors EmployeeLoanStatistics.employee_portfolio — see there for why
        this exists and why it does not go through SalaryAdvanceSerializer."""
        PrivateUserData.can_action(self.request, employee.employee_company.pk)

        current_pay_period = self.get_current_pay_period(employee.employee_company)

        advances = SalaryAdvance.objects.filter(employee=employee).prefetch_related(
            'recoveries__pay_period'
        ).order_by('-advance_date', '-id')

        active, pending, history = [], [], []
        due_by_advance = []
        total_due = Decimal('0.00')

        for advance in advances:
            entry = self._history_entry(advance)
            if advance.status in ACTIVE_STATUSES:
                breakdown = self.compute_advance_breakdown(advance, current_pay_period)
                entry['period_breakdown'] = self._combined_period_breakdown(breakdown)
                due = breakdown['current_period']['due_amount']
                if due > 0:
                    total_due += due
                    due_by_advance.append({'advance_id': advance.id, 'amount': due})
                active.append(entry)
            elif advance.status in ('DRAFT', 'PENDING'):
                entry['can_edit'] = advance.status == 'DRAFT'
                entry['can_submit'] = advance.status == 'DRAFT'
                entry['can_delete'] = advance.status == 'DRAFT'
                pending.append(entry)
            else:
                history.append(entry)

        return {
            'employee': self._employee_summary(employee),
            'summary': self._lifetime_summary(employee),
            'active': active,
            'pending': pending,
            'history': history,
            'next_deduction': {
                'pay_period_id': current_pay_period.id if current_pay_period else None,
                'pay_period_name': current_pay_period.period_name if current_pay_period else None,
                'total_due': total_due,
                'per_advance': due_by_advance,
            },
        }

    def _history_entry(self, advance):
        """One row of the employee's advance history.

        Mirrors EmployeeLoanStatistics._history_entry: enough to read the row
        without opening the advance — how far through it is and whether it is
        settled — plus the id, so the row can link to its own details page.
        """
        principal = advance.advance_amount or Decimal('0.00')
        recovered = advance.total_recovered or Decimal('0.00')
        return {
            'id': advance.id,
            'advance_date': advance.advance_date,
            'advance_amount': principal,
            'recovery_installments': advance.recovery_installments,
            'installment_amount': advance.installment_amount,
            'recovered_amount': recovered,
            'remaining_balance': advance.remaining_balance,
            'recovered_percentage': float(recovered / principal * 100) if principal > 0 else 0.0,
            'is_settled': advance.status == 'RECOVERED' or (advance.remaining_balance or 0) <= 0,
            'status': advance.status,
            'status_display': advance.get_status_display(),
        }

    def _lifetime_summary(self, employee):
        """Everything this employee has ever drawn, across all their advances."""
        disbursed = SalaryAdvance.objects.filter(
            employee=employee, status__in=DISBURSED_STATUSES)
        aggregates = disbursed.aggregate(
            total_taken=Sum('advance_amount'),
            total_recovered=Sum('total_recovered'),
        )
        outstanding = SalaryAdvance.objects.filter(
            employee=employee, status__in=ACTIVE_STATUSES
        ).aggregate(total=Sum('remaining_balance'))['total'] or Decimal('0.00')

        return {
            'advance_count': disbursed.count(),
            'total_taken': aggregates['total_taken'] or Decimal('0.00'),
            'total_recovered': aggregates['total_recovered'] or Decimal('0.00'),
            'total_outstanding': outstanding,
        }

    def _pay_period_stats(self,period):
        company = period.company
        # Recoveries are posted when a run is approved; payroll_processed_date is only set
        # from admin, so every period approved through the normal flow read as unprocessed.
        from service_payroll.reports.base.recovery import advance_balances_after, period_is_posted
        is_processed = period_is_posted(period)
        entries = []

        if is_processed:
            recoveries = AdvanceRecovery.objects.filter(
                pay_period=period,
                advance__employee__employee_company=company
            ).select_related(
                "advance__employee__employee_department",
                "advance__employee__employee_designation",
            )

            # One entry per advance (installment + arrears collected in the same period),
            # with the balance as at the end of this period rather than today's.
            by_advance = {}
            for recovery in recoveries:
                entry = by_advance.get(recovery.advance_id)
                if entry is None:
                    entry = by_advance[recovery.advance_id] = {
                        "employee": self._employee_summary(recovery.advance.employee),
                        "advance_id": recovery.advance_id,
                        "amount_recovered": Decimal("0.00"),
                        "_advance": recovery.advance,
                    }
                entry["amount_recovered"] += recovery.amount_recovered
            balances = advance_balances_after(
                [e["_advance"] for e in by_advance.values()], period)
            for entry in by_advance.values():
                entry["balance_after"] = balances[entry.pop("_advance").pk]
                entries.append(entry)

            total = sum(
                (entry["amount_recovered"] for entry in entries),
                Decimal("0.00"),
            )
            # See the loan version: returned unconditionally but only assigned
            # in the unprocessed branch, so every processed period raised
            # UnboundLocalError.
            total_remaining = sum(
                (entry["balance_after"] for entry in entries),
                Decimal("0.00"),
            )

        else:
            active_advances = SalaryAdvance.objects.filter(
                employee__employee_company=company,
                status__in=ACTIVE_STATUSES,
                remaining_balance__gt=0,
            ).select_related(
                "employee__employee_department",
                "employee__employee_designation",
            )

            for advance in active_advances:
                breakdown = self.compute_advance_breakdown(advance, period)
                due_amount = breakdown["current_period"]["due_amount"]

                if due_amount > 0:
                    entries.append({
                        "employee": self._employee_summary(advance.employee),
                        "advance_id": advance.id,
                        "expected_amount": due_amount,
                        "remaining_after": advance.remaining_balance - due_amount,
                    })

            total = sum(
                (entry["expected_amount"] for entry in entries),
                Decimal("0.00"),
            )
            total_remaining = sum(
                (entry["remaining_after"] for entry in entries),
                Decimal('0.00'),
            )

        return {
            "id": period.id,
            "name": period.period_name,
            "start_date": period.start_date,
            "end_date": period.end_date,
            "is_processed": is_processed,
            "entries": entries,
            "total": total,
            "total_remaining":total_remaining
        }
