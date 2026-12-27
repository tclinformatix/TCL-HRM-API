from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from manage_permissions.models import Action


class ActionAPITest(TestCase):
    """Test cases for Action API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.client = APIClient()
        self.base_url = '/api/service_permission/action/'
        
        # Create test actions
        self.active_action = Action.objects.create(
            name='view',
            is_active=True
        )
        self.inactive_action = Action.objects.create(
            name='create',
            is_active=False
        )
    
    def test_fetch_all_actions(self):
        """Test GET /api/service_permission/action/fetch-all/"""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should only return active actions
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'view')
        self.assertTrue(response.data[0]['is_active'])
    
    def test_fetch_all_actions_empty(self):
        """Test fetch_all when no active actions exist"""
        Action.objects.all().delete()
        
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)
    
    def test_action_ordering(self):
        """Test that actions are ordered by name"""
        Action.objects.all().delete()
        Action.objects.create(name='update', is_active=True)
        Action.objects.create(name='approve', is_active=True)
        Action.objects.create(name='view', is_active=True)
        
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        names = [action['name'] for action in response.data]
        self.assertEqual(names, ['approve', 'update', 'view'])  # Alphabetical order
