# from rest_framework import serializers
# from authentication.models import HRMUser
# from .models import (
#     Feature, Action, Permission, UserPermission, 
#     Role, RolePermission, UserRole
# )

# class FeatureSerializer(serializers.ModelSerializer):
#     class Meta:
#         model = Feature
#         fields = ['id', 'name', 'description', 'created_at', 'updated_at']
#         read_only_fields = ['id', 'created_at', 'updated_at']

#     def validate_name(self, value):

#         if self.instance and self.instance.name == value:
#             return value
        
#         if Feature.objects.filter(name=value).exists():
#             raise serializers.ValidationError("Feature with this name already exists.")
#         return value

# class ActionSerializer(serializers.ModelSerializer):

#     class Meta:
#         model = Action
#         fields = ['id', 'name', 'created_at', 'updated_at']
#         read_only_fields = ['id', 'created_at', 'updated_at']

#     def validate_name(self, value):

#         allowed_actions = [choice[0] for choice in Action.CHOICE_LIST]
#         if value not in allowed_actions:
#             raise serializers.ValidationError(f"Action must be one of: {', '.join(allowed_actions)}")
        
#         if self.instance and self.instance.name == value:
#             return value
        
#         if Action.objects.filter(name=value).exists():
#             raise serializers.ValidationError("Action with this name already exists.")
#         return value

# class PermissionSerializer(serializers.ModelSerializer):

#     feature_name = serializers.CharField(source='feature.name', read_only=True)
#     feature_description = serializers.CharField(source='feature.description', read_only=True)
#     action_names = serializers.SerializerMethodField()
#     action_details = serializers.SerializerMethodField()
    
#     class Meta:
#         model = Permission
#         fields = [
#             'id', 'feature', 'feature_name', 'feature_description', 
#             'action', 'action_names', 'action_details', 
#             'created_at', 'updated_at'
#         ]
#         read_only_fields = ['id', 'created_at', 'updated_at']

#     def get_action_names(self, obj):

#         return [action.name for action in obj.action.all()]

#     def get_action_details(self, obj):

#         return [
#             {
#                 'id': action.id,
#                 'name': action.name,
#                 'display_name': action.get_name_display()
#             }
#             for action in obj.action.all()
#         ]

#     def validate_feature(self, value):

#         if self.instance and self.instance.feature == value:
#             return value
        
#         if Permission.objects.filter(feature=value).exists():
#             raise serializers.ValidationError("Permission already exists for this feature.")
#         return value

#     def validate_action(self, value):

#         if not value:
#             raise serializers.ValidationError("At least one action must be provided.")
#         return value

# class RoleSerializer(serializers.ModelSerializer):

#     class Meta:
#         model = Role
#         fields = ['id', 'name', 'description', 'created_at', 'updated_at']
#         read_only_fields = ['id', 'created_at', 'updated_at']

#     def validate_name(self, value):
#         """
#         Validate that role name is unique
#         """
#         if self.instance and self.instance.name == value:
#             return value
        
#         if Role.objects.filter(name=value).exists():
#             raise serializers.ValidationError("Role with this name already exists.")
#         return value

# class RolePermissionSerializer(serializers.ModelSerializer):

#     role_name = serializers.CharField(source='role.name', read_only=True)
#     role_description = serializers.CharField(source='role.description', read_only=True)
#     permissions_summary = serializers.SerializerMethodField()
#     permissions_details = serializers.SerializerMethodField()
    
#     class Meta:
#         model = RolePermission
#         fields = [
#             'id', 'role', 'role_name', 'role_description', 
#             'permission', 'permissions_summary', 'permissions_details',
#             'created_at', 'updated_at'
#         ]
#         read_only_fields = ['id', 'created_at', 'updated_at']

#     def get_permissions_summary(self, obj):

#         summary = {}
#         for permission in obj.permission.all():
#             feature_name = permission.feature.name
#             actions = [action.name for action in permission.action.all()]
#             summary[feature_name] = actions
#         return summary

#     def get_permissions_details(self, obj):

#         details = []
#         for permission in obj.permission.all():
#             actions = [
#                 {
#                     'id': action.id,
#                     'name': action.name,
#                     'display_name': action.get_name_display()
#                 }
#                 for action in permission.action.all()
#             ]
#             details.append({
#                 'permission_id': permission.id,
#                 'feature': {
#                     'id': permission.feature.id,
#                     'name': permission.feature.name,
#                     'description': permission.feature.description
#                 },
#                 'actions': actions
#             })
#         return details

#     def validate_role(self, value):

#         if self.instance and self.instance.role == value:
#             return value
        
#         if RolePermission.objects.filter(role=value).exists():
#             raise serializers.ValidationError("Role permission already exists for this role.")
#         return value

# class UserRoleSerializer(serializers.ModelSerializer):

#     username = serializers.CharField(source='user.username', read_only=True)
#     user_email = serializers.EmailField(source='user.email', read_only=True)
#     roles_summary = serializers.SerializerMethodField()
#     roles_details = serializers.SerializerMethodField()
    
#     class Meta:
#         model = UserRole
#         fields = [
#             'id', 'user', 'username', 'user_email', 
#             'role', 'roles_summary', 'roles_details',
#             'created_at', 'updated_at'
#         ]
#         read_only_fields = ['id', 'created_at', 'updated_at']

#     def get_roles_summary(self, obj):
#         return [role.name for role in obj.role.all()]

#     def get_roles_details(self, obj):
#         return [
#             {
#                 'id': role.id,
#                 'name': role.name,
#                 'description': role.description
#             }
#             for role in obj.role.all()
#         ]

#     def validate_user(self, value):
#         if self.instance and self.instance.user == value:
#             return value
        
#         if UserRole.objects.filter(user=value).exists():
#             raise serializers.ValidationError("User role already exists for this user.")
#         return value

#     def validate_role(self, value):
#         if not value:
#             raise serializers.ValidationError("At least one role must be provided.")
#         return value

# class UserPermissionSerializer(serializers.ModelSerializer):
#     username = serializers.CharField(source='user.username', read_only=True)
#     user_email = serializers.EmailField(source='user.email', read_only=True)
#     permissions_summary = serializers.SerializerMethodField()
#     permissions_details = serializers.SerializerMethodField()
    
#     class Meta:
#         model = UserPermission
#         fields = [
#             'id', 'user', 'username', 'user_email', 
#             'permission', 'permissions_summary', 'permissions_details'
#         ]
#         read_only_fields = ['id']

#     def get_permissions_summary(self, obj):
#         summary = {}
#         for permission in obj.permission.all():
#             feature_name = permission.feature.name
#             actions = [action.name for action in permission.action.all()]
#             summary[feature_name] = actions
#         return summary

#     def get_permissions_details(self, obj):
#         details = []
#         for permission in obj.permission.all():
#             actions = [
#                 {
#                     'id': action.id,
#                     'name': action.name,
#                     'display_name': action.get_name_display()
#                 }
#                 for action in permission.action.all()
#             ]
#             details.append({
#                 'permission_id': permission.id,
#                 'feature': {
#                     'id': permission.feature.id,
#                     'name': permission.feature.name,
#                     'description': permission.feature.description
#                 },
#                 'actions': actions
#             })
#         return details

#     def validate_user(self, value):
#         if self.instance and self.instance.user == value:
#             return value
        
#         if UserPermission.objects.filter(user=value).exists():
#             raise serializers.ValidationError("User permission already exists for this user.")
#         return value

#     def validate_permission(self, value):
#         if not value:
#             raise serializers.ValidationError("At least one permission must be provided.")
#         return value