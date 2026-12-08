"""
Seed staging with the fictional Meridian company.

    DEMO_PASSWORD=... python manage.py seed_demo_company

Builds on the user guide's company (seed_user_guide_demo) and adds what testing needs:
about 50 employees, dates that follow today, leave requests in every state, a loan being
repaid, and a calculated payroll run for last month. Safe to re-run; refuses to run on
anything but staging.

Sign in as any of these, with DEMO_PASSWORD:

* MTX1001 - HR manager, every permission (the app's contract tests use this one)
* MTX2001 - production manager, no extra permissions
* MTX2004 - machine operator, no extra permissions
"""
import datetime as dt
import os
from decimal import Decimal

from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest
from service_payroll.models import EmployeeLoan, LoanRepayment, LoanType, PayPeriod, PayrollRun, TaxBracket
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from system_manager.management.commands import seed_user_guide_demo as guide
from system_manager.management.staging import require_staging

STAFF_USERS = ['MTX2001', 'MTX2004']
FIRST_NAMES = ['Abdul', 'Ayesha', 'Babul', 'Champa', 'Delwar', 'Eva', 'Faruk', 'Gulshan', 'Habib', 'Ismat',
               'Jamal', 'Kohinoor', 'Liton']
LAST_NAMES = ['Ahmed', 'Khatun', 'Sarker']


def extra_staff():
    """39 more people, so that lists are long enough to page."""
    people = []
    for i in range(39):
        first, last = FIRST_NAMES[i % 13], LAST_NAMES[i // 13]
        gender = 'female' if first in ('Ayesha', 'Champa', 'Eva', 'Gulshan', 'Ismat', 'Kohinoor') else 'male'
        if i % 13 == 12:
            job = ('Store Officer', 'Supply Chain', 'Chattogram Warehouse', 'General Shift')
        elif i % 13 == 11:
            job = ('QA Officer', 'Quality Assurance', 'Gazipur Factory', 'General Shift')
        else:
            job = ('Machine Operator', 'Production', 'Gazipur Factory', 'Night Shift' if i % 4 == 3 else 'General Shift')
        people.append((f'MTX{2101 + i}', first, last, gender, *job, '2025-06-01',
                       'Staff' if job[0] == 'Machine Operator' else 'Officer', 'MTX2002'))
    return people


def month(day):
    """The first and last day of the month `day` is in."""
    first = day.replace(day=1)
    return first, (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


class Command(guide.Command):
    help = "Seed staging's fictional company: people, attendance, leave, a loan and a payroll run."

    def add_arguments(self, parser):
        pass

    def handle(self, *args, **options):
        require_staging()
        password = os.environ.get('DEMO_PASSWORD') or ''
        if len(password) < 12:
            raise CommandError('Set DEMO_PASSWORD (12 characters or more): staging is on the open internet.')

        self.today = timezone.localdate()
        self.this_month = month(self.today)
        self.last_month = month(self.this_month[0] - dt.timedelta(days=1))

        # The guide's company is dated for its screenshots; staging's follows the calendar.
        guide.START, guide.END = self.last_month[0], self.today - dt.timedelta(days=1)
        guide.DEMO_PASSWORD = password
        known = {row[0] for row in guide.EMPLOYEES}
        guide.EMPLOYEES = guide.EMPLOYEES + [row for row in extra_staff() if row[0] not in known]

        with transaction.atomic():
            self.seed()
            self.staff_users(password)
        self.attendance()
        self.after_attendance()
        with transaction.atomic():
            self.leave()
            self.loan()
            self.payroll()
        self.stdout.write(self.style.SUCCESS(
            f'{EmployeeBasicInformation.objects.filter(employee_company=self.company).count()} employees. '
            f'Sign in as {guide.DEMO_USER}, {" or ".join(STAFF_USERS)}.'))

    def pay_setup(self):
        super().pay_setup()
        # Without brackets for the employee's gender, payroll refuses to calculate.
        for gender, free in (('male', 350000), ('female', 400000), ('other', 475000), ('prefer_not_to_say', 350000)):
            for name, low, high, rate in (('Tax free', 0, free, 0), ('First slab', free, free + 100000, 5),
                                          ('Second slab', free + 100000, free + 500000, 10),
                                          ('Rest', free + 500000, None, 15)):
                TaxBracket.objects.get_or_create(
                    company=self.company, bracket_name=name, gender=gender, defaults={
                        'min_amount': low, 'max_amount': high, 'tax_rate': rate,
                        'effective_from': dt.date(2020, 7, 1)})
        self.periods = {}
        for start, end in (self.last_month, self.this_month):
            self.periods[start], _ = PayPeriod.objects.get_or_create(
                company=self.company, start_date=start, end_date=end,
                defaults={'period_name': start.strftime('%B %Y'), 'payment_date': end + dt.timedelta(days=5),
                          'status': 'OPEN'})

    def staff_users(self, password):
        for eid in STAFF_USERS:
            user = HRMUser.objects.filter(employee_profile=self.employees[eid]).first() or HRMUser(
                username=eid, employee_profile=self.employees[eid], is_verified=True, is_active=True, is_blocked=False)
            user.set_password(password)
            user.must_change_password = False
            user.save()

    def leave(self):
        """One request in each state, for the HR manager and for an operator."""
        policy = CompanyLeavePolicy.objects.get(company=self.company, leave_type='Casual Leave')
        start = self.this_month[1] + dt.timedelta(days=10)
        for eid in ('MTX1001', 'MTX2004'):
            for offset, status in enumerate(('Pending', 'Approved', 'Rejected', 'Cancelled')):
                reason = f'Family visit ({status.lower()})'
                if LeaveRequest.objects.filter(employee=self.employees[eid], leave_reason=reason).exists():
                    continue
                day = start + dt.timedelta(days=offset * 7)
                # The approval workflow is not run: these only have to be there to look at.
                LeaveRequest.objects.bulk_create([LeaveRequest(
                    employee=self.employees[eid], leave_policy=policy, leave_start_date=day, leave_end_date=day,
                    leave_days=1, leave_reason=reason, status=status, return_date=day + dt.timedelta(days=1))])

    def loan(self):
        kind, _ = LoanType.objects.get_or_create(company=self.company, loan_code='MTX-PER', defaults={
            'loan_name': 'Personal Loan', 'max_loan_amount': Decimal('100000'), 'max_repayment_period_months': 12})
        loan, created = EmployeeLoan.objects.get_or_create(
            employee=self.employees['MTX2004'], loan_type=kind, defaults={
                'loan_amount': Decimal('12000'), 'interest_rate': 0, 'loan_date': self.last_month[0],
                'repayment_start_date': self.last_month[0], 'total_installments': 12,
                'installment_amount': Decimal('1000'), 'total_paid': Decimal('1000'), 'status': 'ACTIVE',
                'purpose': 'MEDICAL', 'reason': "Father's treatment."})
        if created:
            LoanRepayment.objects.create(
                loan=loan, pay_period=self.periods[self.last_month[0]], repayment_date=self.last_month[1],
                amount_paid=Decimal('1000'), principal_amount=Decimal('1000'), remarks='Paid in cash.')

    def payroll(self):
        period = self.periods[self.last_month[0]]
        run, created = PayrollRun.objects.get_or_create(
            company=self.company, pay_period=period, run_name=f'Regular Payroll - {period.period_name}',
            defaults={'include_overtime': True, 'include_bonuses': True, 'fiscal_start_year': dt.date(2026, 7, 1),
                      'fiscal_end_year': dt.date(2027, 6, 30), 'created_by': self.employees[guide.DEMO_USER],
                      'calculation_started_at': timezone.now()})
        if not created:
            return
        run.location.set(self.locations.values())
        run.employees.set(self.employees.values())
        records, errors = PayrollUtils.calculate_employees_on_run(run, self.employees.values())
        if errors:
            raise CommandError('Payroll did not calculate:\n' + '\n'.join(errors))
        PayrollUtils.recalculate_run_totals(run)
        run.refresh_from_db()
        run.status, run.calculation_completed_at = 'CALCULATED', timezone.now()
        run.save()
        self.stdout.write(f'{run.run_name}: {len(records)} records, net {run.total_net_pay}')
