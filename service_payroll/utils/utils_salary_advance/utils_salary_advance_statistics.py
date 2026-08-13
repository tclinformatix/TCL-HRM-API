import datetime
from decimal import Decimal
from django.db.models import Sum, Count
from ...models import SalaryAdvance, AdvanceRecovery, PayPeriod, PayrollRun, PayrollSettings, EmployeeBasicInformation
from business_company.models import Company

DISBURSED_STATUSES = ['APPROVED', 'PAID', 'RECOVERED']
ACTIVE_STATUSES = ['APPROVED', 'PAID']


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
        latest_paid_run = PayrollRun.objects.filter(
            company=company, status='PAID'
        ).select_related('pay_period').order_by('-pay_period__start_date').first()

        if latest_paid_run:
            return PayPeriod.objects.filter(
                company=company, start_date__gt=latest_paid_run.pay_period.start_date
            ).order_by('start_date').first()

        return PayPeriod.objects.filter(company=company).order_by('start_date').first()

    @staticmethod
    def _estimate_next_period(company, prev_end_date):
        """Project the next pay period's (name, start_date, end_date) from the
        company's payroll frequency when no real PayPeriod row exists yet for it."""
        try:
            frequency = PayrollSettings.objects.get(company=company).payroll_frequency
        except PayrollSettings.DoesNotExist:
            frequency = 'MONTHLY'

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

        installments_remaining = max(advance.recovery_installments - installments_paid, 0)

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

        future_periods_breakdown = []
        remaining = remaining_after_current
        if (remaining > 0 and installments_remaining > 0 and current_pay_period
                and advance.status in ACTIVE_STATUSES):
            future_period_qs = PayPeriod.objects.filter(
                company=advance.employee.employee_company, start_date__gt=current_pay_period.start_date
            )
            if recovery_start_period:
                future_period_qs = future_period_qs.filter(
                    start_date__gte=recovery_start_period.start_date
                )
            real_future_periods = list(future_period_qs.order_by('start_date')[:installments_remaining])

            last_end_date = current_pay_period.end_date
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
                        advance.employee.employee_company, last_end_date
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
        if current['id'] is not None:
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

    def employee_stats(self, employee_id, advance_id):
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(employee_id=employee_id)

        current_pay_period = self.get_current_pay_period(employee.employee_company)

        advance = SalaryAdvance.objects.prefetch_related(
            'recoveries__pay_period'
        ).get(employee=employee, id=advance_id)

        current_advance = self._advance_summary(advance)
        breakdown = self.compute_advance_breakdown(advance, current_pay_period)
        current_advance['period_breakdown'] = self._combined_period_breakdown(breakdown)

        other_advances = SalaryAdvance.objects.filter(
            employee=employee, advance_date__lt=advance.advance_date
        ).exclude(id=advance_id).order_by('-advance_date')

        other_advances_list = [
            {
                'id': other_advance.id,
                'advance_date': other_advance.advance_date,
                'advance_amount': other_advance.advance_amount,
                'recovered_amount': other_advance.total_recovered,
                'remaining_balance': other_advance.remaining_balance,
                'status': other_advance.status,
                'status_display': other_advance.get_status_display(),
            }
            for other_advance in other_advances
        ]

        return {
            'employee': self._employee_summary(employee),
            'current_advance': current_advance,
            'other_advances': other_advances_list,
        }

    def _pay_period_stats(self,period):
        company = period.company
        is_processed = period.payroll_processed_date is not None
        entries = []

        if is_processed:
            recoveries = AdvanceRecovery.objects.filter(
                pay_period=period,
                advance__employee__employee_company=company
            ).select_related(
                "advance__employee__employee_department",
                "advance__employee__employee_designation",
            )

            for recovery in recoveries:
                entries.append({
                    "employee": self._employee_summary(recovery.advance.employee),
                    "advance_id": recovery.advance_id,
                    "amount_recovered": recovery.amount_recovered,
                    "balance_after": recovery.advance.remaining_balance,
                })

            total = sum(
                (entry["amount_recovered"] for entry in entries),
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
