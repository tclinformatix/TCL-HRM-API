from .models import *

class CreateAndCheckPermissionsMiddleware:
    def __init__(self,get_response):
        self.get_response=get_response
    
    
    def get_features_and_actions(self):
        
        features_and_actions={
            
        }
    
    
    def __call__(self, request):
        
        get_features=Feature.objects.all()
        get_actions=Action.objects.all()
        get_permissions=Permission.objects.all()
        get_roles=Role.objects.all()
        get_role_permission=RolePermission.objects.all()
        get_user_role=UserRole.objects.all()
        get_user_permission=UserPermission.objects.all()
        
        
        print(f"All Features: {get_features}")
        print(f"All Actions: {get_actions}")
        print(f"All Permissions: {get_permissions}")
        print(f"All Roles: {get_roles}")
        print(f"All Role Permissions: {get_role_permission}")
        print(f"All User Roles: {get_user_role}")
        print(f"All User Permissions: {get_user_permission}")
        
                
        response=self.get_response(request)
        return response