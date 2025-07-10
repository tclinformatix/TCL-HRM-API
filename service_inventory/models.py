
from django.db import models
from business_company.models import Company, CompanyLocation,CompanyDepartment
from django.core.validators import MinValueValidator
from employee.models import EmployeeBasicInformation
from django.conf import settings
from django_resized import ResizedImageField
from django.utils import timezone
from django.core.exceptions import ValidationError
from pint import UnitRegistry

# Existing models remain the same...
class Store(models.Model):
    name = models.CharField(max_length=255)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='stores')
    location = models.ForeignKey(CompanyLocation, on_delete=models.CASCADE, related_name='stores')
    
    is_active = models.BooleanField(default=True)
    
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.name} -> {self.company.name} -? {self.location.name}'
    
    class Meta:
        verbose_name = 'Store'
        verbose_name_plural = 'Stores'
        ordering = ['-pk']


class ItemCategory(models.Model):
    
    name=models.CharField(max_length=255, unique=True,primary_key=False,null=False, blank=False)
    description = models.TextField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return self.name
    
    class Meta:
        verbose_name = 'Item Category'
        verbose_name_plural = 'Item Categories'
        ordering = ['-pk']

class ItemSubCategory(models.Model):
    
    name=models.CharField(max_length=255, unique=True,primary_key=False,null=False, blank=False)
    description = models.TextField(null=True, blank=True)
    
    category = models.ForeignKey(ItemCategory, on_delete=models.CASCADE, related_name='subcategories')
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return self.name
    
    class Meta:
        verbose_name = 'Item Sub-Category'
        verbose_name_plural = 'Item Sub-Categories'
        ordering = ['-pk']

class Units(models.Model):
    name=models.CharField(max_length=255, unique=True, primary_key=False, null=True, blank=True)
    symbol=models.CharField(max_length=50, unique=True, primary_key=False, null=True, blank=True)
    scale  = models.FloatField(help_text="Scale factor relative to Pint’s base unit", default=1.0)
    
    def __str__(self):
        return f'{self.name} ({self.symbol}) - Scale: {self.scale}'
    
    class Meta:
        verbose_name = 'Unit'
        verbose_name_plural = 'Units'
        ordering = ['name']
class Item(models.Model):
    
    name = models.CharField(max_length=255, unique=True, primary_key=False, null=False, blank=False)
    description = models.TextField(null=True, blank=True)
    unit=models.ForeignKey(Units, on_delete=models.CASCADE, related_name='items', null=False, blank=False)
    
    category = models.ForeignKey(ItemCategory, on_delete=models.CASCADE, related_name='materials')
    subcategory = models.ForeignKey(ItemSubCategory, on_delete=models.CASCADE, related_name='materials', null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"{self.name} - {self.category.name} - {self.subcategory.name if self.subcategory else ''} - Unit: {self.unit.name}"
    
    class Meta:
        verbose_name = 'Item'
        verbose_name_plural = 'Items'
        ordering = ['-pk']