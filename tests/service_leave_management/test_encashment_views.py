from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient
from rest_framework import status
from datetime import date, timedelta
from django.core.exceptions import ValidationError
from service_leave_management.utils.utils_encashment_funcs import EncashmentUtils
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_leave_management.models import (
    CompanyLeavePolicy,
    EncashmentRequest,
    EncashmentSignatoryLayer,
    EncashmentSignatoryApprovalLayer,
    EmployeeLeaveBalance
)

User = get_user_model()

class BaseEncashmentTestCase(APITestCase):
    
    def setUp(self):
        # Create company
        self.company = Company.objects.create(
            name="Test Company",
            company_short_code="TC001"
        )
        
        # Create users
        self.user1 = User.objects.create_user(username='emp001', password='test123')
        self.user2 = User.objects.create_user(username='emp002', password='test123')
        self.user3 = User.objects.create_user(username='emp003', password='test123')
        self.user4 = User.objects.create_user(username='emp004', password='test123')
        
        # Create employees
        self.employee1 = EmployeeBasicInformation.objects.create(
            employee_id='emp001',
            employee_company=self.company,
            employee_first_name='John',
            employee_last_name='Doe'
        )
        
        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id='emp002',
            employee_company=self.company,
            employee_first_name='Jane',
            employee_last_name='Smith'
        )
        
        self.employee3 = EmployeeBasicInformation.objects.create(
            employee_id='emp003',
            employee_company=self.company,
            employee_first_name='Bob',
            employee_last_name='Manager'
        )
        
        self.employee4 = EmployeeBasicInformation.objects.create(
            employee_id='emp004',
            employee_company=self.company,
            employee_first_name='Alice',
            employee_last_name='Director'
        )
        
        # Create earned leave policy
        self.earned_leave_policy = CompanyLeavePolicy.objects.create(
            company=self.company,
            leave_name="Earned Leave",
            include_earned_leave=True,
            encashment_policy=10,
            yearly_leave_days=20
        )
        
        # Create leave balances
        self.employee1_balance = EmployeeLeaveBalance.objects.create(
            employee=self.employee1,
            leave_policy=self.earned_leave_policy,
            year=timezone.now().year,
            leave_balance=15
        )
        
        self.employee2_balance = EmployeeLeaveBalance.objects.create(
            employee=self.employee2,
            leave_policy=self.earned_leave_policy,
            year=timezone.now().year,
            leave_balance=20
        )
        
        # Create signatory layers
        self.layer1 = EncashmentSignatoryLayer.objects.create(
            company=self.company,
            signatory_layer=1
        )
        self.layer1.signatory.add(self.employee3)
        
        self.layer2 = EncashmentSignatoryLayer.objects.create(
            company=self.company,
            signatory_layer=2
        )
        self.layer2.signatory.add(self.employee4)
        
        self.client = APIClient()


class EncashmentRequestCreationTests(BaseEncashmentTestCase):
    
    def test_create_encashment_request_success(self):
        """Test successful encashment request creation"""
        self.client.force_authenticate(user=self.user1)
        
        data = {
            'employee': self.employee1.pk,
            'number_of_days_requested': 5
        }
        
        response = self.client.post('/api/encashment/', data)
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(EncashmentRequest.objects.count(), 1)
        
        request = EncashmentRequest.objects.first()
        self.assertEqual(request.status, 'Pending')
        self.assertEqual(request.number_of_days_requested, 5)
        
        # Check that first approval layer was created
        self.assertEqual(request.approval_layers.count(), 1)
        self.assertEqual(request.approval_layers.first().signatory, self.layer1)
    
    def test_create_encashment_request_exceeds_balance(self):
        """Test creating encashment request with insufficient balance"""
        self.client.force_authenticate(user=self.user1)
        
        data = {
            'employee': self.employee1.pk,
            'number_of_days_requested': 20  # More than balance of 15
        }
        
        response = self.client.post('/api/encashment/', data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('sufficient earned leave balance', str(response.data))
    
    def test_create_encashment_request_exceeds_policy(self):
        """Test creating encashment request exceeding policy limit"""
        self.client.force_authenticate(user=self.user1)
        
        data = {
            'employee': self.employee1.pk,
            'number_of_days_requested': 15  # More than policy limit of 10
        }
        
        response = self.client.post('/api/encashment/', data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('according to policy', str(response.data))
    
    def test_create_duplicate_pending_request_same_employee(self):
        """Test that only one pending request is allowed per employee"""
        self.client.force_authenticate(user=self.user1)
        
        data = {
            'employee': self.employee1.pk,
            'number_of_days_requested': 5
        }
        
        # Create first request
        response1 = self.client.post('/api/encashment/', data)
        self.assertEqual(response1.status_code, status.HTTP_201_CREATED)
        
        # Try to create second request
        response2 = self.client.post('/api/encashment/', data)
        self.assertEqual(response2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', str(response2.data))
    
    def test_different_employees_can_create_pending_requests(self):
        """Test that different employees can have pending requests simultaneously"""
        # Employee 1 creates request
        self.client.force_authenticate(user=self.user1)
        data1 = {
            'employee': self.employee1.pk,
            'number_of_days_requested': 5
        }
        response1 = self.client.post('/api/encashment/', data1)
        self.assertEqual(response1.status_code, status.HTTP_201_CREATED)
        
        # Employee 2 creates request
        self.client.force_authenticate(user=self.user2)
        data2 = {
            'employee': self.employee2.pk,
            'number_of_days_requested': 7
        }
        response2 = self.client.post('/api/encashment/', data2)
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        
        # Both should exist
        self.assertEqual(EncashmentRequest.objects.count(), 2)


class EncashmentApprovalFlowTests(BaseEncashmentTestCase):
    
    def setUp(self):
        super().setUp()
        self.client.force_authenticate(user=self.user1)
        
        # Create encashment request
        encashment_utils = EncashmentUtils(self.client.request if hasattr(self.client, 'request') else type('Request', (), {'user': self.user1, 'data': {}})())
        
        self.encashment_request = EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=5
        )
        # Manually create first layer
        EncashmentSignatoryApprovalLayer.objects.create(
            encashment_request=self.encashment_request,
            signatory=self.layer1,
            status='Pending'
        )
    
    def test_layer1_approval_creates_layer2(self):
        """Test that approving layer 1 creates layer 2"""
        self.client.force_authenticate(user=self.user3)
        
        approval_layer = self.encashment_request.approval_layers.first()
        
        response = self.client.post(
            f'/api/encashment/approvals/{approval_layer.pk}/approve/',
            {'comments': 'Approved by manager'}
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Refresh
        self.encashment_request.refresh_from_db()
        
        # Check layer 1 is approved
        layer1_approval = self.encashment_request.approval_layers.get(signatory=self.layer1)
        self.assertEqual(layer1_approval.status, 'Approved')
        self.assertEqual(layer1_approval.action_by, self.employee3)
        
        # Check layer 2 was created
        self.assertEqual(self.encashment_request.approval_layers.count(), 2)
        layer2_approval = self.encashment_request.approval_layers.get(signatory=self.layer2)
        self.assertEqual(layer2_approval.status, 'Pending')
    
    def test_layer2_approval_completes_request(self):
        """Test that approving layer 2 completes the request and reduces balance"""
        # Approve layer 1
        self.client.force_authenticate(user=self.user3)
        layer1_approval = self.encashment_request.approval_layers.first()
        self.client.post(
            f'/api/encashment/approvals/{layer1_approval.pk}/approve/',
            {'comments': 'Approved'}
        )
        
        # Approve layer 2
        self.client.force_authenticate(user=self.user4)
        self.encashment_request.refresh_from_db()
        layer2_approval = self.encashment_request.approval_layers.get(signatory=self.layer2)
        
        response = self.client.post(
            f'/api/encashment/approvals/{layer2_approval.pk}/approve/',
            {'comments': 'Final approval'}
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Refresh
        self.encashment_request.refresh_from_db()
        self.employee1_balance.refresh_from_db()
        
        # Check request is approved
        self.assertEqual(self.encashment_request.status, 'Approved')
        
        # Check balance is reduced (15 - 5 = 10)
        self.assertEqual(self.employee1_balance.leave_balance, 10)
    
    def test_layer1_rejection_stops_flow(self):
        """Test that rejection at layer 1 stops the approval flow"""
        self.client.force_authenticate(user=self.user3)
        
        layer1_approval = self.encashment_request.approval_layers.first()
        
        response = self.client.post(
            f'/api/encashment/approvals/{layer1_approval.pk}/reject/',
            {'comments': 'Not enough justification'}
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Refresh
        self.encashment_request.refresh_from_db()
        
        # Check request is rejected
        self.assertEqual(self.encashment_request.status, 'Rejected')
        
        # Check no layer 2 was created
        self.assertEqual(self.encashment_request.approval_layers.count(), 1)
        
        # Check balance unchanged
        self.employee1_balance.refresh_from_db()
        self.assertEqual(self.employee1_balance.leave_balance, 15)
    
    def test_unauthorized_user_cannot_approve(self):
        """Test that unauthorized user cannot approve"""
        # User 2 is not in any signatory layer
        self.client.force_authenticate(user=self.user2)
        
        layer1_approval = self.encashment_request.approval_layers.first()
        
        response = self.client.post(
            f'/api/encashment/approvals/{layer1_approval.pk}/approve/',
            {'comments': 'Trying to approve'}
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('permission', str(response.data))
    
    def test_cannot_approve_if_previous_layer_not_approved(self):
        """Test that layer 2 cannot approve before layer 1"""
        # Manually create layer 2 approval
        layer2_approval = EncashmentSignatoryApprovalLayer.objects.create(
            encashment_request=self.encashment_request,
            signatory=self.layer2,
            status='Pending'
        )
        
        self.client.force_authenticate(user=self.user4)
        
        response = self.client.post(
            f'/api/encashment/approvals/{layer2_approval.pk}/approve/',
            {'comments': 'Trying to skip layer 1'}
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Previous layer', str(response.data))


class EncashmentOverrideTests(BaseEncashmentTestCase):
    
    def setUp(self):
        super().setUp()
        
        self.encashment_request = EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=5
        )
        EncashmentSignatoryApprovalLayer.objects.create(
            encashment_request=self.encashment_request,
            signatory=self.layer1,
            status='Pending'
        )
    
    def test_highest_layer_can_override_approve(self):
        """Test that highest layer can directly approve"""
        self.client.force_authenticate(user=self.user4)  # employee4 is in layer 2 (highest)
        
        response = self.client.post(
            f'/api/encashment/approvals/{self.encashment_request.pk}/override/',
            {
                'status': 'Approved',
                'comments': 'Override approval'
            }
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Refresh
        self.encashment_request.refresh_from_db()
        self.employee1_balance.refresh_from_db()
        
        # Check request is approved
        self.assertEqual(self.encashment_request.status, 'Approved')
        
        # Check balance is reduced
        self.assertEqual(self.employee1_balance.leave_balance, 10)
    
    def test_highest_layer_can_override_reject_approved_request(self):
        """Test that highest layer can reject an already approved request"""
        # First approve through normal flow
        self.client.force_authenticate(user=self.user3)
        layer1_approval = self.encashment_request.approval_layers.first()
        self.client.post(f'/api/encashment/approvals/{layer1_approval.pk}/approve/', {'comments': 'OK'})
        
        self.client.force_authenticate(user=self.user4)
        self.encashment_request.refresh_from_db()
        layer2_approval = self.encashment_request.approval_layers.get(signatory=self.layer2)
        self.client.post(f'/api/encashment/approvals/{layer2_approval.pk}/approve/', {'comments': 'OK'})
        
        # Now override with rejection
        self.encashment_request.refresh_from_db()
        
        response = self.client.post(
            f'/api/encashment/approvals/{self.encashment_request.pk}/override/',
            {
                'status': 'Rejected',
                'comments': 'Override rejection after review'
            }
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Refresh
        self.encashment_request.refresh_from_db()
        self.employee1_balance.refresh_from_db()
        
        # Check request is rejected
        self.assertEqual(self.encashment_request.status, 'Rejected')
        
        # Check balance is restored (was reduced to 10, should be back to 15)
        self.assertEqual(self.employee1_balance.leave_balance, 15)
    
    def test_non_highest_layer_cannot_override(self):
        """Test that non-highest layer cannot override"""
        self.client.force_authenticate(user=self.user3)  # employee3 is in layer 1, not highest
        
        response = self.client.post(
            f'/api/encashment/approvals/{self.encashment_request.pk}/override/',
            {
                'status': 'Approved',
                'comments': 'Trying to override'
            }
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('permission', str(response.data))


class EncashmentCancellationTests(BaseEncashmentTestCase):
    
    def setUp(self):
        super().setUp()
        
        self.encashment_request = EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=5
        )
        EncashmentSignatoryApprovalLayer.objects.create(
            encashment_request=self.encashment_request,
            signatory=self.layer1,
            status='Pending'
        )
    
    def test_cancel_pending_request(self):
        """Test cancelling a pending request"""
        self.client.force_authenticate(user=self.user1)
        response = self.client.post(
            f'/api/encashment/{self.encashment_request.pk}/cancel/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        self.encashment_request.refresh_from_db()
        self.assertEqual(self.encashment_request.status, 'Cancelled')
    
    def test_cannot_cancel_approved_request(self):
        """Test that approved request cannot be cancelled"""
        self.encashment_request.status = 'Approved'
        self.encashment_request.save()
        
        self.client.force_authenticate(user=self.user1)
        response = self.client.post(
            f'/api/encashment/{self.encashment_request.pk}/cancel/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot cancel', str(response.data))
    
    def test_cannot_cancel_already_cancelled(self):
        """Test that already cancelled request cannot be cancelled again"""
        self.encashment_request.status = 'Cancelled'
        self.encashment_request.save()
        
        self.client.force_authenticate(user=self.user1)
        response = self.client.post(
            f'/api/encashment/{self.encashment_request.pk}/cancel/'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Already in cancelled status', str(response.data))


class EncashmentUpdateTests(BaseEncashmentTestCase):
    
    def setUp(self):
        super().setUp()
        
        self.encashment_request = EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=5
        )
    
    def test_update_pending_request(self):
        """Test updating a pending request"""
        self.client.force_authenticate(user=self.user1)
        response = self.client.patch(
            f'/api/encashment/{self.encashment_request.pk}/',
            {'number_of_days_requested': 7}
        )
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        self.encashment_request.refresh_from_db()
        self.assertEqual(self.encashment_request.number_of_days_requested, 7)
    
    def test_cannot_update_approved_request(self):
        """Test that approved request cannot be updated"""
        self.encashment_request.status = 'Approved'
        self.encashment_request.save()
        
        self.client.force_authenticate(user=self.user1)
        response = self.client.patch(
            f'/api/encashment/{self.encashment_request.pk}/',
            {'number_of_days_requested': 7}
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot update', str(response.data))


class EncashmentQueryTests(BaseEncashmentTestCase):
    
    def test_fetch_my_encashment_requests(self):
        """Test fetching employee's own encashment requests"""
        self.client.force_authenticate(user=self.user1)
        
        # Create multiple requests
        EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=5,
            status='Pending'
        )
        EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=3,
            status='Approved'
        )
        
        response = self.client.get('/api/encashment/my-requests/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)
    
    def test_fetch_my_earned_leave_balance(self):
        """Test fetching earned leave balance"""
        self.client.force_authenticate(user=self.user1)
        
        response = self.client.get('/api/encashment/my-balance/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, 15)
    
    def test_fetch_signatory_requests(self):
        """Test fetching requests for signatory approval"""
        # Create request
        encashment = EncashmentRequest.objects.create(
            employee=self.employee1,
            number_of_days_requested=5
        )
        EncashmentSignatoryApprovalLayer.objects.create(
            encashment_request=encashment,
            signatory=self.layer1,
            status='Pending'
        )
        
        # Check as signatory
        self.client.force_authenticate(user=self.user3)
        response = self.client.get('/api/encashment/approvals/fetch_signatory_requests/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreater(len(response.data), 0)
    
    def test_check_can_override(self):
        """Test checking if user can override"""
        # Highest layer user
        self.client.force_authenticate(user=self.user4)
        response = self.client.get('/api/encashment/approvals/fetch_can_override/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['can_override'], 'true')
        
        # Non-highest layer user
        self.client.force_authenticate(user=self.user3)
        response = self.client.get('/api/encashment/approvals/fetch_can_override/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['can_override'], 'false')


class EncashmentSignatoryLayerTests(BaseEncashmentTestCase):
    
    def test_signatory_layer_sequential_validation(self):
        """Test that signatory layers must be sequential"""
        with self.assertRaises(ValidationError):
            layer5 = EncashmentSignatoryLayer(
                company=self.company,
                signatory_layer=5  # Skipping 3 and 4
            )
            layer5.save()
    
    def test_employee_cannot_be_in_multiple_layers(self):
        """Test that an employee cannot be in multiple layers"""
        # employee3 is already in layer1
        layer3 = EncashmentSignatoryLayer.objects.create(
            company=self.company,
            signatory_layer=3
        )
        
        with self.assertRaises(ValidationError):
            layer3.add_signatories(self.employee3)
    
    def test_duplicate_layer_number_validation(self):
        """Test that duplicate layer numbers are not allowed"""
        with self.assertRaises(ValidationError):
            duplicate_layer = EncashmentSignatoryLayer(
                company=self.company,
                signatory_layer=1  # Already exists
            )
            duplicate_layer.save()
    
    def test_is_employee_in_highest_layer(self):
        """Test checking if employee is in highest layer"""
        self.assertTrue(
            EncashmentSignatoryLayer.is_employee_in_highest_layer(self.employee4, self.company)
        )
        self.assertFalse(
            EncashmentSignatoryLayer.is_employee_in_highest_layer(self.employee3, self.company)
        )