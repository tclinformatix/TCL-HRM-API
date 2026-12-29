import re
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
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

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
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
    big_logo = models.ImageField(upload_to=company_group_logo_path, blank=True, null=True)
    small_logo = models.ImageField(upload_to=company_group_logo_path, blank=True, null=True)
    favicon = models.ImageField(upload_to=company_group_logo_path, blank=True, null=True)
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
    
    # def save(self, *args, **kwargs):
    #     """Ensure only one instance of CompanyGroup exists"""
    #     if CompanyGroup.objects.exists() and not self.pk:
    #         # If an instance already exists and this is a new one (no primary key yet),
    #         # don't save it
    #         raise ValueError("Only one Company Group instance can exist. Update the existing one instead.")
    #     return super().save(*args, **kwargs)
    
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
        ('DISSOLVED', 'Dissolved')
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
    company_group = models.ForeignKey(CompanyGroup, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='mother company group',related_name="company")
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
    big_logo = models.ImageField(upload_to=company_logo_path, blank=True, null=True)
    small_logo = models.ImageField(upload_to=company_logo_path, blank=True, null=True)
    monochrome_logo = models.ImageField(upload_to=company_logo_path, blank=True, null=True)
    favicon = models.ImageField(upload_to=company_logo_path, blank=True, null=True)
    
    # Status
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='ACTIVE')
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name_plural = "Companies"
        
    def __str__(self):
        return self.name
    
    def get_company_address(self):
        parts = []
        # Only append if the field is truthy (i.e. not None or not empty)
        if self.address_line1:
            parts.append(self.address_line1)

        if self.address_line2:
            parts.append(self.address_line2)

        if self.city:
            parts.append(self.city)

        # Combine state and postal code with a hyphen, but only if at least one is non-empty
        state_postal = ""
        if self.state_province:
            state_postal = self.state_province
        if self.postal_code:
            state_postal = f"{state_postal}-{self.postal_code}" if state_postal else self.postal_code

        if state_postal:
            parts.append(state_postal)

        if self.country:
            # django-countries returns a Country object, not a str — joining it
            # raised TypeError. `.name` is the readable form ("Bangladesh");
            # str() would give the two-letter code.
            parts.append(self.country.name or str(self.country))

        return ", ".join(parts)
        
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


def generate_company_location_code(company_pk, location_name):
    """Generate a unique location code for a company location"""
    # Take first 3 characters of location name (uppercase)
    location_prefix = location_name[:3].upper()
    
    # Generate a shorter unique identifier using uuid4 (first 8 characters)
    unique_id = str(uuid.uuid4())[:8].upper()
    
    # Combine with company primary key
    generated_code = f"{location_prefix}-{unique_id}-{company_pk}"
    
    return generated_code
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
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE,related_name='company')
    name = models.CharField(max_length=255)
    location_type = models.CharField(max_length=10, choices=LOCATION_TYPES, default='HQ')
    location_id_prefix=models.CharField(default='0', help_text="Enter the location ID prefix which will be used to generate the Employee ID",null=False, blank=False)
    short_name = models.CharField(max_length=10,null=True,blank=True)
    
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
    
    # Auto generated codes for departments for program use
    location_code = models.CharField(max_length=20, blank=True, unique=True)
    
    def _generate_unique_location_code(self, max_attempts=10):
        """
        Generate a unique location code with retry logic
        
        Args:
            max_attempts (int): Maximum number of attempts to generate unique code
            
        Returns:
            str: Unique location code
            
        Raises:
            ValidationError: If unable to generate unique code after max attempts
        """
        if not self.company_id:
            raise ValidationError(message="Company must be set before generating location code")
        
        if not self.name:
            raise ValidationError("Location name must be set before generating location code")
        
        collision_codes = []  # Track collisions for debugging
        
        for attempt in range(max_attempts):
            try:
                potential_code = generate_company_location_code(
                    company_pk=self.company.pk,
                    location_name=self.name
                )
                
                # Check if this code already exists (excluding current instance if updating)
                existing_query = CompanyLocation.objects.filter(location_code=potential_code)
                if self.pk:  # If updating existing record, exclude self
                    existing_query = existing_query.exclude(pk=self.pk)
                
                if not existing_query.exists():
                    return potential_code
                
                # Code collision detected
                collision_codes.append(potential_code)
                
            except Exception as e:
                continue
        
        # If we've exhausted all attempts, raise a validation error
        error_msg = (
            f"Unable to generate unique location code after {max_attempts} attempts. "
            f"Collision codes: {collision_codes}. "
            f"Consider increasing max_attempts or reviewing the code generation logic."
        )
        raise ValidationError(error_msg)
    
    def save(self, *args, **kwargs):
        # Generate location code if it doesn't exist
        if not self.location_code:
            try:
                self.location_code = self._generate_unique_location_code()
            except ValidationError as e:
                raise
        
        super().save(*args, **kwargs)
    
    def regenerate_location_code(self, max_attempts=10, force=False):
        """
        Method to regenerate location code if needed
        
        Args:
            max_attempts (int): Maximum number of attempts to generate unique code
            force (bool): Whether to regenerate even if location_code already exists
            
        Returns:
            str: The new location code
            
        Raises:
            ValidationError: If unable to generate unique code
        """
        if self.location_code and not force:
            return self.location_code
        
        old_code = self.location_code
        try:
            self.location_code = self._generate_unique_location_code(max_attempts=max_attempts)
            self.save()
                
            return self.location_code
            
        except ValidationError as e:
            # Restore old code if regeneration failed
            self.location_code = old_code
            raise
    
    def clean(self):
        """Custom validation"""
        super().clean()
        
        # Validate that we can generate a location code
        if not self.location_code and self.company_id and self.name:
            try:
                # This is just a test - we don't actually save the generated code here
                self._generate_unique_location_code(max_attempts=3)
            except ValidationError as e:
                raise ValidationError({'location_code': str(e)})
    
    def __str__(self):
        return f"{self.name} - {self.location_type} ({self.company.name})"
    
    class Meta:
        verbose_name = "Company Location"
        verbose_name_plural = "Company Locations"
        indexes = [
            models.Index(fields=['location_code']),
            models.Index(fields=['company', 'location_type']),
        ]

class DepartmentType(models.Model):
    """Department types (e.g. Sales, Marketing, IT, etc.)"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    department_type = models.CharField(max_length=50, unique=False, help_text="Enter the name of the department type")
    description = models.TextField(blank=True, help_text="Enter a description of the department type")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name_plural = "Department Types"

    def clean(self):
        super().clean()
        if self.department_type:
            qs = DepartmentType.objects.filter(
                company=self.company, 
                department_type__iexact=self.department_type
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError(f"A department type with the name '{self.department_type}' already exists for this company.")

    def save(self, *args, **kwargs):
        self.clean()
        return super().save()
    
    def __str__(self):
        return f"{self.department_type} - {self.company}"


def generate_company_department_code(company_pk,location_pk,department_name):
    """Generate company department code based on company pk and location pk.

    ``location_pk`` may be ``None`` — the FK is nullable — in which case the slot reads
    ``X``. The code only has to be unique, and the uuid segment already guarantees that.
    """
    department_prefix=department_name[:3].upper()
    unique_id = str(uuid.uuid4())[:8].upper()
    generated_code=f"{department_prefix}-{unique_id}-{company_pk}-{location_pk if location_pk is not None else 'X'}"
    return generated_code
class CompanyDepartment(models.Model):
    """Company department"""
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    location=models.ForeignKey(CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True,)
    name = models.CharField(max_length=100)
    department_type = models.ManyToManyField(DepartmentType)
    description = models.TextField(blank=True)
    parent_department = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Parent Department')
    
    department_id_prefix=models.CharField(default='0', help_text="Enter the department ID prefix which will be used to generate the Employee ID",null=False, blank=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    department_code=models.CharField(max_length=40,null=True,blank=True,unique=True)

    
    def _generate_unique_department_code(self,max_attempts=10):
        if not self.company_id:
            raise ValidationError(message="Company must be set before generating department code")
        if not self.name:
            raise ValidationError("Location name must be set before generating department code")

        collision_codes = []  # Track collisions for debugging
        last_error = None

        for attempt in range(max_attempts):
            try:
                # `location` is a nullable FK, so a department may legitimately have none —
                # reading `self.location.pk` unconditionally raised AttributeError for those,
                # every attempt, and the bare `except: continue` below turned it into
                # "Collision codes: []" after ten silent failures. A department with no
                # location was simply impossible to save.
                potential_code=generate_company_department_code(company_pk=self.company.pk,location_pk=self.location_id,department_name=self.name)
                existing_query=CompanyDepartment.objects.filter(department_code=potential_code)
                if self.pk:
                    existing_query=existing_query.exclude(pk=self.pk)
                if not existing_query.exists():
                    return potential_code
                collision_codes.append(potential_code)
            except Exception as e:
                # Remembered rather than discarded: the generator failing for a reason that
                # is not a collision is the far more likely cause of exhausting the attempts,
                # and the message needs to say so instead of blaming collisions.
                last_error = e
                continue

        # If we've exhausted all attempts, raise a validation error
        error_msg = (
            f"Unable to generate unique department code after {max_attempts} attempts. "
            f"Collision codes: {collision_codes}. "
            f"Consider increasing max_attempts or reviewing the code generation logic."
        )
        if last_error is not None:
            error_msg += f" Last error: {last_error!r}."
        raise ValidationError(error_msg)

    def save(self,*args,**kwargs):
        if not self.department_code:
            try:
                self.department_code=self._generate_unique_department_code()
            except ValidationError as e:
                raise
        super().save(*args, **kwargs)
        
    def regenerate_department_code(self,max_attempts=10,force=False):
        if self.department_code and not force:
            return self.department_code
        
        old_code=self.department_code
        
        try:
            self.department_code=self._generate_unique_department_code(max_attempts=max_attempts)
            self.save()
            return self.department_code
        except ValidationError as e:
            self.department_code=old_code
            raise
    
    def clean(self):
        super().clean()
        if not self.department_code and self.company_id and self.name:
            try:
                # This is just a test - we don't actually save the generated code here
                self._generate_unique_department_code(max_attempts=3)
            except ValidationError as e:
                raise ValidationError({'department_code':str(e)})
    
    def __str__(self):
        company_name = self.company.name if self.company else "No Company"
        location_name = self.location.name if self.location else "No Location"
        
        return f"{self.name} - {company_name} - {location_name}"
    
    class Meta:
        verbose_name="Company Department"
        verbose_name_plural="Company Departments"
        indexes=[
            models.Index(fields=['department_code']),
            models.Index(fields=['company', 'location']),
        ]
        ordering=['-pk']

def generate_designation_code(company_pk,designation_title):
    """Generate a unique designation code"""
    # Take first 3 characters of location name (uppercase)
    designation_prefix = designation_title[:3].upper()

    # Generate a shorter unique identifier using uuid4 (first 8 characters)
    unique_id = str(uuid.uuid4())[:8].upper()

    # Combine with company primary key
    generated_code = f"{designation_prefix}-{unique_id}-{company_pk}"

    return generated_code

class Designation(models.Model):
    """Job Designation/titles in the company"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    title = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    
    designation_weight=models.PositiveIntegerField(default=0, validators=[MinValueValidator(0)])
    is_management = models.BooleanField(default=False)
    is_executive = models.BooleanField(default=False)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    designation_code=models.CharField(max_length=20,unique=True,null=True,blank=True)
    
    def _generate_unique_designation_code(self, max_attempts=10):
        """
        Generate a unique designation code with retry logic
        
        Args:
            max_attempts (int): Maximum number of attempts to generate unique code
            
        Returns:
            str: Unique location code
            
        Raises:
            ValidationError: If unable to generate unique code after max attempts
        """
        if not self.company_id:
            raise ValidationError(message="Company must be set before generating designation code")
        if not self.title:
            raise ValidationError("Designation title must be set before generating designation code")

        collision_codes = []  # Track collisions for debugging

        for attempt in range(max_attempts):
            try:
                potential_code = generate_designation_code(
                    company_pk=self.company.pk,
                    designation_title=self.title
                )
                
                # Check if this code already exists (excluding current instance if updating)
                existing_query = Designation.objects.filter(designation_code=potential_code)
                if self.pk:  # If updating existing record, exclude self
                    existing_query = existing_query.exclude(pk=self.pk)
                
                if not existing_query.exists():
                    return potential_code
                
                # Code collision detected
                collision_codes.append(potential_code)
                
            except Exception as e:
                continue
        
        # If we've exhausted all attempts, raise a validation error
        error_msg = (
            f"Unable to generate unique designation code after {max_attempts} attempts. "
            f"Collision codes: {collision_codes}. "
            f"Consider increasing max_attempts or reviewing the code generation logic."
        )
        raise ValidationError(error_msg)
    
    def save(self, *args, **kwargs):
        # Generate designation code if it doesn't exist
        if not self.designation_code:
            try:
                self.designation_code = self._generate_unique_designation_code()
            except ValidationError as e:
                raise
        super().save(*args, **kwargs)
    
    def regenerate_designation_code(self, max_attempts=10, force=False):
        """
        Method to regenerate designation code if needed
        
        Args:
            max_attempts (int): Maximum number of attempts to generate unique code
            force (bool): Whether to regenerate even if designation_code already exists
            
        Returns:
            str: The new designation code
            
        Raises:
            ValidationError: If unable to generate unique code
        """
        if self.designation_code and not force:
            return self.designation_code
        
        old_code = self.designation_code
        try:
            self.designation_code = self._generate_unique_designation_code(max_attempts=max_attempts)
            self.save()
                
            return self.designation_code
            
        except ValidationError as e:
            # Restore old code if regeneration failed
            self.designation_code = old_code
            raise
    
    def clean(self):
        """Custom validation"""
        super().clean()
        
        # Validate that we can generate a location code
        if not self.designation_code and self.company.pk and self.title:
            try:
                # This is just a test - we don't actually save the generated code here
                self._generate_unique_designation_code(max_attempts=3)
            except ValidationError as e:
                raise ValidationError({'location_code': str(e)})
            
    class Meta:
        verbose_name_plural = "Company Designations"
        ordering=['-designation_weight']
        indexes=[
            models.Index(fields=['designation_code'])
        ]
        
    def __str__(self):
        company_name = self.company.name if self.company else "No Company"
        
        return f"{self.title} - ({company_name})"
    

class Holiday(models.Model):
    from employee.models import EmployeeBasicInformation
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

    created_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,related_name='holiday_created_by',on_delete=models.DO_NOTHING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,related_name='holiday_updated_by',on_delete=models.DO_NOTHING)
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
        if self.is_recurring_weekly and not self.non_working_days and self.company:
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
    def is_date_off(company,check_date, location=None):
        """Check if a date is a holiday or non-working day"""
        from django.db.models import Q
        
        # Get weekday name (lowercase)
        day_name = check_date.strftime('%A').lower()

        # A company-wide holiday (no location) applies to every location as well.
        if location:
            location_filter = Q(location=location) | Q(location__isnull=True)
        else:
            location_filter = Q(location__isnull=True)
        
        # Check explicit holidays
        is_holiday = Holiday.objects.filter(
            Q(company=company) & location_filter & (
                # Single or multi-day holiday matches
                Q(date=check_date, end_date__isnull=True) |
                Q(date__lte=check_date, end_date__gte=check_date) |
                # Monthly recurring (same day of month)
                Q(is_recurring_monthly=True, date__day=check_date.day) |
                # Yearly recurring (same day and month)
                Q(is_recurring_yearly=True, date__day=check_date.day, date__month=check_date.month)
            )
            ).exists()
        
        if is_holiday:
            return True
            
        # Check weekly recurring holidays
        weekly_holidays = Holiday.objects.filter(
            company=company,
            is_recurring_weekly=True
        ).filter(location_filter)

        for holiday in weekly_holidays:
            if holiday.non_working_days:
                non_working_days = [d.strip().lower() for d in holiday.non_working_days.split(',')]
                if day_name in non_working_days:
                    return True

        return False
    
    def __str__(self):
        try:
            date_str = self.date.strftime('%d %b %Y')
        except:
            date_str = ""
        recurring_indicator = " (Recurring)" if self.is_recurring_weekly or self.is_recurring_monthly or self.is_recurring_yearly else ""
        return f"{self.name} - {date_str}{recurring_indicator} - {self.company.name}"

    class Meta:
        verbose_name='Holiday'
        verbose_name_plural='Holidays'

class EmployeeIDCreationSettings(models.Model):
    """Settings for generating employee IDs with integration to existing data"""
    
    ID_FORMAT_CHOICES = [
        ('{company_prefix}{location_prefix}{department_prefix}{id_number}', 'All Prefixes + Number'),
        ('{company_prefix}{location_prefix}{id_number}', 'Company + Location + Number'),
        ('{company_prefix}{department_prefix}{id_number}', 'Company + Department + Number'),
        ('{company_prefix}{id_number}', 'Company + Number'),
        ('{location_prefix}{department_prefix}{id_number}', 'Location + Department + Number'),
        ('{location_prefix}{id_number}', 'Location + Number'),
        ('{department_prefix}{id_number}', 'Department + Number'),
        ('{id_number}', 'Number Only'),
        ('{company_prefix}-{location_prefix}-{department_prefix}-{id_number}', 'All Prefixes with Hyphens'),
        ('{company_prefix}-{location_prefix}-{id_number}', 'Company-Location-Number'),
        ('{company_prefix}-{department_prefix}-{id_number}', 'Company-Department-Number'),
        ('{company_prefix}-{id_number}', 'Company-Number'),
    ]
    
    PADDING_CHOICES = [
        ('0', 'Zero Padding (001, 002, 003)'),
        ('none', 'No Padding (1, 2, 3)'),
    ]
    
    company = models.OneToOneField(
        Company, 
        on_delete=models.CASCADE, 
        related_name='employee_id_settings',
        help_text="Company for which these settings apply"
    )
    
    # Prefix control settings
    use_company_prefix = models.BooleanField(
        default=True, 
        help_text="Whether to include company prefix in employee IDs"
    )
    use_location_prefix = models.BooleanField(
        default=True, 
        help_text="Whether to include location prefix in employee IDs"
    )
    use_department_prefix = models.BooleanField(
        default=False, 
        help_text="Whether to include department prefix in employee IDs"
    )
    
    # ID format and structure
    id_format = models.CharField(
        max_length=100,
        choices=ID_FORMAT_CHOICES,
        default='{company_prefix}{location_prefix}{id_number}',
        help_text="Format template for employee ID generation"
    )
    
    # Numeric part settings
    id_length = models.PositiveIntegerField(
        default=4,
        validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="Length of the numeric part of the employee ID"
    )
    
    padding_type = models.CharField(
        max_length=10,
        choices=PADDING_CHOICES,
        default='0',
        help_text="How to pad the numeric part"
    )
    
    # Starting number settings
    starting_number = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
        help_text="Starting number for employee ID sequence"
    )
    
    # Advanced settings
    separator = models.CharField(
        max_length=5,
        default='',
        blank=True,
        help_text="Separator between prefix parts (e.g., '-', '_', or leave empty)"
    )
    
    case_format = models.CharField(
        max_length=10,
        choices=[
            ('upper', 'UPPERCASE'),
            ('lower', 'lowercase'),
            ('title', 'Title Case'),
            ('original', 'Original Case'),
        ],
        default='upper',
        help_text="Case format for prefixes"
    )
    
    # Integration settings
    analyze_existing_ids = models.BooleanField(
        default=True,
        help_text="Analyze existing employee IDs to determine next sequence number"
    )
    
    # REMOVED: last_generated_number field as it causes conflicts
    # We now rely purely on existing data analysis
    
    # Validation settings
    allow_duplicates = models.BooleanField(
        default=False,
        help_text="Allow duplicate employee IDs (not recommended)"
    )
    
    # Status
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this setting is currently active"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Employee ID Creation Setting"
        verbose_name_plural = "Employee ID Creation Settings"
        ordering = ['-company__pk']
    
    def clean(self):
        """Validate the model fields"""
        super().clean()
        
        # Validate ID format contains required placeholders
        if '{id_number}' not in self.id_format:
            raise ValidationError("ID format must contain {id_number} placeholder")
        
        # Check if format matches prefix settings
        format_requires_company = '{company_prefix}' in self.id_format
        format_requires_location = '{location_prefix}' in self.id_format
        format_requires_department = '{department_prefix}' in self.id_format
        
        if format_requires_company and not self.use_company_prefix:
            raise ValidationError("ID format requires company prefix but 'use_company_prefix' is disabled")
        
        if format_requires_location and not self.use_location_prefix:
            raise ValidationError("ID format requires location prefix but 'use_location_prefix' is disabled")
        
        if format_requires_department and not self.use_department_prefix:
            raise ValidationError("ID format requires department prefix but 'use_department_prefix' is disabled")
    
    def get_company_prefix(self):
        """Get company prefix based on settings"""
        if not self.use_company_prefix or not self.company:
            return ""
        
        prefix = self.company.employee_id_prefix if hasattr(self.company, 'employee_id_prefix') and self.company.employee_id_prefix else self.company.name[:3]
        return self._format_case(prefix)
    
    def get_location_prefix(self, location):
        """Get location prefix based on settings"""
        if not self.use_location_prefix or not location:
            return ""
        
        # Use location_id_prefix if available, otherwise use first 2-3 chars of name
        if hasattr(location, 'location_id_prefix') and location.location_id_prefix:
            prefix = str(location.location_id_prefix)
        else:
            prefix = location.name[:3] if location.name else ""
        
        return self._format_case(prefix)
    
    def get_department_prefix(self, department):
        """Get department prefix based on settings"""
        if not self.use_department_prefix or not department:
            return ""
        
        if hasattr(department, 'department_id_prefix') and department.department_id_prefix:
            prefix = str(department.department_id_prefix)
        else:
            prefix = department.name[:3] if department.name else ""
        return self._format_case(prefix)
    
    def _format_case(self, text):
        """Apply case formatting to text"""
        if not text:
            return ""
        
        if self.case_format == 'upper':
            return text.upper()
        elif self.case_format == 'lower':
            return text.lower()
        elif self.case_format == 'title':
            return text.title()
        else:  # original
            return text
    
    def _extract_number_from_employee_id(self, employee_id, expected_prefix=""):
        """
        Extract the numeric part from an existing employee ID
        
        Args:
            employee_id: The employee ID string
            expected_prefix: The expected prefix pattern
            
        Returns:
            int or None: The extracted number, or None if not found
        """
        if not employee_id:
            return None
        
        try:
            # If we have an expected prefix, remove it and get the number
            if expected_prefix:
                if employee_id.startswith(expected_prefix):
                    # Remove the prefix and get the remaining part
                    remaining = employee_id[len(expected_prefix):]
                    # Extract the first number found
                    numbers = re.findall(r'\d+', remaining)
                    if numbers:
                        return int(numbers[0])  # Take the first number after prefix
                return None  # Doesn't match expected prefix
            
            # Fallback: extract the last sequence of digits
            numbers = re.findall(r'\d+', employee_id)
            if numbers:
                # Return the last (usually longest) number found
                return int(numbers[-1])
                
        except (ValueError, AttributeError):
            pass
        
        return None
    
    def analyze_existing_employee_ids(self, location=None, department=None):
        """
        Analyze existing employee IDs to determine the highest sequence number
        for the SPECIFIC prefix combination
        
        Args:
            location: CompanyLocation instance (optional)
            department: CompanyDepartment instance (optional)
            
        Returns:
            dict: Analysis results including max number found and matching IDs
        """
        from employee.models import EmployeeBasicInformation, EmployeeOnboardingRequest
        
        # Get expected prefix pattern for this specific combination
        expected_prefix = self.build_expected_prefix(location, department)
        
        # Get all employees from this company
        # IDs held by onboarding requests count too, or the next one generated would
        # collide with an employee who is only waiting for approval.
        existing_ids = [
            *EmployeeBasicInformation.objects.filter(
                employee_company=self.company
            ).values_list('employee_id', flat=True),
            *EmployeeOnboardingRequest.reserved_employee_codes(self.company),
        ]
        
        max_number = 0
        matching_ids = []
        analyzed_ids = []
        
        for employee_id in existing_ids:
            # FIXED: Only analyze IDs that START with the expected prefix
            if expected_prefix and not employee_id.startswith(expected_prefix):
                continue  # Skip IDs that don't match the prefix pattern
            
            extracted_number = self._extract_number_from_employee_id(employee_id, expected_prefix)
            
            analyzed_ids.append({
                'employee_id': employee_id,
                'extracted_number': extracted_number,
                'matches_pattern': extracted_number is not None
            })
            
            # Only count IDs that match the EXACT prefix pattern
            if extracted_number is not None:
                matching_ids.append(employee_id)
                max_number = max(max_number, extracted_number)
        
        return {
            'max_number': max_number,
            'matching_ids': matching_ids,
            'total_analyzed': len(analyzed_ids),
            'matching_count': len(matching_ids),
            'expected_prefix': expected_prefix,
            'analyzed_details': analyzed_ids
        }
    
    def build_expected_prefix(self, location=None, department=None):
        """Build the expected prefix for the given location/department combination"""
        company_prefix = self.get_company_prefix()
        location_prefix = self.get_location_prefix(location)
        department_prefix = self.get_department_prefix(department)

        # Build prefix according to format (without the number part)
        prefix_format = self.id_format.replace('{id_number}', '')
        try:
            expected_prefix = prefix_format.format(
                company_prefix=company_prefix,
                location_prefix=location_prefix,
                department_prefix=department_prefix
            )
        except KeyError:
            # Fallback: just concatenate available prefixes
            parts = [p for p in [company_prefix, location_prefix, department_prefix] if p]
            expected_prefix = (self.separator or '').join(parts)
        return expected_prefix
    
    def get_next_number(self, location=None, department=None):
        """
        Get the next available number in sequence for the SPECIFIC prefix combination
        
        Args:
            location: CompanyLocation instance (optional)
            department: CompanyDepartment instance (optional)
            
        Returns:
            int: Next available sequence number for this specific prefix combination
        """
        # Always analyze existing IDs for the specific prefix combination
        analysis = self.analyze_existing_employee_ids(location, department)
        existing_max = analysis['max_number']
        
        # Use the higher of: existing max + 1 or starting number
        next_number = max(existing_max + 1, self.starting_number)
        
        return next_number
    
    def format_number(self, number):
        """Format the number part according to settings"""
        if self.padding_type == '0':
            return str(number).zfill(self.id_length)
        else:
            return str(number)
    
    def generate_employee_id(self, location=None, department=None):
        """
        Generate a new employee ID based on current settings and existing data analysis
        
        Args:
            location: CompanyLocation instance (optional)
            department: CompanyDepartment instance (optional)
            
        Returns:
            str: Generated employee ID
        """
        from employee.models import EmployeeBasicInformation
        
        # Get prefixes for this specific combination
        company_prefix = self.get_company_prefix()
        location_prefix = self.get_location_prefix(location)
        department_prefix = self.get_department_prefix(department)
        
        # Generate unique ID
        max_attempts = 1000  # Prevent infinite loop
        attempts = 0
        
        while attempts < max_attempts:
            # Get next number for this specific prefix combination
            next_number = self.get_next_number(location, department)
            formatted_number = self.format_number(next_number)
            
            # Apply format template
            employee_id = self.id_format.format(
                company_prefix=company_prefix,
                location_prefix=location_prefix,
                department_prefix=department_prefix,
                id_number=formatted_number
            )
            
            # Add separator if specified and not already in format
            if self.separator and self.separator not in self.id_format:
                parts = [p for p in [company_prefix, location_prefix, department_prefix, formatted_number] if p]
                employee_id = self.separator.join(parts)
            
            # Check if ID already exists (unless duplicates are allowed)
            if self.allow_duplicates or not EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists():
                # No need to update any tracking field - we rely on existing data
                return employee_id
            
            # If ID exists, this shouldn't happen with our logic, but increment attempts
            attempts += 1
        
        raise ValueError(f"Could not generate unique employee ID after {max_attempts} attempts")
    
    def preview_format(self, location=None, department=None):
        """
        Preview what an employee ID would look like with current settings
        
        Returns:
            dict: Preview information including next ID and analysis
        """
        company_prefix = self.get_company_prefix()
        location_prefix = self.get_location_prefix(location)
        department_prefix = self.get_department_prefix(department)
        
        # Get next number for this specific combination
        next_number = self.get_next_number(location, department)
        sample_number = self.format_number(next_number)
        
        preview_id = self.id_format.format(
            company_prefix=company_prefix,
            location_prefix=location_prefix,
            department_prefix=department_prefix,
            id_number=sample_number
        )
        
        # Get analysis for this specific combination
        analysis = self.analyze_existing_employee_ids(location, department)
        
        return {
            'preview_id': preview_id,
            'next_number': next_number,
            'analysis': analysis,
            'prefixes': {
                'company': company_prefix,
                'location': location_prefix,
                'department': department_prefix
            }
        }
    
    def get_stats_by_combination(self):
        """
        Get statistics for all location/department combinations
        """
        from employee.models import EmployeeBasicInformation
        from business_company.models import CompanyLocation, CompanyDepartment
        
        stats = []
        
        # Get all locations for this company
        locations = CompanyLocation.objects.filter(company=self.company)
        departments = CompanyDepartment.objects.filter(company=self.company) if self.use_department_prefix else [None]
        
        if not self.use_location_prefix:
            locations = [None]
        
        for location in locations:
            for department in departments:
                analysis = self.analyze_existing_employee_ids(location, department)
                
                stats.append({
                    'location': location.name if location else 'No Location',
                    'department': department.name if department else 'No Department',
                    'expected_prefix': analysis['expected_prefix'],
                    'max_number': analysis['max_number'],
                    'matching_count': analysis['matching_count'],
                    'next_number': self.get_next_number(location, department)
                })
        
        return stats

    
    def __str__(self):
        preview = self.preview_format()
        return f"{self.company.name} - Employee ID Settings - Next: {preview['preview_id']}"
