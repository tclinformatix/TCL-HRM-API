from django.db import models
from business_company.models import Company,CompanyLocation
from django.core.validators import MinValueValidator
from employee.models import EmployeeBasicInformation
from django.conf import settings
from django_resized import ResizedImageField

# Create your models here.

class Store(models.Model):
    name=models.CharField(max_length=255)
    company=models.ForeignKey(Company,on_delete=models.CASCADE,related_name='stores')
    location=models.ForeignKey(CompanyLocation,on_delete=models.CASCADE,related_name='stores')
    is_active=models.BooleanField(default=True)
    created_at=models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.name}'
    class Meta:
        verbose_name='Store'
        verbose_name_plural='Stores'

class Category(models.Model):
   
    name=models.CharField(max_length=255)
    description=models.TextField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        verbose_name='Category'
        verbose_name_plural='Categories'
        ordering=['name']

    def __str__(self):
        return self.name
    

def getItemImagePath(instance, filename):
    return f'Item/Item_image/{filename}'
class Item(models.Model):
    
    name=models.CharField(max_length=255)
    store=models.ForeignKey(Store,on_delete=models.CASCADE,related_name='item',null=True,blank=True)
    description=models.TextField(blank=True)
    category=models.ForeignKey(Category,on_delete=models.CASCADE,related_name='items')
    image=ResizedImageField(upload_to=getItemImagePath,null=True,blank=True)
    brand=models.CharField(max_length=255,blank=True)
    model=models.CharField(max_length=255,blank=True)
    serial_number=models.CharField(max_length=255,blank=True)
    purchase_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    purchase_date=models.DateField(null=True,blank=True)
    total_quantity=models.PositiveIntegerField(validators=[MinValueValidator(0)])
    quantity_available = models.PositiveIntegerField(validators=[MinValueValidator(0)])
    is_active=models.BooleanField(default=True)
    created_at=models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name='Item'
        verbose_name_plural='Items'

    def __str__(self):
        return self.name
    
    def save(self, *args, **kwargs):
        # Ensure quantity_available doesn't exceed quantity_total
        if self.quantity_available > self.total_quantity:
            self.quantity_available = self.total_quantity
        super().save(*args, **kwargs)
    
    
class ItemRequest(models.Model):

    STATUS_CHOICES=[
        ('pending','PENDING'),
        ('rejected','REJECTED'),
        ('approved','APPROVED')
    ]

    PRIORITY_CHOICES=[
        ('low','LOW'),
        ('medium','MEDIUM'),
        ('high','HIGH'),
        ('urgent','URGENT')
    ]

    employee=models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='employee_item_requests')
    location=models.ForeignKey(CompanyLocation,on_delete=models.CASCADE,related_name='employee_item_location',null=True,blank=True)
    item=models.ForeignKey(Item,on_delete=models.CASCADE,related_name='item_requests')  # Removed default=True
    requested_date=models.DateField(auto_now_add=True,null=True,blank=True)
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,null=True,blank=True, default='pending')
    quantity=models.PositiveIntegerField(default=1)  # Changed from CharField to PositiveIntegerField

    class Meta:
        verbose_name='Item Request'
        verbose_name_plural='Item Requests'
        ordering = ['-requested_date']

    def __str__(self):
        return f'{self.employee} requested for {self.item} on {self.requested_date}'
    
    @property
    def store(self):
        """Helper property to get store through item"""
        return self.item.store
    

class ItemAssignment(models.Model):
    STATUS_CHOICES = [
        ('assigned', 'ASSIGNED'),
        ('lost', 'LOST'),
        ('damaged', 'DAMAGED')
    ]
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='item_assignments')
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='assignments')
    item_request = models.ForeignKey(ItemRequest, on_delete=models.CASCADE, related_name='assignments')
    quantity_assigned = models.PositiveIntegerField()
    assigned_date = models.DateTimeField(auto_now_add=True)
    return_date = models.DateTimeField(null=True, blank=True) 
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    notes = models.TextField(blank=True)
    
    class Meta:
        verbose_name = 'Item Assignment'
        verbose_name_plural = 'Item Assignments'
        ordering = ['-assigned_date']
    
    def __str__(self):
        return f"{self.employee.employee_full_name()} - {self.item.name} - {self.quantity_assigned} units"

    @property
    def request_location(self):
        """Get location from the original request"""
        return self.item_request.location
    
    @property
    def employee_location(self):
        """Get employee's current working location"""
        return self.employee.employee_working_location
    
    @property
    def item_location(self):
        """Get item's store location"""
        return self.item.store.location if self.item.store else None
    
    @property
    def is_cross_location_assignment(self):
        """Check if request location differs from item location"""
        if self.request_location and self.item_location:
            return self.request_location != self.item_location
        return False
    
    @property
    def location_summary(self):
        """Get formatted location information for display"""
        req_loc = self.request_location.name if self.request_location else "Unknown"
        item_loc = self.item_location.name if self.item_location else "Unknown"
        emp_loc = self.employee_location.name if self.employee_location else "Unknown"
        
        if self.is_cross_location_assignment:
            return f"Cross-location: Requested at {req_loc}, Item from {item_loc}, Employee at {emp_loc}"
        else:
            return f"Same location: {req_loc}"