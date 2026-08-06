from decimal import Decimal
from django.db.models import Sum, Count
from ...models import SalaryAdvance, AdvanceRecovery, PayPeriod, EmployeeBasicInformation
from business_company.models import Company

DISBURSED_STATUSES = ['APPROVED', 'PAID', 'RECOVERED']
ACTIVE_STATUSES = ['APPROVED', 'PAID']


class SalaryAdvanceStatistics:

    def __init__(self, request):
        self.request = request

    @staticmethod
    def get_current_pay_period(company):
        """
        "Current" pay period = the earliest one whose payroll hasn't been
        processed yet (payment_date is only ever set once payroll
        actually runs for that period). Not calendar-date based: if March's
        payroll is paid, April is "current".
        """
        return PayPeriod.objects.filter(
            company=company, payment_date__isnull=True
        ).order_by('start_date').first()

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

        if (advance.status in ACTIVE_STATUSES and advance.remaining_balance > 0
                and paid_in_current_period <= 0 and installments_remaining > 0):
            due_in_current_period = min(advance.installment_amount, advance.remaining_balance)
            installments_remaining -= 1
        else:
            due_in_current_period = Decimal('0.00')

        remaining_after_current = advance.remaining_balance - due_in_current_period
        if remaining_after_current < 0:
            remaining_after_current = Decimal('0.00')

        future_periods_breakdown = []
        remaining = remaining_after_current
        if remaining > 0 and installments_remaining > 0 and current_pay_period:
            future_periods = PayPeriod.objects.filter(
                company=advance.employee.employee_company, start_date__gt=current_pay_period.start_date
            ).order_by('start_date')[:installments_remaining]

            for index, period in enumerate(future_periods, start=1):
                is_last_installment = index == installments_remaining
                amount_due = remaining if is_last_installment else min(advance.installment_amount, remaining)
                future_periods_breakdown.append({
                    'id': period.id,
                    'name': period.period_name,
                    'amount_due': amount_due,
                })
                remaining -= amount_due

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

    def _recovery_list(self, advance):
        return [
            {
                'id': recovery.id,
                'pay_period_id': recovery.pay_period_id,
                'pay_period_name': recovery.pay_period.period_name if recovery.pay_period else None,
                'recovery_date': recovery.recovery_date,
                'amount_recovered': recovery.amount_recovered,
                'remarks': recovery.remarks,
            }
            for recovery in advance.recoveries.all()
        ]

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

    def employee_stats(self, employee_id, advance_id=None):
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(employee_id=employee_id)


        current_pay_period = self.get_current_pay_period(employee.employee_company)
        advances = SalaryAdvance.objects.filter(employee=employee).prefetch_related('recoveries__pay_period').order_by('-advance_date')

        if advance_id:
            advances = advances.filter(id=advance_id)

        current_advance = None
        history = []
        lifetime_taken = Decimal('0.00')
        lifetime_recovered = Decimal('0.00')
        lifetime_outstanding = Decimal('0.00')

        for advance in advances:
            data = self._advance_summary(advance)
            data['recoveries'] = self._recovery_list(advance)

            if advance.status in DISBURSED_STATUSES:
                lifetime_taken += advance.advance_amount
                lifetime_recovered += advance.total_recovered

            if advance.status in (['PENDING'] + ACTIVE_STATUSES):
                data['breakdown'] = self.compute_advance_breakdown(advance, current_pay_period)
                lifetime_outstanding += advance.remaining_balance
                current_advance = data
            else:
                history.append(data)

        return {
            'employee': self._employee_summary(employee),
            'current_advance': current_advance,
            'history': history,
            'summary': {
                'total_taken': lifetime_taken,
                'total_recovered': lifetime_recovered,
                'total_outstanding': lifetime_outstanding,
            },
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
