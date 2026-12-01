"""
The attendance records page lists one date, but filtered on each employee's *current*
status. Exit dates are often entered late - a resignation effective 1 Oct recorded on
25 Oct - and the sync writes 'absent' for every day in between, so the page showed
those people as absent for days they no longer worked there.

These tests pin that a row is listed only when the employee was employed on the
page's date: joined on or before it, and the earliest exit date (the first day gone)
after it. Inactive employees appear for the days they worked.
"""

import datetime as dt
from unittest import mock

from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from attendance.models import AttendanceRecord, AttendanceStatus
from attendance.utils.utils_attendance_record.utils_attendance_record import AttendanceRecordUtil
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation

PRIVATE = 'attendance.utils.utils_attendance_record.utils_attendance_record.PrivateUserData'


class AttendanceListEmploymentDateTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='List Co', employee_id_prefix='LC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        self.joined = dt.date(2025, 1, 1)
        self.seq = 0

    def _employee(self, status='Active', **dates):
        self.seq += 1
        return EmployeeBasicInformation.objects.create(
            employee_id=f'LC{self.seq:03d}',
            employee_first_name='Emp',
            employee_last_name=str(self.seq),
            employee_company=self.company,
            employee_working_location=self.location,
            employee_status=status,
            employee_joining_date=dates.pop('joined', self.joined),
            **dates,
        )

    def _absent(self, employee, date):
        return AttendanceRecord.objects.create(
            employee=employee, date=date, status=AttendanceStatus.ABSENT,
            workhours=0, overtime_hours=0, late_minutes=0,
        )

    def _listed(self, date):
        django_request = APIRequestFactory().get(
            '/', {'company_id': self.company.id, 'date': date.isoformat()}
        )
        request = Request(django_request)
        with mock.patch(f'{PRIVATE}._get_user_company_and_location',
                        return_value=([self.company], [self.location])), \
             mock.patch(f'{PRIVATE}.can_action', return_value=True):
            result = AttendanceRecordUtil(request).fetch_attendance_records()
        rows = result['paginated_data']['results']
        return result, {row['employee'] for row in rows}

    def test_resigned_late_entry_hidden_from_exit_date_on(self):
        # Resigned effective 1 Oct (last working day 30 Sep), recorded much later.
        emp = self._employee('Resigned', employee_resigned_date=dt.date(2026, 10, 1))
        self._absent(emp, dt.date(2026, 9, 30))
        self._absent(emp, dt.date(2026, 10, 1))
        self._absent(emp, dt.date(2026, 10, 20))

        _, before = self._listed(dt.date(2026, 9, 30))
        result, on_exit = self._listed(dt.date(2026, 10, 1))
        _, after = self._listed(dt.date(2026, 10, 20))

        self.assertIn(emp.employee_id, before)
        self.assertNotIn(emp.employee_id, on_exit)
        self.assertNotIn(emp.employee_id, after)
        # The KPI cards must drop them too, not just the table.
        self.assertEqual(result['summary']['total_records'], 0)
        self.assertEqual(result['summary']['absent_count'], 0)

    def test_earliest_of_several_exit_dates_wins(self):
        emp = self._employee(
            'Terminated',
            employee_termination_date=dt.date(2026, 11, 1),
            employee_inactive_date=dt.date(2026, 10, 15),
        )
        self._absent(emp, dt.date(2026, 10, 14))
        self._absent(emp, dt.date(2026, 10, 20))

        self.assertIn(emp.employee_id, self._listed(dt.date(2026, 10, 14))[1])
        self.assertNotIn(emp.employee_id, self._listed(dt.date(2026, 10, 20))[1])

    def test_inactive_shown_for_days_they_worked(self):
        emp = self._employee('Inactive', employee_inactive_date=dt.date(2026, 10, 1))
        self._absent(emp, dt.date(2026, 9, 15))
        self._absent(emp, dt.date(2026, 10, 5))

        self.assertIn(emp.employee_id, self._listed(dt.date(2026, 9, 15))[1])
        self.assertNotIn(emp.employee_id, self._listed(dt.date(2026, 10, 5))[1])

    def test_rows_before_joining_date_hidden(self):
        emp = self._employee(joined=dt.date(2026, 10, 10))
        self._absent(emp, dt.date(2026, 10, 5))
        self._absent(emp, dt.date(2026, 10, 10))

        self.assertNotIn(emp.employee_id, self._listed(dt.date(2026, 10, 5))[1])
        self.assertIn(emp.employee_id, self._listed(dt.date(2026, 10, 10))[1])

    def test_active_employee_without_exit_dates_listed(self):
        emp = self._employee()
        self._absent(emp, dt.date(2026, 10, 5))
        self.assertIn(emp.employee_id, self._listed(dt.date(2026, 10, 5))[1])
