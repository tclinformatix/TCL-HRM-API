"""
The three workspace sections added when the employee tab was rebuilt:
`me.attendance`, `me.leave` and `me.pay_forecast`.

What each one is here to pin:

1. **`me.attendance` answers for any range.** The three endpoints it sits beside
   (`attendance-records/my-{daily,weekly,monthly}-report/`) each take one fixed
   period shape, so none of them could serve a workspace whose range control
   offers "this week", "this month" and a custom span. Its totals come from
   `build_window`, the same function `me.summary` uses, so the two cannot
   disagree about the same range.

2. **Nothing in the future is owed.** The series marks days ahead rather than
   scoring them, which is the other half of the fix pinned by
   `AttendanceMathTest.test_shifts_that_have_not_happened_yet_are_not_owed`.

3. **`me.pay_forecast` prices with payroll's own functions.** It is the
   self-service twin of HR's `payroll-settings/attendance-rules/preview/`, which
   an employee cannot call: that one is gated `payroll-settings` and takes an
   arbitrary `employee_id`. The property worth pinning is not that this endpoint
   exists but that it forces the subject to the caller and shares the divisor --
   `attendance_rules.daily_rate` -- with the run, so an estimate cannot quietly
   be computed against a different day rate than the payslip.
"""
import datetime as dt
from decimal import Decimal

from django.utils import timezone

from attendance.models import AttendanceStatus

from .test_my_workspace import (
    ATTENDANCE,
    LEAVE,
    PAY_FORECAST,
    WEEK_END,
    WEEK_START,
    WorkspaceBase,
)

PAYSLIPS = '/api/dashboard/me/payslips/'


class MyAttendanceSectionTest(WorkspaceBase):

    def call(self, user, **params):
        params.setdefault('date_from', WEEK_START.isoformat())
        params.setdefault('date_to', WEEK_END.isoformat())
        return self.api(user).get(ATTENDANCE, params)

    def test_a_row_per_day_in_the_range(self):
        response = self.call(self.granted())

        self.assertEqual(response.status_code, 200)
        series = response.data['data']['series']
        self.assertEqual(len(series), 5)
        self.assertEqual(series[0]['date'], WEEK_START.isoformat())
        self.assertEqual(series[-1]['date'], WEEK_END.isoformat())

    def test_the_totals_are_the_same_window_the_summary_reports(self):
        """
        One definition of the rate, reached two ways.

        Both endpoints build the same `AttendanceWindow` over the same range, so
        a reader comparing the headline tile with this section must never be
        shown two different numbers for one question.
        """
        for day, status in (
            (dt.date(2026, 7, 6), AttendanceStatus.PRESENT),
            (dt.date(2026, 7, 7), AttendanceStatus.LATE),
            (dt.date(2026, 7, 8), AttendanceStatus.ABSENT),
        ):
            self.attendance(self.alice_employee, day, status)

        user = self.granted()
        section = self.call(user).data['data']['totals']
        summary = self.summary(user).data['data']['attendance']

        self.assertEqual(section['rate'], summary['rate'])
        self.assertEqual(section['working_days'], summary['working_days'])
        self.assertEqual(section['unrecorded_days'], summary['unrecorded_days'])

    def test_days_after_as_of_are_marked_ahead_not_scored(self):
        data = self.call(
            self.granted(), as_of=dt.date(2026, 7, 7).isoformat(),
        ).data['data']

        future = [row['date'] for row in data['series'] if row['is_future']]
        self.assertEqual(future, ['2026-07-08', '2026-07-09', '2026-07-10'])
        self.assertEqual(data['totals']['scheduled_ahead'], 3)
        # Two elapsed days, neither recorded. The three ahead are not counted as
        # gaps, which is the whole point of the clamp.
        self.assertEqual(data['by_status'].get('no_record'), 2)

    def test_the_status_split_separates_a_gap_from_an_absence(self):
        """
        A day nobody recorded is not a day the employee missed.

        Different claims, different buckets: `absent` is a judgement somebody
        entered, `no_record` is the absence of one.
        """
        self.attendance(self.alice_employee, dt.date(2026, 7, 6), AttendanceStatus.ABSENT)

        data = self.call(self.granted(), as_of=WEEK_END.isoformat()).data['data']

        self.assertEqual(data['by_status'].get('absent'), 1)
        self.assertEqual(data['by_status'].get('no_record'), 4)

    def test_punctuality_averages_only_over_days_that_have_times(self):
        """A day with no punch must not drag the average arrival toward midnight."""
        record = self.attendance(
            self.alice_employee, dt.date(2026, 7, 6), AttendanceStatus.PRESENT,
        )
        record.check_in_time = timezone.make_aware(dt.datetime(2026, 7, 6, 9, 30))
        record.check_out_time = timezone.make_aware(dt.datetime(2026, 7, 6, 18, 0))
        record.save()

        punctuality = self.call(self.granted()).data['data']['punctuality']

        self.assertEqual(punctuality['avg_check_in'], '09:30')
        self.assertEqual(punctuality['avg_check_out'], '18:00')

    def test_a_punch_on_an_unscheduled_day_does_not_move_the_arrival_average(self):
        """
        "Average in time" is a question about scheduled days.

        Punches exist on days nobody was rostered: somebody clears a backlog on
        a Sunday, or taps the reader on a public holiday. Those rows carry a
        real `check_in` at an hour that has nothing to do with when the employee
        normally starts, and averaging them in moved the tile by a quarter of an
        hour on one such afternoon. It also disagreed with the dial beside it --
        `on_time_rate` has always counted attended days only, so the gauge read
        one population and its own caption read another.

        The hours are not lost: they stay in the totals, the chart and the day
        table. Only "what time do you normally start" excludes them.
        """
        for day, hour in ((dt.date(2026, 7, 6), 9), (dt.date(2026, 7, 7), 9)):
            record = self.attendance(
                self.alice_employee, day, AttendanceStatus.PRESENT,
            )
            record.check_in_time = timezone.make_aware(dt.datetime(2026, 7, day.day, hour, 0))
            record.check_out_time = timezone.make_aware(dt.datetime(2026, 7, day.day, 17, 0))
            record.save()

        holiday = self.attendance(
            self.alice_employee, dt.date(2026, 7, 8), AttendanceStatus.HOLIDAY,
        )
        holiday.check_in_time = timezone.make_aware(dt.datetime(2026, 7, 8, 15, 0))
        holiday.check_out_time = timezone.make_aware(dt.datetime(2026, 7, 8, 19, 0))
        holiday.save()

        punctuality = self.call(self.granted()).data['data']['punctuality']

        self.assertEqual(
            punctuality['avg_check_in'], '09:00',
            'a holiday punch was averaged into the normal arrival time',
        )
        self.assertEqual(punctuality['avg_check_out'], '17:00')

    def test_the_arrival_average_survives_a_shift_that_crosses_midnight(self):
        """
        Minutes-since-midnight cannot be averaged straight across midnight.

        A night worker punching in at 23:50 and at 00:10 averaged to 12:00 --
        an employee who has never arrived at noon reading as though they always
        do. `_clock_of` folds each time into an offset from the shift start
        before averaging, so those two are -10 and +10 minutes about a midnight
        start and land back on 00:00.
        """
        from dashboard.providers.self_service import _clock_of, _minutes_of

        self.assertEqual(
            _clock_of([_minutes_of('23:50'), _minutes_of('00:10')],
                      _minutes_of('00:00')),
            '00:00',
        )
        # The ordinary day-shift case is untouched: the fold never triggers and
        # the answer is the plain mean it always was.
        self.assertEqual(
            _clock_of([_minutes_of('08:50'), _minutes_of('09:10')],
                      _minutes_of('09:00')),
            '09:00',
        )

    def test_overtime_is_part_of_the_hours_worked_not_an_addition_to_them(self):
        """
        The contract the workspace chart draws, pinned on the wire.

        `compute_hours` sets `workhours` to the whole span less the break and
        `overtime_hours` to the part of that span past the shift end, so
        overtime is a SUBSET. A reader adding the two -- which is what two
        columns side by side invited -- double-counts every overtime hour, and
        on a holiday, where the engine makes every worked hour overtime, counts
        the day twice over.
        """
        record = self.attendance(
            self.alice_employee, dt.date(2026, 7, 6), AttendanceStatus.PRESENT,
        )
        record.workhours = Decimal('9.50')
        record.overtime_hours = Decimal('2.50')
        record.save()

        data = self.call(self.granted()).data['data']
        day = next(row for row in data['series'] if row['date'] == '2026-07-06')

        self.assertEqual(day['work_hours'], 9.5)
        self.assertEqual(day['overtime_hours'], 2.5)
        self.assertLessEqual(
            day['overtime_hours'], day['work_hours'],
            'overtime is drawn as a share of the day; it cannot exceed it',
        )
        # And the cumulative line is the worked hours alone, so it reconciles
        # with a column whose height is `work_hours`.
        self.assertEqual(data['cumulative'][0]['worked'], 9.5)

    def test_absences_are_not_counted_as_punctual(self):
        """
        An absence has no arrival time, so it belongs in no lateness bucket.

        Counting it in the zero-minutes bucket reported a month of absences as
        a month of perfect punctuality -- the chart said "On time: 5" for an
        employee who had not turned up once.
        """
        for day in (dt.date(2026, 7, 6), dt.date(2026, 7, 7)):
            self.attendance(self.alice_employee, day, AttendanceStatus.ABSENT)

        buckets = self.call(
            self.granted(), as_of=WEEK_END.isoformat(),
        ).data['data']['late_buckets']

        self.assertEqual({row['bucket']: row['days'] for row in buckets}['On time'], 0)

    def test_the_weekday_pattern_is_monday_first_and_complete(self):
        weekdays = self.call(self.granted()).data['data']['by_weekday']

        self.assertEqual(
            [row['weekday'] for row in weekdays],
            ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
        )

    def test_expected_hours_come_from_the_shift_net_of_the_break(self):
        # The fixture shift is 09:00-17:00 with a 60 minute break.
        data = self.call(self.granted()).data['data']

        self.assertEqual(data['expected_hours_per_day'], 7.0)
        self.assertEqual(data['shift']['name'], 'General')


class MyLeaveSectionTest(WorkspaceBase):

    def test_the_balances_are_the_ones_the_summary_reports(self):
        user = self.granted()

        section = self.api(user).get(LEAVE).data['data']['balances']
        summary = self.summary(user).data['data']['leave']

        self.assertEqual(section['total_available'], summary['total_available'])
        self.assertEqual(section['basis'], summary['basis'])

    def test_usage_by_month_covers_the_whole_year(self):
        rows = self.api(self.granted()).get(LEAVE).data['data']['usage_by_month']

        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[0]['month'], 'Jan')


class MyPayForecastTest(WorkspaceBase):

    def test_it_explains_itself_rather_than_failing_with_no_structure(self):
        """
        No salary structure is a state, not an error.

        HR's preview raises 400 here, which is right for an operator who chose
        an employee from a list. For the employee themselves a red error box
        names a problem they cannot act on, so this answers 200 with
        `has_forecast: false` and a sentence saying why.
        """
        response = self.api(self.granted()).get(PAY_FORECAST)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['data']['has_forecast'])
        self.assertTrue(response.data['data']['reason'])

    def test_a_pay_period_from_another_company_is_refused(self):
        """The only parameter this takes, validated rather than trusted."""
        from service_payroll.models import PayPeriod

        foreign = PayPeriod.objects.create(
            company=self.beta, period_name='Beta July',
            start_date=dt.date(2026, 7, 1), end_date=dt.date(2026, 7, 31),
            payment_date=dt.date(2026, 8, 5),
        )

        response = self.api(self.granted()).get(
            PAY_FORECAST, {'pay_period_id': foreign.pk},
        )

        self.assertEqual(response.status_code, 400)

    def test_the_divisor_is_the_one_payroll_uses(self):
        """
        `daily_rate` lives in `attendance_rules` precisely so the run, HR's
        preview and this forecast cannot each derive their own.
        """
        from service_payroll.models import PayPeriod, PayrollSettings
        from service_payroll.utils.utils_payroll import attendance_rules

        period = PayPeriod.objects.create(
            company=self.alpha, period_name='July',
            start_date=dt.date(2026, 7, 1), end_date=dt.date(2026, 7, 31),
            payment_date=dt.date(2026, 8, 5),
        )
        PayrollSettings.objects.update_or_create(
            company=self.alpha, defaults={'use_fixed_30_days': True},
        )

        class Structure:
            salary_amount = Decimal('30000')

        self.assertEqual(
            attendance_rules.daily_rate(self.alice_employee, Structure(), period),
            Decimal('1000'),
        )


    def test_the_forecast_is_the_payroll_engines_net_pay(self):
        """
        The forecast is the payroll calculation itself, run for the caller and
        rolled back -- net pay after tax and deductions, not an attendance-only
        estimate -- and it keeps every key the attendance-only version returned.
        """
        from attendance.models import AttendanceSettings
        from service_payroll.models import (
            EmployeeSalaryStructure, PayPeriod, PayrollRun, PayrollSettings, SalaryStructure,
        )

        AttendanceSettings.objects.get_or_create(company=self.alpha, defaults={
            'tracking_methods': ['manual'],
            'working_days': ['monday', 'tuesday', 'wednesday', 'thursday', 'friday'],
            'standard_work_hours': Decimal('8.00'),
        })
        PayrollSettings.objects.update_or_create(
            company=self.alpha, defaults={'tax_calculation_enabled': False},
        )
        structure = SalaryStructure.objects.create(
            company=self.alpha, structure_name='Standard', base_salary=Decimal('30000'),
            is_active=True,
        )
        EmployeeSalaryStructure.objects.create(
            employee=self.alice_employee, salary_structure=structure,
            effective_from=dt.date(2024, 1, 1), is_active=True,
        )
        period = PayPeriod.objects.create(
            company=self.alpha, period_name='July',
            start_date=dt.date(2026, 7, 1), end_date=dt.date(2026, 7, 31),
            payment_date=dt.date(2026, 8, 5),
        )
        runs_before = PayrollRun.objects.count()

        data = self.api(self.granted()).get(
            PAY_FORECAST, {'pay_period_id': period.pk},
        ).data['data']

        self.assertTrue(data['has_forecast'])
        self.assertEqual(data['net'], 30000.0)
        self.assertEqual(data['tax'], {'due': 0.0, 'paid': 0.0, 'unavailable': False})
        self.assertEqual(data['excludes'], [])
        for key in ('gross', 'daily_wage', 'attendance_deductions', 'attendance_deduction_total',
                    'upcoming_recoveries', 'projected_before_tax', 'breakdown', 'assumptions'):
            self.assertIn(key, data)
        self.assertEqual(PayrollRun.objects.count(), runs_before, 'the projection rolled back')
        self.assertEqual(data['mode'], 'FORECAST')

    def test_a_paid_period_shows_what_was_paid(self):
        """Paid is not "nothing to forecast": the payslip itself is the answer."""
        record = self.payroll(self.alice_employee, 30000, dt.date(2026, 7, 5),
                              period_name='June 2026')

        data = self.api(self.granted()).get(
            PAY_FORECAST, {'pay_period_id': record.payroll_run.pay_period_id},
        ).data['data']

        self.assertTrue(data['has_forecast'])
        self.assertEqual(data['mode'], 'ACTUAL')
        self.assertEqual(data['statement']['state'], 'PAID')
        self.assertEqual(data['net'], float(record.net_salary))
        self.assertEqual(data['assumptions'], [])
        self.assertIsNotNone(data['breakdown']['payment'])

    def test_the_switcher_offers_only_periods_that_have_started(self):
        from service_payroll.models import PayPeriod

        record = self.payroll(self.alice_employee, 30000, dt.date(2026, 7, 5),
                              period_name='June 2026')
        today = dt.date.today()
        future = PayPeriod.objects.create(
            company=self.alpha, period_name='Next year',
            start_date=today.replace(year=today.year + 1),
            end_date=today.replace(year=today.year + 1) + dt.timedelta(days=27),
            payment_date=today.replace(year=today.year + 1) + dt.timedelta(days=30),
        )

        api = self.api(self.granted())
        periods = api.get(PAY_FORECAST).data['data']['periods']

        self.assertNotIn(future.pk, [row['id'] for row in periods])
        june = next(row for row in periods if row['id'] == record.payroll_run.pay_period_id)
        self.assertEqual(june['state'], 'PAID')
        self.assertEqual(june['net'], float(record.net_salary))
        self.assertEqual(
            api.get(PAY_FORECAST, {'pay_period_id': future.pk}).status_code, 400,
        )

class MyPayslipsTest(WorkspaceBase):
    """
    The list behind the statement picker.

    It exists because the workspace used to read its download period off
    `me.pay_forecast`, which resolves to the period being worked right now. No
    payroll run exists for that period yet, so the download answered 404 on
    every click and last month's statement was unreachable.
    """

    def test_it_lists_the_periods_the_caller_has_a_record_for(self):
        self.payroll(self.alice_employee, 30000, dt.date(2026, 7, 5), period_name='June 2026')
        self.payroll(self.alice_employee, 30000, dt.date(2026, 8, 5), period_name='July 2026')

        response = self.api(self.granted()).get(PAYSLIPS)

        self.assertEqual(response.status_code, 200)
        data = response.data['data']
        self.assertEqual(data['count'], 2)
        self.assertEqual(
            {row['period_name'] for row in data['periods']},
            {'June 2026', 'July 2026'},
        )
        for row in data['periods']:
            self.assertTrue(row['pay_period_id'], 'the picker has nothing to send')

    def test_it_lists_nobody_elses(self):
        """
        The subject is the caller, and there is no parameter to say otherwise --
        which is what makes an endpoint returning net salary safe to expose to
        an ordinary employee.
        """
        stranger = self.employee(self.alpha, self.alpha_hq)
        self.payroll(stranger, 90000, dt.date(2026, 8, 5), period_name='Theirs')

        response = self.api(self.granted()).get(PAYSLIPS)

        self.assertEqual(response.data['data']['count'], 0)

    def test_an_employee_with_no_payroll_yet_gets_an_empty_list(self):
        """
        Empty, not an error. A new joiner has no statement, and that is a
        normal state the picker renders as "no statements yet".
        """
        response = self.api(self.granted()).get(PAYSLIPS)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['periods'], [])

    def test_a_period_appears_once_even_with_several_runs(self):
        """
        A pay period legitimately holds more than one run, and an employee can
        be in more than one of them. The picker names periods, so a duplicate
        would offer the same statement twice.
        """
        from service_payroll.models import PayPeriod, PayrollRecord, PayrollRun

        period = PayPeriod.objects.create(
            company=self.alpha, period_name='July 2026',
            start_date=dt.date(2026, 7, 1), end_date=dt.date(2026, 7, 31),
            payment_date=dt.date(2026, 8, 5),
        )
        for name in ('Run A', 'Run B'):
            run = PayrollRun.objects.create(
                company=self.alpha, pay_period=period, run_name=name, status='APPROVED',
            )
            PayrollRecord.objects.create(
                payroll_run=run, employee=self.alice_employee, base_salary=30000,
            )

        response = self.api(self.granted()).get(PAYSLIPS)

        self.assertEqual(response.data['data']['count'], 1)

    def test_an_unpaid_period_is_offered_once_it_is_approved(self):
        """
        `MySummaryProvider._pay` filters to `is_paid=True` because it answers
        "what was I last paid". This answers "what can I download": an approved
        run not yet disbursed is a real statement. Before approval the figures
        can still change, so nothing is offered.
        """
        from service_payroll.models import PayPeriod, PayrollRecord, PayrollRun

        period = PayPeriod.objects.create(
            company=self.alpha, period_name='August 2026',
            start_date=dt.date(2026, 8, 1), end_date=dt.date(2026, 8, 31),
            payment_date=dt.date(2026, 9, 5),
        )
        run = PayrollRun.objects.create(
            company=self.alpha, pay_period=period, run_name='August run',
        )
        PayrollRecord.objects.create(
            payroll_run=run, employee=self.alice_employee, base_salary=30000,
        )

        for state in ('DRAFT', 'CALCULATED', 'FINALIZED', 'CANCELLED'):
            PayrollRun.objects.filter(pk=run.pk).update(status=state)
            data = self.api(self.granted()).get(PAYSLIPS, {'refresh': 1}).data['data']
            self.assertEqual(data['periods'], [], state)

        PayrollRun.objects.filter(pk=run.pk).update(status='APPROVED')
        response = self.api(self.granted()).get(PAYSLIPS, {'refresh': 1})

        row = response.data['data']['periods'][0]
        self.assertEqual(row['period_name'], 'August 2026')
        self.assertFalse(row['is_paid'])
