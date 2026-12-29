"""
Raise the receipt vouchers missing for loan repayments that were typed in by hand.

    # look first: this writes nothing
    python manage.py backfill_loan_settlement_vouchers --company=<id>

    # post them into one bank (or cash) account, by its ERP id
    python manage.py backfill_loan_settlement_vouchers --company=<id> --bank-account=<id> --apply

Skips a loan that was never put on the ledger, and a repayment its opening balance already
includes. Running it again posts nothing twice.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from business_company.models import Company
from service_payroll.utils._utils_loan.settlement import backfill


class Command(BaseCommand):
    help = 'Post vouchers for hand-recorded loan repayments (dry-run unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='Company primary key.')
        account = parser.add_mutually_exclusive_group()
        account.add_argument('--bank-account', help='ERP id of the bank account the money went into.')
        account.add_argument('--cash-account', help='ERP id of the cash account the money went into.')
        parser.add_argument('--receipt-date', type=date.fromisoformat, metavar='YYYY-MM-DD',
                            help='Date every voucher on this day instead of the repayment date, '
                                 'for when those months are closed.')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        company = Company.objects.filter(pk=options['company']).first()
        if company is None:
            raise CommandError(f"No company with id {options['company']}.")
        account = None
        if options['bank_account']:
            account = {'payment_method': 'BANK', 'erp_bank_account_id': options['bank_account']}
        elif options['cash_account']:
            account = {'payment_method': 'CASH', 'erp_cash_account_id': options['cash_account']}
        if options['apply'] and account is None:
            raise CommandError('Say where the money went: --bank-account or --cash-account.')
        if not options['apply']:
            self.stdout.write(self.style.WARNING('DRY RUN: nothing will be posted.'))

        results = backfill.run(company, account=account, receipt_date=options['receipt_date'],
                               apply=options['apply'])
        counts = {}
        for result in results:
            row = result.repayment
            counts[result.outcome] = counts.get(result.outcome, 0) + 1
            self.stdout.write(
                f'  {result.outcome:<8} repayment {row.pk:<7} loan {row.loan_id:<7} '
                f'{row.loan.employee.employee_id:<14} {row.repayment_date} '
                f'{row.amount_paid:>14}  {result.detail}')
        self.stdout.write(', '.join(f'{count} {name.lower()}' for name, count in counts.items())
                          or 'No hand-recorded repayments without a voucher.')
        if counts.get(backfill.FAILED):
            raise CommandError('Some vouchers were not posted. Fix what each line names and run again.')
