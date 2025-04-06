from django.db import models
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _
from django.core.validators import RegexValidator, MinValueValidator
import uuid


class Industry(models.Model):
    """Industry classification for companies"""
    name = models.CharField(max_length=100, unique=True,help_text="Enter the name of the industry")
    description = models.TextField(blank=True)
    
    class Meta:
        verbose_name_plural = "Industries"
    
    def __str__(self):
        return self.name

class CompanyType(models.Model):
    """Type of company (e.g., LLC, Corporation)"""
    name = models.CharField(max_length=100, unique=True,help_text="Enter the type of the company")
    description = models.TextField(blank=True)
    
    class Meta:
        verbose_name_plural = "Company Types"
    
    def __str__(self):
        return self.name

def getCompanyLogoPath(instance, filename):
    """Generate file path for company logo"""
    return f'company_logos/{instance.name}/{filename}'

class Company(models.Model):
    """Main company model"""
    # Basic information
    name = models.CharField(max_length=255)
    trading_name = models.CharField(max_length=255, blank=True, help_text="DBA (Doing Business As) name if different from legal name")
    logo = models.ImageField(upload_to=getCompanyLogoPath   , null=True, blank=True)
    
    # Registration details
    registration_number = models.CharField(max_length=50, blank=True)
    tax_id = models.CharField(max_length=50, blank=True, help_text="Tax identification number")
    company_type = models.ForeignKey(CompanyType, on_delete=models.SET_NULL, null=True, blank=True)
    date_established = models.DateField(null=True, blank=True)
    
    # Business details
    industries = models.ManyToManyField(Industry, blank=True)
    description = models.TextField(blank=True)
    mission_statement = models.TextField(blank=True)
    vision = models.TextField(blank=True)
    tagline=models.TextField(blank=True, help_text="A short, catchy phrase that summarizes the company")
    
    # Web presence
    website = models.URLField(blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    # Meta data
    is_active = models.BooleanField(default=True)
    
    class Meta:
        verbose_name_plural = "Companies"
    
    def __str__(self):
        return self.name