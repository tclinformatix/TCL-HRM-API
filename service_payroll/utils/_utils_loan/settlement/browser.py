"""
The Loan Repayments page: every repayment whatever its source, the loans still owed, and the
totals above them. Paged and filtered here, because a company has tens of thousands of rows.
"""

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import (
    ERPVoucherReference, EmployeeLoan, LoanInstallmentSchedule, LoanRepayment, LoanSettlement,
    OutstandingDeductions,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import as_link
from service_payroll.utils._utils_loan.utils_loan_schedule import interest_enabled

from . import arrears
from .quote import ZERO, row_due

EXPORT_LIMIT = 20000


def _name_fields(prefix):
    return tuple(f'{prefix}employee_{part}_name' for part in ('first', 'middle', 'last'))


def _parse_date(value, label):
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f'{label} is not a valid date.')


class LoanRepaymentBrowser:

    ORDERINGS = {
        'repayment_date': ('repayment_date', 'pk'), '-repayment_date': ('-repayment_date', '-pk'),
        'amount_paid': ('amount_paid', 'pk'), '-amount_paid': ('-amount_paid', '-pk'),
    }

    def __init__(self, request):
        self.request = request
        self.params = request.query_params
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(request)

    # -------------------------------------------------------------- dropdowns

    def utils(self):
        """The lists the page's pickers ask for, gated by this feature and no other."""
        from service_payroll.utils._utils_loan.utils_loan_calculator import add_open_loans

        builder = MetadataBuilder(self.request)
        if self.params.get('static') == 'true':
            builder.data['companies'] = [
                {'id': company.pk, 'name': company.name, 'short_name': company.short_name}
                for company in sorted(builder.user_companies, key=lambda company: company.pk)]
        for name, add in (
            ('location', builder.add_location), ('department', builder.add_department),
            # Whoever has left may still owe.
            ('employee', builder.add_employee), ('loan_type', builder.add_loan_type),
            ('loan', lambda: add_open_loans(builder)),
        ):
            if self.params.get(name) == 'true':
                add()
        return builder.build()

    # ---------------------------------------------------------------- filters

    def _scope(self, queryset, loan=''):
        """Company, location and the filters every tab shares. ``loan`` is the path to it."""
        employee = f'{loan}employee__'
        queryset = queryset.filter(**{
            f'{employee}employee_company__in': self.companies,
            f'{employee}employee_working_location__in': self.locations})
        company_id = self.params.get('company_id')
        if company_id:
            PrivateUserData.can_action(self.request, company_id)
            queryset = queryset.filter(**{f'{employee}employee_company_id': company_id})
        for param, lookup in (
            ('location_id', f'{employee}employee_working_location_id'),
            ('department_id', f'{employee}employee_department_id'),
            ('employee_id', f'{employee}employee_id'),
            ('loan_type_id', f'{loan}loan_type_id'),
            ('loan_id', f'{loan}pk'),
        ):
            if self.params.get(param):
                queryset = queryset.filter(**{lookup: self.params[param]})
        search = (self.params.get('search') or '').strip()
        if search:
            queryset = NameSearch.annotate(queryset, name_fields=_name_fields(employee)).filter(
                NameSearch.build_q(search)
                | Q(**{f'{employee}employee_id__icontains': search})
                | Q(**{f'{loan}loan_type__loan_name__icontains': search}))
        return queryset

    def _repayments(self):
        queryset = self._scope(LoanRepayment.objects.all(), 'loan__')
        source = self.params.get('source')
        if source:
            queryset = queryset.filter(source__in=source.split(','))
        if self.params.get('date_from'):
            queryset = queryset.filter(
                repayment_date__gte=_parse_date(self.params['date_from'], 'From date'))
        if self.params.get('date_to'):
            queryset = queryset.filter(
                repayment_date__lte=_parse_date(self.params['date_to'], 'To date'))
        return queryset

    def _ordered_repayments(self):
        ordering = self.ORDERINGS.get(
            self.params.get('ordering'), self.ORDERINGS['-repayment_date'])
        return self._repayments().select_related(
            'loan__employee__employee_department', 'loan__employee__employee_designation',
            'loan__loan_type', 'pay_period', 'payroll_record__payroll_run', 'settlement_receipt',
        ).order_by(*ordering)

    def _paged(self, queryset, describe):
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        return paginator.get_paginated_response(describe(page))

    # ------------------------------------------------------------- repayments

    def browse(self):
        return self._paged(self._ordered_repayments(), self._describe_repayments)

    @staticmethod
    def _balances_after(rows):
        """``{repayment_id: what the loan stood at after it}``.

        Worked back from today's balance: a loan brought in with an opening balance has
        repayments that are not on file, so counting forward from the amount lent would
        overstate it.
        """
        balance = {}
        by_loan = {}
        for loan_id, pk, principal in (
            LoanRepayment.objects.filter(loan_id__in={row.loan_id for row in rows})
            .order_by('loan_id', '-repayment_date', '-pk')
            .values_list('loan_id', 'pk', 'principal_amount')
        ):
            by_loan.setdefault(loan_id, []).append((pk, principal))
        for loan in {row.loan_id: row.loan for row in rows}.values():
            running = Decimal(loan.remaining_balance)
            for pk, principal in by_loan.get(loan.pk, ()):
                balance[pk] = running
                running += principal
        return balance

    @staticmethod
    def _vouchers(rows):
        """A payroll repayment is a line in its run's accrual; a settlement has its own."""
        keys = {}
        for row in rows:
            receipt = getattr(row, 'settlement_receipt', None)
            if receipt is not None:
                keys[row.pk] = (ERPVoucherReference.SOURCE_EMP_LOAN_SETTLE, str(receipt.pk))
            elif row.payroll_record_id:
                keys[row.pk] = (ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                                str(row.payroll_record.payroll_run_id))
        found = {(ref.source_type, ref.source_id): ref for ref in
                 ERPVoucherReference.objects.filter(
                     source_type__in={key[0] for key in keys.values()},
                     source_id__in={key[1] for key in keys.values()})} if keys else {}
        return {pk: as_link(found.get(key)) for pk, key in keys.items()}

    def _describe_repayments(self, rows):
        rows = list(rows)
        balances, vouchers = self._balances_after(rows), self._vouchers(rows)
        described = []
        for row in rows:
            employee = row.loan.employee
            receipt = getattr(row, 'settlement_receipt', None)
            run = row.payroll_record.payroll_run if row.payroll_record_id else None
            described.append({
                'id': row.pk,
                'loan_id': row.loan_id,
                'loan_status': row.loan.status,
                'loan_type_name': row.loan.loan_type.loan_name,
                **_employee(employee),
                'source': row.source,
                'source_label': row.get_source_display(),
                'repayment_date': str(row.repayment_date),
                'amount_paid': str(row.amount_paid),
                'principal_amount': str(row.principal_amount),
                'interest_amount': str(row.interest_amount),
                'balance_after': str(balances[row.pk]),
                'pay_period_name': row.pay_period.period_name if row.pay_period else None,
                'payroll_run_id': run.pk if run else None,
                'payroll_run_name': run.run_name if run else None,
                'settlement_id': receipt.settlement_id if receipt else None,
                'payment_method': receipt.get_payment_method_display() if receipt else None,
                'reference_no': (receipt.cheque_number or receipt.reference_no) if receipt else '',
                'remarks': row.remarks,
                'voucher': vouchers.get(row.pk),
            })
        return described

    def summary(self):
        """Totals for the same filters the list uses, plus what is waiting on someone."""
        rows = {row['source']: row for row in self._repayments().order_by().values('source')
                .annotate(count=Count('pk'), amount=Sum('amount_paid'),
                          principal=Sum('principal_amount'), interest=Sum('interest_amount'))}

        def total(field):
            return sum((row[field] or 0 for row in rows.values()), 0)

        loans = self._open_loans().aggregate(count=Count('pk'), owed=Sum('remaining_balance'))
        settlements = self._scope(LoanSettlement.objects.all(), 'loan__')
        by_status = {row['status']: row['count'] for row in
                     settlements.order_by().values('status').annotate(count=Count('pk'))}
        overdue = settlements.filter(
            status__in=LoanSettlement.RECEIVABLE_STATUSES,
            settlement_date__lt=timezone.localdate())
        waiting = settlements.filter(status__in=LoanSettlement.RECEIVABLE_STATUSES).aggregate(
            amount=Sum(F('amount') - F('amount_received')))['amount'] or ZERO
        return {
            'repayments': {
                'count': total('count'), 'amount': str(total('amount')),
                'principal': str(total('principal')), 'interest': str(total('interest')),
            },
            'by_source': [{
                'source': key, 'label': label, 'count': rows.get(key, {}).get('count', 0),
                'amount': str(rows.get(key, {}).get('amount') or ZERO),
            } for key, label in LoanRepayment.SOURCE_CHOICES],
            'open_loans': {'count': loans['count'], 'outstanding': str(loans['owed'] or ZERO)},
            'settlements': {
                'by_status': by_status,
                'pending_approval': by_status.get('PENDING', 0),
                'awaiting_payment': sum(
                    by_status.get(status, 0) for status in LoanSettlement.RECEIVABLE_STATUSES),
                'awaiting_amount': str(waiting),
                'payment_overdue': overdue.count(),
            },
        }

    # ------------------------------------------------------------- open loans

    def _open_loans(self):
        return self._scope(EmployeeLoan.objects.filter(
            status__in=EmployeeLoan.RECOVERABLE_STATUSES, remaining_balance__gt=0))

    def open_loans(self):
        queryset = self._open_loans().select_related(
            'employee__employee_company', 'employee__employee_department',
            'employee__employee_designation', 'loan_type')
        if self.params.get('in_arrears') == 'true':
            # A first cut in the database; the exact amount is worked out per row.
            queryset = queryset.filter(Exists(OutstandingDeductions.objects.filter(
                employee=OuterRef('employee'), total_outstanding__gt=0,
                outstanding__icontains='loan',
            ).exclude(payroll_run__status='CANCELLED')))
        return self._paged(queryset.order_by('-remaining_balance', 'pk'), self._describe_loans)

    def _describe_loans(self, loans):
        loans = list(loans)
        settlements = {row.loan_id: row for row in LoanSettlement.objects.filter(
            loan__in=loans, status__in=LoanSettlement.OPEN_STATUSES)}
        next_rows = {}
        for row in LoanInstallmentSchedule.objects.filter(
                loan__in=loans, is_paid=False).order_by('loan_id', 'installment_no'):
            next_rows.setdefault(row.loan_id, row)
        interest_on = {}
        described = []
        for loan in loans:
            company_id = loan.employee.employee_company_id
            if company_id not in interest_on:
                interest_on[company_id] = interest_enabled(loan)
            row = next_rows.get(loan.pk) if interest_on[company_id] else None
            settlement = settlements.get(loan.pk)
            described.append({
                'id': loan.pk,
                **_employee(loan.employee),
                'loan_type_name': loan.loan_type.loan_name,
                'status': loan.status,
                'status_label': loan.get_status_display(),
                'loan_date': str(loan.loan_date),
                'loan_amount': str(loan.loan_amount),
                'total_paid': str(loan.total_paid),
                'remaining_balance': str(loan.remaining_balance),
                'interest_outstanding': str(
                    loan.interest_outstanding if interest_on[company_id] else ZERO),
                'arrears': str(arrears.owed(loan)),
                'next_deduction': str(
                    row_due(row).total if row
                    else min(loan.installment_amount, loan.remaining_balance)),
                'settlement_id': settlement.pk if settlement else None,
                'settlement_status': settlement.status if settlement else None,
                'settlement_status_label': (
                    settlement.get_status_display() if settlement else None),
            })
        return described

    # ----------------------------------------------------------------- export

    def export(self):
        from openpyxl import Workbook
        from openpyxl.styles import Font

        queryset = self._ordered_repayments()
        count = queryset.count()
        if count > EXPORT_LIMIT:
            raise ValidationError(
                f'{count} repayments match. Narrow the dates or filters to {EXPORT_LIMIT} or fewer.')
        columns = [
            ('Date', 'repayment_date'), ('Employee ID', 'employee_id'),
            ('Employee', 'employee_full_name'), ('Department', 'employee_department'),
            ('Loan', 'loan_type_name'), ('Loan No.', 'loan_id'), ('Source', 'source_label'),
            ('Pay Period', 'pay_period_name'), ('Payment Method', 'payment_method'),
            ('Reference', 'reference_no'), ('Amount', 'amount_paid'),
            ('Principal', 'principal_amount'), ('Interest', 'interest_amount'),
            ('Balance After', 'balance_after'), ('Voucher', 'voucher'), ('Remarks', 'remarks'),
        ]
        amounts = {'amount_paid', 'principal_amount', 'interest_amount', 'balance_after'}
        book = Workbook()
        sheet = book.active
        sheet.title = 'Loan Repayments'
        sheet.append([title for title, _ in columns])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = 'A2'
        for row in self._describe_repayments(queryset):
            sheet.append([_cell(row, key, amounts) for _, key in columns])
        for index, (title, key) in enumerate(columns, start=1):
            letter = sheet.cell(row=1, column=index).column_letter
            sheet.column_dimensions[letter].width = max(len(title) + 4, 16)
            if key in amounts:
                for cell in sheet[letter][1:]:
                    cell.number_format = '#,##0.00'
        buffer = BytesIO()
        book.save(buffer)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = (
            f'attachment; filename="Loan_Repayments_{timezone.localdate():%Y%m%d}.xlsx"')
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response


def _cell(row, key, amounts):
    value = row[key]
    if key == 'voucher':
        return (value or {}).get('voucher_no') or ''
    if key in amounts:
        return Decimal(value)
    # Typed text such as a remark must not be read by Excel as a formula.
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@'):
        return f"'{value}"
    return value


def _employee(employee):
    return {
        'employee_id': employee.employee_id,
        'employee_full_name': employee.employee_full_name(),
        'employee_department': (
            employee.employee_department.name if employee.employee_department else None),
        'employee_designation': (
            employee.employee_designation.title if employee.employee_designation else None),
        'company_id': employee.employee_company_id,
    }
