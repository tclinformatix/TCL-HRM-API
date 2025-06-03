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
    
    def test_fetch_single_action(self):
        """Test GET /api/service_permission/action/{id}/fetch-action/"""
        url = f'{self.base_url}{self.active_action.pk}/fetch-action/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'view')
        self.assertTrue(response.data['is_active'])
    
    def test_fetch_action_not_found(self):
        """Test GET /api/service_permission/action/{invalid_id}/fetch-action/"""
        url = f'{self.base_url}99999/fetch-action/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Action not found')
    
    def test_create_action_success(self):
        """Test POST /api/service_permission/action/create/"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'update',
            'is_active': True
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'update')
        self.assertTrue(Action.objects.filter(name='update').exists())
    
    def test_create_action_duplicate_name(self):
        """Test POST /api/service_permission/action/create/ with duplicate name"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'view',  # Already exists
            'is_active': True
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Check if it's serializer validation error or IntegrityError
        if 'error' in response.data:
            self.assertEqual(response.data['error'], 'Action name must be unique')
        else:
            self.assertIn('name', response.data)
    
    def test_create_action_invalid_choice(self):
        """Test POST /api/service_permission/action/create/ with invalid choice"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'invalid_action',
            'is_active': True
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data)
    
    def test_create_action_missing_name(self):
        """Test POST /api/service_permission/action/create/ without name"""
        url = f'{self.base_url}create/'
        data = {
            'is_active': True
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data)
    
    def test_create_action_default_active(self):
        """Test POST /api/service_permission/action/create/ with default is_active"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'delete'
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['is_active'])  # Should default to True
    
    def test_update_action_success(self):
        """Test PUT /api/service_permission/action/{id}/update/"""
        url = f'{self.base_url}{self.active_action.pk}/update/'
        data = {
            'name': 'export',
            'is_active': False
        }
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'export')
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        action = Action.objects.get(pk=self.active_action.pk)
        self.assertEqual(action.name, 'export')
        self.assertFalse(action.is_active)
    
    def test_update_action_not_found(self):
        """Test PUT /api/service_permission/action/{invalid_id}/update/"""
        url = f'{self.base_url}99999/update/'
        data = {'name': 'import'}
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Action not found')
    
    def test_update_action_invalid_choice(self):
        """Test PUT /api/service_permission/action/{id}/update/ with invalid choice"""
        url = f'{self.base_url}{self.active_action.pk}/update/'
        data = {
            'name': 'invalid_choice',
            'is_active': True
        }
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data)
    
    def test_delete_action_success(self):
        """Test DELETE /api/service_permission/action/{id}/delete/"""
        action = Action.objects.create(name='approve')
        url = f'{self.base_url}{action.pk}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(response.data['message'], 'Action deleted successfully')
        self.assertFalse(Action.objects.filter(pk=action.pk).exists())
    
    def test_delete_action_not_found(self):
        """Test DELETE /api/service_permission/action/{invalid_id}/delete/"""
        url = f'{self.base_url}99999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Action not found')
    
    def test_action_choices_validation(self):
        """Test all valid action choices can be created"""
        valid_choices = ['update', 'delete', 'export', 'import', 'approve', 'reject']
        
        for choice in valid_choices:
            url = f'{self.base_url}create/'
            data = {'name': choice, 'is_active': True}
            response = self.client.post(url, data, format='json')
            
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertEqual(response.data['name'], choice)
    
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
    
    def test_action_serializer_fields(self):
        """Test that all expected fields are returned"""
        url = f'{self.base_url}{self.active_action.pk}/fetch-action/'
        response = self.client.get(url)
        
        expected_fields = ['id', 'name', 'is_active', 'created_at', 'updated_at']
        
        for field in expected_fields:
            self.assertIn(field, response.data)
    
    def test_fetch_inactive_action(self):
        """Test fetching an inactive action by ID (should still work)"""
        url = f'{self.base_url}{self.inactive_action.pk}/fetch-action/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'create')
        self.assertFalse(response.data['is_active'])