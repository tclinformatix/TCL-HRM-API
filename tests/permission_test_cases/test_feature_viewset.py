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
