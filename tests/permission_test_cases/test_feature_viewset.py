from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from manage_permissions.models import Feature


class FeatureAPITest(TestCase):
    """Test cases for Feature API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.client = APIClient()
        self.base_url = '/api/service_permission/feature/'
        
        # Create test features
        self.parent_feature = Feature.objects.create(
            name='User Management',
            description='Manages user accounts'
        )
        self.child_feature = Feature.objects.create(
            name='User Creation',
            description='Create new users',
            parent_feature=self.parent_feature
        )
    
    def test_fetch_all_features(self):
        """Test GET /api/service_permission/feature/fetch-all/"""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)
        self.assertEqual(response.data[0]['name'], 'User Creation')  # Ordered by name
        self.assertEqual(response.data[1]['name'], 'User Management')
    
    def test_fetch_single_feature(self):
        """Test GET /api/service_permission/feature/{id}/fetch-feature/"""
        url = f'{self.base_url}{self.parent_feature.pk}/fetch-feature/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'User Management')
        self.assertEqual(response.data['children_count'], 1)
    
    def test_fetch_feature_not_found(self):
        """Test GET /api/service_permission/feature/{invalid_id}/fetch-feature/"""
        url = f'{self.base_url}99999/fetch-feature/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Feature not found')
    
    def test_create_feature_success(self):
        """Test POST /api/service_permission/feature/create/"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'Content Management',
            'description': 'Manage content',
            'is_active': True
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Content Management')
        self.assertTrue(Feature.objects.filter(name='Content Management').exists())
    
    def test_create_feature_with_parent(self):
        """Test POST /api/service_permission/feature/create/ with parent"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'User Deletion',
            'description': 'Delete users',
            'parent_feature': self.parent_feature.pk,
            'is_active': True
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['parent_feature'], self.parent_feature.pk)
    
    def test_create_feature_duplicate_name(self):
        """Test POST /api/service_permission/feature/create/ with duplicate name"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'User Management',  # Already exists
            'description': 'Duplicate'
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Check if it's serializer validation error or IntegrityError
        if 'error' in response.data:
            self.assertEqual(response.data['error'], 'Feature name must be unique')
        else:
            self.assertIn('name', response.data)  # Serializer validation error
    
    def test_create_feature_missing_name(self):
        """Test POST /api/service_permission/feature/create/ without name"""
        url = f'{self.base_url}create/'
        data = {
            'description': 'Missing name'
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data)
    
    def test_update_feature_success(self):
        """Test PUT /api/service_permission/feature/{id}/update/"""
        url = f'{self.base_url}{self.parent_feature.pk}/update/'
        data = {
            'name': 'Updated User Management',
            'description': 'Updated description',
            'is_active': False
        }
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated User Management')
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        feature = Feature.objects.get(pk=self.parent_feature.pk)
        self.assertEqual(feature.name, 'Updated User Management')
    
    def test_update_feature_not_found(self):
        """Test PUT /api/service_permission/feature/{invalid_id}/update/"""
        url = f'{self.base_url}99999/update/'
        data = {'name': 'Updated Name'}
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Feature not found')
    
    def test_update_feature_circular_reference(self):
        """Test PUT /api/service_permission/feature/{id}/update/ circular reference"""
        url = f'{self.base_url}{self.parent_feature.pk}/update/'
        data = {
            'name': 'User Management',
            'parent_feature': self.child_feature.pk  # Would create circular reference
        }
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('circular reference', str(response.data))
    
    def test_delete_feature_success(self):
        """Test DELETE /api/service_permission/feature/{id}/delete/"""
        feature = Feature.objects.create(name='To Delete')
        url = f'{self.base_url}{feature.pk}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(response.data['message'], 'Feature deleted successfully')
        self.assertFalse(Feature.objects.filter(pk=feature.pk).exists())
    
    def test_delete_feature_not_found(self):
        """Test DELETE /api/service_permission/feature/{invalid_id}/delete/"""
        url = f'{self.base_url}99999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Feature not found')
    
    def test_delete_feature_cascade(self):
        """Test DELETE /api/service_permission/feature/{id}/delete/ with children"""
        initial_count = Feature.objects.count()
        url = f'{self.base_url}{self.parent_feature.pk}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        # Both parent and child should be deleted (cascade)
        self.assertEqual(Feature.objects.count(), initial_count - 2)
    
    def test_feature_serializer_fields(self):
        """Test that all expected fields are returned"""
        url = f'{self.base_url}{self.parent_feature.pk}/fetch-feature/'
        response = self.client.get(url)
        
        expected_fields = [
            'id', 'name', 'description', 'parent_feature',
            'is_active', 'children_count', 'created_at', 'updated_at'
        ]
        
        for field in expected_fields:
            self.assertIn(field, response.data)
        
        # parent_feature_name only appears when parent_feature is not None
        # Test with child feature that has a parent
        url = f'{self.base_url}{self.child_feature.pk}/fetch-feature/'
        response = self.client.get(url)
        self.assertIn('parent_feature_name', response.data)
    
    def test_children_count_calculation(self):
        """Test children_count field calculation"""
        # Create additional child
        Feature.objects.create(
            name='User Editing',
            parent_feature=self.parent_feature
        )
        
        url = f'{self.base_url}{self.parent_feature.pk}/fetch-feature/'
        response = self.client.get(url)
        
        self.assertEqual(response.data['children_count'], 2)
    
