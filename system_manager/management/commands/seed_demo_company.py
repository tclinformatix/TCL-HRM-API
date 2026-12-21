"""
Seed staging with the fictional Meridian company.

    DEMO_PASSWORD=... ADMIN_PASSWORD=... python manage.py seed_demo_company

Builds on management/demo_company.py and adds about 50 employees, dates that follow today,
and something to see on every HRM page (management/demo_people.py, demo_pay.py). Safe to
re-run; refuses to run on anything but staging.

Sign in as any of these, with DEMO_PASSWORD unless it says otherwise:

* TCL10001 - superuser, with ADMIN_PASSWORD. Only set when the account is created, so one
  changed in the app survives the next deploy.
* MTX1001 - HR manager, every permission (the app's contract tests use this one)
* MTX2001 - production manager, MTX2004 - machine operator, and the rest of the people
  named in demo_company: no extra permissions
"""
import datetime as dt
import os

from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from service_payroll.models import PayPeriod, PayrollSettings, TaxBracket
from system_manager.management import demo_company as guide
from system_manager.management.demo_pay import PayData
from system_manager.management.demo_people import PeopleData
from system_manager.management.staging import require_staging

NAMED_USERS = [row[0] for row in guide.EMPLOYEES if row[0] != guide.DEMO_USER]
ADMIN_USER = 'TCL10001'
# An employee too: self-service pages and ERP approvals look one up by the username.
ADMIN = (ADMIN_USER, 'Nexora', 'Admin', 'male', 'Managing Director', 'HR & Admin', 'Head Office',
         'Flexible Office', '2018-01-15', 'Manager', None)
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


def fiscal_year(day):
    """The first and last day of the July-June year `day` is in."""
    year = day.year if day.month >= 7 else day.year - 1
    return dt.date(year, 7, 1), dt.date(year + 1, 6, 30)


def month(day):
    """The first and last day of the month `day` is in."""
    first = day.replace(day=1)
    return first, (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)


class Command(PeopleData, PayData, guide.DemoCompany):
    help = "Seed staging's fictional company: people, attendance, leave, a loan and a payroll run."

    def add_arguments(self, parser):
        pass

    def handle(self, *args, **options):
        require_staging()
        password = os.environ.get('DEMO_PASSWORD') or ''
        if len(password) < 12:
            raise CommandError('Set DEMO_PASSWORD (12 characters or more): staging is on the open internet.')

        admin_password = os.environ.get('ADMIN_PASSWORD') or ''
        if len(admin_password) < 12:
            raise CommandError(f'Set ADMIN_PASSWORD (12 characters or more), for {ADMIN_USER}.')

        self.today = timezone.localdate()
        self.fiscal_year = fiscal_year
        self.months = [month(self.today)]  # this one, then back
        for _ in range(3):
            self.months.append(month(self.months[-1][0] - dt.timedelta(days=1)))
        self.this_month, self.last_month = self.months[:2]

        # Dates follow the calendar.
        guide.START, guide.END = self.months[-1][0], self.today - dt.timedelta(days=1)
        guide.DEMO_PASSWORD = password
        known = {row[0] for row in guide.EMPLOYEES}
        guide.EMPLOYEES = guide.EMPLOYEES + [row for row in [ADMIN, *extra_staff()] if row[0] not in known]

        with transaction.atomic():
            self.seed()
            self.staff_users(password)
            self.admin_user(admin_password)
        self.attendance()
        self.after_attendance()
        self.grade_of = {row[0]: row[9] for row in guide.EMPLOYEES}
        for step in (self.profiles, self.leave, self.encashment, self.core_hr, self.recruitment, self.appraisal,
                     self.leaving, self.pay_settings, self.bonuses, self.loan, self.advances, self.payroll, self.mess):
            with transaction.atomic():
                step()
        self.stdout.write(self.style.SUCCESS(
            f'{EmployeeBasicInformation.objects.filter(employee_company=self.company).count()} employees. '
            f'Sign in as {ADMIN_USER}, {guide.DEMO_USER}, {", ".join(NAMED_USERS)}.'))

    def pay_setup(self):
        super().pay_setup()
        self.fiscal = fiscal_year(self.last_month[0])
        PayrollSettings.objects.filter(company=self.company).update(
            fiscal_start=self.fiscal[0], fiscal_end=self.fiscal[1])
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
        for start, end in self.months:
            self.periods[start], _ = PayPeriod.objects.get_or_create(
                company=self.company, start_date=start, end_date=end,
                defaults={'period_name': start.strftime('%B %Y'), 'payment_date': end + dt.timedelta(days=5),
                          'status': 'OPEN'})

    def staff_users(self, password):
        # Everyone with a name in demo_company: they approve things and are notified.
        for eid in NAMED_USERS:
            user = HRMUser.objects.filter(employee_profile=self.employees[eid]).first() or HRMUser(
                username=eid, employee_profile=self.employees[eid], is_verified=True, is_active=True, is_blocked=False)
            user.set_password(password)
            user.must_change_password = False
            user.save()

    def admin_user(self, password):
        user = HRMUser.objects.filter(username=ADMIN_USER).first()
        if user is None:
            user = HRMUser(username=ADMIN_USER, must_change_password=False)
            user.set_password(password)
        user.employee_profile = self.employees[ADMIN_USER]
        user.is_superuser = user.is_staff = user.is_admin = user.is_verified = user.is_active = True
        user.is_blocked = False
        user.save()
