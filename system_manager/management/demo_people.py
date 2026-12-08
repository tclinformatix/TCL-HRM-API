"""
Staging's demo data for everything about people but pay: profiles, leave, notices, documents,
recruitment, appraisals, people leaving, and what they know and own.

Mixed into seed_demo_company, which checks first that this is staging. Every row is looked up
before it is made, so a re-run adds only what is missing.
"""
import datetime as dt
from decimal import Decimal

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APIClient

from authentication.models import HRMUser
from core_hr.models import (DocumentCategory, DocumentGeneration, DocumentRecieved, DocumentRequest, DocumentTemplate,
                            DocumentType, EmployeeDocumentType, Notice, NoticeRecipient, NoticeTemplate)
from employee.models import (CompanyResignationPolicySettings, CompanyTermination, CompanyTerminationPolicySettings,
                             EmployeeBankInformation, EmployeeEducationalInformation,
                             EmployeeEmergencyContactInformation, EmployeeInvestments, EmployeeMedicalHistory,
                             EmployeeNationalityInformation, EmployeeResignation, EmployeeSkill,
                             EmployeeSkillCatalogue, EmployeeWorkExperience)
from salary_appraisal.models import CompanySalaryAppraisalSettings, SalaryAppraisal, SalaryIncrementRequest
from service_leave_management.models import (CompanyLeavePolicy, CompanyLeaveSignatoryLayer, EncashmentRequest,
                                             LeaveRequest, LeaveRequestApproval)
from service_payroll.models import EmployeeSalaryStructure
from service_recruitment_management.models import (JobDefaultQuestionAnswer, JobPosting,
                                                   JobSpecificQuestionnaireSections, Question)

LEAVE_API = '/api/service_leave_management/'
# A one-page PDF, for the places that insist on a file.
PDF = (b'%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n'
       b'3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n')


class PeopleData:

    def user(self, eid):
        return HRMUser.objects.get(username=eid)

    def call(self, eid, method, path, data=None):
        """Use the app's own API as `eid`, so that approvals, balances and notifications follow."""
        user = self.user(eid)
        user.is_superuser = True  # for this request only; never saved
        client = APIClient(SERVER_NAME=(settings.ALLOWED_HOSTS or ['testserver'])[0].lstrip('*.') or 'testserver')
        client.force_authenticate(user)
        response = getattr(client, method)(path, data or {}, format='json', secure=True)
        if response.status_code >= 400:
            raise CommandError(f'{method.upper()} {path} as {eid}: {response.status_code} '
                               f'{getattr(response, "data", response.content)}')
        return response

    # ------------------------------------------------------------------ profiles
    def profiles(self):
        degrees = {'Manager': ('Master', 'University of Dhaka'), 'Officer': ('Bachelor', 'North South University'),
                   'Staff': ('SSC', 'Gazipur High School')}
        for i, (eid, emp) in enumerate(sorted(self.employees.items())):
            grade = self.grade_of[eid]
            degree, school = degrees[grade]
            EmployeeEducationalInformation.objects.get_or_create(employee_id=emp, defaults={
                'employee_highest_achieved_degree': degree, 'employee_highest_achieving_institution_name': school})
            EmployeeNationalityInformation.objects.get_or_create(employee_id=emp, defaults={
                'employee_nationality': 'Bangladeshi', 'employee_national_id': f'{1990000000 + i}'})
            EmployeeEmergencyContactInformation.objects.get_or_create(employee_id=emp, defaults={
                'employee_emergency_contact_name': f'Family of {emp.employee_first_name}',
                'employee_emergency_contact_relationship': 'Brother',
                'employee_emergency_contact_no': f'+880 1800-00{i:04d}'})
            EmployeeMedicalHistory.objects.get_or_create(employee_id=emp, defaults={'diabetes_history': i % 9 == 0})
            if grade != 'Staff':
                EmployeeWorkExperience.objects.get_or_create(employee_id=emp, defaults={
                    'employee_previous_organization_name': 'Padma Fabrics Limited',
                    'employee_previous_organization_designation': 'Officer',
                    'employee_previous_organization_joining_date': dt.date(2014, 1, 1),
                    'employee_previous_organization_leaving_date': dt.date(2017, 12, 31)})
            if i % 5:  # the rest are paid in cash
                EmployeeBankInformation.objects.get_or_create(employee_id=emp, defaults={
                    'bank_name': 'Demo Bank PLC', 'branch_name': 'Banani', 'account_type': 'Salary',
                    'account_holder_name': f'{emp.employee_first_name} {emp.employee_last_name}',
                    'account_number': f'0012000{i:06d}'})

        for name, code, category, people in (
                ('Payroll processing', 'PAY', 'HR', ['MTX1001', 'MTX1002', 'MTX1003']),
                ('Circular knitting', 'KNIT', 'Production', ['MTX2004', 'MTX2005', 'MTX2006']),
                ('Fabric inspection', 'INSP', 'Quality', ['MTX2003', 'MTX2002'])):
            skill, _ = EmployeeSkillCatalogue.objects.get_or_create(company=self.company, code=f'MTX-{code}', defaults={
                'name': name, 'category': category})
            for score, eid in zip((5, 4, 3), people):
                EmployeeSkill.objects.get_or_create(employee=self.employees[eid], skill=skill, defaults={
                    'proficiency': {5: 'expert', 4: 'advanced', 3: 'intermediate'}[score], 'proficiency_score': score,
                    'certified': score == 5})

        for eid, kind, amount, status in (('MTX1001', 'Fixed Deposit', 150000, 'Approved'),
                                          ('MTX1003', 'Mutual Funds', 80000, 'Draft'),
                                          ('MTX2001', 'Savings Account', 60000, 'Rejected')):
            EmployeeInvestments.objects.get_or_create(
                employee=self.employees[eid], fiscal_year=str(self.fiscal[0].year), investment_type=kind, defaults={
                    'investment_amount': Decimal(amount), 'investment_date': self.fiscal[0],
                    'declaration_status': status})

    # ------------------------------------------------------------------ leave
    def leave(self):
        """Leave at every step of its approval, taken through the real approval chain."""
        for policy in CompanyLeavePolicy.objects.filter(company=self.company):
            for location in self.locations.values():
                layer = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=policy, signatory_location=location, signatory_layer=1).first()
                if layer is None:
                    layer = CompanyLeaveSignatoryLayer.objects.create(
                        company_leave_policy=policy, signatory_location=location, signatory_layer=1)
                    layer.signatories.set([self.employees['MTX1001']])

        casual = CompanyLeavePolicy.objects.get(company=self.company, leave_type='Casual Leave')
        sick = CompanyLeavePolicy.objects.get(company=self.company, leave_type='Sick Leave')
        # (who, policy, weeks from now, days, how far it gets)
        for eid, policy, week, days, outcome in (
                ('MTX2004', casual, 2, 1, 'waiting'), ('MTX2005', casual, 3, 2, 'line manager approved'),
                ('MTX2006', casual, 4, 1, 'approved'), ('MTX2003', sick, 2, 2, 'approved'),
                ('MTX2002', casual, 5, 1, 'rejected'), ('MTX1002', casual, 3, 1, 'cancelled'),
                ('MTX3001', sick, 4, 3, 'waiting')):
            reason = f'Family matter (demo: {outcome})'
            if LeaveRequest.objects.filter(employee=self.employees[eid], leave_policy=policy, leave_reason=reason).exists():
                continue
            # Sunday: a working day for everyone, and never one of a Friday-Saturday weekend.
            start = self.today + dt.timedelta(weeks=week)
            start += dt.timedelta(days=(6 - start.weekday()) % 7)
            request_id = self.call(eid, 'post', f'{LEAVE_API}employee-leave-request/create/', {
                'leave_policy': policy.pk, 'leave_start_date': start.isoformat(),
                'leave_end_date': (start + dt.timedelta(days=days - 1)).isoformat(),
                'leave_reason': reason}).data['id']
            self.decide(request_id, outcome)

    def decide(self, request_id, outcome):
        if outcome == 'cancelled':
            leave = LeaveRequest.objects.get(pk=request_id)
            leave.status = 'Cancelled'
            leave.save()
            return
        steps = {'waiting': 0, 'line manager approved': 1}.get(outcome, 10)
        verb = 'reject' if outcome == 'rejected' else 'approve'
        for _ in range(steps):
            if LeaveRequest.objects.get(pk=request_id).status != 'Pending':
                return
            waiting = LeaveRequestApproval.objects.filter(
                leave_request_id=request_id, status='Pending').select_related('signatory_layer')
            if not waiting:
                return
            # The line manager first, then the department's head, then the layers in order.
            approval = min(waiting, key=lambda a: (
                a.line_manager_id is None, a.department_lead_id is None,
                a.signatory_layer.signatory_layer if a.signatory_layer else 0, a.pk))
            who = approval.line_manager or approval.department_lead or approval.signatory_employee
            self.call(who.employee_id, 'post', f'{LEAVE_API}leave-management/{approval.pk}/{verb}/',
                      {'comments': 'Demo decision.'})

    def encashment(self):
        CompanyLeavePolicy.objects.filter(company=self.company, leave_type='Annual Leave').update(
            include_earned_leave=True, encashment_requests_per_year=2, encashment_policy=Decimal('100'))
        for eid, status in (('MTX1003', 'Draft'), ('MTX2001', 'Rejected')):
            EncashmentRequest.objects.get_or_create(employee=self.employees[eid], status=status, defaults={
                'number_of_days_requested': 3, 'employee_comments': 'Cannot take these days this year.'})

    # ------------------------------------------------------------------ notices and documents
    def core_hr(self):
        hr = self.user('MTX1001')
        NoticeTemplate.objects.get_or_create(company=self.company, template_name='General announcement', defaults={
            'template_purpose': 'administrative', 'template_html_body': '<p>Dear colleagues,</p><p>...</p>'})
        for title, body, publish, kind in (
                ('Victory Day holiday', '<p>All offices are closed on 16 December.</p>', True, 'COMPANY'),
                ('Fire drill at Gazipur', '<p>A fire drill takes place this Sunday at 11:00.</p>', True, 'LOCATION'),
                ('Revised canteen menu', '<p>Draft, waiting for the new prices.</p>', False, 'DEPARTMENT')):
            if Notice.objects.filter(company=self.company, title=title).exists():
                continue
            notice = Notice.objects.create(company=self.company, department=self.departments['HR & Admin'],
                                           title=title, content=body, created_by=hr)
            to = NoticeRecipient.objects.create(notice=notice, recipient_type=kind, created_by=hr)
            if kind == 'COMPANY':
                to.recipient_company.set([self.company])
            elif kind == 'LOCATION':
                to.recipient_company_location.set([self.locations['Gazipur Factory']])
            else:
                to.recipient_department.set([self.departments['Production']])
            if publish:
                notice.publish(hr)

        for category, kinds in (('Personal Documents', ('NID', 'Passport')), ('Tax Documents', ('eTIN', 'Tax Return'))):
            row, _ = DocumentCategory.objects.get_or_create(document_category_name=category)
            for kind in kinds:
                DocumentType.objects.get_or_create(document_category=row, document_type_name=kind)
        for eid, kind, received in (('MTX2004', 'NID', None), ('MTX2005', 'eTIN', 'pending'),
                                    ('MTX2003', 'Passport', 'approved'), ('MTX1003', 'Tax Return', 'rejected')):
            doc_type = DocumentType.objects.get(document_type_name=kind)
            request, created = DocumentRequest.objects.get_or_create(
                requester=hr, document_type=doc_type, assigned_to=self.employees[eid], defaults={
                    'document_category': doc_type.document_category, 'purpose': 'Personnel file', 'priority': 'medium',
                    'submission_deadline': timezone.now() + dt.timedelta(days=14)})
            if created and received:
                DocumentRecieved.objects.create(
                    document_request=request, uploaded_by=self.user(eid), status=received,
                    **({'approved_by': hr, 'approved_at': timezone.now()} if received == 'approved' else {}))

        for kind, category, name, body in (
                ('Employment Certificate', 'employment', 'Standard employment certificate',
                 '<p>This is to certify that {{employee_name}} works at {{company_name}}.</p>'),
                ('Salary Certificate', 'compensation', 'Standard salary certificate',
                 '<p>{{employee_name}} draws a monthly salary of {{salary}}.</p>')):
            doc_type, _ = EmployeeDocumentType.objects.get_or_create(name=kind, defaults={'category': category})
            template = DocumentTemplate.objects.filter(document_type=doc_type, name=name).first() or \
                DocumentTemplate.objects.create(company=self.company, document_type=doc_type, name=name,
                                                template_content=body)
            if not DocumentGeneration.objects.filter(template=template).exists():
                DocumentGeneration.objects.create(employee=self.employees['MTX2004'], template=template,
                                                  employee_type='existing', status='draft', generated_by=hr)

    # ------------------------------------------------------------------ recruitment
    def recruitment(self):
        hr = self.user('MTX1001')
        jobs = {}
        for title, dept, status, start, end in (
                ('Merchandiser', 'Supply Chain', 'published', -10, 30), ('QA Inspector', 'Quality Assurance', 'closed', -60, -20),
                ('Payroll Officer', 'HR & Admin', 'draft', 5, 35)):
            jobs[title] = JobPosting.objects.filter(company=self.company, title=title).first() or JobPosting.objects.create(
                company=self.company, department=self.departments[dept], title=title, status=status,
                is_published=status == 'published', description=f'<p>We are looking for a {title}.</p>',
                office_location='Dhaka', created_by=hr, application_start_date=self.today + dt.timedelta(days=start),
                application_end_date=self.today + dt.timedelta(days=end))
        people = (('Tania', 'Haque', 'FEMALE', 'IN_PROGRESS'), ('Rasel', 'Ahmed', 'MALE', 'SHORTLISTED'),
                  ('Mitu', 'Das', 'FEMALE', 'INTERVIEWED'), ('Imran', 'Kabir', 'MALE', 'REJECTED'),
                  ('Sadia', 'Noor', 'FEMALE', 'FINAL_SELECTED'), ('Hasan', 'Ali', 'MALE', 'HIRED'))
        for i, (first, last, gender, status) in enumerate(people):
            job = jobs['Merchandiser'] if i < 4 else jobs['QA Inspector']
            email = f'{first.lower()}.{last.lower()}@mail.example'
            if JobDefaultQuestionAnswer.objects.filter(job_posting=job, email=email).exists():
                continue
            JobDefaultQuestionAnswer.objects.create(
                job_posting=job, first_name=first, last_name=last, email=email, phone=f'+880 1900-0000{i}',
                highest_achieved_education='BACHELORS_DEGREE', years_of_experience=i + 1, gender=gender,
                expected_salary=Decimal(40000 + i * 5000), date_of_birth=dt.date(1992 + i, 3, 14),
                resume_or_cv=ContentFile(PDF, name=f'{first}.pdf'), submitted_at=timezone.now(),
                application_status=status)
        section, created = JobSpecificQuestionnaireSections.objects.get_or_create(
            job_posting=jobs['Merchandiser'], defaults={'created_by': hr})
        if created:
            Question.objects.create(questionnaire=section, question_type=Question._meta.get_field('question_type').choices[0][0],
                                    question_text='Which buyers have you worked with?')

    # ------------------------------------------------------------------ appraisal
    def appraisal(self):

        policy, _ = CompanySalaryAppraisalSettings.objects.get_or_create(company=self.company, defaults={
            'policy': Decimal('5'), 'date': 1, 'month': 7})
        start = self.this_month[1] + dt.timedelta(days=1)
        for eid, action, percent, status in (('MTX2003', 'promotion', 12, 'draft'), ('MTX2005', 'salary_change', 8, 'draft'),
                                             ('MTX3001', 'salary_change', 10, 'rejected')):
            emp = self.employees[eid]
            if SalaryAppraisal.objects.filter(employee=emp).exists():
                continue
            salary = EmployeeSalaryStructure.objects.get(employee=emp, is_active=True).salary_amount
            SalaryAppraisal.objects.create(
                company=self.company, employee=emp, action_type=action, appraisal_type='increment',
                current_designation=emp.employee_designation, current_salary=salary,
                current_working_location=emp.employee_working_location, current_department=emp.employee_department,
                change_by=Decimal(percent), final_salary=salary * (100 + percent) / 100,
                final_designation=self.designations['Line Supervisor'] if action == 'promotion' else emp.employee_designation,
                effective_from=start, approval_status=status)
        for eid, status in (('MTX2004', 'draft'), ('MTX2002', 'rejected')):
            if not SalaryIncrementRequest.objects.filter(employee=self.employees[eid]).exists():
                SalaryIncrementRequest.objects.create(
                    salary_increment_settings=policy, company=self.company, employee=self.employees[eid], status=status,
                    current_salary=self.structures[self.grade_of[eid]].base_salary, increment_percentage=Decimal('10'),
                    effective_from=start, remarks='Two years without an increment.')

    # ------------------------------------------------------------------ leaving
    def leaving(self):
        notice, _ = CompanyResignationPolicySettings.objects.get_or_create(
            company=self.company, notice_period_name='Standard', defaults={'notice_period_days': 60})
        for eid, why, status in (('MTX2101', 'better_opportunity', 'draft'), ('MTX2102', 'family_reasons', 'rejected'),
                                 ('MTX2103', 'relocation', 'cancelled')):
            EmployeeResignation.objects.get_or_create(employee=self.employees[eid], defaults={
                'resignation_reason': why, 'status': status, 'notice_period_type': notice,
                'reason_details': 'Demo resignation.'})
        notice, _ = CompanyTerminationPolicySettings.objects.get_or_create(
            company=self.company, notice_period_name='Standard', defaults={'notice_period_days': 120})
        for eid, kind, why, status in (('MTX2104', 'termination_by_company', 'attendance_issues', 'draft'),
                                       ('MTX2105', 'mutual_agreement', 'mutual_agreement', 'cancelled')):
            CompanyTermination.objects.get_or_create(employee=self.employees[eid], defaults={
                'termination_type': kind, 'termination_reason': why, 'initiated_by': 'hr_department',
                'initiated_by_user': self.user('MTX1001'), 'status': status, 'notice_period_type': notice,
                'reason_details': 'Demo termination.'})
