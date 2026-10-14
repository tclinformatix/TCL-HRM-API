"""
========================================================================================
Test Suite: Employee Offboarding & Separation Management
Framework:  Django REST Framework (DRF) APITestCase
Standard:   ISTQB / ISO 29119 Senior SQA Automated Test Specification
Traceability: docs/sqa/test-cases/06_OFFBOARDING_MANAGEMENT/TC_EMPLOYEE_OFFBOARDING.md
========================================================================================
"""

from datetime import date, timedelta
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import (
    Company,
    CompanyLocation,
    CompanyDepartment,
    Designation,
)
from employee.models import (
    EmployeeBasicInformation,
    CompanyResignationPolicySettings,
    CompanyTerminationPolicySettings,
    EmployeeResignation,
    CompanyTermination,
)

User = get_user_model()


class EmployeeOffboardingAPITestCase(APITestCase):
    """
    Test suite verifying Employee Resignation and Termination management APIs,
    date math engines, notice period overrides, and RBAC authorization boundaries.
    """

    def setUp(self):
        # Create isolated test administrative user (zero production/real data)
        self.admin_user = User.objects.create_superuser(
            username='sqa_offboarding_admin',
            email='sqa_admin@nexora.local',
            password='TestPassword#123'
        )
        self.client.force_authenticate(user=self.admin_user)

        # 1. Base Company Hierarchy Fixtures
        self.company = Company.objects.create(
            name='Nexora Test Enterprise',
            short_name='NTE',
            company_type='LLC',
            email='info@nexora.local',
            status='ACTIVE'
        )

        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='HQ Campus',
            location_type='HQ',
            location_id_prefix=101,
            address_line1='Floor 12, Innovation Tower',
            city='Dhaka',
            country='BD'
        )

        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Engineering & SQA'
        )

        self.designation = Designation.objects.create(
            company=self.company,
            title='Senior SQA Engineer',
            is_management=False,
            designation_weight=10
        )

        # 2. Resignation & Termination Policy Fixtures
        self.resignation_policy = CompanyResignationPolicySettings.objects.create(
            company=self.company,
            notice_period_name='Standard 30-Day Notice',
            notice_period_days=30,
            description='Default resignation policy'
        )

        self.termination_policy = CompanyTerminationPolicySettings.objects.create(
            company=self.company,
            notice_period_name='Immediate Severance',
            notice_period_days=0,
            description='Default company termination policy'
        )

        # 3. Active Employee Master Record
        self.active_employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP-OFFB-001',
            employee_first_name='Rahim',
            employee_last_name='Uddin',
            employee_status='Active',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=365)
        )

        # 4. Inactive/Resigned Employee for Negative Boundary Testing
        self.resigned_employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP-OFFB-002',
            employee_first_name='Karim',
            employee_last_name='Chowdhury',
            employee_status='Resigned',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=500)
        )

    # -------------------------------------------------------------------------
    # TC_OFFB_API_001: Resignation Policy Creation
    # -------------------------------------------------------------------------
    def test_tc_offb_api_001_create_resignation_policy(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_001
        # Feature:     Resignation Policy Settings
        # Test Type:   API Test (DRF)
        # Priority:    P1 - High
        # Severity:    High
        # Description: Verify POST /api/employee/company-resignation-policy-settings/
        #              persists policy name, company scoping, and standard notice days.
        # ==============================================================================
        """
        payload = {
            "company": self.company.id,
            "notice_period_name": "Executive 60 Days",
            "notice_period_days": 60,
            "description": "Executive notice period policy"
        }
        url = "/api/employee/employee/company-resignation-policy-settings/create/"
        response = self.client.post(url, data=payload, format="json")

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            f"Failed creating resignation policy: {response.data}"
        )
        self.assertEqual(response.data["notice_period_name"], "Executive 60 Days")
        self.assertEqual(response.data["notice_period_days"], 60)

    # -------------------------------------------------------------------------
    # TC_OFFB_API_002: Self-Service Resignation & Last Working Day Auto Calculation
    # -------------------------------------------------------------------------
    def test_tc_offb_api_002_submit_resignation_and_date_calculation(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_002
        # Feature:     Employee Resignation Request - Calculation Engine
        # Test Type:   API / Business Logic Test (DRF)
        # Priority:    P1 - High
        # Severity:    Critical
        # Description: Verify submitting a resignation automatically computes
        #              last_working_day = notice_period_start_date + notice_period_days.
        # ==============================================================================
        """
        start_date = date.today() + timedelta(days=1)
        expected_last_day = start_date + timedelta(days=30)

        # Instantiate resignation record under policy
        resignation = EmployeeResignation.objects.create(
            employee=self.active_employee,
            resignation_reason='better_opportunity',
            reason_details='Accepted leadership position at tech firm',
            notice_period_type=self.resignation_policy,
            notice_period_start_date=start_date,
            status='initiated'
        )

        # Assert default status and date math
        self.assertEqual(resignation.status, 'initiated')
        self.assertEqual(resignation.standard_notice_period_days, 30)
        self.assertEqual(resignation.last_working_day, expected_last_day)

    # -------------------------------------------------------------------------
    # TC_OFFB_API_003: Actual Notice Days Override
    # -------------------------------------------------------------------------
    def test_tc_offb_api_003_actual_notice_days_override(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_003
        # Feature:     Resignation Notice Period Negotiation
        # Test Type:   Unit / Business Logic Test
        # Priority:    P1 - High
        # Severity:    High
        # Description: Verify that agreed actual_notice_period_days (e.g. 10 days)
        #              overrides policy standard (30 days) for last working day calculation.
        # ==============================================================================
        """
        start_date = date.today()
        actual_days = 10
        expected_last_day = start_date + timedelta(days=actual_days)

        resignation = EmployeeResignation.objects.create(
            employee=self.active_employee,
            resignation_reason='personal_reasons',
            notice_period_type=self.resignation_policy,
            notice_period_start_date=start_date,
            actual_notice_period_days=actual_days
        )

        self.assertEqual(resignation.last_working_day, expected_last_day)
        self.assertEqual(resignation.actual_notice_period_days, 10)

    # -------------------------------------------------------------------------
    # TC_OFFB_API_004: HR Admin Create Resignation on Employee Behalf
    # -------------------------------------------------------------------------
    def test_tc_offb_api_004_hr_create_resignation_on_behalf(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_004
        # Feature:     Employee Resignation Management (HR ViewSet)
        # Test Type:   API Test (DRF)
        # Priority:    P1 - High
        # Severity:    High
        # Description: Verify POST /api/employee/employee/employee-resignation-management/create/
        #              sets created_by_hr=True and records audit trail.
        # ==============================================================================
        """
        start_date = date.today().strftime('%Y-%m-%d')
        payload = {
            "employee": self.active_employee.employee_id,
            "resignation_reason": "relocation",
            "reason_details": "Relocating abroad with family",
            "notice_period_type": self.resignation_policy.id,
            "notice_period_start_date": start_date,
            "employee_comments": "Filed by HR on mutual discussion"
        }
        url = "/api/employee/employee/employee-resignation-management/create/"
        response = self.client.post(url, data=payload, format="json")

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            f"Failed HR resignation creation: {response.data}"
        )
        created_record = EmployeeResignation.objects.get(employee=self.active_employee)
        self.assertTrue(created_record.created_by_hr)
        self.assertEqual(created_record.resignation_reason, "relocation")

    # -------------------------------------------------------------------------
    # TC_OFFB_API_005: Resignation Cancellation Workflow
    # -------------------------------------------------------------------------
    def test_tc_offb_api_005_cancel_resignation_request(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_005
        # Feature:     Resignation State Machine - Cancellation
        # Test Type:   API Test (DRF)
        # Priority:    P2 - Medium
        # Severity:    Medium
        # Description: Verify PATCH /api/employee/employee/employee-resignation-management/{id}/cancel/
        #              transitions status to 'cancelled'.
        # ==============================================================================
        """
        resignation = EmployeeResignation.objects.create(
            employee=self.active_employee,
            resignation_reason='other',
            notice_period_type=self.resignation_policy,
            status='pending',
            created_by_hr=True
        )

        url = f"/api/employee/employee/employee-resignation-management/{resignation.pk}/cancel/"
        response = self.client.patch(url, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        resignation.refresh_from_db()
        self.assertEqual(resignation.status, 'cancelled')

    # -------------------------------------------------------------------------
    # TC_OFFB_API_006: Company-Initiated Termination Creation
    # -------------------------------------------------------------------------
    def test_tc_offb_api_006_company_initiated_termination_creation(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_006
        # Feature:     Employee Termination Management
        # Test Type:   API Test (DRF)
        # Priority:    P1 - High
        # Severity:    Critical
        # Description: Verify CompanyTermination record creation with termination type,
        #              effective date, and payment in lieu amount.
        # ==============================================================================
        """
        effective_date = date.today() + timedelta(days=14)
        termination = CompanyTermination.objects.create(
            employee=self.active_employee,
            termination_type='mutual_agreement',
            termination_reason='restructuring',
            reason_details='Company departmental restructuring',
            initiated_by='hr_department',
            notice_period_type=self.termination_policy,
            initiation_date=date.today(),
            effective_date=effective_date,
            payment_in_lieu_amount=75000.00,
            status='initiated'
        )

        self.assertIsNotNone(termination.pk)
        self.assertEqual(termination.termination_type, 'mutual_agreement')
        self.assertEqual(float(termination.payment_in_lieu_amount), 75000.00)
        self.assertEqual(termination.status, 'initiated')

    # -------------------------------------------------------------------------
    # TC_OFFB_API_007: Non-Active Employee Separation Rejection (Negative Boundary)
    # -------------------------------------------------------------------------
    def test_tc_offb_api_007_reject_resignation_for_inactive_employee(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_007
        # Feature:     Offboarding Integrity Guards
        # Test Type:   Negative / Validation Test (DRF)
        # Priority:    P2 - Medium
        # Severity:    High
        # Description: Verify that attempting to create a resignation for an employee
        #              whose status is NOT 'Active' raises validation error.
        # ==============================================================================
        """
        payload = {
            "employee": self.resigned_employee.employee_id,
            "resignation_reason": "career_change",
            "notice_period_type": self.resignation_policy.id,
            "notice_period_start_date": date.today().strftime('%Y-%m-%d')
        }
        url = "/api/employee/employee/employee-resignation-management/create/"
        response = self.client.post(url, data=payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)
        self.assertIn("Resignation can only be created for an active employee", str(response.data["error"]))

    # -------------------------------------------------------------------------
    # TC_OFFB_API_008: RBAC Permission Enforcement (Security Boundary)
    # -------------------------------------------------------------------------
    def test_tc_offb_api_008_unauthorized_user_permission_denied(self):
        """
        # ==============================================================================
        # TC-ID:       TC_OFFB_API_008
        # Feature:     RBAC Security & Permission Matrix
        # Test Type:   Security / RBAC Test (DRF)
        # Priority:    P1 - High
        # Severity:    Critical
        # Description: Verify that an unprivileged user without employee-resignation-management
        #              permission is blocked with HTTP 403 Forbidden.
        # ==============================================================================
        """
        unauthorized_user = User.objects.create_user(
            username='unauthorized_sqa_staff',
            email='unauth@nexora.local',
            password='RandomPassword#2026'
        )
        self.client.force_authenticate(user=unauthorized_user)

        url = f"/api/employee/employee/employee-resignation-management/fetch/?company_id={self.company.id}"
        response = self.client.get(url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
            f"Expected 403 Forbidden for unauthorized user, got {response.status_code}"
        )
