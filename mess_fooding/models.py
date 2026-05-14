from django.db import models
from business_company.models import Company,CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import PayPeriod
from django.core.validators import MinValueValidator

# Create your models here.
class MessFooding(models.Model):

    company = models.ForeignKey(Company,on_delete=models.PROTECT,related_name='mess_fooding')
    location = models.ForeignKey(CompanyLocation,on_delete=models.PROTECT,related_name='mess_fooding')

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Mess Fooding"

    def __str__(self):
        return f"Mess Fooding for the company: {self.company.name}, location: {self.location.name}"
    

class MessFoodingHeader(models.Model):

    STATUS_CHOICES = [
        ('DRAFT','Draft'),
        ('SUBMITTED','Submitted'),
        ('FINALIZED','Finalized'),
        ('COLLECTED','Collected')
    ]

    mess_fooding = models.ForeignKey(MessFooding,on_delete=models.PROTECT,related_name='mess_fooding_header')
    pay_period = models.ForeignKey(PayPeriod,on_delete=models.PROTECT,related_name='mess_fooding_header')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,default='DRAFT')

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Header"

    def __str__(self):
        return f"Mess Fooding Header for the pay period: {self.pay_period.period_name}"
    

class MessFoodingCredited(models.Model):

    mess_fooding_header = models.ForeignKey(MessFoodingHeader,on_delete=models.CASCADE,related_name='mess_fooding_credited')
    date = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Credited"

    def __str__(self):
        return f"{self.date} - {self.amount}"
    
class MessFoodingDebited(models.Model):

    mess_fooding_header = models.ForeignKey(MessFoodingHeader,on_delete=models.CASCADE,related_name='mess_fooding_debited',null=True,blank=True)
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.PROTECT,related_name='mess_fooding_debited')
    date = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Debited"

    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()}({self.employee.employee_id}) - ({self.date})Amount: {self.amount}"
    
