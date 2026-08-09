from decimal import Decimal
from django.db.models import Sum, Count
from ...models import EmployeeLoan, LoanRepayment, PayPeriod, PayrollRun, EmployeeBasicInformation
from system_manager.utils.private_user_data import PrivateUserData

DISBURSED_STATUSES = ['APPROVED', 'ACTIVE', 'COMPLETED']
ACTIVE_STATUSES = ['APPROVED', 'ACTIVE']


class EmployeeLoanStatistics:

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
                    }
                past_periods_by_id[key]['amount_paid'] += repayment.amount_paid

        past_periods_breakdown = list(past_periods_by_id.values())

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
            future_periods = PayPeriod.objects.filter(
                company=loan.employee.employee_company, start_date__gt=current_pay_period.start_date
            ).order_by('start_date')[:installments_remaining]

            for index, period in enumerate(future_periods, start=1):
                is_last_installment = index == installments_remaining
                amount_due = remaining if is_last_installment else min(loan.installment_amount, remaining)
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

    def _repayment_list(self, loan):
        return [
            {
                'id': repayment.id,
                'pay_period_id': repayment.pay_period_id,
                'pay_period_name': repayment.pay_period.period_name if repayment.pay_period else None,
                'repayment_date': repayment.repayment_date,
                'amount_paid': repayment.amount_paid,
                'principal_amount': repayment.principal_amount,
                'interest_amount': repayment.interest_amount,
                'remarks': repayment.remarks,
            }
            for repayment in loan.repayments.all()
        ]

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

    def employee_stats(self, employee_id, loan_id=None):
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(employee_id=employee_id)
        PrivateUserData.can_action(self.request,employee.employee_company.pk)
        current_pay_period = self.get_current_pay_period(employee.employee_company)
        current_payroll_run = self._get_payroll_run(employee.employee_company, current_pay_period) if current_pay_period else None
        loans = EmployeeLoan.objects.filter(employee=employee).prefetch_related(
            'repayments__pay_period'
        ).select_related('loan_type').order_by('-loan_date')

        if loan_id:
            loans = loans.filter(id=loan_id)

        current_loans = []
        history = []
        lifetime_taken = Decimal('0.00')
        lifetime_recovered = Decimal('0.00')
        lifetime_outstanding = Decimal('0.00')
        current_period_due_total = Decimal('0.00')

        for loan in loans:
            data = self._loan_summary(loan)
            data['repayments'] = self._repayment_list(loan)

            if loan.status in DISBURSED_STATUSES:
                lifetime_taken += loan.loan_amount
                lifetime_recovered += loan.total_paid

            if loan.status in (['PENDING'] + ACTIVE_STATUSES):
                breakdown = self.compute_loan_breakdown(loan, current_pay_period, payroll_run=current_payroll_run)
                data['breakdown'] = breakdown
                data['loan_deduction_skipped'] = breakdown['current_period']['skipped']
                lifetime_outstanding += loan.remaining_balance
                current_period_due_total += breakdown['current_period']['due_amount']
                current_loans.append(data)
            else:
                history.append(data)

        return {
            'employee': self._employee_summary(employee),
            'current_loans': current_loans,
            'history': history,
            'summary': {
                'total_taken': lifetime_taken,
                'total_recovered': lifetime_recovered,
                'total_outstanding': lifetime_outstanding,
                'active_loan_count': len(current_loans),
                'current_period_due_total': current_period_due_total,
            },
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
