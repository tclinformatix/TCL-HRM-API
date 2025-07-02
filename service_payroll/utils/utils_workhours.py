
from attendance.models import AttendanceSettings
from business_company.models import Holiday
from calendar import monthrange
from datetime import timezone,date,timedelta

def get_working_hours_per_month(company):
    try:
        settings = company.attendance_settings
    except AttendanceSettings.DoesNotExist:
        return 0

    # Define working days and hours
    working_days_set = len(set(settings.working_days))
    working_days_in_a_year = working_days_set * 52
    total_holidays_in_a_year = get_total_holiday_days_in_standard_year(company)
    daily_hours = float(settings.standard_work_hours)

    net_working_days_in_a_year = working_days_in_a_year - total_holidays_in_a_year
    net_working_days_in_a_month = net_working_days_in_a_year/12
    net_working_hours_in_a_month = net_working_days_in_a_month * daily_hours

    return net_working_hours_in_a_month

def get_total_holiday_days_in_standard_year(company):
    #not taking any leap year
    start_date = date(2020, 1, 1)
    end_date = date(2020, 12, 31)

    total_holidays = 0
    checked_dates = set()
    current = start_date

    while current <= end_date:
        if current not in checked_dates and Holiday.is_date_off(company, current):
            total_holidays += 1
            checked_dates.add(current)
        current += timedelta(days=1)

    return total_holidays