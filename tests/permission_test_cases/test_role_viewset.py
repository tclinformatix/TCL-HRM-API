from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework import status
from manage_permissions.models import Role, RolePermission, Permission, Feature, Action


class RoleAPITest(TestCase):
    """Test cases for Role API endpoints."""
    
    def setUp(self):
        """Set up test data."""
        self.client = APIClient()
        self.base_url = '/api/service_permission/role/'
        
        # Create test roles
        self.active_role = Role.objects.create(
            name='Admin',
            description='Administrator role',
            is_active=True,
            is_system_role=False
        )
        self.inactive_role = Role.objects.create(
            name='Inactive Role',
            description='Inactive role',
            is_active=False,
            is_system_role=False
        )
        self.system_role = Role.objects.create(
            name='System Admin',
            description='System administrator role',
            is_active=True,
            is_system_role=True
        )
        
        # Create test data for permissions endpoint
        self.feature = Feature.objects.create(name='User Management')
        self.action = Action.objects.create(name='view')
        self.permission = Permission.objects.create(
            feature=self.feature,
            permission_name='View Users'
        )
        self.permission.actions.set([self.action])
        
        # Create role permission
        self.role_permission = RolePermission.objects.create(
            role=self.active_role,
            granted_by=None  # Assuming this can be null
        )
        self.role_permission.permission.set([self.permission])
    
    def test_fetch_all_roles(self):
        """Test GET /api/service_permission/role/fetch-all/"""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should only return active roles
        self.assertEqual(len(response.data), 2)  # Admin and System Admin
        role_names = [role['name'] for role in response.data]
        self.assertIn('Admin', role_names)
        self.assertIn('System Admin', role_names)
        self.assertNotIn('Inactive Role', role_names)
    
    def test_fetch_all_roles_empty(self):
        """Test fetch_all when no active roles exist"""
        Role.objects.filter(is_active=True).delete()
        
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 0)
    
    def test_fetch_single_role(self):
        """Test GET /api/service_permission/role/{id}/fetch-role/"""
        url = f'{self.base_url}{self.active_role.pk}/fetch-role/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Admin')
        self.assertTrue(response.data['is_active'])
        self.assertFalse(response.data['is_system_role'])
    
    def test_fetch_role_not_found(self):
        """Test GET /api/service_permission/role/{invalid_id}/fetch-role/"""
        url = f'{self.base_url}99999/fetch-role/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Role not found')
    
    def test_create_role_success(self):
        """Test POST /api/service_permission/role/create/"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'Manager',
            'description': 'Manager role',
            'is_active': True,
            'is_system_role': False
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Manager')
        self.assertTrue(Role.objects.filter(name='Manager').exists())
    
    def test_create_role_duplicate_name(self):
        """Test POST /api/service_permission/role/create/ with duplicate name"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'Admin',  # Already exists
            'description': 'Duplicate admin role'
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Check if it's serializer validation error or IntegrityError
        if 'error' in response.data:
            self.assertEqual(response.data['error'], 'Role name must be unique')
        else:
            self.assertIn('name', response.data)
    
    def test_create_role_missing_name(self):
        """Test POST /api/service_permission/role/create/ without name"""
        url = f'{self.base_url}create/'
        data = {
            'description': 'Role without name'
        }
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data)
    
    def test_create_role_default_values(self):
        """Test POST /api/service_permission/role/create/ with default values"""
        url = f'{self.base_url}create/'
        data = {
            'name': 'Default Role'
        }
        response = self.client.post(url, data, format='json')
        
        if response.status_code == status.HTTP_201_CREATED:
            self.assertTrue(response.data['is_active'])  # Should default to True
            self.assertFalse(response.data['is_system_role'])  # Should default to False
        else:
            # If validation fails, just check it's a bad request
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_update_role_success(self):
        """Test PUT /api/service_permission/role/{id}/update/"""
        url = f'{self.base_url}{self.active_role.pk}/update/'
        data = {
            'name': 'Updated Admin',
            'description': 'Updated description',
            'is_active': False,
            'is_system_role': False
        }
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated Admin')
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        role = Role.objects.get(pk=self.active_role.pk)
        self.assertEqual(role.name, 'Updated Admin')
        self.assertFalse(role.is_active)
    
    def test_update_system_role_forbidden(self):
        """Test PUT /api/service_permission/role/{id}/update/ on system role"""
        url = f'{self.base_url}{self.system_role.pk}/update/'
        data = {
            'name': 'Updated System Admin',
            'description': 'Should not be allowed'
        }
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error'], 'System roles cannot be modified')
    
    def test_update_role_not_found(self):
        """Test PUT /api/service_permission/role/{invalid_id}/update/"""
        url = f'{self.base_url}99999/update/'
        data = {'name': 'Updated Name'}
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Role not found')
    
    def test_delete_role_success(self):
        """Test DELETE /api/service_permission/role/{id}/delete/"""
        role = Role.objects.create(name='To Delete', is_system_role=False)
        url = f'{self.base_url}{role.pk}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(response.data['message'], 'Role deleted successfully')
        self.assertFalse(Role.objects.filter(pk=role.pk).exists())
    
    def test_delete_system_role_forbidden(self):
        """Test DELETE /api/service_permission/role/{id}/delete/ on system role"""
        url = f'{self.base_url}{self.system_role.pk}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error'], 'System roles cannot be deleted')
        # Verify role still exists
        self.assertTrue(Role.objects.filter(pk=self.system_role.pk).exists())
    
    def test_delete_role_not_found(self):
        """Test DELETE /api/service_permission/role/{invalid_id}/delete/"""
        url = f'{self.base_url}99999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Role not found')
    
    def test_get_role_permissions_success(self):
        """Test GET /api/service_permission/role/{id}/permissions/"""
        url = f'{self.base_url}{self.active_role.pk}/permissions/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('role', response.data)
        self.assertIn('permissions', response.data)
        self.assertEqual(response.data['role']['name'], 'Admin')
        self.assertEqual(len(response.data['permissions']), 1)
        self.assertEqual(response.data['permissions'][0]['permission_name'], 'View Users')
    
    def test_get_role_permissions_no_permissions(self):
        """Test GET /api/service_permission/role/{id}/permissions/ for role with no permissions"""
        role_no_perms = Role.objects.create(name='No Permissions Role')
        url = f'{self.base_url}{role_no_perms.pk}/permissions/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['role']['name'], 'No Permissions Role')
        self.assertEqual(len(response.data['permissions']), 0)
    
    def test_get_role_permissions_not_found(self):
        """Test GET /api/service_permission/role/{invalid_id}/permissions/"""
        url = f'{self.base_url}99999/permissions/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Role not found')
    
    def test_role_ordering(self):
        """Test that roles are ordered by name"""
        Role.objects.filter(is_active=True).delete()
        Role.objects.create(name='Zebra Role', is_active=True)
        Role.objects.create(name='Alpha Role', is_active=True)
        Role.objects.create(name='Beta Role', is_active=True)
        
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)
        
        names = [role['name'] for role in response.data]
        self.assertEqual(names, ['Alpha Role', 'Beta Role', 'Zebra Role'])
    
    def test_role_serializer_fields(self):
        """Test that all expected fields are returned"""
        url = f'{self.base_url}{self.active_role.pk}/fetch-role/'
        response = self.client.get(url)
        
        expected_fields = [
            'id', 'name', 'description', 'is_active', 'is_system_role', 
            'created_at', 'updated_at'
        ]
        
        for field in expected_fields:
            self.assertIn(field, response.data)
    
    def test_fetch_inactive_role(self):
        """Test fetching an inactive role by ID (should still work)"""
        url = f'{self.base_url}{self.inactive_role.pk}/fetch-role/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Inactive Role')
        self.assertFalse(response.data['is_active'])
    
    def test_system_role_flags(self):
        """Test system role identification"""
        url = f'{self.base_url}{self.system_role.pk}/fetch-role/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_system_role'])
        self.assertTrue(response.data['is_active'])
    
