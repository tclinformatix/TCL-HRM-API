from django.db import models
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _
from django.core.validators import RegexValidator, MinValueValidator
from django_countries.fields import CountryField
import uuid

# Models for a business company application and models

class Industry(models.Model):
    """Industry classification for companies"""
    name = models.CharField(max_length=100, unique=True,help_text="Enter the name of the industry")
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