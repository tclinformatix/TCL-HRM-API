"""Render the leave request PDF for a real request and assert the balance table."""
from datetime import date, timedelta
from django.test import TestCase, RequestFactory
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import KeepTogether, Paragraph

from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_leave_management.models import (
    CompanyLeavePolicy, CompanyLeaveSignatoryLayer, EmployeeLeaveBalance, LeaveRequest,
)
from service_leave_management.report_generators.generate_pdf_leave_requests import (
    LeaveRequestPDFGenerator,
)
from service_leave_management.utils.utils_service_leavel_management import (
    ServiceLeaveManagementUtils,
)


def _balance_tables(flowables):
    """The balance tables, unwrapped from the KeepTogether they are built inside."""
    tables = []
    for flowable in flowables:
        candidates = flowable._content if isinstance(flowable, KeepTogether) else [flowable]
        tables.extend(c for c in candidates if hasattr(c, '_cellvalues'))
    return tables


def _texts(row):
    """Cell text, whether the cell is a plain string or a wrapped Paragraph."""
    return [
        cell.getPlainText() if isinstance(cell, Paragraph) else cell
        for cell in row
    ]


class PdfBalanceSectionTestCase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name='PDF Co', short_name='PDF', company_type='LLC',
            email='pdf@co.com', status='ACTIVE')
        self.dept = CompanyDepartment.objects.create(company=self.company, name='Eng')
        self.loc = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ',
            location_id_prefix=100, address_line1='1 St', city='Dhaka', country='BD')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='PDF001', employee_first_name='Pee', employee_last_name='Dee',
            employee_company=self.company, employee_department=self.dept,
            employee_working_location=self.loc, employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=900))
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Annual Leave', leave_days_per_year=20,
            max_carry_forward_percentage=50, is_paid=True, include_holidays=True)
        self.approver = EmployeeBasicInformation.objects.create(
            employee_id='PDF002', employee_first_name='App', employee_last_name='Rover',
            employee_company=self.company, employee_department=self.dept,
            employee_working_location=self.loc, employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=1200))
        layer = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=self.policy, signatory_layer=1,
            signatory_department=self.dept, signatory_location=self.loc)
        layer.signatories.add(self.approver)
        EmployeeLeaveBalance.objects.create(
            employee=self.employee, leave_policy=self.policy, year=2026,
            total_used_days=4)

    def test_balance_source_matches_the_email(self):
        """PDF and email both read calculate_leave_balance_for_year, incl. pending."""
        req = LeaveRequest(
            employee=self.employee, leave_policy=self.policy,
            leave_start_date=date(2026, 3, 2), leave_end_date=date(2026, 3, 6),
            leave_days=0, status='Pending')
        req.save()

        figures = ServiceLeaveManagementUtils.calculate_leave_balance_for_year(
            2026, self.employee)
        annual = figures['Annual Leave']
        self.assertEqual(annual['used_leave'], 4)
        self.assertEqual(annual['pending_leave'], 5)      # the request just saved
        self.assertEqual(annual['remaining_leave'], 16)
        self.assertEqual(annual['total_allocated'], 20)   # remaining + used

    def test_pdf_balance_table_has_four_columns_per_type(self):
        req = LeaveRequest(
            employee=self.employee, leave_policy=self.policy,
            leave_start_date=date(2026, 3, 2), leave_end_date=date(2026, 3, 6),
            leave_days=0, status='Pending')
        req.save()

        http_request = RequestFactory().get('/')
        generator = LeaveRequestPDFGenerator(request=http_request)
        flowables = generator._create_leave_balance_section(req)

        tables = _balance_tables(flowables)
        self.assertEqual(len(tables), 1)
        main, sub, data = [_texts(row) for row in tables[0]._cellvalues]

        self.assertEqual(sub, ['Entitled', 'Used', 'Pending', 'Available', ''])
        # Entitled 20, Used 4, Pending 5, Available 16, Total Used 4
        self.assertEqual(data, ['20', '4', '5', '16', '4'])
        self.assertEqual(len(main), 5)

    def test_balance_table_wraps_instead_of_overflowing_the_page(self):
        """Many leave types split across stacked blocks that fit the page width.

        Squeezing every type onto one row used to shrink the columns below the
        width of the word 'Available', so the sub-headers printed across their
        own grid lines.
        """
        for i in range(2, 8):
            CompanyLeavePolicy.objects.create(
                company=self.company, leave_type=f'Extra Leave Type {i}',
                leave_days_per_year=5, max_carry_forward_percentage=0,
                is_paid=True, include_holidays=True)

        req = LeaveRequest(
            employee=self.employee, leave_policy=self.policy,
            leave_start_date=date(2026, 3, 2), leave_end_date=date(2026, 3, 6),
            leave_days=0, status='Pending')
        req.save()

        generator = LeaveRequestPDFGenerator(request=RequestFactory().get('/'))
        tables = _balance_tables(generator._create_leave_balance_section(req))

        self.assertGreater(len(tables), 1, 'seven leave types must wrap onto more than one block')

        printable_width = (
            LeaveRequestPDFGenerator.PAGE_WIDTH
            - LeaveRequestPDFGenerator.MARGIN_LEFT
            - LeaveRequestPDFGenerator.MARGIN_RIGHT
        )
        for table in tables:
            self.assertLessEqual(sum(table._colWidths), printable_width + 0.5)
            sub_widths = [w for w in table._colWidths][:4]
            for width in sub_widths:
                # every sub-header must still fit on one line inside its cell
                self.assertGreaterEqual(width, stringWidth('Available', 'Helvetica-Bold', 7))

        # Only the final block carries the Total Used column
        self.assertEqual(_texts(tables[-1]._cellvalues[0])[-1], 'TotalUsed')  # 'Total<br/>Used'
        for table in tables[:-1]:
            self.assertEqual(len(table._cellvalues[0]) % 4, 0)

    def test_full_pdf_renders(self):
        """The whole document still builds with the widened balance table."""
        req = LeaveRequest(
            employee=self.employee, leave_policy=self.policy,
            leave_start_date=date(2026, 3, 2), leave_end_date=date(2026, 3, 6),
            leave_days=0, status='Pending')
        req.save()

        http_request = RequestFactory().get('/')
        generator = LeaveRequestPDFGenerator(request=http_request)
        response = generator.generate_pdf(leave_request=req)

        body = b''.join(response.streaming_content) if hasattr(response, 'streaming_content') else response.content
        self.assertTrue(body.startswith(b'%PDF'))
        self.assertGreater(len(body), 1000)
