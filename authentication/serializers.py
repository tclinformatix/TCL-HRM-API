from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _
from employee.models import EmployeeBasicInformation, EmployeeContactInformation, EmployeePersonalInformation
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from .models import HRMUser, VerificationCode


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
                except EmployeeContactInformation.MultipleObjectsReturned:
                    # Personal email is not unique across employees
                    raise serializers.ValidationError({
                        'employee_id_or_email': _("This email is shared by multiple employees. Please sign up with your Employee ID or office email.")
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
    employee_id = serializers.SerializerMethodField()
    company_id = serializers.SerializerMethodField()
    
    class Meta:
        model = User
        fields = ['id','employee_id','company_id','username', 'email', 'is_staff', 'is_active', 
                  'is_verified', 'date_joined', 'last_login', 'is_employee']
        read_only_fields = ['id', 'employee_id','company_id','date_joined', 'last_login', 'is_verified']

    def get_employee_id(self,obj):
        
        if obj.employee_profile:
            return obj.employee_profile.employee_id
        return None
    
    def get_company_id(self,obj):
        
        if obj.employee_profile and obj.employee_profile.employee_company:
            return obj.employee_profile.employee_company.id
        return None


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

class VerificationSerializer(serializers.Serializer):
    """
    Serializer for email verification
    """
    user_id = serializers.UUIDField()
    code = serializers.CharField(max_length=6)
    
    def validate(self, data):
        """
        Validate the verification data.
        """
        user_id = data.get('user_id')
        code = data.get('code')
        
        # Check user exists
        try:
            user = HRMUser.objects.get(id=user_id)
        except HRMUser.DoesNotExist:
            raise serializers.ValidationError("User not found.")
        
        # Check if user is already verified
        if user.is_verified:
            raise serializers.ValidationError("User is already verified.")
        
        # Check verification code exists
        try:
            verification = VerificationCode.objects.filter(
                user=user,
                code=code,
                is_used=False
            ).latest('created_at')
        except VerificationCode.DoesNotExist:
            raise serializers.ValidationError("Invalid verification code.")
        
        # Check if code is expired
        if verification.is_expired:
            raise serializers.ValidationError("Verification code has expired.")
        
        return data

class PasswordResetRequestSerializer(serializers.Serializer):
    """
    Serializer for requesting a password reset
    """
    identifier = serializers.CharField(required=True, help_text="Username or email address")
    
    def validate_identifier(self, value):
        """
        Validate the identifier
        """
        if not value:
            raise serializers.ValidationError("Identifier is required")
        return value

class PasswordResetConfirmSerializer(serializers.Serializer):
    """
    Serializer for confirming a password reset
    """
    # The reset request no longer returns user_id (it told anyone whether an
    # account existed), so the confirm step takes the same identifier the user
    # typed. user_id is still accepted from clients built before that change.
    identifier = serializers.CharField(required=False)
    user_id = serializers.UUIDField(required=False)
    code = serializers.CharField(required=True)
    new_password = serializers.CharField(required=True, write_only=True)
    confirm_password = serializers.CharField(required=True, write_only=True)
    
    def validate(self, data):
        """
        Validate the password reset confirmation data
        """
        if not data.get('identifier') and not data.get('user_id'):
            raise serializers.ValidationError({"identifier": "This field is required."})

        # Check if passwords match
        if data['new_password'] != data['confirm_password']:
            raise serializers.ValidationError({"confirm_password": "Passwords do not match"})
        
        # Validate password strength
        try:
            validate_password(data['new_password'])
        except ValidationError as e:
            raise serializers.ValidationError({"new_password": list(e.messages)})
        
        return data
    
class UserDetailsSerializer(serializers.ModelSerializer):
    user_information = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeBasicInformation
        fields = ['user_information']

    def get_user_information(self,obj):
        request = self.context['request']
        hrm_user = HRMUser.objects.get(username=obj.employee_id)
        personal_information = EmployeePersonalInformation.objects.filter(employee_id=obj).first()
        contact_information = EmployeeContactInformation.objects.filter(employee_id=obj).first()

        information = {
            'id':hrm_user.id,
            'username':hrm_user.username,
            'email':hrm_user.email,
            'employee_id':obj.employee_id,
            'employee_full_name':obj.employee_full_name(),
            'employee_first_name':obj.employee_first_name,
            'employee_middle_name':obj.employee_middle_name,
            'employee_last_name':obj.employee_last_name,
            'employee_photo':request.build_absolute_uri(obj.employee_photo.url) if obj.employee_photo else "",
            'employee_gender': personal_information.employee_gender if personal_information else "",
            'employee_blood_group':personal_information.employee_blood_group if personal_information else "",
            'employee_date_of_birth':personal_information.employee_date_of_birth if personal_information else "",
            'employee_status':obj.get_employee_status_display(),
            'employee_hiring_date':obj.employee_hiring_date,
            'employee_joining_date':obj.employee_joining_date,
            'employee_termination_date':obj.employee_termination_date,
            'company_id':obj.employee_company_id,
            # The names beside the ids. An id is enough to link a record, but
            # anything that has to *read* as a person's role -- a profile
            # header, a greeting, the context Nexora AI is given about who it
            # is talking to -- needs the words, and resolving them one id at a
            # time from the client costs a permissioned round trip per label
            # that most employees are not allowed to make about their own job
            # title.
            'company_name':obj.employee_company.name if obj.employee_company else "",
            'department_id':obj.employee_department_id,
            'department_name':obj.employee_department.name if obj.employee_department else "",
            'designation_id':obj.employee_designation_id,
            'designation_title':obj.employee_designation.title if obj.employee_designation else "",
            'appointment_location_id':obj.employee_appointment_location_id,
            'working_location_id':obj.employee_working_location_id,
            'contact_information':{
                'employee_personal_phone':contact_information.employee_personal_contact_no if contact_information else "",
                'employee_office_phone':contact_information.employee_office_contact_no if contact_information else "",
                'employee_office_email':contact_information.employee_office_email if contact_information else "",
                'employee_personal_email':contact_information.employee_personal_email if contact_information else ""
            }
        }
        return information


