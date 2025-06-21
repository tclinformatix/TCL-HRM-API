from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from django.contrib.auth import get_user_model
from manage_permissions.models import RolePermission, Role, Permission, Feature, Action

User = get_user_model()


class RolePermissionAPITest(TestCase):
    """Test cases for RolePermission API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.client = APIClient()
        self.base_url = '/api/service_permission/role-permission/'
        
        # Create test user
        self.user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        
        # Create test roles
        self.role1 = Role.objects.create(
            name='Admin',
            description='Administrator role'
        )
        self.role2 = Role.objects.create(
            name='Manager',
            description='Manager role'
        )
        
        # Create test features and actions
        self.feature1 = Feature.objects.create(name='User Management')
        self.feature2 = Feature.objects.create(name='Content Management')
        self.action_view = Action.objects.create(name='view')
        self.action_create = Action.objects.create(name='create')
        
        # Create test permissions
        self.permission1 = Permission.objects.create(
            feature=self.feature1,
            permission_name='View Users',
            is_active=True
        )
        self.permission1.actions.set([self.action_view])
        
        self.permission2 = Permission.objects.create(
            feature=self.feature1,
            permission_name='Create Users',
            is_active=True
        )
        self.permission2.actions.set([self.action_create])
        
        self.permission3 = Permission.objects.create(
            feature=self.feature2,
            permission_name='View Content',
            is_active=True
        )
        self.permission3.actions.set([self.action_view])
        
        # Create test role permission
        self.role_permission = RolePermission.objects.create(
            role=self.role1,
            granted_by=self.user
        )
        self.role_permission.permission.set([self.permission1, self.permission2])
    
    def test_fetch_all_role_permissions(self):
        """Test GET /api/service_permission/role-permission/fetch-all/"""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['role'], self.role1.pk)
    
    def test_fetch_all_role_permissions_empty(self):
        """Test fetch_all when no role permissions exist"""
        RolePermission.objects.all().delete()
        
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)
    
    def test_fetch_all_role_permissions_ordering(self):
        """Test that role permissions are ordered by role__name"""
        # Create another role permission for testing order
        role_permission2 = RolePermission.objects.create(
            role=self.role2,
            granted_by=self.user
        )
        role_permission2.permission.set([self.permission3])
        
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(len(response.data), 2)
        # Should be ordered by role name: Admin, Manager
        self.assertEqual(response.data[0]['role'], self.role1.pk)  # Admin
        self.assertEqual(response.data[1]['role'], self.role2.pk)  # Manager
    
    def test_assign_permissions_to_role_success(self):
        """Test POST /api/service_permission/role-permission/assign/"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': self.role2.pk,
            'permission_ids': [self.permission1.pk, self.permission3.pk]
        }
        
        # Set user in request for granted_by field
        self.client.force_authenticate(user=self.user)
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['message'], 'Permissions assigned successfully')
        self.assertIn('role_permission', response.data)
        
        # Verify role permission created
        role_permission = RolePermission.objects.get(role=self.role2)
        self.assertEqual(role_permission.permission.count(), 2)
    
    def test_assign_permissions_to_existing_role_permission(self):
        """Test assigning permissions to role that already has RolePermission"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': self.role1.pk,  # Already has role permission
            'permission_ids': [self.permission3.pk]
        }
        
        self.client.force_authenticate(user=self.user)
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)  # Updated, not created
        self.assertEqual(response.data['message'], 'Permissions assigned successfully')
        
        # Verify permission was added
        self.role_permission.refresh_from_db()
        self.assertEqual(self.role_permission.permission.count(), 3)
    
    def test_assign_permissions_missing_role_id(self):
        """Test assign without role_id"""
        url = f'{self.base_url}assign/'
        data = {
            'permission_ids': [self.permission1.pk]
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'role_id and permission_ids are required')
    
    def test_assign_permissions_missing_permission_ids(self):
        """Test assign without permission_ids"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': self.role1.pk
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'role_id and permission_ids are required')
    
    def test_assign_permissions_empty_permission_ids(self):
        """Test assign with empty permission_ids"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': self.role1.pk,
            'permission_ids': []
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'role_id and permission_ids are required')
    
    def test_assign_permissions_invalid_role(self):
        """Test assign with non-existent role"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': 99999,
            'permission_ids': [self.permission1.pk]
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Role not found')
    
    def test_assign_permissions_invalid_permission_ids(self):
        """Test assign with non-existent permission IDs"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': self.role2.pk,
            'permission_ids': [99998, 99999]
        }
        
        self.client.force_authenticate(user=self.user)
        response = self.client.post(url, data, format='json')
        
        # Should succeed but permissions won't be found/added
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Verify no permissions were actually added
        role_permission = RolePermission.objects.get(role=self.role2)
        self.assertEqual(role_permission.permission.count(), 0)
    
    def test_remove_permissions_from_role_success(self):
        """Test POST /api/service_permission/role-permission/remove/"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role1.pk,
            'permission_ids': [self.permission1.pk]
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['message'], 'Permissions removed successfully')
        
        # Verify permission was removed
        self.role_permission.refresh_from_db()
        self.assertEqual(self.role_permission.permission.count(), 1)
        self.assertFalse(self.role_permission.permission.filter(pk=self.permission1.pk).exists())
    
    def test_remove_permissions_multiple(self):
        """Test removing multiple permissions"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role1.pk,
            'permission_ids': [self.permission1.pk, self.permission2.pk]
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify all permissions were removed
        self.role_permission.refresh_from_db()
        self.assertEqual(self.role_permission.permission.count(), 0)
    
    def test_remove_permissions_missing_role_id(self):
        """Test remove without role_id"""
        url = f'{self.base_url}remove/'
        data = {
            'permission_ids': [self.permission1.pk]
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'role_id and permission_ids are required')
    
    def test_remove_permissions_missing_permission_ids(self):
        """Test remove without permission_ids"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role1.pk
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'role_id and permission_ids are required')
    
    def test_remove_permissions_empty_permission_ids(self):
        """Test remove with empty permission_ids"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role1.pk,
            'permission_ids': []
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'role_id and permission_ids are required')
    
    def test_remove_permissions_role_permission_not_found(self):
        """Test remove from role that has no RolePermission"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role2.pk,  # Has no RolePermission
            'permission_ids': [self.permission1.pk]
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Role permission not found')
    
    def test_remove_permissions_invalid_permission_ids(self):
        """Test remove with non-existent permission IDs"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role1.pk,
            'permission_ids': [99998, 99999]
        }
        response = self.client.post(url, data, format='json')
        
        # Should succeed but no permissions will be removed
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify original permissions still exist
        self.role_permission.refresh_from_db()
        self.assertEqual(self.role_permission.permission.count(), 2)
    
    def test_remove_permissions_that_dont_exist_on_role(self):
        """Test removing permissions that aren't assigned to the role"""
        url = f'{self.base_url}remove/'
        data = {
            'role_id': self.role1.pk,
            'permission_ids': [self.permission3.pk]  # Not assigned to role1
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify original permissions still exist
        self.role_permission.refresh_from_db()
        self.assertEqual(self.role_permission.permission.count(), 2)
    
    def test_assign_permissions_no_authenticated_user(self):
        """Test assign permissions without authenticated user"""
        url = f'{self.base_url}assign/'
        data = {
            'role_id': self.role2.pk,
            'permission_ids': [self.permission1.pk]
        }
        # Don't authenticate user
        response = self.client.post(url, data, format='json')
        
        # Since permission_classes = [permissions.AllowAny], it should work
        # but might fail due to granted_by field with anonymous user
        if response.status_code == status.HTTP_201_CREATED:
            role_permission = RolePermission.objects.get(role=self.role2)
            # granted_by might be None or anonymous user depending on implementation
            self.assertIsNotNone(role_permission)
        else:
            # Could be 400 if anonymous user causes issues with granted_by field
            self.assertIn(response.status_code, [
                status.HTTP_400_BAD_REQUEST, 
                status.HTTP_401_UNAUTHORIZED, 
                status.HTTP_403_FORBIDDEN
            ])
    
    def test_role_permission_serializer_fields(self):
        """Test that all expected fields are returned"""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        expected_fields = ['id', 'role', 'permission', 'granted_by', 'created_at', 'updated_at']
        
        if len(response.data) > 0:
            for field in expected_fields:
                self.assertIn(field, response.data[0])
    
    def test_assign_and_remove_workflow(self):
        """Test complete assign and remove workflow"""
        # First assign permissions to role2
        assign_url = f'{self.base_url}assign/'
        assign_data = {
            'role_id': self.role2.pk,
            'permission_ids': [self.permission1.pk, self.permission3.pk]
        }
        
        self.client.force_authenticate(user=self.user)
        assign_response = self.client.post(assign_url, assign_data, format='json')
        self.assertEqual(assign_response.status_code, status.HTTP_201_CREATED)
        
        # Verify permissions were assigned
        role_permission = RolePermission.objects.get(role=self.role2)
        self.assertEqual(role_permission.permission.count(), 2)
        
        # Then remove one permission
        remove_url = f'{self.base_url}remove/'
        remove_data = {
            'role_id': self.role2.pk,
            'permission_ids': [self.permission1.pk]
        }
        
        remove_response = self.client.post(remove_url, remove_data, format='json')
        self.assertEqual(remove_response.status_code, status.HTTP_200_OK)
        
        # Verify one permission was removed
        role_permission.refresh_from_db()
        self.assertEqual(role_permission.permission.count(), 1)
        self.assertTrue(role_permission.permission.filter(pk=self.permission3.pk).exists())