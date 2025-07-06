from django.db import models
from business_company.models import Company,CompanyDepartment 
# Create your models here.

class JobPosting(models.Model):
    
    JOB_TYPE_CHOICES = (
        ('full_time', 'Full Time'),
        ('part_time', 'Part Time'),
    )
    JOB_SITE_CHOICES = (
        ('on_site', 'On-site'),
        ('remote', 'Remote'),
        ('hybrid', 'Hybrid'),
    )
    
    company = models.ForeignKey(Company, on_delete=models.SET_NULL, null=True, blank=True)
    department = models.ForeignKey(CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True)
    office_location = models.CharField(max_length=255, null=True, blank=True)
    
    title = models.CharField(max_length=255,null=False, blank=False)
    description = models.TextField(null=False, blank=False)
    
    job_type = models.CharField(max_length=20, choices=JOB_TYPE_CHOICES, default='full_time')
    job_site = models.CharField(max_length=20, choices=JOB_SITE_CHOICES, default='on_site')
    
    class Meta:
        verbose_name = 'Job Posting'
        verbose_name_plural = 'Job Postings'
        ordering = ['-id']
    
    def __str__(self):
        return f"{self.title} at {self.company.name if self.company else 'No Company'}"


