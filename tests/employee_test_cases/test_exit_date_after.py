"""
The exit date a resignation or termination workflow stores.

An exit date is the first day the employee is gone, so the workflow stores the day after
the approved last working day - otherwise payroll and attendance would drop that last
working day.
"""

from datetime import date
from unittest import mock

from django.test import SimpleTestCase

from employee.tasks import _exit_date_after


class ExitDateAfterTest(SimpleTestCase):

    def test_is_the_day_after_the_last_working_day(self):
        self.assertEqual(_exit_date_after(date(2026, 8, 4)), date(2026, 8, 5))

    def test_rolls_over_a_month_end(self):
        self.assertEqual(_exit_date_after(date(2026, 8, 31)), date(2026, 9, 1))

    def test_missing_last_working_day_falls_back_to_today(self):
        with mock.patch('django.utils.timezone.localdate', return_value=date(2026, 8, 4)):
            self.assertEqual(_exit_date_after(None), date(2026, 8, 5))
