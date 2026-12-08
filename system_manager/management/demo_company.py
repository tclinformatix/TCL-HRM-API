"""
The fictional Meridian companies that seed_demo_company builds staging on.

Not a command, so it cannot be run by itself: seed_demo_company checks first that this is
staging. Began as a copy of seed_user_guide_demo, which is kept out of git.

* **Meridian Textiles Limited** (MTX): fully set up.
* **Meridian Logistics Limited** (MLG): nothing configured, to try first-time set-up on.
"""
import datetime as dt
import random
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from attendance.attendance_engine import recompute_range
from attendance.models import (AttendanceRecord, AttendanceRegularizationRequest, AttendanceSettings,
                               BiotimeFetchWindow, BiotimePunch, WorkShift)
from authentication.models import HRMUser
from business_company.models import (Company, CompanyDepartment, CompanyGroup, CompanyLocation,
                                     CompanyRelationship, DepartmentType, Designation,
                                     EmployeeIDCreationSettings, Holiday, Industry)
from employee.models import (EmployeeBasicInformation, EmployeeContactInformation,
                             EmployeePersonalInformation, EmployeeReportingHierarchy,
                             EmployeeSpecificHoliday, EmployeeWorkingLocationTransferRequest,
                             EmployeeWorkSchedule)
from manage_permissions.models import Permission, UserExtentededPermission, UserPermission
from service_leave_management.models import CompanyLeavePolicy
from service_payroll.models import (AllowanceType, DeductionType, EmployeeAllowance, EmployeeDeduction,
                                    EmployeeSalaryStructure, OvertimeRecord, OvertimeType, PayPeriod,
                                    PayrollSettings, SalaryGrade, SalaryStructure)

DHAKA = ZoneInfo('Asia/Dhaka')
START = dt.date(2026, 9, 1)
END = dt.date(2026, 10, 5)
DEMO_USER = 'MTX1001'
DEMO_PASSWORD = None  # seed_demo_company sets it, START and END
NOTE = 'Demo data. Fictional.'

LOCATIONS = [
    # name, type, prefix, short, address, city
    ('Head Office', 'HO', '1', 'HO', 'House 24, Road 11, Banani', 'Dhaka'),
    ('Gazipur Factory', 'FACTORY', '2', 'GZF', 'Plot 7, BSCIC Industrial Area, Konabari', 'Gazipur'),
    ('Chattogram Warehouse', 'WAREHOUSE', '3', 'CTW', '18 Port Connecting Road, Halishahar', 'Chattogram'),
]
DEPARTMENT_TYPES = ['Support', 'Operations']
DEPARTMENTS = [
    # name, location, prefix, type
    ('HR & Admin', 'Head Office', '10', 'Support'),
    ('Finance & Accounts', 'Head Office', '11', 'Support'),
    ('Production', 'Gazipur Factory', '20', 'Operations'),
    ('Quality Assurance', 'Gazipur Factory', '21', 'Operations'),
    ('Supply Chain', 'Chattogram Warehouse', '30', 'Operations'),
]
DESIGNATIONS = [
    # title, weight, management, executive
    ('Managing Director', 100, True, True),
    ('HR Manager', 70, True, False),
    ('HR Executive', 40, False, False),
    ('Accounts Manager', 70, True, False),
    ('Production Manager', 70, True, False),
    ('Line Supervisor', 50, False, False),
    ('QA Officer', 40, False, False),
    ('Machine Operator', 20, False, False),
    ('Store Officer', 30, False, False),
]
# id, first, last, gender, designation, department, location, shift, joined, grade, manager
EMPLOYEES = [
    ('MTX1001', 'Nadia', 'Rahman', 'female', 'HR Manager', 'HR & Admin', 'Head Office', 'General Shift', '2021-03-01', 'Manager', 'MTX1000'),
    ('MTX1000', 'Arif', 'Hossain', 'male', 'Managing Director', 'HR & Admin', 'Head Office', 'Flexible Office', '2018-01-15', 'Manager', None),
    ('MTX1002', 'Farzana', 'Akter', 'female', 'HR Executive', 'HR & Admin', 'Head Office', 'General Shift', '2023-07-02', 'Officer', 'MTX1001'),
    ('MTX1003', 'Kamal', 'Uddin', 'male', 'Accounts Manager', 'Finance & Accounts', 'Head Office', 'General Shift', '2020-05-10', 'Manager', 'MTX1000'),
    ('MTX2001', 'Sabbir', 'Chowdhury', 'male', 'Production Manager', 'Production', 'Gazipur Factory', 'General Shift', '2019-09-01', 'Manager', 'MTX1000'),
    ('MTX2002', 'Rina', 'Begum', 'female', 'Line Supervisor', 'Production', 'Gazipur Factory', 'General Shift', '2022-02-14', 'Officer', 'MTX2001'),
    ('MTX2003', 'Tanjim', 'Islam', 'male', 'QA Officer', 'Quality Assurance', 'Gazipur Factory', 'General Shift', '2024-01-08', 'Officer', 'MTX2001'),
    ('MTX2004', 'Mahmud', 'Hasan', 'male', 'Machine Operator', 'Production', 'Gazipur Factory', 'General Shift', '2024-06-03', 'Staff', 'MTX2002'),
    ('MTX2005', 'Shirin', 'Sultana', 'female', 'Machine Operator', 'Production', 'Gazipur Factory', 'General Shift', '2025-02-01', 'Staff', 'MTX2002'),
    ('MTX2006', 'Jahid', 'Khan', 'male', 'Machine Operator', 'Production', 'Gazipur Factory', 'Night Shift', '2025-04-20', 'Staff', 'MTX2002'),
    ('MTX3001', 'Rafiq', 'Mia', 'male', 'Store Officer', 'Supply Chain', 'Chattogram Warehouse', 'General Shift', '2023-11-12', 'Officer', 'MTX1003'),
]
SHIFTS = [
    # name, start, end, break, grace, flexible, night
    ('General Shift', dt.time(9, 0), dt.time(18, 0), 60, 15, False, False),
    ('Night Shift', dt.time(22, 0), dt.time(6, 0), 30, 15, False, True),
    ('Flexible Office', dt.time(8, 0), dt.time(20, 0), 60, 0, True, False),
]


class DemoCompany(BaseCommand):
    # ------------------------------------------------------------------ organisation
    def seed(self):
        industry, _ = Industry.objects.get_or_create(
            name='Textiles and Apparel', defaults={'industry_type': 'Manufacturing', 'description': ''})
        logistics, _ = Industry.objects.get_or_create(
            name='Logistics', defaults={'industry_type': 'Transportation', 'description': ''})
        group, _ = CompanyGroup.objects.get_or_create(name='Meridian Group', defaults={
            'description': f'Garment manufacturing and logistics group. {NOTE}',
            'website': 'https://meridian-group.example', 'headquarters_country': 'BD',
            'headquarters_city': 'Dhaka'})

        self.company = self.company_row('Meridian Textiles Limited', 'MTX', group, industry, True, {
            'registration_number': 'C-000000/2018', 'tax_id': '000000000001',
            'email': 'info@meridian-textiles.example', 'phone': '+880 2-0000-0001',
            'website': 'https://meridian-textiles.example',
            'address_line1': 'House 24, Road 11, Banani', 'postal_code': '1213',
            'founded_date': dt.date(2018, 1, 15),
            'tag_line': 'Fabric you can trust',
            'mission_statement': 'Make dependable garments, fairly and safely.',
            'vision_statement': 'A garment maker people are proud to work for.',
        })
        self.empty = self.company_row('Meridian Logistics Limited', 'MLG', group, logistics, False, {
            'registration_number': 'C-000000/2022', 'tax_id': '000000000002',
            'email': 'info@meridian-logistics.example', 'phone': '+880 2-0000-0002',
            'website': 'https://meridian-logistics.example',
            'address_line1': '18 Port Connecting Road, Halishahar', 'city': 'Chattogram', 'postal_code': '4216',
            'founded_date': dt.date(2022, 6, 1),
        })
        CompanyRelationship.objects.get_or_create(
            from_company=self.company, to_company=self.empty,
            defaults={'relationship_type': 'SISTER', 'description': NOTE})

        c = self.company
        self.locations = {}
        for name, kind, prefix, short, address, city in LOCATIONS:
            self.locations[name], _ = CompanyLocation.objects.get_or_create(company=c, name=name, defaults={
                'location_type': kind, 'location_id_prefix': prefix, 'short_name': short,
                'address_line1': address, 'address_line2': '', 'city': city, 'state_province': '',
                'postal_code': '', 'country': 'BD', 'phone': '', 'email': '',
                'opening_date': dt.date(2018, 1, 15), 'is_active': True})

        types = {}
        for name in DEPARTMENT_TYPES:
            types[name], _ = DepartmentType.objects.get_or_create(company=c, department_type=name,
                                                                  defaults={'description': ''})
        self.departments = {}
        for name, location, prefix, kind in DEPARTMENTS:
            dept, _ = CompanyDepartment.objects.get_or_create(company=c, name=name, defaults={
                'location': self.locations[location], 'department_id_prefix': prefix, 'description': ''})
            dept.department_type.set([types[kind]])
            self.departments[name] = dept

        self.designations = {}
        for title, weight, management, executive in DESIGNATIONS:
            self.designations[title], _ = Designation.objects.get_or_create(company=c, title=title, defaults={
                'designation_weight': weight, 'is_management': management, 'is_executive': executive,
                'description': ''})

        EmployeeIDCreationSettings.objects.get_or_create(company=c, defaults={
            'use_company_prefix': True, 'use_location_prefix': True, 'use_department_prefix': False,
            'id_format': '{company_prefix}{location_prefix}{id_number}', 'id_length': 3,
            'padding_type': '0', 'starting_number': 1, 'separator': '', 'case_format': 'upper',
            'analyze_existing_ids': True, 'allow_duplicates': False, 'is_active': True})

        self.pay_setup()
        self.time_setup()
        self.people()
        self.access()

    def company_row(self, name, prefix, group, industry, parent, extra):
        defaults = {
            'legal_name': name, 'trading_name': name, 'short_name': prefix, 'employee_id_prefix': prefix,
            'company_type': 'LC', 'company_group': group, 'is_parent_company': parent,
            'address_line2': '', 'city': 'Dhaka', 'state_province': '', 'country': 'BD',
            'description': NOTE, 'mission_statement': '', 'vision_statement': '', 'tag_line': '',
            'status': 'ACTIVE', **extra}
        company, _ = Company.objects.get_or_create(name=name, defaults=defaults)
        company.industries.add(industry)
        return company

    # ------------------------------------------------------------------ pay
    def pay_setup(self):
        c = self.company
        PayrollSettings.objects.get_or_create(company=c, defaults={
            'payroll_frequency': 'MONTHLY', 'currency': 'BDT', 'pay_period_start_day': 1,
            'pay_period_end_day': 31, 'default_payment_date': 5, 'overtime_calculation_enabled': True,
            'standard_working_hours_per_day': Decimal('8.00'), 'overtime_multiplier': Decimal('1.50'),
            'fiscal_start': dt.date(2026, 7, 1), 'fiscal_end': dt.date(2027, 6, 30)})
        self.grades = {}
        for name, code, low, high in [('Manager', 'MGR', 90000, 250000), ('Officer', 'OFF', 40000, 89999),
                                      ('Staff', 'STF', 15000, 39999)]:
            self.grades[name], _ = SalaryGrade.objects.get_or_create(company=c, grade_code=f'MTX-{code}', defaults={
                'grade_name': name, 'min_salary': Decimal(low), 'max_salary': Decimal(high),
                'description': '', 'is_active': True})
        allowances = {}
        for name, code, kind, amount in [('House Rent', 'HRA', 'PERCENTAGE', 50), ('Medical', 'MED', 'FIXED', 1500),
                                         ('Conveyance', 'CNV', 'FIXED', 1000)]:
            allowances[code], _ = AllowanceType.objects.get_or_create(company=c, allowance_code=f'MTX-{code}', defaults={
                'allowance_name': name, 'calculation_type': kind, 'default_amount': Decimal(amount),
                'is_taxable': code == 'HRA', 'is_mandatory': code != 'CNV', 'is_active': True, 'description': ''})
        deductions = {}
        for name, code, category, kind, amount in [('Provident Fund', 'PF', 'STATUTORY', 'PERCENTAGE', 5),
                                                   ('Canteen', 'CAN', 'VOLUNTARY', 'FIXED', 800)]:
            deductions[code], _ = DeductionType.objects.get_or_create(company=c, deduction_code=f'MTX-{code}', defaults={
                'deduction_name': name, 'category': category, 'calculation_type': kind,
                'default_amount': Decimal(amount), 'is_mandatory': code == 'PF', 'is_active': True,
                'description': ''})
        self.allowances, self.deductions = allowances, deductions
        self.structures = {}
        for grade, base in [('Manager', 120000), ('Officer', 55000), ('Staff', 22000)]:
            s, _ = SalaryStructure.objects.get_or_create(company=c, structure_name=f'{grade} Standard', defaults={
                'salary_grade': self.grades[grade], 'base_salary': Decimal(base), 'is_active': True,
                'description': ''})
            s.allowances.set(allowances.values())
            s.deductions.set([deductions['PF']])
            self.structures[grade] = s
        for year, month in [(2026, 9), (2026, 10), (2026, 11)]:
            start = dt.date(year, month, 1)
            end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
            PayPeriod.objects.get_or_create(company=c, start_date=start, end_date=end, defaults={
                'period_name': start.strftime('%B %Y'), 'payment_date': end + dt.timedelta(days=5),
                'status': 'OPEN'})
        OvertimeType.objects.get_or_create(company=c, overtime_code='MTX-HOL', defaults={
            'overtime_name': 'Holiday Overtime', 'calculation_type': 'MULTIPLIER',
            'rate_multiplier': Decimal('2.00'), 'is_active': True, 'is_taxable': True,
            'description': 'Work on a weekly or public holiday.'})

    # ------------------------------------------------------------------ time
    def time_setup(self):
        c = self.company
        AttendanceSettings.objects.get_or_create(company=c, defaults={
            'tracking_methods': ['biometric', 'manual'],
            'working_days': ['saturday', 'sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            'standard_work_hours': Decimal('8.00'), 'overtime_enabled': True, 'geolocation_required': False,
            'strict_attendance': False, 'auto_lock_enabled': False, 'lock_day_of_month': 5,
            'time_zone': 'Asia/Dhaka', 'week_start_date': 5})
        self.shifts = {}
        for name, start, end, brk, grace, flexible, night in SHIFTS:
            shift = WorkShift.objects.filter(name=name, company=c).first()
            if shift is None:
                shift = WorkShift.objects.create(
                    name=name, start_time=start, end_time=end, break_duration_minutes=brk,
                    grace_period_minutes=grace, flexible_hours=flexible, is_night_shift=night)
                shift.company.set([c])
            self.shifts[name] = shift
        self.shifts['General Shift'].location.set(self.locations.values())
        self.shifts['Night Shift'].location.set([self.locations['Gazipur Factory']])
        self.shifts['Flexible Office'].location.set([self.locations['Head Office']])

        Holiday.objects.get_or_create(company=c, name='Weekly Holidays', defaults={
            'is_recurring_weekly': True, 'recurring_weekly': 1, 'non_working_days': 'friday', 'description': ''})
        for name, date, yearly in [('Company Foundation Day', dt.date(2026, 9, 14), False),
                                   ('Victory Day', dt.date(2026, 12, 16), True),
                                   ('International Mother Language Day', dt.date(2027, 2, 21), True),
                                   ('Independence Day', dt.date(2027, 3, 26), True)]:
            Holiday.objects.get_or_create(company=c, name=name, defaults={
                'date': date, 'end_date': date, 'is_recurring_yearly': yearly,
                'recurring_yearly': int(yearly), 'description': ''})

        for leave_type, days, paid in [('Casual Leave', 10, True), ('Sick Leave', 14, True),
                                       ('Annual Leave', 20, True), ('Unpaid Leave', 30, False)]:
            CompanyLeavePolicy.objects.get_or_create(company=c, leave_type=leave_type, defaults={
                'leave_days_per_year': days, 'max_carry_forward_percentage': 0, 'is_paid': paid,
                'is_department_lead_first_signatory': False, 'is_line_manager_first_signatory': True,
                'skip_line_manager_if_in_signatory': True, 'skip_department_lead_if_in_signatory': True,
                'include_holidays': False, 'include_earned_leave': False, 'encashment_requests_per_year': 0,
                'encashment_policy': Decimal('0'), 'is_special_leave': False, 'is_active': True,
                'allow_document_upload': leave_type == 'Sick Leave', 'allow_previous_date': True})

    # ------------------------------------------------------------------ people
    def people(self):
        c = self.company
        rnd = random.Random(7)
        self.employees = {}
        for (eid, first, last, gender, title, dept, location, shift, joined, grade, _m) in EMPLOYEES:
            loc = self.locations[location]
            emp, _ = EmployeeBasicInformation.objects.get_or_create(employee_id=eid, defaults={
                'employee_first_name': first, 'employee_last_name': last, 'employee_company': c,
                'employee_appointment_location': loc, 'employee_working_location': loc,
                'employee_salary_location': loc, 'employee_department': self.departments[dept],
                'employee_designation': self.designations[title], 'employee_status': 'Active',
                'employee_hiring_date': dt.date.fromisoformat(joined),
                'employee_joining_date': dt.date.fromisoformat(joined)})
            self.employees[eid] = emp
            n = eid[3:]
            EmployeePersonalInformation.objects.get_or_create(employee_id=emp, defaults={
                'employee_gender': gender, 'employee_fathers_name': f'Father of {first}',
                'employee_mothers_name': f'Mother of {first}', 'employee_marital_status': 'Single',
                'employee_blood_group': rnd.choice(['A+', 'B+', 'O+', 'AB+']),
                'employee_date_of_birth': dt.date(1985 + rnd.randint(0, 15), rnd.randint(1, 12), rnd.randint(1, 28))})
            EmployeeContactInformation.objects.get_or_create(employee_id=emp, defaults={
                'employee_personal_contact_no': f'+880 1700-00{n}',
                'employee_personal_email': f'{first.lower()}.{last.lower()}@mail.example',
                'employee_office_email': f'{first.lower()}.{last.lower()}@meridian-textiles.example',
                'employee_present_address': f'{loc.address_line1}, {loc.city}',
                'employee_permanent_address': f'Village Road {n}, {loc.city}'})
            EmployeeWorkSchedule.objects.get_or_create(employee=emp, is_current=True, defaults={
                'workshift': self.shifts[shift], 'effective_from': dt.date.fromisoformat(joined)})
            structure = self.structures[grade]
            EmployeeSalaryStructure.objects.get_or_create(employee=emp, salary_structure=structure, defaults={
                'effective_from': dt.date(2026, 7, 1), 'is_active': True, 'remarks': '',
                'custom_base_salary': structure.base_salary + Decimal(rnd.randint(0, 8) * 1000)})

        for (eid, *_rest, manager) in EMPLOYEES:
            if manager:
                EmployeeReportingHierarchy.objects.get_or_create(
                    employee=self.employees[eid], manager=self.employees[manager], company=c,
                    defaults={'hierarchy_level': 1, 'is_active': True, 'is_primary': True})

        EmployeeAllowance.objects.get_or_create(
            employee=self.employees['MTX2001'], allowance_type=self.allowances['CNV'],
            defaults={'amount': Decimal('3000'), 'effective_from': dt.date(2026, 7, 1), 'is_active': True,
                      'remarks': 'Travels between the factory and head office.'})
        EmployeeDeduction.objects.get_or_create(
            employee=self.employees['MTX2004'], deduction_type=self.deductions['CAN'],
            defaults={'amount': Decimal('800'), 'effective_from': dt.date(2026, 7, 1), 'is_active': True,
                      'remarks': ''})
        EmployeeSpecificHoliday.objects.get_or_create(employee=self.employees['MTX3001'],
                                                      defaults={'holiday_days': ['friday', 'saturday']})

        ct = self.locations['Chattogram Warehouse']
        for eid, status, date, reason in [
            ('MTX1001', 'Pending', dt.date(2026, 12, 1), 'To lead HR for the warehouse team during the expansion.'),
            ('MTX2005', 'Pending', dt.date(2026, 11, 1), 'Needed at the warehouse for the winter season stock-up.'),
            ('MTX2003', 'Approved', dt.date(2026, 9, 1), 'Quality checks for outgoing shipments.'),
        ]:
            EmployeeWorkingLocationTransferRequest.objects.get_or_create(
                employee=self.employees[eid], transfer_date=date, defaults={
                    'current_location': self.employees[eid].employee_working_location,
                    'transferred_location': ct, 'reason': reason, 'status': status,
                    'initiated_by': self.employees[DEMO_USER], 'transfer_applied': False})

    def access(self):
        employee = self.employees[DEMO_USER]
        user = HRMUser.objects.filter(employee_profile=employee).first()
        if user is None:
            user = HRMUser(username=DEMO_USER, employee_profile=employee, is_verified=True,
                           is_active=True, is_blocked=False)
        user.set_password(DEMO_PASSWORD)
        user.must_change_password = False
        user.save()
        grant = UserPermission.objects.filter(user=user, reason=NOTE).first()
        if grant is None:
            grant = UserPermission.objects.create(user=user, permission_type='GRANT', is_active=True, reason=NOTE)
        grant.permission.set(Permission.objects.all())
        grant.companies.set([self.company, self.empty])
        # Permissions say what she may do; extended permissions say whose data she
        # sees. Without these she sees only her own location's people, and the
        # empty company is missing from every company list.
        scope, _ = UserExtentededPermission.objects.get_or_create(user=user)
        scope.is_active = True
        scope.save()
        scope.companies.set([self.company, self.empty])
        scope.locations.set(CompanyLocation.objects.filter(company__in=[self.company, self.empty]))

    # ------------------------------------------------------------------ attendance
    def attendance(self):
        """Five weeks of punches, then the real engine turns them into records."""
        c = Company.objects.get(name='Meridian Textiles Limited')
        employees = list(EmployeeBasicInformation.objects.filter(employee_company=c))
        shifts = {e.employee_id: e.employee_work_schedule.filter(is_current=True).first().workshift.name
                  for e in employees}
        weekly_off = {'MTX3001': {4, 5}}  # Friday + Saturday
        foundation_day = dt.date(2026, 9, 14)
        rnd = random.Random(42)
        BiotimePunch.objects.filter(company=c).delete()
        rows, seq = [], 990_000_000

        def punch(emp, when, state, where):
            nonlocal seq
            seq += 1
            rows.append(BiotimePunch(
                company=c, emp_code=emp.employee_id[3:], employee=emp, punch_time=when, punch_state=state,
                area_alias=where, terminal_alias=f'{where} Gate', terminal_sn=f'DEMO-{where[:3].upper()}',
                biotime_id=seq, upload_time=when, source='backfill'))

        day = START
        while day <= END:
            for e in employees:
                off = weekly_off.get(e.employee_id, {4})
                if day.weekday() in off or day == foundation_day:
                    continue
                roll = rnd.random()
                if roll < 0.04:
                    continue  # absent
                where = e.employee_working_location.short_name or 'HO'
                shift = shifts[e.employee_id]
                if shift == 'Night Shift':
                    start = dt.datetime.combine(day, dt.time(21, 50), DHAKA) + dt.timedelta(minutes=rnd.randint(0, 20))
                    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(6, 0), DHAKA) + dt.timedelta(minutes=rnd.randint(0, 25))
                elif shift == 'Flexible Office':
                    start = dt.datetime.combine(day, dt.time(9, 30), DHAKA) + dt.timedelta(minutes=rnd.randint(-40, 60))
                    end = start + dt.timedelta(hours=9, minutes=rnd.randint(-20, 60))
                else:
                    late = roll > 0.88
                    start = dt.datetime.combine(day, dt.time(8, 45), DHAKA) + dt.timedelta(
                        minutes=rnd.randint(35, 70) if late else rnd.randint(0, 25))
                    stay = rnd.randint(105, 160) if rnd.random() < 0.15 else rnd.randint(0, 25)
                    end = dt.datetime.combine(day, dt.time(18, 0), DHAKA) + dt.timedelta(minutes=stay)
                punch(e, start, 0, where)
                if 0.04 <= roll < 0.07:
                    continue  # forgot to punch out
                punch(e, end, 1, where)
            day += dt.timedelta(days=1)
        BiotimePunch.objects.bulk_create(rows, batch_size=500)

        BiotimeFetchWindow.objects.filter(company=c).delete()
        now = timezone.now()
        BiotimeFetchWindow.objects.create(
            company=c, window_start=dt.datetime.combine(START, dt.time(0, 0), DHAKA),
            window_end=dt.datetime.combine(END + dt.timedelta(days=1), dt.time(12, 0), DHAKA),
            fetched_at=now, punches_returned=len(rows), source='backfill')
        result = recompute_range(c, START, END, mark_absent=True, reason='User guide demo data')
        self.stdout.write(f'{len(rows)} punches; engine: {result.as_dict()}')

    def after_attendance(self):
        c = Company.objects.get(name='Meridian Textiles Limited')
        OvertimeRecord.objects.filter(employee__employee_company=c, overtime_date__lt=dt.date(2026, 9, 16),
                                      status='PENDING').update(status='APPROVED')

        me = EmployeeBasicInformation.objects.get(employee_id=DEMO_USER)
        farzana = EmployeeBasicInformation.objects.get(employee_id='MTX1002')
        mahmud = EmployeeBasicInformation.objects.get(employee_id='MTX2004')
        wanted = [
            (me, 'draft', 'Forgot to punch out after the payroll review meeting.'),
            (me, 'pending', 'Fingerprint reader at the head office gate was not working.'),
            (me, 'rejected', 'Came in late because of a client visit.'),
            (farzana, 'pending', 'Attended the labour office hearing in the morning.'),
            (mahmud, 'pending', 'Punched in on the wrong terminal; worked the full shift.'),
        ]
        for employee, status, reason in wanted:
            if AttendanceRegularizationRequest.objects.filter(employee=employee, reason=reason).exists():
                continue
            used = AttendanceRegularizationRequest.objects.filter(employee=employee).values('attendance_record')
            record = (AttendanceRecord.objects
                      .filter(employee=employee, date__range=(START, END), status__in=['late', 'absent', 'present'])
                      .exclude(pk__in=used).order_by(F('check_out_time').asc(nulls_first=True), 'status', '-date').first())
            if record is None:
                continue
            nine = dt.datetime.combine(record.date, dt.time(9, 0), DHAKA)
            AttendanceRegularizationRequest.objects.create(
                attendance_record=record, employee=employee, date=record.date,
                current_check_in_time=record.check_in_time, current_check_out_time=record.check_out_time,
                current_status=record.status, current_workhours=getattr(record, 'workhours', None),
                current_overtime_hours=getattr(record, 'overtime_hours', None),
                requested_status='present', requested_check_in_time=nine,
                requested_check_out_time=nine + dt.timedelta(hours=9),
                status=status, reason=reason,
                reviewer_comments='A client visit is not a reason to change attendance; apply for short leave instead.'
                if status == 'rejected' else '')
