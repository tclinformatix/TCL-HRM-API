"""
My Workspace: the caller's own attendance, leave, pay, requests and reporting line.

What this pins, in the order it matters:

1. **The subject is always you.** The endpoint this replaces had a fallback that
   picked `EmployeeBasicInformation.objects.filter(employee_status='Active').first()`
   when it could not resolve the caller -- an arbitrary other employee's calendar,
   salary and leave. No provider here takes a subject parameter at all.

2. **The attendance rate is the one in `attendance.metrics`.** Not a second
   formula, not a hardcoded 22-day month, not `days * 0.7` from a bare `except`.
   The denominator counts days that were actually owed, so a holiday cannot make
   somebody look absent.

3. **Numbers that were structurally impossible before.** "Last salary" reported
   0.00 for everybody, permanently: the view ran the payroll query, discarded it,
   read an undated salary-structure row instead, wrote it to `net_salary`, and
   the block that displayed it read `amount`.

4. **Calendar rows that never appeared.** Weekly offs (filtered by `date__range`,
   which recurrence rows never match) and salary payments (selected by pay period
   but filed under payment date, so they landed in a month the calendar was not
   showing).
"""
import datetime as dt

from django.test import TestCase

from attendance.models import AttendanceRecord, AttendanceStatus, WorkShift
from business_company.models import Holiday
from dashboard.core.attendance_math import build_window
from dashboard.core.provider import PROVIDERS
from employee.models import EmployeeWorkSchedule
from service_payroll.models import (
    EmployeeLoan,
    LoanType,
    PayPeriod,
    PayrollRecord,
    PayrollRun,
    SalaryAdvance,
)

from .test_workspace_foundation import WorkspaceTestBase

SUMMARY = '/api/dashboard/me/summary/'
CALENDAR = '/api/dashboard/me/calendar/'
REQUESTS = '/api/dashboard/me/requests/'
ORG_GRAPH = '/api/dashboard/me/org-graph/'
ATTENDANCE = '/api/dashboard/me/attendance/'
LEAVE = '/api/dashboard/me/leave/'
PAY_FORECAST = '/api/dashboard/me/pay-forecast/'

# A full working week inside July 2026: Monday 6th to Friday 10th.
WEEK_START = dt.date(2026, 7, 6)
WEEK_END = dt.date(2026, 7, 10)


class WorkspaceBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.shift = self.workshift()
        self.schedule(self.alice_employee)

    # -- fixtures ------------------------------------------------------

    def workshift(self, name='General'):
        shift = WorkShift.objects.create(
            name=name, start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            break_duration_minutes=60, grace_period_minutes=10,
        )
        shift.company.add(self.alpha)
        return shift

    def schedule(self, employee, start=None, end=None):
        """
        A work schedule, which is what makes a day count as owed.

        Without one every day is `unscheduled` and the attendance rate is
        undefined -- deliberately, because an employee with no shift on record
        owes no attendance and must not be scored as though they do.
        """
        return EmployeeWorkSchedule.objects.create(
            employee=employee, workshift=self.shift,
            effective_from=start or (WEEK_START - dt.timedelta(days=365)),
            effective_to=end,
            is_current=True,
        )

    def attendance(self, employee, date, status):
        return AttendanceRecord.objects.create(
            employee=employee, date=date, status=status,
            check_in_method='manual', check_out_method='manual',
            check_in_location='HQ', check_out_location='HQ',
        )

    def holiday(self, name, date=None, location=None, weekly_days=None):
        return Holiday.objects.create(
            company=self.alpha, location=location, name=name, date=date,
            is_recurring_weekly=bool(weekly_days),
            non_working_days=weekly_days or '',
        )

    def payroll(self, employee, base, payment_date, period_name=None):
        """
        A paid payroll record.

        `base_salary` is set and the totals are left to the model:
        `PayrollRecord.save()` calls `recalculate_totals()`, so gross, deductions
        and net are derived from the components. A fixture that wrote those
        directly would be asserting against numbers the application itself would
        never produce.
        """
        self._seq += 1
        period = PayPeriod.objects.create(
            company=self.alpha, period_name=period_name or f'Period {self._seq}',
            start_date=dt.date(2026, 6, 1), end_date=dt.date(2026, 6, 30),
            payment_date=payment_date,
        )
        run = PayrollRun.objects.create(
            company=self.alpha, pay_period=period, run_name=f'Run {self._seq}',
        )
        return PayrollRecord.objects.create(
            payroll_run=run, employee=employee, base_salary=base,
            is_paid=True, payment_date=payment_date,
        )

    def loan(self, employee, status, amount=1000):
        """
        A loan. `remaining_balance` is the model's own -- `EmployeeLoan.save()`
        derives it from what has actually been repaid.
        """
        self._seq += 1
        loan_type = LoanType.objects.create(
            company=self.alpha, loan_name='Personal Loan', loan_code=f'PL{self._seq}',
            interest_rate=0,
        )
        return EmployeeLoan.objects.create(
            employee=employee, loan_type=loan_type, loan_amount=amount,
            interest_rate=0, loan_date=WEEK_START, total_installments=10,
            installment_amount=100, remaining_balance=amount, status=status,
        )

    # -- calling -------------------------------------------------------

    def granted(self, employee=None):
        """
        A user holding `analytics:view`, linked to an employee.

        Defaults to Alice rather than making a new user, because
        `HRMUser.employee_profile` is a OneToOne: two users cannot share one
        employee, and every fixture in this file is about Alice's own record.
        """
        if employee is None:
            self.grant(self.alice, ('analytics', 'view'))
            return self.alice
        self._seq += 1
        user = self.user(f'worker-{self._seq}', employee)
        self.grant(user, ('analytics', 'view'))
        return user

    def summary(self, user, **params):
        params.setdefault('date_from', WEEK_START.isoformat())
        params.setdefault('date_to', WEEK_END.isoformat())
        return self.api(user).get(SUMMARY, params)


class AttendanceMathTest(WorkspaceBase):
    """The denominator, which every percentage on the page depends on."""

    def test_a_full_week_of_working_days(self):
        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 5)
        self.assertEqual(window.off_days, 0)
        self.assertEqual(window.unscheduled_days, 0)

    def test_shifts_that_have_not_happened_yet_are_not_owed(self):
        """
        The defect that told employees to ask HR about attendance for next week.

        Asking for a range that runs past today -- which "this month" does on
        every day but the last -- counted every remaining shift as a working day.
        That both depressed the rate (the denominator held days nobody could yet
        have attended) and produced `unrecorded_days` for them, which the
        workspace rendered as "N working day(s) with no attendance recorded. Ask
        HR if this looks wrong."

        Here two of the week's five days have happened. Only those two are owed.
        """
        window = build_window(
            self.alice_employee, WEEK_START, WEEK_END,
            as_of=dt.date(2026, 7, 7),
        )

        self.assertEqual(window.working_days, 2)
        self.assertEqual(window.scheduled_ahead, 3)
        # The three future days are not a data-quality problem, so they must not
        # be counted as one.
        self.assertEqual(window.unrecorded_days, 2)

    def test_a_future_day_is_not_reported_as_a_missing_record(self):
        """A fully-attended range to date reports no gap, mid-range."""
        for day in (dt.date(2026, 7, 6), dt.date(2026, 7, 7)):
            self.attendance(self.alice_employee, day, AttendanceStatus.PRESENT)

        window = build_window(
            self.alice_employee, WEEK_START, WEEK_END,
            as_of=dt.date(2026, 7, 7),
        )

        self.assertEqual(window.unrecorded_days, 0)
        self.assertEqual(window.rate, 100.0)
        self.assertEqual(window.serialize()['scheduled_ahead'], 3)

    def test_a_range_wholly_in_the_past_is_unaffected_by_the_clamp(self):
        window = build_window(
            self.alice_employee, WEEK_START, WEEK_END,
            as_of=dt.date(2026, 8, 1),
        )

        self.assertEqual(window.working_days, 5)
        self.assertEqual(window.scheduled_ahead, 0)

    def test_a_company_wide_holiday_applies_to_an_employee_with_a_location(self):
        """
        The regression that made everyone look absent on Eid.

        `Holiday.is_date_off` matches `Q(location=...)` or `Q(location__isnull=True)`,
        never both, and every caller passes a location -- so a company-wide
        holiday (the ones with a null location) applied to nobody.
        """
        self.holiday('Eid', date=dt.date(2026, 7, 8))  # location deliberately null

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 4)
        self.assertEqual(window.off_days, 1)

    def test_a_weekly_off_is_not_a_working_day(self):
        self.holiday('Weekend', weekly_days='friday')

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 4)

    def test_days_with_no_shift_are_reported_apart_from_the_rate(self):
        """
        An employee with no work schedule owes nothing, and is not scored.

        Folding these into the denominator turns a data-entry gap into a
        performance figure; folding them into the numerator hides it entirely.
        """
        stranger = self.employee(self.alpha, self.alpha_hq)  # no schedule

        window = build_window(stranger, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 0)
        self.assertEqual(window.unscheduled_days, 5)
        self.assertIsNone(window.rate)

    def test_the_rate_matches_the_shared_formula(self):
        for day, status in (
            (dt.date(2026, 7, 6), AttendanceStatus.PRESENT),
            (dt.date(2026, 7, 7), AttendanceStatus.LATE),
            (dt.date(2026, 7, 8), AttendanceStatus.HALF_DAY),
            (dt.date(2026, 7, 9), AttendanceStatus.ON_LEAVE),
            (dt.date(2026, 7, 10), AttendanceStatus.ABSENT),
        ):
            self.attendance(self.alice_employee, day, status)

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        from attendance import metrics
        self.assertEqual(
            window.rate,
            metrics.attendance_rate(present=1, late=1, half_day=1, on_leave=1,
                                    exchanged_leave=0, working_days=5),
        )
        self.assertEqual(window.credited, 4)
        self.assertEqual(window.absent, 1)

    def test_a_period_with_nothing_owed_has_no_rate(self):
        """
        `None`, never 0.0. A week of holidays is not a week of absence, and 0%
        on a summary sheet is what gets a compliant employee asked about it.
        """
        self.holiday('Shutdown', date=WEEK_START)
        Holiday.objects.filter(name='Shutdown').update(end_date=WEEK_END)

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 0)
        self.assertIsNone(window.rate)
        self.assertEqual(window.serialize()['rate_display'], 'N/A')

    def test_working_days_with_no_record_are_visible(self):
        """
        A gap is not an absence.

        The old HR dashboard added its absent count only `if total_records > 0`,
        so a day the sync never ran reported zero absences rather than everybody
        missing. This number is what makes that day visible instead.
        """
        self.attendance(self.alice_employee, WEEK_START, AttendanceStatus.PRESENT)

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.unrecorded_days, 4)

    def test_leave_approved_for_next_week_does_not_push_the_rate_over_100(self):
        """
        The defect that put 162% on the employee's own dashboard.

        Approving leave writes an `ON_LEAVE` attendance row for every date in
        the span, at approval time -- so on Tuesday, leave booked for Thursday
        already exists as a record. The denominator correctly excluded Thursday
        (`as_of` bounds it); the numerator was one aggregate over the whole
        range and counted it anyway. Two owed days, three credited.
        """
        self.attendance(self.alice_employee, dt.date(2026, 7, 6), AttendanceStatus.PRESENT)
        self.attendance(self.alice_employee, dt.date(2026, 7, 7), AttendanceStatus.PRESENT)
        for day in (dt.date(2026, 7, 8), dt.date(2026, 7, 9), dt.date(2026, 7, 10)):
            self.attendance(self.alice_employee, day, AttendanceStatus.ON_LEAVE)

        window = build_window(
            self.alice_employee, WEEK_START, WEEK_END,
            as_of=dt.date(2026, 7, 7),
        )

        self.assertEqual(window.working_days, 2)
        self.assertEqual(window.credited, 2)
        self.assertEqual(window.rate, 100.0)
        # Reported, not discarded: the reader is told the leave is booked and
        # simply has not come round yet.
        self.assertEqual(window.credited_ahead_days, 3)
        self.assertEqual(window.serialize()['credited_ahead_days'], 3)

    def test_working_on_a_holiday_does_not_push_the_rate_over_100(self):
        """
        A holiday owes nothing, so attending it cannot earn credit against it.

        The day is out of the denominator by `is_off_for`, and the record on it
        used to stay in the numerator -- five owed days, five credited, plus one
        for the holiday worked.
        """
        self.holiday('Eid', date=dt.date(2026, 7, 8))
        for day in (dt.date(2026, 7, 6), dt.date(2026, 7, 7), dt.date(2026, 7, 8),
                    dt.date(2026, 7, 9), dt.date(2026, 7, 10)):
            self.attendance(self.alice_employee, day, AttendanceStatus.PRESENT)

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 4)
        self.assertEqual(window.credited, 4)
        self.assertEqual(window.rate, 100.0)
        self.assertEqual(window.credited_off_days, 1)

    def test_a_record_outside_the_work_schedule_does_not_push_the_rate_over_100(self):
        """
        The commonest cause in real data: a schedule dated after the attendance.

        A schedule row created when the employee's shift was set up carries an
        `effective_from` later than records that already existed, so those days
        are `unscheduled` -- out of the denominator -- while their records stayed
        in the numerator.
        """
        EmployeeWorkSchedule.objects.filter(employee=self.alice_employee).update(
            effective_from=dt.date(2026, 7, 9),
        )
        for day in (dt.date(2026, 7, 6), dt.date(2026, 7, 7), dt.date(2026, 7, 8),
                    dt.date(2026, 7, 9), dt.date(2026, 7, 10)):
            self.attendance(self.alice_employee, day, AttendanceStatus.PRESENT)

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.working_days, 2)
        self.assertEqual(window.unscheduled_days, 3)
        self.assertEqual(window.credited, 2)
        self.assertEqual(window.rate, 100.0)
        self.assertEqual(window.credited_unscheduled_days, 3)

    def test_an_absence_on_a_day_nothing_was_owed_is_not_reported_as_credit(self):
        """
        Only credited statuses go in the new counters.

        `credited_off_days` answers "did you work when you did not have to",
        so an ABSENT row on a holiday -- which some sync jobs write -- must not
        appear there and claim the opposite.
        """
        self.holiday('Eid', date=dt.date(2026, 7, 8))
        self.attendance(self.alice_employee, dt.date(2026, 7, 8), AttendanceStatus.ABSENT)

        window = build_window(self.alice_employee, WEEK_START, WEEK_END)

        self.assertEqual(window.credited_off_days, 0)
        self.assertEqual(window.absent, 0)


class SummaryProviderTest(WorkspaceBase):

    def test_the_last_salary_is_the_one_that_was_paid(self):
        """
        Regression for a number that read 0.00 for every employee, forever.

        The view queried `PayrollRecord`, discarded the result, read an
        `EmployeeSalaryStructure` row with no `order_by`, wrote it to
        `net_salary`, and then displayed `amount` -- a key nothing ever set.
        """
        record = self.payroll(self.alice_employee, base=50000,
                              payment_date=dt.date(2026, 7, 3), period_name='June 2026')

        pay = self.summary(self.granted()).data['data']['pay']

        self.assertTrue(pay['has_record'])
        self.assertEqual(pay['net_salary'], float(record.net_salary))
        self.assertEqual(pay['gross_salary'], float(record.gross_salary))
        self.assertEqual(pay['total_deductions'], float(record.total_deductions))
        self.assertEqual(pay['payment_date'], '2026-07-03')
        self.assertEqual(pay['pay_period'], 'June 2026')

    def test_the_most_recent_payment_wins(self):
        self.payroll(self.alice_employee, base=10, payment_date=dt.date(2026, 5, 3))
        latest = self.payroll(self.alice_employee, base=99, payment_date=dt.date(2026, 7, 3))

        pay = self.summary(self.granted()).data['data']['pay']

        self.assertEqual(pay['net_salary'], float(latest.net_salary))
        self.assertEqual(pay['payment_date'], '2026-07-03')

    def test_no_payment_says_so_rather_than_reporting_zero(self):
        pay = self.summary(self.granted()).data['data']['pay']

        self.assertFalse(pay['has_record'])
        self.assertNotIn('net_salary', pay)

    def test_live_obligations_include_disbursed(self):
        """
        `LIVE_STATUSES`, not a status literal.

        Both models carry a comment explaining that adding `DISBURSED` silently
        narrowed every hand-written `['APPROVED', 'ACTIVE']` filter -- so a loan
        that had actually been paid out stopped being counted.
        """
        loan = self.loan(self.alice_employee, status='DISBURSED')

        obligations = self.summary(self.granted()).data['data']['obligations']

        self.assertEqual(obligations['loans']['count'], 1)
        self.assertEqual(obligations['loans']['outstanding'], float(loan.remaining_balance))

    def test_a_finished_loan_is_not_an_obligation(self):
        self.loan(self.alice_employee, status='COMPLETED')

        obligations = self.summary(self.granted()).data['data']['obligations']

        self.assertEqual(obligations['loans']['count'], 0)

    def test_the_summary_is_never_cached(self):
        """
        Structural, not incidental. Analytics cache keys are company/location
        scoped, so a cached per-employee payload is one employee's salary served
        to their colleague.
        """
        provider = PROVIDERS['me.summary']

        self.assertTrue(provider.per_employee)
        self.assertIsNone(provider.cache_ttl)

        body = self.summary(self.granted()).data
        self.assertEqual(body['cache'], 'miss')


class SubjectIsAlwaysTheCallerTest(WorkspaceBase):
    """The disclosure the old endpoint's fallback branch could produce."""

    def test_an_employee_id_parameter_is_ignored(self):
        other = self.employee(self.alpha, self.alpha_hq)
        self.payroll(other, base=999999, payment_date=dt.date(2026, 7, 3))
        mine = self.payroll(self.alice_employee, base=1, payment_date=dt.date(2026, 7, 3))

        body = self.summary(self.granted(), employee_id=other.employee_id).data['data']

        self.assertEqual(body['employee']['employee_id'], self.alice_employee.employee_id)
        self.assertEqual(body['pay']['net_salary'], float(mine.net_salary))
        self.assertNotEqual(body['pay']['net_salary'], 999999.0)

    def test_a_user_with_no_profile_gets_an_explanation_not_a_stranger(self):
        stranger = self.user('profileless')
        self.grant(stranger, ('analytics', 'view'))
        self.payroll(self.alice_employee, base=50000, payment_date=dt.date(2026, 7, 3))

        response = self.summary(stranger)

        self.assertEqual(response.status_code, 400)
        self.assertNotIn('50000', str(response.data))

    def test_the_org_graph_is_locked_to_the_caller(self):
        other = self.employee(self.alpha, self.alpha_hq)

        body = self.api(self.granted()).get(
            ORG_GRAPH, {'employee_id': other.employee_id},
        ).data['data']

        self.assertEqual(body['focus_employee_id'], self.alice_employee.employee_id)
        self.assertEqual(body['scope']['kind'], 'self')


class CalendarProviderTest(WorkspaceBase):

    def calendar(self, user, **params):
        params.setdefault('month', 7)
        params.setdefault('year', 2026)
        return self.api(user).get(CALENDAR, params)

    def test_a_weekly_off_appears(self):
        """
        Regression: holidays were read with `date__gte`/`date__lte`, which a
        recurrence row never matches, so weekends were invisible on the calendar.
        """
        self.holiday('Weekend', weekly_days='friday')

        events = self.calendar(self.granted()).data['data']['events']

        friday = events.get('2026-07-10', [])
        self.assertTrue(
            any(event['type'] == 'holiday' for event in friday),
            f'no holiday event on the Friday; got {friday}',
        )

    def test_a_salary_payment_lands_in_the_month_it_was_paid(self):
        """
        Regression: records were selected by pay period and then filed under
        `payment_date`. A June period paid on 3 July matched June's window and
        was written to a July date -- a date June's calendar does not render, so
        the payment appeared in neither month.
        """
        record = self.payroll(self.alice_employee, base=50000,
                              payment_date=dt.date(2026, 7, 3))

        events = self.calendar(self.granted()).data['data']['events']

        payments = [e for e in events.get('2026-07-03', []) if e['type'] == 'salary_payment']
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0]['net_salary'], float(record.net_salary))

    def test_attendance_rows_appear_on_their_dates(self):
        self.attendance(self.alice_employee, dt.date(2026, 7, 7), AttendanceStatus.LATE)

        events = self.calendar(self.granted()).data['data']['events']

        row = [e for e in events['2026-07-07'] if e['type'] == 'attendance'][0]
        self.assertEqual(row['status'], AttendanceStatus.LATE)

    def leave_request(self, start, end, status):
        """A leave request in a given state, created the way the model creates one."""
        from service_leave_management.models import (
            CompanyLeavePolicy, CompanyLeaveSignatoryLayer, LeaveRequest,
        )
        self._seq += 1
        policy = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type=f'Annual-{self._seq}', leave_days_per_year=365,
        )
        layer = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=policy, signatory_layer=1,
            signatory_location=self.alpha_hq,
        )
        layer.signatories.set([self.employee(self.alpha, self.alpha_hq)])

        request = LeaveRequest.objects.create(
            employee=self.alice_employee, leave_policy=policy,
            leave_start_date=start, leave_end_date=end,
            leave_days=(end - start).days + 1, leave_reason='x', status='Pending',
        )
        if status != 'Pending':
            LeaveRequest.objects.filter(pk=request.pk).update(status=status)
        return request

    def test_a_rejected_leave_is_not_painted_onto_the_calendar(self):
        """
        Those are days the employee worked. Showing them as leave is not a
        display quirk -- it is the calendar asserting something untrue about
        where somebody was.
        """
        self.leave_request(dt.date(2026, 7, 7), dt.date(2026, 7, 9), 'Rejected')

        events = self.calendar(self.granted()).data['data']['events']

        leave = [e for e in events.get('2026-07-08', []) if e['type'] == 'leave']
        self.assertEqual(leave, [])

    def test_a_cancelled_leave_is_not_painted_onto_the_calendar(self):
        self.leave_request(dt.date(2026, 7, 7), dt.date(2026, 7, 9), 'Cancelled')

        events = self.calendar(self.granted()).data['data']['events']

        self.assertEqual(
            [e for e in events.get('2026-07-08', []) if e['type'] == 'leave'], [],
        )

    def test_a_pending_leave_is_shown_and_says_it_is_pending(self):
        """
        Kept, not dropped: "I have asked for these days" is worth seeing on your
        own calendar. It carries its status so the UI can colour it apart from
        an approved day off rather than implying one.
        """
        self.leave_request(dt.date(2026, 7, 7), dt.date(2026, 7, 9), 'Pending')

        events = self.calendar(self.granted()).data['data']['events']

        leave = [e for e in events['2026-07-08'] if e['type'] == 'leave']
        self.assertEqual(len(leave), 1)
        self.assertEqual(leave[0]['status'], 'Pending')

    def test_an_approved_leave_is_shown(self):
        self.leave_request(dt.date(2026, 7, 7), dt.date(2026, 7, 9), 'Approved')

        events = self.calendar(self.granted()).data['data']['events']

        leave = [e for e in events['2026-07-08'] if e['type'] == 'leave']
        self.assertEqual(len(leave), 1)
        self.assertEqual(leave[0]['status'], 'Approved')

    def test_an_unknown_event_type_is_rejected(self):
        response = self.calendar(self.granted(), event_types='attendance,telepathy')

        self.assertEqual(response.status_code, 400)
        self.assertIn('telepathy', str(response.data))

    def test_event_types_narrow_the_response(self):
        self.attendance(self.alice_employee, dt.date(2026, 7, 7), AttendanceStatus.PRESENT)
        self.payroll(self.alice_employee, base=1, payment_date=dt.date(2026, 7, 3))

        events = self.calendar(self.granted(), event_types='attendance').data['data']['events']

        kinds = {event['type'] for rows in events.values() for event in rows}
        self.assertEqual(kinds, {'attendance'})


class MyRequestsTest(WorkspaceBase):

    def test_pending_requests_of_my_own_are_listed(self):
        self.loan(self.alice_employee, status='PENDING')

        body = self.api(self.granted()).get(REQUESTS).data['data']

        self.assertEqual(body['total'], 1)
        self.assertEqual(body['rows'][0]['kind'], 'employee_loan')
        self.assertTrue(body['rows'][0]['deep_link'].startswith('/'))

    def test_somebody_elses_request_is_not_listed(self):
        other = self.employee(self.alpha, self.alpha_hq)
        self.loan(other, status='PENDING')

        body = self.api(self.granted()).get(REQUESTS).data['data']

        self.assertEqual(body['total'], 0)

    def test_a_resolved_request_is_not_listed(self):
        self.loan(self.alice_employee, status='DISBURSED')
        SalaryAdvance.objects.all().delete()

        body = self.api(self.granted()).get(REQUESTS).data['data']

        self.assertEqual(body['total'], 0)


class EndpointGateTest(WorkspaceBase):

    def test_every_workspace_endpoint_needs_the_analytics_permission(self):
        # Their own employee: `employee_profile` is a OneToOne, so this user
        # cannot borrow Alice's.
        ungranted = self.user('nobody', self.employee(self.alpha, self.alpha_hq))

        for url in (SUMMARY, CALENDAR, REQUESTS, ORG_GRAPH,
                    ATTENDANCE, LEAVE, PAY_FORECAST):
            with self.subTest(url=url):
                self.assertEqual(self.api(ungranted).get(url).status_code, 403)

    def test_the_manifest_offers_the_workspace_widgets(self):
        widgets = {
            widget['key']: widget
            for tab in self.api(self.granted()).get('/api/dashboard/manifest/').data['tabs']
            if tab['key'] == 'workspace'
            for widget in tab['widgets']
        }

        self.assertEqual(
            set(widgets),
            {'me.summary', 'me.requests', 'me.calendar', 'me.org_graph',
             'me.attendance', 'me.leave', 'me.pay_forecast', 'me.payroll_export',
             'me.payslips'},
        )
        for widget in widgets.values():
            self.assertTrue(widget['endpoint'], f"{widget['key']} has no endpoint to call")

        # A widget served by this app either names the provider that enforces its
        # permissions, or says which existing gated endpoint it reuses. Neither
        # is optional: `provider=None` with no explanation is indistinguishable
        # from having forgotten to write one.
        for widget in widgets.values():
            self.assertTrue(
                widget['provider'] or widget['reuses'],
                f"{widget['key']} names neither a provider nor what it reuses",
            )

    def test_a_failure_does_not_leak_internals(self):
        """
        The six legacy actions each returned `f'An error occurred: {str(e)}'`
        with a 500, handing model names and SQL fragments to anyone who could
        provoke one. `AnalyticsViewSetMixin.serve` replaces that once.
        """
        from unittest.mock import patch

        with patch.object(
            PROVIDERS['me.summary'], 'build',
            side_effect=RuntimeError('SELECT secret FROM hidden'),
        ):
            response = self.summary(self.granted())

        self.assertEqual(response.status_code, 500)
        self.assertNotIn('hidden', str(response.data))
        self.assertNotIn('SELECT', str(response.data))


class QueryBudgetTest(WorkspaceBase):

    def test_the_summary_does_not_scale_with_the_period(self):
        """
        A month must cost exactly what a week costs.

        The endpoint this replaces asked whether each date was a holiday inside
        a per-day loop, and `Holiday.is_date_off` costs two queries per call --
        so widening the range widened the query count with it. `HolidayCalendar`
        loads the range once and answers from memory.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        user = self.granted()
        for offset in range(20):
            self.attendance(
                self.alice_employee, WEEK_START + dt.timedelta(days=offset),
                AttendanceStatus.PRESENT,
            )

        def cost(date_from, date_to):
            with CaptureQueriesContext(connection) as captured:
                response = self.summary(user, date_from=date_from, date_to=date_to)
            self.assertEqual(response.status_code, 200)
            return len(captured)

        # Warm the permission cache first: the very first request pays to build
        # the caller's effective set and later ones read it from Redis, which
        # would otherwise read as the period mattering when it does not.
        cost('2026-07-06', '2026-07-10')

        week = cost('2026-07-06', '2026-07-10')
        month = cost('2026-07-01', '2026-07-31')

        self.assertEqual(
            month, week,
            f'a month cost {month} queries and a week {week}: the range is being '
            f'walked with a query per day.',
        )
