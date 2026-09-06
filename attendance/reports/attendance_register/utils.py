"""
Attendance Register — every employee, every day, in full.

The document HR prints at the end of a month and files. One banner per
employee, one row per calendar day, a subtotal closing each employee, and a
grand total.

It reads through :class:`attendance.report_context.ReportContext`, which is the
module's own prefetch bundle: holidays, weekly offs, resolved shift windows,
attendance rows, pending leave and pending regularization for the whole
population in a fixed number of queries. Answering those per employee-day is
what the bundle was written to stop — a 500-employee month asked each of them
about fifteen thousand times, and one of them was a full-company HTTP crawl of
the biometric device.

Two things this register says that a plain dump of ``AttendanceRecord`` cannot:

* **A day with no row is not an absence.** It is one of three different things —
  a holiday, a weekly off, or a gap where nothing was ever recorded — and the
  ``Status`` column names which. Treating them alike is how a day nobody synced
  reported zero absences instead of everybody missing.
* **A record may not be trustworthy.** ``data_confidence`` is carried through:
  ``provisional`` means the raw punches behind the row were not known to be
  complete when it was computed. It is printed rather than hidden, because the
  row still gets written and a hedged number that says so beats a confident one
  that is wrong.
"""

import datetime as dt

from django.core.exceptions import ValidationError

from attendance.models import AttendanceRecord, AttendanceStatus
from attendance.report_context import ReportContext
from hr_reports import (
    FMT_INT, FMT_NUMBER, FMT_TEXT, BaseWorkforceReport, card, cards_section,
    column, group_row, info_section, note_section, subtotal_row, table_section,
)

#: How the day reads when nothing was recorded and nothing excused it.
NOT_RECORDED = 'Not recorded'

#: Detail rows above which the PDF is refused rather than attempted.
#:
#: Measured on this deployment, whole company for one month: 11,451 rows build
#: in 2.3s, render to Excel in 10.5s, and render to PDF in **144.6s**. One
#: department for the same month -- 1,452 rows -- renders to PDF in 5.6s. The
#: PDF renderer is super-linear in row count (8x the rows cost 26x the time),
#: which is its own behaviour and predates this report.
#:
#: A download button that occupies a worker for two and a half minutes and times
#: out behind the gateway is worse than one that says how to narrow the request,
#: so the limit is enforced with a message naming the filters that will get the
#: caller under it. Preview is unaffected (it paginates server-side) and Excel is
#: unaffected (10.5s at full company scope is slow but usable).
MAX_PDF_ROWS = 3000

_STATUS_LABELS = dict(AttendanceStatus.choices)


def _hours(value):
    return float(value or 0)


def _time(value):
    return value.strftime('%H:%M') if value else ''


class AttendanceRegisterReport(BaseWorkforceReport):
    REPORT_NAME = 'Attendance Register'
    SHEET_TITLE = 'Attendance Register'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        employees = list(self.ctx.employees(params))
        start, end = self.ctx.date_from, self.ctx.date_to

        rows, totals = self._rows(employees, start, end)

        sections = [
            cards_section([
                card('Employees', totals['employees'], fmt=FMT_INT, color='primary'),
                card('Days Covered', (end - start).days + 1, fmt=FMT_INT),
                card('Records', totals['records'], fmt=FMT_INT),
                card('Hours Worked', totals['worked'], fmt=FMT_NUMBER, color='success'),
                card('Overtime Hours', totals['overtime'], fmt=FMT_NUMBER, color='info'),
                card('Late Minutes', totals['late_minutes'], fmt=FMT_INT,
                     color='warning' if totals['late_minutes'] else None),
                card('Days Not Recorded', totals['not_recorded'], fmt=FMT_INT,
                     color='danger' if totals['not_recorded'] else None),
            ]),
            info_section(self.ctx.info(params)),
            table_section(
                header='Daily Attendance',
                columns=self._columns(),
                rows=rows,
                grouped=True,
                totals={'worked': 'sum', 'overtime': 'sum', 'late_minutes': 'sum'},
                empty_text='No employees match these filters.',
            ),
            note_section(
                'A day with no attendance record is shown as its reason — Holiday, '
                'Weekly Off, or "Not recorded" where neither applies. "Not recorded" '
                'is a gap in the data, not a judgement that the employee was absent; '
                'absence is a recorded status.\n\n'
                'Confidence reports whether the raw punches behind a record were '
                'known to be complete when it was computed. "Provisional" means they '
                'were not — the record is the best reading of incomplete source data '
                'and the reason is printed beside it.\n\n'
                '*AFL marks a day covered by a leave request still awaiting approval; '
                '*AFR marks one with a regularization request still awaiting approval. '
                'Neither has changed the status yet.',
                header='How to read this',
            ),
        ]
        return {
            'company': company,
            'sub_title': self.ctx.info(params)['Period'],
            'sections': sections,
        }

    # ── rows ────────────────────────────────────────────────────────────────
    def _rows(self, employees, start, end):
        """
        One prefetch bundle per company in the population.

        ``ReportContext`` is built around a single company — it resolves that
        company's weekly-off configuration and holiday calendar — so a report
        spanning the caller's whole grant builds one per company rather than
        stamping the first company's calendar on everybody.
        """
        by_company = {}
        for employee in employees:
            by_company.setdefault(employee.employee_company_id, []).append(employee)

        dates = [start + dt.timedelta(days=offset)
                 for offset in range((end - start).days + 1)]

        rows = []
        totals = {'employees': 0, 'records': 0, 'worked': 0.0, 'overtime': 0.0,
                  'late_minutes': 0, 'not_recorded': 0}

        for members in by_company.values():
            context = ReportContext(members[0].employee_company, members, start, end)
            for employee in sorted(members, key=lambda e: e.employee_id):
                rows.append(group_row(
                    f'{employee.employee_id} — {employee.employee_full_name()}',
                    meta={
                        'department': getattr(employee.employee_department, 'name', '') or '—',
                        'designation': getattr(employee.employee_designation, 'title', '') or '—',
                        'location': getattr(employee.employee_working_location, 'name', '') or '—',
                    },
                ))
                subtotal = {'worked': 0.0, 'overtime': 0.0, 'late_minutes': 0}
                for date in dates:
                    row = self._day(context, employee, date)
                    rows.append(row)
                    subtotal['worked'] += row['worked']
                    subtotal['overtime'] += row['overtime']
                    subtotal['late_minutes'] += row['late_minutes']
                    if row['status'] == NOT_RECORDED:
                        totals['not_recorded'] += 1
                    if row['recorded']:
                        totals['records'] += 1

                rows.append(subtotal_row(
                    f'Total — {employee.employee_id}', subtotal, level=0,
                ))
                totals['employees'] += 1
                totals['worked'] += subtotal['worked']
                totals['overtime'] += subtotal['overtime']
                totals['late_minutes'] += subtotal['late_minutes']

        return rows, totals

    def _day(self, context, employee, date):
        record = context.record_for(employee, date)
        markers = context.pending_markers(employee, date)

        if record is not None:
            status = _STATUS_LABELS.get(record.status, record.status)
            confidence = record.get_data_confidence_display()
            if record.data_confidence != AttendanceRecord.CONFIDENCE_CONFIRMED:
                confidence = record.provisional_reason or confidence
            return {
                'date': date,
                'day': date.strftime('%a'),
                'status': status,
                'check_in': _time(record.check_in_time),
                'check_out': _time(record.check_out_time),
                'worked': _hours(record.workhours),
                'overtime': _hours(record.overtime_hours),
                'late_minutes': int(record.late_minutes or 0),
                'confidence': confidence,
                'markers': markers,
                'recorded': True,
            }

        # No row. Say which of the three reasons it is rather than leaving a
        # blank the reader will resolve as absence.
        holiday = context.holiday_info(employee, date)
        if holiday is not None:
            status = holiday['name'] or 'Holiday'
        elif context.is_weekend(date):
            status = 'Weekly Off'
        else:
            status = NOT_RECORDED

        return {
            'date': date, 'day': date.strftime('%a'), 'status': status,
            'check_in': '', 'check_out': '', 'worked': 0.0, 'overtime': 0.0,
            'late_minutes': 0, 'confidence': '', 'markers': markers,
            'recorded': False,
        }

    # ── export guards ───────────────────────────────────────────────────────
    def generate_pdf(self, params):
        prepared = self._prepared(params)
        detail = next((section for section in prepared['sections']
                       if section.get('kind') == 'table'), None)
        count = len(detail['rows']) if detail else 0
        if count > MAX_PDF_ROWS:
            raise ValidationError(
                f'This register covers {count:,} rows, more than the {MAX_PDF_ROWS:,} '
                'a PDF can be rendered for in reasonable time. Narrow it by '
                'department, designation or employee search, or choose a shorter '
                'period. The Excel download and the on-screen preview have no such '
                'limit.'
            )
        return super().generate_pdf(params)

    @staticmethod
    def _columns():
        from hr_reports import FMT_DATE

        return [
            column('date', 'Date', FMT_DATE, width=0.9),
            column('day', 'Day', FMT_TEXT, width=0.5),
            column('status', 'Status', FMT_TEXT, width=1.3),
            column('check_in', 'In', FMT_TEXT, align='center', width=0.6),
            column('check_out', 'Out', FMT_TEXT, align='center', width=0.6),
            column('worked', 'Hours', FMT_NUMBER, width=0.7),
            column('overtime', 'Overtime', FMT_NUMBER, width=0.7),
            column('late_minutes', 'Late (min)', FMT_INT, width=0.7),
            column('confidence', 'Confidence', FMT_TEXT, width=1.4),
            column('markers', 'Pending', FMT_TEXT, align='center', width=0.7),
        ]
