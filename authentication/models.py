from django.db import models
from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
import uuid

class CustomUserManager(BaseUserManager):
    
    def create_user(self, username, email=None, password=None, **extra_fields):
        if not username:
            raise ValueError(_('The Employee ID field must be set'))
        
        email = self.normalize_email(email) if email else None
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('is_verified', True)

        if extra_fields.get('is_staff') is not True:
            raise ValueError(_('Superuser must have is_staff=True.'))
        if extra_fields.get('is_superuser') is not True:
            raise ValueError(_('Superuser must have is_superuser=True.'))

        return self.create_user(username, email, password, **extra_fields)

class HRMUser(AbstractBaseUser, PermissionsMixin):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    username = models.CharField(max_length=100, unique=True)
    email = models.EmailField(_('email address'), blank=True, null=True)
    
    # Link to employee if applicable - renamed field to avoid clash with employee_id
    employee_profile = models.OneToOneField(
        'employee.EmployeeBasicInformation', 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='user_account'
    )
    
    # Add related_name to avoid clashes with auth.User
    groups = models.ManyToManyField(
        'auth.Group',
        verbose_name=_('groups'),
        blank=True,
        related_name='hrmuser_set',
        related_query_name='hrmuser'
    )
    user_permissions = models.ManyToManyField(
        'auth.Permission',
        verbose_name=_('user permissions'),
        blank=True,
        related_name='hrmuser_set',
        related_query_name='hrmuser'
    )
    
    # Permissions and status fields
    
    # For HRM Users
    is_admin = models.BooleanField(default=False) #Needed to define user if they are the admin of the system or not. Will get special permissions
    is_blocked = models.BooleanField(default=False) #Needed to block the user from logging in to the system
    is_verified = models.BooleanField(default=False) #Needed to verify the user if they are verified or not. Will be used for email verification

    # For Developers
    is_staff = models.BooleanField(default=False)
    is_superuser = models.BooleanField(default=False) #Needed to login to admin panel of Django
    
    is_active = models.BooleanField(default=True)

    # Session security. Every JWT carries the auth_version it was issued under;
    # bumping it (password change/reset, block, deactivation) retires every
    # token the user holds at once.
    auth_version = models.PositiveIntegerField(default=0)
    # Set while the account still has the default password it was created with.
    # Login then only issues a token that can change the password.
    must_change_password = models.BooleanField(default=False)

    # Timestamps
    date_joined = models.DateTimeField(default=timezone.now)
    last_login = models.DateTimeField(blank=True, null=True)
    
    objects = CustomUserManager()

    USERNAME_FIELD = 'username'
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = _('user')
        verbose_name_plural = _('users')

    def __str__(self):
        return f"{self.username} - {self.employee_profile.employee_full_name() if self.employee_profile else ''}"
    
    @property
    def is_employee(self):
        return True if self.employee_profile else None

class VerificationCode(models.Model):
    PURPOSE_VERIFY = 'verify'
    PURPOSE_RESET = 'reset'
    # Rows written before the purpose column existed; accepted for either use
    # until they expire (codes live for an hour).
    PURPOSE_LEGACY = ''
    PURPOSE_CHOICES = (
        (PURPOSE_VERIFY, 'Email verification'),
        (PURPOSE_RESET, 'Password reset'),
        (PURPOSE_LEGACY, 'Legacy'),
    )

    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE, related_name='verification_codes')
    code = models.CharField(max_length=6)
    purpose = models.CharField(max_length=10, choices=PURPOSE_CHOICES, default=PURPOSE_LEGACY, blank=True)
    # Wrong guesses against this code; it is burnt after MAX_CODE_ATTEMPTS.
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    
    def __str__(self):
        return f"Verification code for {self.user.username}"
    
    @property
    def is_expired(self):
        return timezone.now() > self.expires_at

class AuthenticationLog(models.Model):
    """Model to track authentication activities"""
    ACTION_CHOICES = (
        ('LOGIN', 'Login'),
        ('LOGOUT', 'Logout'),
        ('SIGNUP', 'Signup'),
        ('PASSWORD_RESET', 'Password Reset'),
        ('VERIFICATION', 'Email Verification'),
        ('TOKEN_REFRESH', 'Token Refresh'),
        ('LOGIN_FAILED', 'Login Failed'),
        ('PASSWORD_CHANGE', 'Password Change'),
        ('LOGIN_THROTTLED', 'Login Throttled'),
    )
    
    user = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    details = models.JSONField(blank=True, null=True)  # For storing additional info
    
    def __str__(self):
        if self.user:
            return f"{self.get_action_display()} - {self.user.username} at {self.timestamp}"
        return f"{self.get_action_display()} at {self.timestamp}"
