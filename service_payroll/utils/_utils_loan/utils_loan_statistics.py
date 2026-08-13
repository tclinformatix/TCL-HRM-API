import datetime
from decimal import Decimal
from django.db.models import Sum, Count
from ...models import EmployeeLoan, LoanRepayment, PayPeriod, PayrollRun, EmployeeBasicInformation, PayrollSettings
from system_manager.utils.private_user_data import PrivateUserData

DISBURSED_STATUSES = ['APPROVED', 'ACTIVE', 'COMPLETED']
ACTIVE_STATUSES = ['APPROVED', 'ACTIVE']


class EmployeeLoanStatistics:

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
    def _get_payroll_run(company, pay_period):
        """Most recent non-cancelled run for a period. skip_loan_for_employee(s) only
        ever gets populated on the run once payroll calculation actually executes."""
        return PayrollRun.objects.filter(
            company=company, pay_period=pay_period
        ).exclude(status='CANCELLED').order_by('-created_at').first()

    @staticmethod
    def _skipped_employee_ids(payroll_run):
        if not payroll_run or not payroll_run.skip_loan_for_employee:
            return set()
        return set(payroll_run.skip_loan_for_employees.values_list('pk', flat=True))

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
    def compute_loan_breakdown(loan, current_pay_period, payroll_run=None):
        paid_in_past_periods = Decimal('0.00')
        paid_in_current_period = Decimal('0.00')
        installments_paid = 0
        past_periods_by_id = {}

        for repayment in loan.repayments.select_related('pay_period').order_by('repayment_date'):
            installments_paid += 1
            if current_pay_period and repayment.pay_period_id == current_pay_period.id:
                paid_in_current_period += repayment.amount_paid
            else:
                paid_in_past_periods += repayment.amount_paid
                key = repayment.pay_period_id or f'manual-{repayment.id}'
                if key not in past_periods_by_id:
                    past_periods_by_id[key] = {
                        'id': repayment.pay_period_id,
                        'name': repayment.pay_period.period_name if repayment.pay_period else 'Manual',
                        'amount_paid': Decimal('0.00'),
                        'skipped': False,
                        'sort_date': repayment.pay_period.start_date if repayment.pay_period else repayment.repayment_date,
                    }
                past_periods_by_id[key]['amount_paid'] += repayment.amount_paid

        # Also surface past periods where this loan's deduction was skipped
        # entirely (no repayment exists because the employee was in that
        # period's PayrollRun.skip_loan_for_employees).
        covered_period_ids = {pid for pid in past_periods_by_id if isinstance(pid, int)}
        skipped_period_qs = PayPeriod.objects.filter(
            company=loan.employee.employee_company, start_date__gte=loan.loan_date
        ).exclude(id__in=covered_period_ids).order_by('start_date')
        if current_pay_period:
            skipped_period_qs = skipped_period_qs.filter(start_date__lt=current_pay_period.start_date)

        for period in skipped_period_qs:
            past_payroll_run = EmployeeLoanStatistics._get_payroll_run(loan.employee.employee_company, period)
            if loan.employee_id in EmployeeLoanStatistics._skipped_employee_ids(past_payroll_run):
                past_periods_by_id[period.id] = {
                    'id': period.id,
                    'name': period.period_name,
                    'amount_paid': Decimal('0.00'),
                    'skipped': True,
                    'sort_date': period.start_date,
                }

        past_periods_breakdown = sorted(past_periods_by_id.values(), key=lambda p: p['sort_date'])
        for entry in past_periods_breakdown:
            entry.pop('sort_date', None)

        installments_remaining = max(loan.total_installments - installments_paid, 0)

        is_current_period_skipped = False
        if current_pay_period:
            if payroll_run is None:
                payroll_run = EmployeeLoanStatistics._get_payroll_run(
                    loan.employee.employee_company, current_pay_period
                )
            is_current_period_skipped = loan.employee_id in EmployeeLoanStatistics._skipped_employee_ids(payroll_run)

        if (loan.status in ACTIVE_STATUSES and loan.remaining_balance > 0
                and paid_in_current_period <= 0 and installments_remaining > 0
                and not is_current_period_skipped):
            due_in_current_period = min(loan.installment_amount, loan.remaining_balance)
            installments_remaining -= 1
        else:
            due_in_current_period = Decimal('0.00')

        remaining_after_current = loan.remaining_balance - due_in_current_period
        if remaining_after_current < 0:
            remaining_after_current = Decimal('0.00')

        future_periods_breakdown = []
        remaining = remaining_after_current
        if remaining > 0 and installments_remaining > 0 and current_pay_period:
            real_future_periods = list(PayPeriod.objects.filter(
                company=loan.employee.employee_company, start_date__gt=current_pay_period.start_date
            ).order_by('start_date')[:installments_remaining])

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
                    period_name, _, period_end = EmployeeLoanStatistics._estimate_next_period(
                        loan.employee.employee_company, last_end_date
                    )
                    period_id = None
                    last_end_date = period_end
                    is_estimated = True

                is_last_installment = index == installments_remaining
                amount_due = remaining if is_last_installment else min(loan.installment_amount, remaining)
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
                'skipped': is_current_period_skipped,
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

    def _loan_summary(self, loan):
        return {
            'id': loan.id,
            'loan_type': loan.loan_type.loan_name,
            'loan_amount': loan.loan_amount,
            'interest_rate': loan.interest_rate,
            'loan_date': loan.loan_date,
            'total_installments': loan.total_installments,
            'installment_amount': loan.installment_amount,
            'total_paid': loan.total_paid,
            'remaining_balance': loan.remaining_balance,
            'status': loan.status,
            'status_display': loan.get_status_display(),
            'remarks': loan.remarks,
        }

    def company_stats(self, company_id, start_date=None, end_date=None, pay_period_id=None):
        pay_period_stats = None
        PrivateUserData.can_action(self.request,company_id)
        if pay_period_id:
            period = PayPeriod.objects.get(pk=pay_period_id, company_id=company_id)
            start_date, end_date = period.start_date, period.end_date
            pay_period_stats = self._pay_period_stats(period)

        loans = EmployeeLoan.objects.filter(
            employee__employee_company_id=company_id
        )
        repayments = LoanRepayment.objects.filter(
            loan__employee__employee_company_id=company_id
        )

        date_filtered_loans = loans
        date_filtered_repayments = repayments

        if start_date:
            date_filtered_loans = date_filtered_loans.filter(
                loan_date__gte=start_date
            )
            date_filtered_repayments = date_filtered_repayments.filter(
                repayment_date__gte=start_date
            )

        if end_date:
            date_filtered_loans = date_filtered_loans.filter(
                loan_date__lte=end_date
            )
            date_filtered_repayments = date_filtered_repayments.filter(
                repayment_date__lte=end_date
            )

        total_loan_taken = date_filtered_loans.filter(
            status__in=DISBURSED_STATUSES
        ).aggregate(
            total=Sum("loan_amount")
        )["total"] or Decimal("0.00")

        total_recovered = date_filtered_repayments.aggregate(
            total=Sum("amount_paid")
        )["total"] or Decimal("0.00")

        total_outstanding = loans.filter(
            status__in=ACTIVE_STATUSES
        ).aggregate(
            total=Sum("remaining_balance")
        )["total"] or Decimal("0.00")

        status_breakdown = []
        status_counts = date_filtered_loans.values("status").annotate(
            count=Count("id"),
            amount=Sum("loan_amount")
        )

        counts_by_status = {row["status"]: row for row in status_counts}

        for status_code, status_label in EmployeeLoan.STATUS_CHOICES:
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
                "total_loan_taken": total_loan_taken,
                "total_recovered": total_recovered,
                "total_outstanding": total_outstanding,
            },
            "status_breakdown": status_breakdown,
            "pay_period": pay_period_stats,   # Only populated when pay_period_id is provided
        }

    def _combined_period_breakdown(self, breakdown):
        combined = []

        for period in breakdown['past_periods_breakdown']:
            combined.append({
                'pay_period_id': period['id'],
                'pay_period_name': period['name'],
                'status': 'skipped' if period['skipped'] else 'past',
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

    def employee_stats(self, employee_id, loan_id):
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(employee_id=employee_id)
        PrivateUserData.can_action(self.request, employee.employee_company.pk)
        current_pay_period = self.get_current_pay_period(employee.employee_company)
        current_payroll_run = self._get_payroll_run(employee.employee_company, current_pay_period) if current_pay_period else None

        loan = EmployeeLoan.objects.prefetch_related(
            'repayments__pay_period'
        ).select_related('loan_type').get(employee=employee, id=loan_id)

        current_loan = self._loan_summary(loan)
        breakdown = self.compute_loan_breakdown(loan, current_pay_period, payroll_run=current_payroll_run)
        current_loan['loan_deduction_skipped'] = breakdown['current_period']['skipped']
        current_loan['period_breakdown'] = self._combined_period_breakdown(breakdown)

        # Every *other* loan this employee holds, not only the ones raised
        # earlier. A loan taken after this one is just as much a part of their
        # borrowing history — filtering by `loan_date__lt` hid it, so the page
        # could show an employee as having no history while they held two other
        # active loans.
        other_loans = EmployeeLoan.objects.filter(
            employee=employee
        ).exclude(id=loan_id).select_related('loan_type').order_by('-loan_date')

        other_loans_list = [self._history_entry(other_loan) for other_loan in other_loans]

        return {
            'employee': self._employee_summary(employee),
            'current_loan': current_loan,
            'other_loans': other_loans_list,
            'summary': self._lifetime_summary(employee),
        }

    def _history_entry(self, loan):
        """One row of the employee's loan history.

        Carries enough to be read without opening the loan — what it was for,
        how far through it is, and whether it is settled — plus the id, so the
        row can link to its own details page.
        """
        amount = loan.loan_amount or Decimal('0.00')
        paid = loan.total_paid or Decimal('0.00')
        return {
            'id': loan.id,
            'loan_type': loan.loan_type.loan_name if loan.loan_type_id else None,
            'loan_date': loan.loan_date,
            'loan_amount': amount,
            'interest_rate': loan.interest_rate,
            'total_installments': loan.total_installments,
            'installment_amount': loan.installment_amount,
            'recovered_amount': paid,
            'remaining_balance': loan.remaining_balance,
            'repaid_percentage': float(paid / amount * 100) if amount > 0 else 0.0,
            'is_settled': loan.status in ('COMPLETED',) or (loan.remaining_balance or 0) <= 0,
            'status': loan.status,
            'status_display': loan.get_status_display(),
        }

    def _lifetime_summary(self, employee):
        """Everything this employee has ever borrowed, across all their loans."""
        disbursed = EmployeeLoan.objects.filter(
            employee=employee, status__in=DISBURSED_STATUSES)
        aggregates = disbursed.aggregate(
            total_taken=Sum('loan_amount'),
            total_recovered=Sum('total_paid'),
        )
        outstanding = EmployeeLoan.objects.filter(
            employee=employee, status__in=ACTIVE_STATUSES
        ).aggregate(total=Sum('remaining_balance'))['total'] or Decimal('0.00')

        return {
            'loan_count': disbursed.count(),
            'total_taken': aggregates['total_taken'] or Decimal('0.00'),
            'total_recovered': aggregates['total_recovered'] or Decimal('0.00'),
            'total_outstanding': outstanding,
        }

    def _pay_period_stats(self, period):
        company = period.company
        is_processed = period.payroll_processed_date is not None
        entries = []
        skipped_entries = []

        payroll_run = self._get_payroll_run(company, period)
        skipped_employee_ids = self._skipped_employee_ids(payroll_run)

        if is_processed:
            repayments = LoanRepayment.objects.filter(
                pay_period=period,
                loan__employee__employee_company=company
            ).select_related(
                "loan__employee__employee_department",
                "loan__employee__employee_designation",
            )

            for repayment in repayments:
                entries.append({
                    "employee": self._employee_summary(repayment.loan.employee),
                    "loan_id": repayment.loan_id,
                    "amount_paid": repayment.amount_paid,
                    "balance_after": repayment.loan.remaining_balance,
                })

            total = sum(
                (entry["amount_paid"] for entry in entries),
                Decimal("0.00"),
            )
            # A processed period reports the balance still outstanding after the
            # repayments it actually booked. This was previously left unset,
            # which made the return statement raise UnboundLocalError for every
            # processed period.
            total_remaining = sum(
                (entry["balance_after"] for entry in entries),
                Decimal("0.00"),
            )

            if skipped_employee_ids:
                covered_loan_ids = {entry["loan_id"] for entry in entries}
                skipped_loans = EmployeeLoan.objects.filter(
                    employee_id__in=skipped_employee_ids,
                    employee__employee_company=company,
                ).exclude(id__in=covered_loan_ids).select_related(
                    "employee__employee_department", "employee__employee_designation"
                )
                for loan in skipped_loans:
                    skipped_entries.append({
                        "employee": self._employee_summary(loan.employee),
                        "loan_id": loan.id,
                        "would_be_due": min(loan.installment_amount, loan.remaining_balance),
                        "remaining_balance": loan.remaining_balance,
                    })

        else:
            active_loans = EmployeeLoan.objects.filter(
                employee__employee_company=company,
                status__in=ACTIVE_STATUSES,
                remaining_balance__gt=0,
            ).select_related(
                "employee__employee_department",
                "employee__employee_designation",
            )

            for loan in active_loans:
                if loan.employee_id in skipped_employee_ids:
                    skipped_entries.append({
                        "employee": self._employee_summary(loan.employee),
                        "loan_id": loan.id,
                        "would_be_due": min(loan.installment_amount, loan.remaining_balance),
                        "remaining_balance": loan.remaining_balance,
                    })
                    continue

                breakdown = self.compute_loan_breakdown(loan, period, payroll_run=payroll_run)
                due_amount = breakdown["current_period"]["due_amount"]

                if due_amount > 0:
                    entries.append({
                        "employee": self._employee_summary(loan.employee),
                        "loan_id": loan.id,
                        "expected_amount": due_amount,
                        "remaining_after": loan.remaining_balance - due_amount,
                    })

            total = sum(
                (entry["expected_amount"] for entry in entries),
                Decimal("0.00"),
            )
            total_remaining = sum(
                (entry["remaining_after"] for entry in entries),
                Decimal('0.00'),
            )

        skipped_total = sum(
            (entry["would_be_due"] for entry in skipped_entries),
            Decimal("0.00"),
        )

        return {
            "id": period.id,
            "name": period.period_name,
            "start_date": period.start_date,
            "end_date": period.end_date,
            "is_processed": is_processed,
            "entries": entries,
            "total": total,
            "total_remaining":total_remaining,
            "loan_deduction_skipped_for_run": bool(payroll_run and payroll_run.skip_loan_for_employee),
            "skipped_entries": skipped_entries,
            "skipped_total": skipped_total,
        }
