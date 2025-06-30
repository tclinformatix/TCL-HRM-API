
from django.db import models
from business_company.models import Company, CompanyLocation,CompanyDepartment
from django.core.validators import MinValueValidator
from employee.models import EmployeeBasicInformation
from django.conf import settings
from django_resized import ResizedImageField
from django.utils import timezone
from django.core.exceptions import ValidationError

# Existing models remain the same...
class Store(models.Model):
    name = models.CharField(max_length=255)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='stores')
    location = models.ForeignKey(CompanyLocation, on_delete=models.CASCADE, related_name='stores')
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.name}'
    
    class Meta:
        verbose_name = 'Store'
        verbose_name_plural = 'Stores'

class Category(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = 'Category'
        verbose_name_plural = 'Categories'
        ordering = ['name']

    def __str__(self):
        return self.name

def getItemImagePath(instance, filename):
    return f'Item/Item_image/{filename}'

class Item(models.Model):
    name = models.CharField(max_length=255)
    store = models.ForeignKey(Store, on_delete=models.CASCADE, related_name='item', null=True, blank=True)
    description = models.TextField(blank=True)
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name='items')
    image = ResizedImageField(upload_to=getItemImagePath, null=True, blank=True)
    brand = models.CharField(max_length=255, blank=True)
    model = models.CharField(max_length=255, blank=True)
    serial_number = models.CharField(max_length=255, blank=True)
    purchase_price = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    purchase_date = models.DateField(null=True, blank=True)
    total_quantity = models.PositiveIntegerField(validators=[MinValueValidator(0)])
    quantity_available = models.PositiveIntegerField(validators=[MinValueValidator(0)])
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Item'
        verbose_name_plural = 'Items'

    def __str__(self):
        return self.name
    
    def save(self, *args, **kwargs):
        # Ensure quantity_available doesn't exceed total_quantity
        if self.quantity_available > self.total_quantity:
            self.quantity_available = self.total_quantity
        super().save(*args, **kwargs)

class ItemRequest(models.Model):
    STATUS_CHOICES = [
        ('pending', 'PENDING'),
        ('rejected', 'REJECTED'),
        ('approved', 'APPROVED')
    ]

    PRIORITY_CHOICES = [
        ('low', 'LOW'),
        ('medium', 'MEDIUM'),
        ('high', 'HIGH'),
        ('urgent', 'URGENT')
    ]

    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='employee_item_requests')
    location = models.ForeignKey(CompanyLocation, on_delete=models.CASCADE, related_name='employee_item_location', null=True, blank=True)
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='item_requests')
    requested_date = models.DateField(auto_now_add=True)
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, null=True, blank=True, default='pending')
    quantity = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = 'Item Request'
        verbose_name_plural = 'Item Requests'
        ordering = ['-requested_date']

    def __str__(self):
        return f'{self.employee} requested for {self.item} on {self.requested_date}'
    
    @property
    def store(self):
        """Helper property to get store through item"""
        return self.item.store

class DepartmentItemRequest(models.Model):
    STATUS_CHOICES = [
        ('pending', 'PENDING'),
        ('approved', 'APPROVED'),
        ('rejected', 'REJECTED')
    ]

    PRIORITY_CHOICES = [
            ('low', 'LOW'),
            ('medium', 'MEDIUM'),
            ('high', 'HIGH'),
            ('urgent', 'URGENT')
        ]
    department = models.ForeignKey(
        CompanyDepartment, 
        on_delete=models.CASCADE, 
        related_name='department_item_requests'
    )
    item = models.ForeignKey(
        Item, 
        on_delete=models.CASCADE, 
        related_name='department_requests'
    )
    requested_by = models.ForeignKey(
        EmployeeBasicInformation, 
        on_delete=models.CASCADE, 
        related_name='department_requests_made',
        help_text="Employee who made the request on behalf of the department"
    )

    # Request details
    quantity_requested = models.PositiveIntegerField(
        validators=[MinValueValidator(1)],
        help_text="Number of items requested"
    )

    
    # Dates
    requested_date = models.DateTimeField(auto_now_add=True)
    expected_usage_date = models.DateField(
        null=True, 
        blank=True,
        help_text="When the department expects to use these items"
    )

     # Classification
    priority = models.CharField(
        max_length=20, 
        choices=PRIORITY_CHOICES, 
        default='medium'
    )
    status = models.CharField(
        max_length=20, 
        choices=STATUS_CHOICES, 
        default='pending'
    )
    
    # Additional information
    usage_description = models.TextField(
        blank=True,
        help_text="How the department plans to use these items"
    )
    budget_code = models.CharField(
        max_length=50, 
        blank=True,
        help_text="Budget or cost center code for this request"
    )
    
    # Administrative fields
    notes = models.TextField(blank=True)
    rejection_reason = models.TextField(
        blank=True,
        help_text="Reason for rejection if status is rejected"
    )
    admin_notes = models.TextField(
        blank=True,
        help_text="Internal notes for administrators"
    )
    
    # Tracking
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Department Item Request'
        verbose_name_plural = 'Department Item Requests'
        ordering = ['-requested_date', '-priority']
        indexes = [
            models.Index(fields=['status', 'priority']),
            models.Index(fields=['department', 'requested_date']),
            models.Index(fields=['item', 'status']),
        ]

    def __str__(self):
        return f"{self.department.name} - {self.item.name} ({self.quantity_requested} units) - {self.get_status_display()}"

    def clean(self):
        """Validate the model fields"""
        if self.quantity_approved > self.quantity_requested:
            raise ValidationError("Approved quantity cannot exceed requested quantity")
        
        if self.expected_usage_date and self.expected_usage_date < timezone.now().date():
            raise ValidationError("Expected usage date cannot be in the past")
        
        if self.status == 'approved' and self.quantity_approved == 0:
            raise ValidationError("Approved requests must have quantity_approved > 0")

    def save(self, *args, **kwargs):
        self.clean()
        
        # Auto-set dates based on status changes
        if self.pk:  # If updating existing record
            old_instance = DepartmentItemRequest.objects.get(pk=self.pk)
            if old_instance.status != self.status:
                if self.status in ['approved', 'rejected']:
                    self.approved_date = timezone.now()
        super().save(*args, **kwargs)

    @property
    def is_pending(self):
        """Check if request is still pending"""
        return self.status == 'pending'
    
    
    @property
    def approval_percentage(self):
        """Calculate what percentage of the request was approved"""
        if self.quantity_requested == 0:
            return 0
        return (self.quantity_approved / self.quantity_requested) * 100
    
    @property
    def days_pending(self):
        """Calculate how many days the request has been pending"""
        if self.status == 'pending':
            return (timezone.now().date() - self.requested_date.date()).days
        return 0
    
    @property
    def store(self):
        """Helper property to get store through item"""
        return self.item.store if self.item else None


class ItemAssignment(models.Model):
    STATUS_CHOICES = [
        ('assigned', 'ASSIGNED'),
        ('returned', 'RETURNED'),  # Added returned status
        ('lost', 'LOST'),
        ('damaged', 'DAMAGED')
    ]
    
    RETURN_CONDITION_CHOICES = [
        ('good', 'GOOD CONDITION'),
        ('damaged', 'DAMAGED'),
        ('lost', 'LOST'),
        ('partial', 'PARTIAL RETURN')
    ]
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='item_assignments')
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='assignments')
    item_request = models.ForeignKey(ItemRequest, on_delete=models.CASCADE, related_name='assignments')
    quantity_assigned = models.PositiveIntegerField()
    quantity_returned = models.PositiveIntegerField(default=0) 
    assigned_date = models.DateTimeField(auto_now_add=True)
    return_date = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='assigned')
    return_condition = models.CharField(max_length=20, choices=RETURN_CONDITION_CHOICES, null=True, blank=True)  # Condition of returned items
    return_reason = models.TextField(blank=True)  # Reason for return
    notes = models.TextField(blank=True)
    
    class Meta:
        verbose_name = 'Item Assignment'
        verbose_name_plural = 'Item Assignments'
        ordering = ['-assigned_date']
    
    def __str__(self):
        return f"{self.employee.employee_full_name()} - {self.item.name} - {self.quantity_assigned} units"

