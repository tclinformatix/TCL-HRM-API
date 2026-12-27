"""
One employee's month, as dated events.

Ported from `dashboard/utils/employee_dashboard.py::_gather_employee_calendar_events`
rather than rewritten: the event vocabulary, the field names and the display
priority are what the existing calendar UI renders, and changing them would be
a redesign nobody asked for. Each source is still one query over the range.

Three things did change, all of them defects rather than choices:

1. **Holidays came from a `date__range` filter**, which matches only explicit
   one-off rows. Every weekly off, and every monthly or yearly recurrence whose
   stored `date` falls outside the month being viewed, was invisible -- so a
   Friday weekend never appeared on the calendar at all. Now read through
   :class:`HolidayCalendar`, which resolves recurrence and company-wide scope
   the same way attendance does.

2. **Salary payments were selected by pay period and keyed by payment date.**
   A January period paid on 5 February matched the January window and was then
   filed under 5 February -- a date January's calendar does not display. The
   filter is now on `payment_date`, the field the event is actually keyed by.

3. **Loans were filtered `['APPROVED', 'ACTIVE', 'COMPLETED']`**, which silently
   stopped matching the day `DISBURSED` was introduced. The advances block beside
   it had already been fixed to use the model's own constant; this one had not.

4. **Leave was gathered regardless of status.** A request that was refused or
   withdrawn was written onto every day it would have covered, identically to an
   approved one, so a rejected week read as a week off. Rejected and Cancelled
   are excluded; Pending is kept, because "I have asked for these days" is worth
   seeing on your own calendar, and it is now distinguishable from Approved.
"""
import datetime as dt
from collections import defaultdict

from django.utils import timezone

from attendance.holiday_calendar import HolidayCalendar
from attendance.models import AttendanceRecord
from service_leave_management.models import LeaveRequest
from service_payroll.models import (
    BonusRecord,
    EmployeeLoan,
    LoanRepayment,
    OvertimeRecord,
    PayrollRecord,
    SalaryAdvance,
)

EVENT_TYPES = (
    'attendance', 'leaves', 'holidays', 'payroll',
    'loans', 'bonuses', 'overtime', 'advances',
)

#: Leave statuses that belong on a calendar. `Rejected` and `Cancelled` do not:
#: those are days the person was at work. Kept as a constant so the reason is in
#: one place rather than inline in the query.
CALENDAR_LEAVE_STATUSES = ('Approved', 'Pending')

#: Display order within a single day. A holiday outranks an attendance row
#: because it explains it.
EVENT_PRIORITY = {
    'holiday': 1,
    'leave': 2,
    'attendance': 3,
    'salary_payment': 4,
    'bonus': 5,
    'overtime': 6,
    'loan_disbursement': 7,
    'loan_repayment': 8,
    'salary_advance': 9,
}


def _key(date):
    return date.strftime('%Y-%m-%d')


def _local_time(value):
    return timezone.localtime(value).strftime('%I:%M %p') if value else None


def gather(employee, start_date, end_date, event_types=None):
    """Events for `employee` between `start_date` and `end_date`, keyed by date."""
    event_types = set(event_types or EVENT_TYPES)
    events = defaultdict(list)

    if 'attendance' in event_types:
        for record in AttendanceRecord.objects.filter(
            employee=employee, date__gte=start_date, date__lte=end_date,
        ).order_by('date'):
            events[_key(record.date)].append({
                'type': 'attendance',
                'status': record.status,
                'check_in_time': _local_time(record.check_in_time),
                'check_out_time': _local_time(record.check_out_time),
                'work_hours': float(record.workhours) if record.workhours else 0,
                'overtime_hours': float(record.overtime_hours) if record.overtime_hours else 0,
                'is_regularized': record.is_regularized,
                'notes': record.notes,
            })

    if 'leaves' in event_types:
        # Overlap, not containment: a leave that starts in the previous month and
        # runs into this one still covers days on this calendar.
        #
        # Status-filtered, unlike the version this replaces. A Rejected or
        # Cancelled request describes days the employee worked; painting them as
        # leave is not a display quirk, it is the calendar asserting something
        # untrue about where somebody was.
        for leave in LeaveRequest.objects.filter(
            employee=employee,
            leave_start_date__lte=end_date,
            leave_end_date__gte=start_date,
            status__in=CALENDAR_LEAVE_STATUSES,
        ).select_related('leave_policy'):
            day = max(leave.leave_start_date, start_date)
            last = min(leave.leave_end_date, end_date)
            while day <= last:
                events[_key(day)].append({
                    'type': 'leave',
                    'leave_type': leave.leave_policy.leave_type if leave.leave_policy else 'Unknown',
                    'status': leave.status,
                    'reason': leave.leave_reason,
                    'is_start_date': day == leave.leave_start_date,
                    'is_end_date': day == leave.leave_end_date,
                    'total_leave_days': leave.leave_days,
                })
                day += dt.timedelta(days=1)

    # A profile with no company has no holiday rules to read; the rest of the
    # calendar is still perfectly renderable, so this skips rather than raises.
    if 'holidays' in event_types and employee.employee_company is not None:
        location = employee.employee_working_location
        calendar = HolidayCalendar(
            employee.employee_company, start_date, end_date,
            locations=[location] if location else None,
        )
        calendar.load_employee_specific([employee])
        day = start_date
        while day <= end_date:
            holiday = calendar.holiday_for(day, location)
            if holiday is not None:
                events[_key(day)].append({
                    'type': 'holiday',
                    'name': holiday.name,
                    'description': holiday.description,
                    'is_recurring': any([
                        holiday.is_recurring_weekly,
                        holiday.is_recurring_monthly,
                        holiday.is_recurring_yearly,
                    ]),
                })
            elif calendar.has_specific_holiday(employee, day):
                # The employee's own weekly off, which has no Holiday row behind
                # it. Shown because an unexplained blank day reads as a gap.
                events[_key(day)].append({
                    'type': 'holiday',
                    'name': 'Weekly off',
                    'description': 'Your scheduled non-working day.',
                    'is_recurring': True,
                })
            day += dt.timedelta(days=1)

    if 'payroll' in event_types:
        for payroll in PayrollRecord.objects.filter(
            employee=employee, is_paid=True,
            payment_date__gte=start_date, payment_date__lte=end_date,
        ).select_related('payroll_run', 'payroll_run__pay_period'):
            run = payroll.payroll_run
            events[_key(payroll.payment_date)].append({
                'type': 'salary_payment',
                'gross_salary': float(payroll.gross_salary),
                'net_salary': float(payroll.net_salary),
                'total_deductions': float(payroll.total_deductions),
                'payroll_run': run.run_name if run else None,
                'payment_period': run.pay_period.period_name if run and run.pay_period else None,
            })

    if 'loans' in event_types:
        for loan in EmployeeLoan.objects.filter(
            employee=employee,
            loan_date__gte=start_date, loan_date__lte=end_date,
            status__in=EmployeeLoan.LIVE_STATUSES + ('COMPLETED',),
        ).select_related('loan_type'):
            events[_key(loan.loan_date)].append({
                'type': 'loan_disbursement',
                'loan_type': loan.loan_type.loan_name,
                'amount': float(loan.loan_amount),
                'status': loan.status,
                'installments': loan.total_installments,
            })

        for repayment in LoanRepayment.objects.filter(
            loan__employee=employee,
            repayment_date__gte=start_date, repayment_date__lte=end_date,
        ).select_related('loan', 'loan__loan_type'):
            events[_key(repayment.repayment_date)].append({
                'type': 'loan_repayment',
                'source': repayment.source,
                'loan_type': repayment.loan.loan_type.loan_name,
                'amount_paid': float(repayment.amount_paid),
                'principal_amount': float(repayment.principal_amount),
                'interest_amount': float(repayment.interest_amount),
            })

    if 'bonuses' in event_types:
        for bonus in BonusRecord.objects.filter(
            employee=employee,
            bonus_date__gte=start_date, bonus_date__lte=end_date,
            status__in=['APPROVED', 'PAID'],
        ).select_related('bonus_type'):
            events[_key(bonus.bonus_date)].append({
                'type': 'bonus',
                'bonus_type': bonus.bonus_type.bonus_name,
                'amount': float(bonus.bonus_amount),
                'status': bonus.status,
            })

    if 'overtime' in event_types:
        for overtime in OvertimeRecord.objects.filter(
            employee=employee,
            overtime_date__gte=start_date, overtime_date__lte=end_date,
            status='APPROVED',
        ).select_related('overtime_type'):
            events[_key(overtime.overtime_date)].append({
                'type': 'overtime',
                'overtime_type': overtime.overtime_type.overtime_name,
                'hours_worked': float(overtime.hours_worked),
                'total_amount': float(overtime.total_amount),
                'hourly_rate': float(overtime.hourly_rate),
            })

    if 'advances' in event_types:
        for advance in SalaryAdvance.objects.filter(
            employee=employee,
            advance_date__gte=start_date, advance_date__lte=end_date,
            status__in=SalaryAdvance.LIVE_STATUSES,
        ):
            events[_key(advance.advance_date)].append({
                'type': 'salary_advance',
                'amount': float(advance.advance_amount),
                'status': advance.status,
                'recovery_installments': advance.recovery_installments,
                'reason': advance.reason,
            })

    return {
        date: sorted(rows, key=lambda row: EVENT_PRIORITY.get(row['type'], 10))
        for date, rows in events.items()
    }


def summarise(events):
    """Totals over a gathered calendar, for the strip above it."""
    type_counts = defaultdict(int)
    attendance = defaultdict(int)
    financial = defaultdict(float)

    for rows in events.values():
        for row in rows:
            kind = row['type']
            type_counts[kind] += 1

            if kind == 'attendance':
                # Keyed by the stored status so a new AttendanceStatus member
                # shows up here instead of being silently dropped, which is what
                # the previous if/elif ladder did to `exchanged_leave`.
                attendance[row['status']] += 1
            elif kind == 'leave':
                attendance['leave_days'] += 1
            elif kind == 'salary_payment':
                financial['total_salary_received'] += row.get('net_salary', 0)
            elif kind == 'bonus':
                financial['total_bonuses'] += row.get('amount', 0)
            elif kind == 'overtime':
                financial['total_overtime_earnings'] += row.get('total_amount', 0)
            elif kind == 'loan_disbursement':
                financial['total_loan_disbursed'] += row.get('amount', 0)
            elif kind == 'salary_advance':
                financial['total_advances_received'] += row.get('amount', 0)
            elif kind == 'loan_repayment':
                financial['total_loan_repayments'] += row.get('amount_paid', 0)

    return {
        'total_event_days': len(events),
        'event_type_counts': dict(type_counts),
        'attendance_summary': dict(attendance),
        'financial_summary': dict(financial),
    }
