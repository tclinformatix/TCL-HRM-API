from django.db import models
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _
from django.core.validators import RegexValidator, MinValueValidator
from django_countries.fields import CountryField
from phonenumber_field.modelfields import PhoneNumberField

import uuid

# Models for a business company application and models

class Industry(models.Model):
    """Industry classification for companies"""
    INDUSTRY_TYPES = [
        ('IT', 'Information Technology'),
        ('Finance', 'Finance'),
        ('Healthcare', 'Healthcare'),
        ('Manufacturing', 'Manufacturing'),
        ('Retail', 'Retail'),
        ('Construction', 'Construction'),
        ('Telecommunications', 'Telecommunications'),
        ('Energy', 'Energy'),
        ('Transportation', 'Transportation'),
        ('Hospitality', 'Hospitality'),
        ('Education', 'Education'),
        ('Agriculture', 'Agriculture'),
        ('Real Estate', 'Real Estate'),
        ('Entertainment', 'Entertainment'),
        ('Media', 'Media'),
        ('Pharmaceuticals', 'Pharmaceuticals'),
        ('Automotive', 'Automotive'),
        ('Food & Beverage', 'Food & Beverage'),
        ('Other', 'Other')
    ]
    
    name = models.CharField(max_length=100, unique=True,help_text="Enter the name of the industry")
    industry_type=models.CharField(max_length=50, choices=INDUSTRY_TYPES, default='Other', help_text="Select the type of industry")
    description = models.TextField(blank=True)
    
    class Meta:
        verbose_name_plural = "Industries"
    
    def __str__(self):
        return self.name


# function to generate path for company group logo
def company_group_logo_path(instance, filename):
    return f'company_groups/logos/{instance.name}/{filename}'

class CompanyGroup(models.Model):
    """Parent group that can contain multiple related companies. For one business group, there can be only one company group which will be the mother company."""
    name = models.CharField(max_length=255)
    logo = models.ImageField(upload_to=company_group_logo_path, blank=True, null=True)
    description = models.TextField(blank=True)
    website = models.URLField(blank=True)
    founded_date = models.DateField(blank=True, null=True)
    headquarters_country = CountryField(blank=True, null=True)
    headquarters_city = models.CharField(max_length=100, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Company Groups"
    
    def __str__(self):
        return self.name
    
    @property
    def company_count(self):
        return self.companies.count()
    
    def save(self, *args, **kwargs):
        """Ensure only one instance of CompanyGroup exists"""
        if CompanyGroup.objects.exists() and not self.pk:
            # If an instance already exists and this is a new one (no primary key yet),
            # don't save it
            raise ValueError("Only one Company Group instance can exist. Update the existing one instead.")
        return super().save(*args, **kwargs)
    
    @classmethod
    def get_solo(cls):
        """Get the single instance or create it if it doesn't exist"""
        obj, created = cls.objects.get_or_create(pk=1)
        return obj

# function to generate path for company group logo
def company_logo_path(instance, filename):
    return f'company/logos/{instance.name}/{filename}'

class Company(models.Model):
    """Main company model to store all core business information"""
    COMPANY_TYPES = [
        # Limited company and partnership types
        ('PLC', 'Private Limited Company'),('LC', 'Limited Company'),('LLC', 'Limited Liability Company'),('LLP', 'Limited Liability Partnership'),('PART', 'Partnership'),

        ('JV','Joint Venture'),
        ('SP', 'Sole Proprietorship'),
        ('COOP', 'Cooperative'),
        
        # Organization Type
        
        ('NPO', 'Non-Profit Organization'),
        ('GOV', 'Government Agency'),
        ('NGO', 'Non-Governmental Organization'),
        ('CORP', 'Corporation'),
        ('INC', 'Incorporated'),
        ('S-CORP', 'S Corporation'),
        ('C-CORP', 'C Corporation'),
        ('B-CORP', 'Benefit Corporation'),
        ('FRANCHISE', 'Franchise'),
        ('SUBSIDIARY', 'Subsidiary'),
        ('BRANCH', 'Branch Office'),
        ('ASSOCIATION', 'Association'),
        ('FOUNDATION', 'Foundation'),
        
        # Funding and Investment Types
        ('BANK', 'Bank'),('TRUST', 'Trust'),('VCF', 'Venture Capital Firm'),('PEF', 'Private Equity Firm'),('HEDGEFUND', 'Hedge Fund'),
        ('REIT', 'Real Estate Investment Trust'),('INVESTMENT', 'Investment Company'),('MUTUALFUND', 'Mutual Fund'),
        ('ETF', 'Exchange-Traded Fund'),('PENSION', 'Pension Fund'),('INSURANCE', 'Insurance Company'),
        ('CREDITUNION', 'Credit Union'),('SAVINGS', 'Savings and Loan Association'),('MUTUALASSOCIATION', 'Mutual Association'),
        ('COOPERATIVE', 'Cooperative Society'),('CREDITCOOPERATIVE', 'Credit Cooperative'),('SAVINGSCOOPERATIVE', 'Savings Cooperative'),
        ('AGRICULTURAL', 'Agricultural Cooperative'),('HOUSING', 'Housing Cooperative'),('WORKERS', 'Workers Cooperative'),
        ('CONSUMER', 'Consumer Cooperative'),('MARKETING', 'Marketing Cooperative'),('PURCHASING', 'Purchasing Cooperative'),
        ('SERVICE', 'Service Cooperative'),
        
        ('DBA', 'Doing Business As'),
        ('OTHER', 'Other')
    ]
    
    STATUS_CHOICES = [
        ('ACTIVE', 'Active'),
        ('INACTIVE', 'Inactive'),
        ('SUSPENDED', 'Suspended'),
        ('DISSOLVED', 'Dissolved'),
        ('PENDING', 'Pending Approval')
    ]
    
    # Basic Information
    name = models.CharField(max_length=255)
    legal_name = models.CharField(max_length=255, blank=True)
    trading_name = models.CharField(max_length=255, blank=True)
    short_name = models.CharField(max_length=50, blank=True,help_text="Enter the short name of the company which will be used to generate the Employee ID")
    employee_id_prefix = models.CharField(max_length=10, blank=True, help_text="Enter the employee ID prefix which will be used to generate the Employee ID")
    company_type = models.CharField(max_length=30, choices=COMPANY_TYPES, default='LLC')
    registration_number = models.CharField(max_length=100, blank=True)
    tax_id = models.CharField(max_length=100, blank=True)
    company_group = models.ForeignKey(CompanyGroup, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='mother company group')
    is_parent_company = models.BooleanField(default=False)
    
    # Contact and Location
    email = models.EmailField(blank=True)
    phone = models.CharField(blank=True)
    website = models.URLField(blank=True)
    
    # Address
    address_line1 = models.CharField(max_length=255, blank=True)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state_province = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = CountryField(blank=True, null=True)
    
    # Business Details
    description = models.TextField(blank=True)
    mission_statement = models.TextField(blank=True)
    vision_statement = models.TextField(blank=True)
    tag_line=models.CharField(max_length=255, blank=True)
    founded_date = models.DateField(blank=True, null=True)
    industries = models.ManyToManyField(Industry, blank=True, related_name='companies')
    logo = models.ImageField(upload_to=company_logo_path, blank=True, null=True)
    
    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='ACTIVE')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name_plural = "Companies"
        
    def __str__(self):
        return self.name
    
    @property
    def is_sister_concern(self):
        return bool(self.company_group and not self.is_parent_company)
    
    @property
    def sister_companies(self):
        if not self.company_group:
            return Company.objects.none()
        return Company.objects.filter(company_group=self.company_group).exclude(id=self.id)

class CompanyRelationship(models.Model):
    """Defines relationships between companies (partnerships, subsidiaries, etc.)"""
    RELATIONSHIP_TYPES = [
        ('SUBSIDIARY', 'Subsidiary'),
        ('SISTER', 'Sister Concern'),
        ('PARTNER', 'Business Partner'),
        ('VENDOR', 'Vendor'),
        ('CLIENT', 'Client'),
        ('COMPETITOR', 'Competitor'),
        ('OTHER', 'Other')
    ]
    
    from_company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='relationships_from')
    to_company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='relationships_to')
    relationship_type = models.CharField(max_length=20, choices=RELATIONSHIP_TYPES)
    ownership_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    description = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = ('from_company', 'to_company', 'relationship_type')
        
    def __str__(self):
        return f"{self.from_company} → {self.relationship_type} → {self.to_company}"

def document_file_path(instance, filename):
    """Generate file path for company documents"""
    return f'company_documents/{instance.company.name}/{filename}'
class CompanyDocument(models.Model):
    """Store company documents (certificates, licenses, contracts, etc.)"""
    DOCUMENT_TYPES = [
        ('CERT', 'Certificate'),
        ('LICENSE', 'License'),
        ('CONTRACT', 'Contract'),
        ('POLICY', 'Policy'),
        ('REPORT', 'Report'),
        ('OTHER', 'Other'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='documents')
    title = models.CharField(max_length=255)
    document_type = models.CharField(max_length=10, choices=DOCUMENT_TYPES, default='OTHER')
    file = models.FileField(upload_to=document_file_path)
    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    description = models.TextField(blank=True)
    is_confidential = models.BooleanField(default=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.title} ({self.company.name})"

class ExternalContact(models.Model):
    """External contacts for a company"""
    CONTACT_TYPES = [
        ('CLIENT', 'Client'),
        ('VENDOR', 'Vendor'),
        ('PARTNER', 'Partner'),
        ('INVESTOR', 'Investor'),
        ('OTHER', 'Other'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='contacts')
    name = models.CharField(max_length=255)
    organization = models.CharField(max_length=255, blank=True)
    position = models.CharField(max_length=100, blank=True)
    contact_type = models.CharField(max_length=10, choices=CONTACT_TYPES, default='OTHER')
    email = models.EmailField(blank=True)
    phone = PhoneNumberField(blank=True)
    address = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.name} - {self.organization} ({self.company.name})"


class CompanyLocation(models.Model):
    """Different physical locations of a company (HQ, branches, factories, etc.)"""
    LOCATION_TYPES = [
        ('SITE', 'Site'),
        ('PROJECT', 'Project'),
        ('HO', 'Head Office'),
        ('REGIONAL', 'Regional Office'),
        ('HQ', 'Headquarters'),
        ('BRANCH', 'Branch Office'),
        ('FACTORY', 'Factory/Manufacturing'),
        ('WAREHOUSE', 'Warehouse'),
        ('RETAIL', 'Retail Location'),
        ('OTHER', 'Other')
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    location_type = models.CharField(max_length=10, choices=LOCATION_TYPES, default='HQ')
    location_id_prefix=models.IntegerField(default=0, help_text="Enter the location ID prefix which will be used to generate the Employee ID",null=False, blank=False)
    
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100)
    state_province = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = CountryField()
    
    phone = PhoneNumberField(blank=True)
    email = models.EmailField(blank=True)

    opening_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.name} - {self.location_type} ({self.company.name})"


class DepartmentType(models.Model):
    """Department types (e.g. Sales, Marketing, IT, etc.)"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    department_type = models.CharField(max_length=50, unique=True, help_text="Enter the name of the department type")
    description = models.TextField(blank=True, help_text="Enter a description of the department type")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name_plural = "Department Types"
    
    def __str__(self):
        return f"{self.company} - {self.department_type}"
class CompanyDepartment(models.Model):
    """Company department"""
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    location=models.ForeignKey(CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True,)
    name = models.CharField(max_length=100)
    department_type = models.ManyToManyField(DepartmentType,null=True, blank=True)
    description = models.TextField(blank=True)
    parent_department = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Parent Department')
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.name} - {self.company.name}"

class Designation(models.Model):
    """Job Designation/titles in the company"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    department = models.ForeignKey(CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True)
    title = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    
    designation_weight=models.PositiveIntegerField(default=0, validators=[MinValueValidator(0)])
    is_management = models.BooleanField(default=False)
    is_executive = models.BooleanField(default=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.title} ({self.company.name})"
    

class Holiday(models.Model):
    """This model is for storing company holidays"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="holidays")
    location = models.ForeignKey(CompanyLocation, on_delete=models.CASCADE, null=True, blank=True)
    name = models.CharField(max_length=255)
    date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    
    # Recurring pattern flags
    is_recurring_weekly = models.BooleanField(default=False)
    is_recurring_monthly = models.BooleanField(default=False)
    is_recurring_yearly = models.BooleanField(default=False)
    
    # Frequency values
    recurring_weekly = models.IntegerField(default=0)
    recurring_monthly = models.IntegerField(default=0)
    recurring_yearly = models.IntegerField(default=0)
    
    # Store non-working days directly
    non_working_days = models.CharField(
        max_length=200, 
        blank=True, 
        null=True,
        help_text="Days that are holidays (e.g., 'saturday,sunday')"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def clean(self):
        from django.core.exceptions import ValidationError
        
        # Basic validation
        if self.end_date and self.date and self.end_date < self.date:
            raise ValidationError("End date must be after start date")
            
        # Ensure only one recurring type is selected
        recurring_count = sum([
            1 if self.is_recurring_weekly else 0,
            1 if self.is_recurring_monthly else 0,
            1 if self.is_recurring_yearly else 0
        ])
        
        if recurring_count > 1:
            raise ValidationError("Only one recurring type can be selected")
            
        # Set appropriate recurring value based on type
        if self.is_recurring_weekly:
            self.recurring_weekly = max(1, self.recurring_weekly)
            self.recurring_monthly = 0
            self.recurring_yearly = 0
        elif self.is_recurring_monthly:
            if not self.date:
                raise ValidationError("Date is required for monthly recurring holidays")
            self.recurring_monthly = max(1, self.recurring_monthly)
            self.recurring_weekly = 0
            self.recurring_yearly = 0
            self.non_working_days = None
        elif self.is_recurring_yearly:
            if not self.date:
                raise ValidationError("Date is required for yearly recurring holidays")
            self.recurring_yearly = max(1, self.recurring_yearly)
            self.recurring_weekly = 0
            self.recurring_monthly = 0
            self.non_working_days = None
        else:
            # Non-recurring holiday
            if not self.date:
                raise ValidationError("Date is required for non-recurring holidays")
            self.recurring_weekly = 0
            self.recurring_monthly = 0
            self.recurring_yearly = 0
            self.non_working_days = None
    
    def save(self, *args, **kwargs):
        self.clean()
        
        # Auto-populate non_working_days from AttendanceSettings if it's empty and weekly recurring
        if self.is_recurring_weekly and not self.non_working_days and self.company_id:
            try:
                settings = self.company.attendance_settings
                all_days = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
                
                # Convert working_days to a list
                if isinstance(settings.working_days, list):
                    working_days = settings.working_days
                elif isinstance(settings.working_days, str):
                    working_days = [d.strip() for d in settings.working_days.split(',')]
                else:
                    working_days = list(settings.working_days)
                
                # Set non-working days as days not in working_days
                non_working = [day for day in all_days if day not in working_days]
                self.non_working_days = ','.join(non_working)
            except:
                pass
        
        super().save(*args, **kwargs)
    
    @staticmethod
    def is_date_off(company, check_date):
        """Check if a date is a holiday or non-working day"""
        from django.db.models import Q
        
        # Get weekday name (lowercase)
        day_name = check_date.strftime('%A').lower()
        
        # Check explicit holidays
        is_holiday = Holiday.objects.filter(
            company=company
        ).filter(
            # Single or multi-day holiday matches
            Q(date=check_date, end_date__isnull=True) | 
            Q(date__lte=check_date, end_date__gte=check_date) |
            # Monthly recurring (same day of month)
            Q(is_recurring_monthly=True, date__day=check_date.day) |
            # Yearly recurring (same day and month)
            Q(is_recurring_yearly=True, date__day=check_date.day, date__month=check_date.month)
        ).exists()
        
        if is_holiday:
            return True
            
        # Check weekly recurring holidays
        weekly_holidays = Holiday.objects.filter(
            company=company,
            is_recurring_weekly=True
        )
        
        for holiday in weekly_holidays:
            if holiday.non_working_days:
                non_working_days = [d.strip() for d in holiday.non_working_days.split(',')]
                if day_name in non_working_days:
                    return True
        
        return False
    
    def __str__(self):
        if self.is_recurring_weekly:
            if self.non_working_days:
                days_list = [d.strip().capitalize() for d in self.non_working_days.split(',')]
                return f"{self.name} - Weekly ({', '.join(days_list)})"
            return f"{self.name} - Weekly"
        elif self.is_recurring_monthly and self.date:
            return f"{self.name} - Monthly (Day {self.date.day})"
        elif self.is_recurring_yearly and self.date:
            return f"{self.name} - Yearly ({self.date.strftime('%d %b')})"
        elif self.date:
            if self.end_date:
                return f"{self.name} ({self.date} to {self.end_date})"
            return f"{self.name} ({self.date})"
        return self.name