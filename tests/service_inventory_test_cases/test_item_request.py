from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from django.contrib.auth.models import User
from service_inventory.models import ItemRequest, Item, Category, Company, EmployeeBasicInformation, ItemAssignment
from datetime import date


class ItemRequestViewSetTestCase(TestCase):
    
    def setUp(self):
        """Set up test data"""
        self.client = APIClient()
        
        # Create test company
        self.company = Company.objects.create(name="Test Company")
        
        # Create test category
        self.category = Category.objects.create(
            name="Electronics",
            company=self.company
        )
        
        # Create test item
        self.item = Item.objects.create(
            name="Laptop",
            category=self.category,
            total_quantity=100,
            quantity_available=100
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="EMP001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
            employee_status="Active"
        )
        
        # Create test request
        self.item_request = ItemRequest.objects.create(
            employee=self.employee,
            item=self.item,
            requested_date=date.today(),
            quantity="10",
            status="pending"
        )

    def test_create_request(self):
        """Test creating a new item request"""
        url = '/api/service_inventory/item-request/create-request/'
        data = {
            'employee': self.employee.employee_id,
            'item': self.item.id,
            'requested_date': date.today(),
            'quantity': '5',
            'priority': 'medium'
        }
        
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ItemRequest.objects.count(), 2)

    def test_fetch_all_requests(self):
        """Test fetching all requests"""
        url = '/api/service_inventory/item-request/get-all-requests/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_single_request(self):
        """Test fetching a single request"""
        url = f'/api/service_inventory/item-request/{self.item_request.id}/get-request/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.item_request.id)

    def test_approve_and_assign(self):
        """Test approving request and creating assignment"""
        url = f'/api/service_inventory/item-request/{self.item_request.id}/approve-and-assign/'
        data = {'approved_quantity': 8}
        
        response = self.client.patch(url, data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check request status updated
        self.item_request.refresh_from_db()
        self.assertEqual(self.item_request.status, 'approved')
        self.assertEqual(self.item_request.quantity, '8')
        
        # Check item quantity deducted
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity_available, 92)
        
        # Check assignment created
        self.assertTrue(ItemAssignment.objects.filter(item_request=self.item_request).exists())

    def test_approve_insufficient_quantity(self):
        """Test approval with insufficient quantity"""
        url = f'/api/service_inventory/item-request/{self.item_request.id}/approve-and-assign/'
        data = {'approved_quantity': 150}  # More than available
        
        response = self.client.patch(url, data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Insufficient quantity', response.data['error'])

    def test_reverse_approval(self):
        """Test reversing an approved request"""
        # First approve the request
        self.item_request.status = 'approved'
        self.item_request.quantity = '10'
        self.item_request.save()
        
        self.item.quantity_available = 90
        self.item.save()
        
        # Create assignment
        ItemAssignment.objects.create(
            employee=self.employee,
            item=self.item,
            item_request=self.item_request,
            quantity_assigned=10,
            status='assigned'
        )
        
        # Now reverse it
        url = f'/api/service_inventory/item-request/{self.item_request.id}/reverse-approval/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check request status reverted
        self.item_request.refresh_from_db()
        self.assertEqual(self.item_request.status, 'pending')
        
        # Check quantity added back
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity_available, 100)
        
        # Check assignment deleted
        self.assertFalse(ItemAssignment.objects.filter(item_request=self.item_request).exists())

    def test_reject_request(self):
        """Test rejecting a request"""
        url = f'/api/service_inventory/item-request/{self.item_request.id}/reject-request/'
        data = {'rejection_reason': 'Not justified'}
        
        response = self.client.patch(url, data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check status updated
        self.item_request.refresh_from_db()
        self.assertEqual(self.item_request.status, 'rejected')

    def test_update_request(self):
        """Test updating a pending request"""
        url = f'/api/service_inventory/item-request/{self.item_request.id}/update-request/'
        data = {'quantity': '15', 'priority': 'high'}
        
        response = self.client.patch(url, data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check fields updated
        self.item_request.refresh_from_db()
        self.assertEqual(self.item_request.quantity, '15')
        self.assertEqual(self.item_request.priority, 'high')

    def test_cannot_approve_non_pending(self):
        """Test cannot approve non-pending request"""
        self.item_request.status = 'approved'
        self.item_request.save()
        
        url = f'/api/service_inventory/item-request/{self.item_request.id}/approve-and-assign/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Only pending requests', response.data['error'])

    def test_cannot_reverse_non_approved(self):
        """Test cannot reverse non-approved request"""
        url = f'/api/service_inventory/item-request/{self.item_request.id}/reverse-approval/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Only approved requests', response.data['error'])

    def test_cannot_reject_non_pending(self):
        """Test cannot reject non-pending request"""
        self.item_request.status = 'approved'
        self.item_request.save()
        
        url = f'/api/service_inventory/item-request/{self.item_request.id}/reject-request/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Only pending requests', response.data['error'])

    def test_filter_by_employee(self):
        """Test filtering requests by employee"""
        url = '/api/service_inventory/item-request/get-all-requests/'
        response = self.client.get(url, {'employee_id': self.employee.employee_id})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_filter_by_status(self):
        """Test filtering requests by status"""
        url = '/api/service_inventory/item-request/get-all-requests/'
        response = self.client.get(url, {'status': 'pending'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)