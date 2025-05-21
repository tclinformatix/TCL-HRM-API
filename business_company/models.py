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
    """
    Model for company holidays with flexible recurring patterns
    """
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='holidays')
    location = models.ForeignKey(CompanyLocation, on_delete=models.CASCADE, related_name='holidays')
    name = models.CharField(max_length=255, null=False, blank=False)
    date = models.DateField()
    description = models.TextField(blank=True)
    
    # Recurring pattern flags
    is_recurring_yearly = models.BooleanField(default=False)
    is_recurring_monthly = models.BooleanField(default=False)
    is_recurring_weekly = models.BooleanField(default=False)
    
    # Frequency of recurrence (e.g., every 1 week, every 2 weeks, etc.)
    recurring_year = models.PositiveIntegerField(default=0)
    recurring_month = models.PositiveIntegerField(default=0)
    recurring_week = models.PositiveIntegerField(default=0)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        date_str = self.date.strftime('%d %b %Y')
        
        # Show recurring pattern in description
        if self.is_recurring_weekly:
            weekday = self.date.strftime('%A')  # Get day name (Monday, Tuesday, etc.)
            if self.recurring_week == 1:
                pattern = f"Weekly ({weekday})"
            else:
                pattern = f"Every {self.recurring_week} weeks ({weekday})"
            return f"{self.name} - {pattern} - {self.company.name}"
        
        elif self.is_recurring_monthly:
            day = self.date.day
            if self.recurring_month == 1:
                pattern = f"Monthly (Day {day})"
            else:
                pattern = f"Every {self.recurring_month} months (Day {day})"
            return f"{self.name} - {pattern} - {self.company.name}"
            
        elif self.is_recurring_yearly:
            month_day = self.date.strftime('%d %b')
            if self.recurring_year == 1:
                pattern = f"Yearly ({month_day})"
            else:
                pattern = f"Every {self.recurring_year} years ({month_day})"
            return f"{self.name} - {pattern} - {self.company.name}"
        
        # Non-recurring holiday
        return f"{self.name} - {date_str} - {self.company.name}"
    
    @property
    def is_recurring(self):
        """Check if holiday has any recurring pattern."""
        return self.is_recurring_weekly or self.is_recurring_monthly or self.is_recurring_yearly
    
    def clean(self):
        """Validate holiday data."""
        from django.core.exceptions import ValidationError
        
        # Ensure only one recurring type is selected
        recurring_types = sum([
            1 if self.is_recurring_yearly else 0,
            1 if self.is_recurring_monthly else 0,
            1 if self.is_recurring_weekly else 0
        ])
        
        if recurring_types > 1:
            raise ValidationError("A holiday can only have one recurring pattern (weekly, monthly, or yearly)")
        
        # Set appropriate recurring value based on type
        if self.is_recurring_yearly:
            if self.recurring_year <= 0:
                self.recurring_year = 1  # Default to yearly
            self.recurring_month = 0
            self.recurring_week = 0
        elif self.is_recurring_monthly:
            if self.recurring_month <= 0:
                self.recurring_month = 1  # Default to monthly
            self.recurring_year = 0
            self.recurring_week = 0
        elif self.is_recurring_weekly:
            if self.recurring_week <= 0:
                self.recurring_week = 1  # Default to weekly
            self.recurring_year = 0
            self.recurring_month = 0
        else:
            # Non-recurring holiday
            self.recurring_year = 0
            self.recurring_month = 0
            self.recurring_week = 0
        
        # Verify location belongs to company
        if self.location and self.company and self.location.company.id != self.company.id:
            raise ValidationError(f"Location does not belong to the selected company")
    
    def save(self, *args, **kwargs):
        """Override save to run validation."""
        self.clean()
        super().save(*args, **kwargs)
    
    class Meta:
        verbose_name = 'Holiday'
        verbose_name_plural = 'Holidays'
        ordering = ['date']
        indexes = [
            models.Index(fields=['company', 'date']),
            models.Index(fields=['location', 'date']),
        ]
    