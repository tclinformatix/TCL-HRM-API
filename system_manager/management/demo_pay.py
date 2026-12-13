"""
Staging's demo data for pay: payroll runs at every stage, bonuses, loans, advances, emergency
records and the mess.

Mixed into seed_demo_company, which checks first that this is staging. Every row is looked up
before it is made, so a re-run adds only what is missing.

Loans, advances and payroll are approved in ERP, which is seeded after HRM. So nothing here is
left waiting for an approval ERP has never heard of: each is a draft, for you to submit, or
already decided.
"""
import datetime as dt
from decimal import Decimal

from django.core.management.base import CommandError
from django.utils import timezone

from mess_fooding.models import MessFooding, MessFoodingCredited, MessFoodingDebited, MessFoodingHeader
from service_payroll.models import (BankAdviceTemplate, BonusRecord, BonusType, EmergencyAdvancePayout, EmployeeLoan,
                                    LoanRepayment, LoanSettings, LoanType, PayrollDisbursementSettings, PayrollGroup,
                                    PayrollGroupMember, PayrollRecord, PayrollRecordHold, PayrollRecordSystemGenerated,
                                    PayrollRun, SalaryAdvance, SalaryAdvanceSettings)
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils
from service_payroll.utils.utils_payroll.utils_payroll_signatory_handler import PayrollSignatoryHandler


class PayData:

    def pay_settings(self):
        LoanSettings.objects.get_or_create(company=self.company)
        SalaryAdvanceSettings.objects.get_or_create(company=self.company)
        PayrollDisbursementSettings.objects.get_or_create(company=self.company)
        if not BankAdviceTemplate.objects.filter(company=self.company).exists():
            BankAdviceTemplate.objects.create(company=self.company, name='Demo Bank letter', is_default=True)
        for name, place in (('Factory floor', 'Gazipur Factory'), ('Office staff', 'Head Office')):
            group, _ = PayrollGroup.objects.get_or_create(company=self.company, name=name)
            for emp in self.employees.values():
                if emp.employee_working_location_id == self.locations[place].pk:
                    PayrollGroupMember.objects.get_or_create(employee=emp, defaults={'group': group})

    def bonuses(self):
        types = {}
        for code, name, extra in (('EID', 'Festival Bonus', {'calculation_type': 'PERCENTAGE', 'percentage': Decimal('50')}),
                                  ('ATT', 'Attendance Bonus', {'calculation_type': 'FIXED', 'default_amount': Decimal('1000')})):
            types[code], _ = BonusType.objects.get_or_create(company=self.company, bonus_code=f'MTX-{code}', defaults={
                'bonus_name': name, **extra})
        for eid, code, month, status in (('MTX2004', 'ATT', 'last', 'APPROVED'), ('MTX2005', 'ATT', 'last', 'APPROVED'),
                                         ('MTX2006', 'ATT', 'this', 'PENDING'), ('MTX2002', 'EID', 'this', 'PENDING'),
                                         ('MTX2003', 'EID', 'this', 'REJECTED')):
            start, end = self.last_month if month == 'last' else self.this_month
            kind = types[code]
            BonusRecord.objects.get_or_create(employee=self.employees[eid], bonus_type=kind, pay_period=self.periods[start],
                                              defaults={'bonus_date': end, 'status': status,
                                                        'bonus_amount': kind.default_amount or Decimal('25000')})

    # ------------------------------------------------------------------ loans and advances
    def loan(self):
        personal, _ = LoanType.objects.get_or_create(company=self.company, loan_code='MTX-PER', defaults={
            'loan_name': 'Personal Loan', 'max_loan_amount': Decimal('100000'), 'max_repayment_period_months': 12})
        hr = self.employees['MTX1001']
        for eid, amount, status, paid in (('MTX2004', 12000, 'ACTIVE', 1000), ('MTX2005', 20000, 'DRAFT', 0),
                                          ('MTX2003', 30000, 'APPROVED', 0), ('MTX2002', 50000, 'REJECTED', 0),
                                          ('MTX3001', 6000, 'COMPLETED', 6000)):
            loan, created = EmployeeLoan.objects.get_or_create(
                employee=self.employees[eid], loan_type=personal, defaults={
                    'loan_amount': Decimal(amount), 'interest_rate': 0, 'loan_date': self.last_month[0],
                    'repayment_start_date': self.last_month[0], 'total_installments': 12,
                    'installment_amount': Decimal(amount) / 12, 'total_paid': Decimal(paid), 'status': status,
                    'purpose': 'MEDICAL', 'reason': "A parent's treatment.",
                    **({} if status in ('DRAFT', 'REJECTED') else {'approved_by': hr, 'approved_at': timezone.now()})})
            if created and paid:
                LoanRepayment.objects.create(
                    loan=loan, pay_period=self.periods[self.last_month[0]], repayment_date=self.last_month[1],
                    amount_paid=Decimal(paid), principal_amount=Decimal(paid), remarks='Paid in cash.')

    def advances(self):
        period = self.periods[self.this_month[0]]
        hr = self.employees['MTX1001']
        for eid, amount, status in (('MTX2004', 3000, 'DRAFT'), ('MTX2005', 4000, 'APPROVED'),
                                    ('MTX2006', 5000, 'DISBURSED'), ('MTX2003', 8000, 'REJECTED')):
            SalaryAdvance.objects.get_or_create(
                employee=self.employees[eid], recovery_start_period=period, defaults={
                    'advance_amount': Decimal(amount), 'advance_date': self.today, 'recovery_installments': 1,
                    'disbursed_amount': Decimal(amount) if status == 'DISBURSED' else Decimal('0'), 'status': status,
                    'purpose': 'MEDICAL', 'reason': 'Unexpected medical bill.',
                    **({} if status in ('DRAFT', 'REJECTED') else {'approved_by': hr, 'approved_at': timezone.now()})})
        for eid, amount in (('MTX2101', 2500), ('MTX2102', 4000)):
            EmergencyAdvancePayout.objects.get_or_create(
                employee=self.employees[eid], pay_period=period, defaults={
                    'amount': Decimal(amount), 'reason': 'Hospital admission in the family.', 'created_by': hr})

    # ------------------------------------------------------------------ payroll
    def payroll(self):
        """Four months of runs, one at each stage: paid, approved, calculated, and a draft."""
        for months_ago, stage in ((3, 'PAID'), (2, 'APPROVED'), (1, 'CALCULATED'), (0, 'DRAFT')):
            self.payroll_run(self.periods[self.months[months_ago][0]], stage)

    def payroll_run(self, period, stage):
        fiscal = self.fiscal_year(period.start_date)
        run, created = PayrollRun.objects.get_or_create(
            company=self.company, pay_period=period, run_name=f'Regular Payroll - {period.period_name}',
            defaults={'include_overtime': True, 'include_bonuses': True, 'fiscal_start_year': fiscal[0],
                      'fiscal_end_year': fiscal[1], 'created_by': self.employees['MTX1001']})
        if not created:
            return
        run.location.set(self.locations.values())
        run.employees.set(self.employees.values())
        if stage == 'DRAFT':
            return
        run.calculation_started_at = timezone.now()
        records, errors = PayrollUtils.calculate_employees_on_run(run, self.employees.values())
        if errors:
            raise CommandError('Payroll did not calculate:\n' + '\n'.join(errors))
        PayrollUtils.recalculate_run_totals(run)
        run.refresh_from_db()
        run.status, run.calculation_completed_at = 'CALCULATED', timezone.now()
        run.save()
        self.stdout.write(f'{run.run_name}: {len(records)} records, net {run.total_net_pay}')
        if stage == 'CALCULATED':
            return
        PayrollSignatoryHandler().on_approved(run.pk, {'actor': 'MTX1001'})
        run.refresh_from_db()
        if run.status != 'APPROVED':
            raise CommandError(f'{run.run_name} is {run.status} after approval.')
        self.pay(run, everyone=stage == 'PAID')

    def pay(self, run, everyone):
        """Pay a run as the payment screen does, but for the voucher in ERP."""
        records = list(PayrollRecord.objects.filter(payroll_run=run, net_salary__gt=0).order_by('employee__employee_id'))
        if not everyone:
            held, part, *_rest = records
            PayrollRecordHold.objects.create(
                payroll_run=run, employee=held.employee, payroll_record=held, category='DOCUMENTATION',
                reason='Bank details not confirmed.', held_by=self.employees['MTX1001'])
            self.pay_record(part, (part.net_salary / 2).quantize(Decimal('1')), run)
            records = records[2:len(records) // 2]
        for record in records:
            self.pay_record(record, record.net_salary, run)
        PayrollDisbursementUtils.settle_zero_net_records(run)
        PayrollDisbursementUtils.refresh_run_paid_status(run)

    def pay_record(self, record, amount, run):
        date = run.pay_period.payment_date
        final = PayrollDisbursementUtils.apply_payment(record, amount)
        record.payment_date, record.payment_method = date, 'CASH'
        record.save(update_fields=['is_paid', 'payment_date', 'amount_paid', 'payment_method', 'updated_at'],
                    skip_recalculate=True)
        PayrollDisbursementUtils.record_payment(record, amount, date, paid_by=self.employees['MTX1001'], is_final=final)
        if final:
            PayrollRecordSystemGenerated.objects.filter(payroll_run=run, employee=record.employee).update(
                is_paid=True, payment_date=date)

    # ------------------------------------------------------------------ mess
    def mess(self):
        mess, _ = MessFooding.objects.get_or_create(company=self.company, location=self.locations['Gazipur Factory'])
        for (start, _end), status in ((self.last_month, 'FINALIZED'), (self.this_month, 'DRAFT')):
            header, created = MessFoodingHeader.objects.get_or_create(
                mess_fooding=mess, pay_period=self.periods[start], defaults={'status': status})
            if not created:
                continue
            MessFoodingCredited.objects.create(mess_fooding_header=header, date=start, amount=Decimal('30000'))
            for eid in ('MTX2004', 'MTX2005', 'MTX2006'):
                for day in (0, 7, 14):
                    MessFoodingDebited.objects.create(mess_fooding_header=header, employee=self.employees[eid],
                                                      date=start + dt.timedelta(days=day), amount=Decimal('350'))
