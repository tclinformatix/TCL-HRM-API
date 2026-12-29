import datetime
from decimal import Decimal
from django.db.models import Sum, Count
from ...models import EmployeeLoan, LoanRepayment, PayPeriod, PayrollRun, EmployeeBasicInformation, PayrollSettings
from system_manager.utils.private_user_data import PrivateUserData
from service_payroll.utils._utils_loan.utils_loan_schedule import installments_left
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    attach_period_vouchers,
)

# Derived, never restated. These were literals from before DISBURSED existed, so every
# statistic and legacy report built on them stopped seeing a loan between its payout and its
# first repayment, while counting approved-but-unpaid loans that payroll never touches.
# See EmployeeLoan.RECOVERABLE_STATUSES and reports/base/recovery.py, which share the fix.
ACTIVE_STATUSES = list(EmployeeLoan.RECOVERABLE_STATUSES)
DISBURSED_STATUSES = ACTIVE_STATUSES + ['COMPLETED']
# Not disbursed yet, but still headed there — shown a projected repayment schedule.
PLANNED_STATUSES = ('DRAFT', 'PENDING', 'APPROVED')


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
        row: it is a per-company setting, so re-reading it once per projected
        period was 10 of the 27 queries a single employee_stats call issued."""
        if frequency is None:
            frequency = EmployeeLoanStatistics._payroll_frequency(company)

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
        has_direct_payment = False
        past_periods_by_id = {}

        for repayment in loan.repayments.select_related('pay_period').order_by('repayment_date'):
            paid_directly = repayment.source == 'SETTLEMENT'
            has_direct_payment = has_direct_payment or paid_directly
            if not paid_directly:
                installments_paid += 1
            if current_pay_period and repayment.pay_period_id == current_pay_period.id:
                paid_in_current_period += repayment.amount_paid
            else:
                paid_in_past_periods += repayment.amount_paid
                key = repayment.pay_period_id or f'manual-{repayment.id}'
                if key not in past_periods_by_id:
                    past_periods_by_id[key] = {
                        'id': repayment.pay_period_id,
                        'name': (repayment.pay_period.period_name if repayment.pay_period
                                 else 'Direct payment' if paid_directly else 'Manual'),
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

        if has_direct_payment:
            # Paying directly changes how many are left, so count what is actually owed.
            installments_remaining = installments_left(loan)
        else:
            installments_remaining = max(loan.total_installments - installments_paid, 0)

        is_current_period_skipped = False
        if current_pay_period:
            if payroll_run is None:
                payroll_run = EmployeeLoanStatistics._get_payroll_run(
                    loan.employee.employee_company, current_pay_period
                )
            is_current_period_skipped = loan.employee_id in EmployeeLoanStatistics._skipped_employee_ids(payroll_run)

        # Mirrors payroll's eligibility filter (repayment_start_date <= pay_period.end_date,
        # see PayrollUtils._calculate_loan_deductions), so a period is not shown as due
        # before payroll will actually deduct in it. A loan with no start date falls back
        # to its loan date, as the amortization schedule does.
        repayment_start = loan.repayment_start_date or loan.loan_date
        is_repayment_eligible = (
            current_pay_period is None or repayment_start <= current_pay_period.end_date
        )

        if (loan.status in ACTIVE_STATUSES and loan.remaining_balance > 0
                and paid_in_current_period <= 0 and installments_remaining > 0
                and not is_current_period_skipped and is_repayment_eligible):
            due_in_current_period = min(loan.installment_amount, loan.remaining_balance)
            installments_remaining -= 1
        else:
            due_in_current_period = Decimal('0.00')

        remaining_after_current = loan.remaining_balance - due_in_current_period
        if remaining_after_current < 0:
            remaining_after_current = Decimal('0.00')

        # A loan not yet disbursed still has a planned schedule: nothing is due now, so
        # the whole balance falls from the current period (or the repayment start,
        # whichever is later) onwards — that month included. Rejected, cancelled and
        # completed loans get no projection.
        is_active = loan.status in ACTIVE_STATUSES
        is_planned = loan.status in PLANNED_STATUSES

        future_periods_breakdown = []
        remaining = remaining_after_current
        if (remaining > 0 and installments_remaining > 0 and current_pay_period
                and (is_active or is_planned)):
            future_period_qs = PayPeriod.objects.filter(
                company=loan.employee.employee_company,
                # The period the repayment start date falls in counts: a loan starting
                # on 13 Sep is first deducted in September's payroll.
                end_date__gte=repayment_start,
            )
            if is_active:
                future_period_qs = future_period_qs.filter(start_date__gt=current_pay_period.start_date)
            else:
                future_period_qs = future_period_qs.filter(start_date__gte=current_pay_period.start_date)
            real_future_periods = list(future_period_qs.order_by('start_date')[:installments_remaining])

            # Resolved once for the whole projection rather than inside the loop.
            frequency = EmployeeLoanStatistics._payroll_frequency(loan.employee.employee_company)
            last_end_date = current_pay_period.end_date
            if is_planned:
                # The planned schedule includes the current period itself.
                last_end_date = current_pay_period.start_date - datetime.timedelta(days=1)
            # Projected periods must not land before repayment is allowed to start.
            start_anchor = repayment_start
            if frequency not in ('WEEKLY', 'BI_WEEKLY'):
                start_anchor = start_anchor.replace(day=1)
            last_end_date = max(last_end_date, start_anchor - datetime.timedelta(days=1))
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
                        loan.employee.employee_company, last_end_date, frequency=frequency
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
                # Part of the schedule only once repayment has started, or when something
                # was actually collected in it — July must not show on a September loan.
                'in_schedule': current_pay_period is not None and (
                    paid_in_current_period > 0
                    or (loan.status in ACTIVE_STATUSES and is_repayment_eligible)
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
            # The FK column, not employee_company.name: this helper also runs
            # once per row in _pay_period_stats, where the company is not
            # select_related, so touching the relation would be an N+1.
            'company_id': employee.employee_company_id,
            'department': employee.employee_department.name if employee.employee_department else None,
            'designation': employee.employee_designation.title if employee.employee_designation else None,
            'location': employee.employee_working_location.name if employee.employee_working_location else None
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

        attach_period_vouchers(combined)
        return combined

    def employee_stats(self, loan_id, employee_id=None):
        """
        `employee_id` is optional: the loan already knows whose it is.

        Requiring it forced the details page to fetch the loan first and only
        then the statistics, turning two independent calls into a chain. Callers
        that have it may still pass it, in which case it is enforced — a loan id
        must not be readable through someone else's employee id.
        """
        loan_queryset = EmployeeLoan.objects.prefetch_related(
            'repayments__pay_period'
        ).select_related(
            'loan_type', 'employee__employee_company',
            'employee__employee_department', 'employee__employee_designation',
        )
        if employee_id:
            loan = loan_queryset.get(employee__employee_id=employee_id, id=loan_id)
        else:
            loan = loan_queryset.get(id=loan_id)

        employee = loan.employee
        PrivateUserData.can_action(self.request, employee.employee_company.pk)
        current_pay_period = self.get_current_pay_period(employee.employee_company)
        current_payroll_run = self._get_payroll_run(employee.employee_company, current_pay_period) if current_pay_period else None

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

    def employee_portfolio(self, employee):
        """
        Everything one borrower needs about their own loans, in one call.

        The management pages answer "what is the state of this loan I picked";
        this answers "what do I owe, and when does the next deduction land",
        which is the question the borrower actually has. Built from the same
        pieces employee_stats uses — _lifetime_summary, _history_entry,
        compute_loan_breakdown — so the figures a borrower sees and the figures
        payroll sees cannot drift apart.

        Deliberately not serialized through EmployeeLoanSerializer: that one
        carries the ERP signatory strip, which would be one cross-service round
        trip per loan.
        """
        PrivateUserData.can_action(self.request, employee.employee_company.pk)

        company = employee.employee_company
        current_pay_period = self.get_current_pay_period(company)
        current_payroll_run = self._get_payroll_run(company, current_pay_period) if current_pay_period else None

        loans = EmployeeLoan.objects.filter(employee=employee).select_related(
            'loan_type'
        ).prefetch_related('repayments__pay_period').order_by('-loan_date', '-id')

        active, pending, history = [], [], []
        due_by_loan = []
        total_due = Decimal('0.00')

        for loan in loans:
            entry = self._history_entry(loan)
            if loan.status in ACTIVE_STATUSES:
                breakdown = self.compute_loan_breakdown(
                    loan, current_pay_period, payroll_run=current_payroll_run
                )
                entry['loan_deduction_skipped'] = breakdown['current_period']['skipped']
                entry['period_breakdown'] = self._combined_period_breakdown(breakdown)
                due = breakdown['current_period']['due_amount']
                if due > 0:
                    total_due += due
                    due_by_loan.append({
                        'loan_id': loan.id,
                        'loan_type': entry['loan_type'],
                        'amount': due,
                    })
                active.append(entry)
            elif loan.status in ('DRAFT', 'PENDING'):
                # Not yet money — kept apart from the settled history so the
                # borrower can see what is still waiting on someone else.
                entry['can_edit'] = loan.status == 'DRAFT'
                entry['can_submit'] = loan.status == 'DRAFT'
                entry['can_delete'] = loan.status == 'DRAFT'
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
                'per_loan': due_by_loan,
            },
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
        # Repayments are posted when a run is approved; payroll_processed_date is only set
        # from admin, so every period approved through the normal flow read as unprocessed.
        from service_payroll.reports.base.recovery import loan_balances_after, period_is_posted
        is_processed = period_is_posted(period)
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

            # One entry per loan: a period can hold this month's installment and an
            # arrears collection against the same loan. The balance is as at the end of
            # this period, not today's.
            by_loan = {}
            for repayment in repayments:
                entry = by_loan.get(repayment.loan_id)
                if entry is None:
                    entry = by_loan[repayment.loan_id] = {
                        "employee": self._employee_summary(repayment.loan.employee),
                        "loan_id": repayment.loan_id,
                        "amount_paid": Decimal("0.00"),
                        "_loan": repayment.loan,
                    }
                entry["amount_paid"] += repayment.amount_paid
            balances = loan_balances_after([e["_loan"] for e in by_loan.values()], period)
            for entry in by_loan.values():
                entry["balance_after"] = balances[entry.pop("_loan").pk]
                entries.append(entry)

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
