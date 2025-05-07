from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from employee.models import EmployeeBasicInformation, EmployeeContactInformation

User=get_user_model()

class SignupSerializer(serializers.Serializer):
    employee_id_or_email = serializers.CharField(max_length=100)
    password = serializers.CharField(min_length=8, write_only=True)
    password_confirm = serializers.CharField(min_length=8, write_only=True)
    
    def validate(self, data):
        # Check if passwords match
        if data['password'] != data['password_confirm']:
            raise serializers.ValidationError({
                'password_confirm': _("Passwords do not match.")
            })
        
        identifier = data['employee_id_or_email']
        
        # Check if it's an email address (basic check)
        is_email = '@' in identifier
        
        # Try to find the employee
        if is_email:
            # Look for employee with this email (office or personal)
            try:
                # Try office email first
                contact_info = EmployeeContactInformation.objects.get(employee_office_email=identifier)
                employee = contact_info.employee_id
            except EmployeeContactInformation.DoesNotExist:
                try:
                    # Then try personal email
                    contact_info = EmployeeContactInformation.objects.get(employee_personal_email=identifier)
                    employee = contact_info.employee_id
                except EmployeeContactInformation.DoesNotExist:
                    raise serializers.ValidationError({
                        'employee_id_or_email': _("No employee found with this email address.")
                    })
        else:
            # Look for employee with this ID
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=identifier)
            except EmployeeBasicInformation.DoesNotExist:
                raise serializers.ValidationError({
                    'employee_id_or_email': _("No employee found with this Employee ID.")
                })
        
        # Check if user already exists
        if User.objects.filter(username=identifier).exists():
            raise serializers.ValidationError({
                'employee_id_or_email': _("User account already exists.")
            })
        
        if User.objects.filter(employee_profile=employee).exists():
            raise serializers.ValidationError({
                'employee_id_or_email': _("An account is already associated with this employee.")
            })
        
        # Store employee object for later use
        data['employee'] = employee
        return data

class VerifyEmailSerializer(serializers.Serializer):
    verification_code = serializers.CharField(max_length=6)
    user_id = serializers.UUIDField()

class LoginSerializer(serializers.Serializer):
    identifier = serializers.CharField(max_length=100)  # Can be username, employee_id, or email
    password = serializers.CharField(write_only=True)
    
    def validate(self, data):
        return data

class UserSerializer(serializers.ModelSerializer):
    is_employee = serializers.BooleanField(read_only=True)
    
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'is_staff', 'is_active', 
                  'is_verified', 'date_joined', 'last_login', 'is_employee']
        read_only_fields = ['id', 'date_joined', 'last_login', 'is_verified']

class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(min_length=8, write_only=True)
    new_password = serializers.CharField(min_length=8, write_only=True)
    new_password_confirm = serializers.CharField(min_length=8, write_only=True)
    
    def validate(self, data):
        # Check if new passwords match
        if data['new_password'] != data['new_password_confirm']:
            raise serializers.ValidationError(_("New passwords do not match."))
        
        return data
    
    def validate_current_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError(_("Current password is incorrect."))
        
        return value

