
from calendar import monthrange
from datetime import datetime
from django.utils import timezone
from attendance.models import AttendanceSettings


def get_working_hours_per_month(company, year=None, month=None):

    now = timezone.now()
    year = year or now.year
    month = month or now.month

    try:
        settings = company.attendance_settings
    except AttendanceSettings.DoesNotExist:
        return 0  # Or raise error

    # Get working days list from settings (e.g., ['monday', 'tuesday', ...])
    working_days = settings.working_days

    # Count how many of those working days occur in the month
    total_days = monthrange(year, month)[1]  # total days in month
    working_day_count = 0
    for day in range(1, total_days + 1):
        date = datetime(year, month, day)
        if date.strftime('%A').lower() in working_days:
            working_day_count += 1

    total_working_hours = working_day_count * float(settings.standard_work_hours)
    return total_working_hours