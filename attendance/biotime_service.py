# attendance/biotime_service.py
"""
Backwards-compatible facade over the new ingestion and recompute pipeline.

The 1,200-line class that used to live here did five jobs at once - HTTP client,
punch parser, shift resolver, attendance calculator and bulk writer - with a
per-employee loop that issued ten to fifteen queries per employee per day. It has been
split into focused modules:

* :mod:`attendance.biotime_client`      - HTTP, and storing raw punches
* :mod:`attendance.shift_resolver`      - which shift, and which shift owns a punch
* :mod:`attendance.attendance_calculator` - punches + shift -> a day's attendance (pure)
* :mod:`attendance.attendance_engine`   - bulk read, compute, bulk write
* :mod:`attendance.holiday_calendar`    - prefetched holiday answers

This module remains so that existing callers, tests and any operator scripts keep
working. New code should use the modules above directly.
"""

from __future__ import annotations

import datetime
import logging
from typing import Dict, List, Optional

from django.utils import timezone

from business_company.models import Company
from employee.models import EmployeeBasicInformation

from .attendance_engine import recompute_range
from .biotime_client import BiotimeClient, resolve_emp_codes, store_punches
from .ingest_coverage import record_fetch
from .models import AttendanceSettings, BioTime, BiotimePunch

logger = logging.getLogger(__name__)


class BiotimeService:
    """Deprecated. Kept as a thin adapter onto the new pipeline."""

    def __init__(self, company_id):
        self.company = Company.objects.get(id=company_id)
        self.bio_time = BioTime.objects.get(company=self.company)
        self.attendance_settings = AttendanceSettings.objects.filter(company=self.company).first()
        self.client = BiotimeClient(self.company, config=self.bio_time)
        self.logger = logging.getLogger('BiotimeService')

        # Preserved for callers that read these directly.
        self.base_url = self.bio_time.bio_time_base_url
        self.username = self.bio_time.bio_time_username
        self.password = self.bio_time.bio_time_password
        self.token = None

    # -- HTTP -------------------------------------------------------------

    def authenticate(self) -> bool:
        try:
            self.token = self.client.authenticate()
            return True
        except Exception as e:
            self.logger.error("Authentication error: %s", e)
            return False

    def _day_window(self, date: str):
        """The fetch window for ``date``, widened by a day so overnight shifts stay whole."""
        date_part = date.split(' ')[0] if ' ' in date else date
        day = datetime.datetime.strptime(date_part, '%Y-%m-%d').date()

        tz = self.client.tz
        since = timezone.make_aware(datetime.datetime.combine(day, datetime.time.min), tz)
        until = timezone.make_aware(
            datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time.max), tz
        )
        return since, until

    def fetch_all_records(self, date: str, page_size: int = None) -> List[Dict]:
        """
        Every punch for ``date``, widened by a day so overnight shifts stay whole.

        Prefer ``attendance.tasks.ingest_range``: this returns raw dicts for display
        only and does not persist anything.
        """
        since, until = self._day_window(date)
        return self.client.fetch_transactions(since, until, page_size=page_size or 5000)

    def ingest_date(self, date: str, source: str = BiotimePunch.SOURCE_RECONCILE) -> int:
        """Fetch and persist one day's punches. Returns the number newly stored."""
        since, until = self._day_window(date)
        raw = self.client.fetch_transactions(since, until, page_size=5000)
        stored = len(store_punches(self.company, raw, self.client, source=source))
        # Without this the day looks never fetched, and coverage keeps flagging it.
        record_fetch(self.company, since, until, punches_returned=len(raw), source=source)
        return stored

    # -- processing -------------------------------------------------------

    def process_employee_attendance(self, biotime_records: List[Dict], date: str,
                                    company_id: Optional[str] = None,
                                    strict_attendance: bool = False, location=None) -> Dict:
        """
        Store ``biotime_records`` (if any) and rebuild that date's attendance.

        Signature is unchanged, including the now-ignored ``strict_attendance``
        argument - strictness is read from AttendanceSettings inside the engine, which
        is where it always came from anyway.
        """
        attendance_date = datetime.datetime.strptime(date, '%Y-%m-%d').date()

        if biotime_records:
            store_punches(self.company, biotime_records, self.client,
                          source=BiotimePunch.SOURCE_RECONCILE)

        result = recompute_range(self.company, attendance_date, attendance_date, location=location)

        summary = result.as_dict()
        return {
            'processed_count': summary['created'] + summary['updated'],
            'error_count': summary['error_count'],
            'errors': summary['errors'],
            'attendance_record_serilizer': None,
            **summary,
        }

    def process_attendance_for_date(self, date: str, company_id: Optional[str] = None,
                                    location=None) -> Dict:
        try:
            stored = self.ingest_date(date)
            attendance_date = datetime.datetime.strptime(date, '%Y-%m-%d').date()
            result = recompute_range(self.company, attendance_date, attendance_date, location=location)
            return {'success': True, 'date': date, 'punches_stored': stored, **result.as_dict()}
        except Exception as e:
            self.logger.error("Error processing attendance for date %s: %s", date, e)
            return {'success': False, 'error': str(e)}

    # -- lookups kept for compatibility ------------------------------------

    def _find_employee_by_numeric_id(self, emp_code: str):
        pk = resolve_emp_codes(self.company, [emp_code]).get(emp_code)
        if pk is None:
            return None
        return EmployeeBasicInformation.objects.filter(pk=pk).first()
