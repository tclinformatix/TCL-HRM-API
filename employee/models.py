from django.contrib.postgres.fields import ArrayField
from django.db import models
from django_resized import ResizedImageField
from business_company.models import *
from attendance.models import WorkShift
import datetime
from multiselectfield import MultiSelectField

# Create your models here.
def getEmployeePicturePath(instance, filename):
    return f'employee_photos/{instance.employee_id}/{filename}'
class EmployeeBasicInformation(models.Model):
    
    EMPLOYMENT_STATUS_CHOICE_LIST = (
        ('Active', 'Active'),
        ('Inactive', 'Inactive'),
        ('On Leave', 'On Leave'),
        ('Resigned', 'Resigned'),
        ('Terminated', 'Terminated'),
        ('Retired', 'Retired'),
    )

    # Use 'employee_id' as the actual field name and primary key
    employee_id = models.CharField(
        max_length=20,
        null=False,
        blank=False,
        primary_key=True,
        verbose_name="Employee ID"
    )
    employee_first_name = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="First Name"
    )
    employee_middle_name = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Middle Name"
    )
    employee_last_name = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        verbose_name="Last Name"
    )
    
    employee_company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="Employee Company"
    )
    
    employee_appointment_location = models.ForeignKey(
        CompanyLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="employee_appointment_location",
        verbose_name="Employee Appointment Location"
    )
    
    employee_working_location = models.ForeignKey(
        CompanyLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="employee_working_location",
        verbose_name="Working Location"
    )

    employee_salary_location = models.ForeignKey(
        CompanyLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="employee_salary_location",
        verbose_name="Salary Location"
    )
    
    employee_department = models.ForeignKey(
        CompanyDepartment,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="Department"
    )
    employee_designation = models.ForeignKey(
        Designation,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name="Designation"
    )
    
    employee_status = models.CharField(
        max_length=20,
        choices=EMPLOYMENT_STATUS_CHOICE_LIST,
        default='Active',
        null=False,
        blank=False,
        verbose_name="Employment Status"
    )
    employee_photo = ResizedImageField(
        upload_to=getEmployeePicturePath,
        null=True,
        blank=True,
        verbose_name="Employee Photo"
    )
    
    employee_hiring_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Hiring Date"
    )
    
    employee_joining_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Joining Date"
    )
    employee_termination_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Termination Date"
    )
    employee_resigned_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Resignation Date"
    )

    employee_retired_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Retired Date"
    )

    employee_inactive_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Inactive Date"
    )

    # ── Search columns ───────────────────────────────────────────────────────
    # Maintained entirely by a BEFORE INSERT/UPDATE trigger (see employee
    # migration 0039), never by application code. A trigger rather than a
    # save() hook because employees arrive through bulk_create, bulk_update,
    # queryset .update(), the admin, the bulk-upload importer and external
    # scripts — a Python-side hook would miss most of those and leave rows
    # silently unsearchable.
    #
    # Whatever the ORM writes here is overwritten by the trigger; the fields
    # exist so queries can filter on the indexed columns.
    search_full_name = models.TextField(
        null=True,
        blank=True,
        editable=False,
        verbose_name="Search: Normalised Full Name",
    )
    # soundex() of each name word, so "toton" finds "Tutan". Trigram
    # similarity cannot do this — the two share no trigram at all.
    search_phonetic = ArrayField(
        models.TextField(),
        default=list,
        blank=True,
        editable=False,
        verbose_name="Search: Phonetic Codes",
    )

    class Meta:
        verbose_name = "Employee Basic Information"
        verbose_name_plural = "Employee Basic Information"
        ordering = ['-employee_id']
    
    def employee_full_name(self):
        name_parts = [
            self.employee_first_name,
            self.employee_middle_name,
            self.employee_last_name
        ]
        # Handle None, empty strings, NaN, and convert to string
        valid_parts = []
        for part in name_parts:
            if part is not None and str(part).strip() and str(part).lower() != 'nan':
                valid_parts.append(str(part).strip())
        
        return " ".join(valid_parts)
    
    def employee_formatted_name(self):
        name_parts = [
            self.employee_id,
            self.employee_first_name,
            self.employee_middle_name,
            self.employee_last_name
        ]
        return " ".join(part for part in name_parts if part)

    def __str__(self):
        return self.employee_id


class EmployeePersonalInformation(models.Model):
    
    GENDER_CHOICE_LIST = (
        ('male','Male'),
        ('female','Female'),
        ('other','Other'),
        ('prefer_not_to_say','Prefer Not to Say'),
    )
    
    MARITAL_STATUS_CHOICE_LIST = (
        ('Single', 'Single'),
        ('Married', 'Married'),
        ('Divorced', 'Divorced'),
        ('Widowed', 'Widowed'),
        ('Widower', 'Widower'),
        
    )

    RELIGION_LIST = (
        ('Islam','Islam'),
        ('Hinduism','Hinduism'),
        ('Christian','Christian'),
        ('Buddhism','Buddhism')
        
    )
    
    BLOOD_GROUP_CHOICE_LIST = (
        ('A+', 'A+'),
        ('A-', 'A-'),
        ('B+', 'B+'),
        ('B-', 'B-'),
        ('AB+', 'AB+'),
        ('AB-', 'AB-'),
        ('O+', 'O+'),
        ('O-', 'O-'),
    )
    
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    employee_gender=models.CharField(max_length=20, choices=GENDER_CHOICE_LIST, default='male', null=False, blank=False, verbose_name="Employee Gender")
    employee_fathers_name = models.CharField(max_length=100, null=False, blank=False, verbose_name="Employee Fathers Name")
    employee_mothers_name = models.CharField(max_length=100, null=False, blank=False, verbose_name="Employee Mothers Name")
    employee_marital_status = models.CharField(max_length=20, choices=MARITAL_STATUS_CHOICE_LIST, default='Single', null=False, blank=False, verbose_name="Employee Marital Status")
    employee_spouse_name = models.CharField(max_length=100, null=True, blank=True, verbose_name="Employee Spouse Name")
    employee_blood_group = models.CharField(max_length=5, choices=BLOOD_GROUP_CHOICE_LIST, null=True, blank=True, verbose_name="Employee Blood Group")
    employee_religion = models.CharField(max_length=20, choices=RELIGION_LIST, default='Islam',null=True, blank=True, verbose_name="Employee Religion")
    employee_date_of_birth = models.DateField(null=False, blank=False, verbose_name="Employee Date of Birth")
    
    class Meta:
        verbose_name = 'Employee Personal Information'
        verbose_name_plural = 'Employee Personal Information'
        
    def __str__(self):
        return str(self.employee_id.employee_id)

def getEmployeeDocumentPath(instance,filename):
    return f'emloyee_documents/educational_certificates/{instance.employee_id}/{filename}'
class EmployeeEducationalInformation(models.Model):
    
    EDUCATIONAL_QUALIFICATION_CHOICE_LIST = (
        ('PSC','PSC'),
        ('JSC','JSC'),
        ('SSC', 'SSC'),
        ('HSC', 'HSC'),
        ('Diploma', 'Diploma'),
        ('Bachelor', 'Bachelor'),
        ('Master', 'Master'),
        ('PhD', 'PhD'),
    )
    
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    employee_highest_achieved_degree = models.CharField(max_length=20, choices=EDUCATIONAL_QUALIFICATION_CHOICE_LIST, default='Bachelor', null=False, blank=False, verbose_name="Employee Highest Achieved Degree")
    employee_highest_achieving_institution_name = models.CharField(max_length=100, null=False, blank=False,verbose_name="Employee Highest Achieving Institution Name")
    employee_jsc_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee JSC Certificate",null=True,blank=True)
    employee_psc_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee PSC Certificate",null=True,blank=True)
    employee_ssc_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee SSC Certificate",null=True,blank=True)
    employee_hsc_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee HSC Certificate",null=True,blank=True)
    employee_diploma_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee Diploma Certificate",null=True,blank=True)
    employee_bachelor_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee Bachelor Certificate",null=True,blank=True)
    employee_master_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee Master Certificate",null=True,blank=True)
    employee_phd_certificate = models.FileField(upload_to=getEmployeeDocumentPath, verbose_name="Employee PhD Certificate",null=True,blank=True)

    class Meta:
        verbose_name = 'Employee Educational Information'
        verbose_name_plural = 'Employee Educational Information'
    
    def __str__(self):
        return str(self.employee_id.employee_id)


def getEmployeeWorkDocumentPath(instance,filename):
    return f'emloyee_documents/work_certificates/{instance.employee_id}/{filename}'
class EmployeeWorkExperience(models.Model):
    
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    employee_previous_organization_name = models.CharField(max_length=100, null=True, blank=True, verbose_name="Employee_Previous_Organization_Name")
    employee_previous_organization_designation = models.CharField(max_length=100, null=True, blank=True, verbose_name="Employee Previous Organization Designation")
    employee_previous_organization_joining_date = models.DateField(null=True, blank=True, verbose_name="Employee Previous Organization Joining Date")
    employee_previous_organization_leaving_date = models.DateField(null=True, blank=True, verbose_name="Employee Previous Organization Leaving Date")
    employee_previous_organization_experience_certificate = models.FileField(upload_to=getEmployeeWorkDocumentPath, verbose_name="Employee Previous Organization Experience Certificate",null=True,blank=True)
    
    class Meta:
        verbose_name = 'Employee Work Experience'
        verbose_name_plural = 'Employee Work Experience'
    
    def __str__(self):
        return str(self.employee_id.employee_id)

def getEmployeeOtherDocumentPath(instance,filename):
    return f'emloyee_documents/other_documents/{instance.employee_id}/{filename}'
class EmployeeAdditionalDocuments(models.Model):

    employee_id=models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    document=models.FileField(upload_to=getEmployeeOtherDocumentPath,null=False,verbose_name="Employee Other Documents")

    class Meta:
        verbose_name='Employee Additional Document'
        verbose_name_plural='Employee Additional Documents'

    def __str__(self):
        return f"{self.employee_id.employee_full_name()} - {self.document.name}"

def getEmployeeNationalityDocumentPath(instance,filename):
    return f'emloyee_documents/nationality_documents/{instance.employee_id}/{filename}'
def getEmployeeNationalIDDocumentPath(instance,filename):
    return f'emloyee_documents/national_id/{instance.employee_id}/{filename}'
def getEmployeePassportDocumentPath(instance,filename):
    return f'emloyee_documents/passport/{instance.employee_id}/{filename}'


class EmployeeNationalityInformation(models.Model):
    
    NATIONALITY_CHOICE_LIST = (
        ('Bangladeshi', 'Bangladeshi'),
        ('Indian', 'Indian'),
        ('Emirati', 'Emirati'),
        ('Nepali', 'Nepali'),
        ('Bhutanese', 'Bhutanese'),
        ('Sri Lankan', 'Sri Lankan'),
        ('Pakistani', 'Pakistani'),
        ('Afghani', 'Afghani'),
        ('Other', 'Other'),
    )
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    employee_nationality=models.CharField(max_length=20, choices=NATIONALITY_CHOICE_LIST, default='Bangladeshi', null=False, blank=False, verbose_name="Employee Nationality")
    employee_national_id = models.CharField(max_length=20, null=True, blank=True, verbose_name="Employee National Identification number")
    employee_national_id_scanned_copy = models.FileField(upload_to=getEmployeeNationalIDDocumentPath, verbose_name="Employee National ID Scanned Copy",null=True,blank=True)
    employee_passport_number = models.CharField(max_length=30, null=True, blank=True, verbose_name="Employee Passport Number")
    employee_passport_scanned_copy = models.FileField(upload_to=getEmployeePassportDocumentPath, verbose_name="Employee Passport Scanned Copy",null=True,blank=True)
    employe_ssn=models.CharField(max_length=20, null=True, blank=True, verbose_name="Employee Social Security Number")
    employee_birth_certificate_number = models.CharField(max_length=30, null=True, blank=True, verbose_name="Employee Birth Certificate Number")
    employee_other_nationality_document = models.FileField(upload_to=getEmployeeNationalityDocumentPath, verbose_name="Employee Other Nationality Document",null=True,blank=True)
    
    class Meta:
        verbose_name = 'Employee Nationality Information'
        verbose_name_plural = 'Employee Nationality Information'
    
    def __str__(self):
        return str(self.employee_id.employee_id)
    
    
class EmployeeContactInformation(models.Model):
    
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    employee_personal_contact_no = models.CharField(max_length=20, null=False, blank=False, verbose_name="Employee Personal Contact")
    employee_alternative_contact_no = models.CharField(max_length=20, null=True, blank=True, verbose_name="Employee Alternative Contact")
    employee_office_contact_no = models.CharField(max_length=20, null=True, blank=True, verbose_name="Employee Office Contact")
    employee_personal_email = models.EmailField(null=False, blank=False, verbose_name="Employee Email")
    employee_office_email=models.EmailField(null=True, blank=True, verbose_name="Employee Office Email")
    employee_present_address=models.TextField(null=False, blank=False, verbose_name="Employee Present Address")
    employee_permanent_address=models.TextField(null=False, blank=False, verbose_name="Employee Permanent Address")
    
    class Meta:
        verbose_name = 'Employee Contact Information'
        verbose_name_plural = 'Employee Contact Information'
    
    def __str__(self):
        return str(self.employee_id.employee_id)
    

class EmployeeEmergencyContactInformation(models.Model):
    
    RELATIONSHIP_CHOICE_LIST = (
        ('Father', 'Father'),
        ('Mother', 'Mother'),
        ('Brother', 'Brother'),
        ('Sister', 'Sister'),
        ('Spouse', 'Spouse'),
        ('Friend', 'Friend'),
        ('Others', 'Others'),
    )
    
    employee_id = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE)
    employee_emergency_contact_name = models.CharField(max_length=100, null=False, blank=False, verbose_name="Emergency Contact Name")
    employee_emergency_contact_relationship = models.CharField(max_length=20, choices=RELATIONSHIP_CHOICE_LIST, default='Others', null=False, blank=False, verbose_name="Emergency Contact Relationship")
    employee_emergency_contact_no = models.CharField(max_length=20, null=False, blank=False, verbose_name="Emergency Contact Number")
    employee_emergency_contact_address = models.TextField(null=True, blank=True, verbose_name="Emergency Contact Address")
    
    class Meta:
        verbose_name = 'Employee Emergency Contact Information'
        verbose_name_plural = 'Employee Emergency Contact Information'
    
    def __str__(self):
        return str(self.employee_id.employee_id)

    
class EmployeeMedicalHistory(models.Model):
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    asthma_history=models.BooleanField(null=False,blank=False,default=False)
    diabetes_history=models.BooleanField(null=False,blank=False,default=False)
    heart_disease_history=models.BooleanField(null=False,blank=False,default=False)
    epilepsy_history=models.BooleanField(null=False,blank=False,default=False)
    kidney_disease_history=models.BooleanField(null=False,blank=False,default=False)
    blood_pressure_history=models.BooleanField(null=False,blank=False,default=False)
    allergy_history=models.TextField(null=True,blank=True)
    
    class Meta:
        verbose_name = 'Employee Medical History'
        verbose_name_plural = 'Employee Medical History'
    
    def __str__(self):
        return str(self.employee_id.employee_id)

class EmployeePoliceCaseInformation(models.Model):
    
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    police_case_history=models.BooleanField(null=False,blank=False,default=False)
    police_case_description=models.TextField(null=True,blank=True)
    
    class Meta:
        verbose_name = 'Employee Police Case Information'
        verbose_name_plural = 'Employee Police Case Information'
    
    def __str__(self):
        return str(self.employee_id.employee_id)

def getEmployeeBankDocumentPath(instance, filename):
    return f'employee_documents/{instance.employee_id_id}/bank/{filename}'

class EmployeeBankInformation(models.Model):
    
    ACCOUNT_TYPE=(
        ('Savings', 'Savings'),
        ('Salary', 'Salary'),
        ('Joint', 'Joint'),
        ('Business', 'Business'),
        ('Corporate', 'Corporate'),
        ('NRI', 'NRI'),
        ('Student', 'Student'),
        ('Zero Balance', 'Zero Balance'),
        ('Recurring Deposit', 'Recurring Deposit'),
        ('Current', 'Current'),
        ('Fixed Deposit', 'Fixed Deposit'),
        ('Recurring Deposit', 'Recurring Deposit'),
    )
    
    employee_id = models.OneToOneField(EmployeeBasicInformation, on_delete=models.CASCADE)
    bank_name=models.CharField(max_length=100,null=True,blank=True,verbose_name="Bank Name")
    branch_name=models.CharField(max_length=100,null=True,blank=True,verbose_name="Branch Name")
    bank_address=models.TextField(null=True,blank=True,verbose_name="Bank Address")
    
    account_holder_name=models.CharField(max_length=100,null=True,blank=True,verbose_name="Account Holder Name")
    account_number=models.CharField(max_length=50,null=True,blank=True,verbose_name="Account Number")
    account_type=models.CharField(max_length=20,choices=ACCOUNT_TYPE,default='Salary',verbose_name="Account Type")
    # Optional; uploaded with the Add Employee form.
    bank_document=models.FileField(upload_to=getEmployeeBankDocumentPath,null=True,blank=True,max_length=255,verbose_name="Bank Document")
    
    class Meta:
        verbose_name = 'Employee Bank Information'
        verbose_name_plural = 'Employee Bank Information'
    
    def __str__(self):
        return str(self.employee_id.employee_id)


class EmployeeWorkSchedule(models.Model):
    """
    This model is for storing employee work schedule information
    """
    employee=models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name="employee_work_schedule")
    workshift=models.ForeignKey(WorkShift,on_delete=models.CASCADE,blank=True,null=True)
    effective_from=models.DateField(blank=True,null=True)
    effective_to=models.DateField(blank=True,null=True)
    is_current=models.BooleanField(default=False)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.employee} - {self.workshift.name} ({self.effective_from} to {self.effective_to})"
    class Meta:
        verbose_name="Employee Work Schedule"
        verbose_name_plural="Employee Work Schedules"



from django.conf import settings
from datetime import date, timedelta

def getResignationDocumentPath(instance, filename):
    return f'employee_documents/resignation/{instance.employee.employee_id}/{filename}'
def getTerminationDocumentPath(instance, filename):
    return f'employee_documents/termination/{instance.employee.employee_id}/{filename}'


# Common status choices for all termination models
STATUS_CHOICES = (
    ('draft', 'Draft'),
    ('pending', 'Pending'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('cancelled', 'Cancelled'),
)

class CompanyResignationPolicySettings(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE,related_name='company_resignation_policy_settings')
    description = models.TextField(null=True,blank=True)
    notice_period_name = models.CharField(max_length=30,null=False,blank=False)
    notice_period_days = models.PositiveIntegerField(null=False,blank=False,default=30)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Company Resignation Policy Setting"
        verbose_name_plural = "Company Resignation Policy Settings"
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.company.name} - {self.notice_period_name} - {self.notice_period_days}"

class EmployeeResignation(models.Model):
    """
    Employee self-initiated resignation
    """
    RESIGNATION_REASONS = (
        ('better_opportunity', 'Better Opportunity'),
        ('personal_reasons', 'Personal Reasons'),
        ('family_reasons', 'Family Reasons'),
        ('health_issues', 'Health Issues'),
        ('relocation', 'Relocation'),
        ('career_change', 'Career Change'),
        ('work_environment', 'Work Environment'),
        ('compensation_issues', 'Compensation Issues'),
        ('work_life_balance', 'Work-Life Balance'),
        ('retirement', 'Retirement'),
        ('other', 'Other'),
    )
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE)
    resignation_reason = models.CharField(max_length=30, choices=RESIGNATION_REASONS)
    reason_details = models.TextField(null=True, blank=True)
    
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='initiated')
    submission_date = models.DateField(default=date.today)
    
    # Notice Period Management
    notice_period_type = models.ForeignKey(CompanyResignationPolicySettings,on_delete=models.PROTECT,related_name='employee_resignation')
    standard_notice_period_days = models.IntegerField(default=30)
    actual_notice_period_days = models.IntegerField(null=True, blank=True)
    notice_period_start_date = models.DateField(null=True, blank=True)
    last_working_day = models.DateField(null=True, blank=True)
    payment_in_lieu_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    
    resignation_letter = models.FileField(upload_to=getResignationDocumentPath, null=True, blank=True)
    employee_comments = models.TextField(null=True, blank=True)

    # Filed by HR through resignation management rather than by the employee.
    # HR sees its own drafts there; an employee's drafts stay private until submitted.
    created_by_hr = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Employee Resignation"
        verbose_name_plural = "Employee Resignations"
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.employee.employee_id} - Resignation ({self.status})"
    
    def save(self, *args, **kwargs):
        # Set default notice period start date if not provided
        if not self.notice_period_start_date:
            self.notice_period_start_date = self.submission_date

        # The company policy owns the standard notice length. Copy it only when the
        # policy is first set or swapped, so editing a policy later does not move the
        # last working day of resignations already filed under it.
        if self.notice_period_type_id and self._notice_period_type_changed():
            self.standard_notice_period_days = self.notice_period_type.notice_period_days

        # An agreed actual notice length (0 means leaving immediately) overrides the policy.
        if self.actual_notice_period_days is not None:
            notice_days = self.actual_notice_period_days
        else:
            notice_days = self.standard_notice_period_days or 0

        if self.notice_period_start_date:
            self.last_working_day = self.notice_period_start_date + timedelta(days=notice_days)

        super().save(*args, **kwargs)

    def _notice_period_type_changed(self):
        if self._state.adding or not self.pk:
            return True
        return not EmployeeResignation.objects.filter(
            pk=self.pk, notice_period_type_id=self.notice_period_type_id
        ).exists()

    def _get_line_managers(self, employee):
        line_manager_relations = EmployeeReportingHierarchy.objects.filter(
            employee=employee,
            is_active=True,
            manager__isnull=False
        ).select_related('manager').order_by('hierarchy_level')

        if not line_manager_relations.exists():
            return None

        line_managers = [relation.manager for relation in line_manager_relations]
        line_managers = [manager for manager in line_managers if (manager != employee and manager.employee_status == 'Active')]

        return line_managers if line_managers else None

    def _get_department_heads(self, employee):
        from django.db.models import Max

        if not employee.employee_department:
            return None

        department_employees = EmployeeBasicInformation.objects.filter(
            employee_status = 'Active',
            employee_department=employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')

        if not department_employees.exists():
            return None

        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']

        if highest_weight is None:
            return None

        department_heads = list(department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        ).exclude(pk=employee.pk))

        return department_heads if department_heads else None


class CompanyTerminationPolicySettings(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE,related_name='company_termination_policy_settings')
    description = models.TextField(null=True,blank=True)
    notice_period_name = models.CharField(max_length=30,null=False,blank=False)
    notice_period_days = models.PositiveIntegerField(null=False,blank=False,default=30)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Company Termination Policy Setting"
        verbose_name_plural = "Company Termination Policy Settings"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.company.name} - {self.notice_period_name} - {self.notice_period_days}"

class CompanyTermination(models.Model):
    """
    Company-initiated termination & Mutual agreements
    """
    TERMINATION_TYPE_CHOICES = (
        ('termination_by_company', 'Termination by Company'),
        ('mutual_agreement', 'Mutual Agreement'),
        ('early_retirement', 'Early Retirement'),
        ('voluntary_redundancy', 'Voluntary Redundancy'),
        ('end_of_contract', 'End of Contract'),
    )
    
    TERMINATION_REASONS = (
        # Company termination reasons
        ('performance_issues', 'Performance Issues'),
        ('misconduct', 'Misconduct'),
        ('violation_of_policy', 'Violation of Company Policy'),
        ('redundancy', 'Redundancy'),
        ('cost_cutting', 'Cost Cutting'),
        ('restructuring', 'Company Restructuring'),
        ('attendance_issues', 'Attendance Issues'),
        ('insubordination', 'Insubordination'),
        ('breach_of_contract', 'Breach of Contract'),
        
        # Mutual agreement reasons
        ('mutual_agreement', 'Mutual Agreement'),
        ('early_retirement_mutual', 'Early Retirement (Mutual)'),
        ('voluntary_redundancy_mutual', 'Voluntary Redundancy'),
        ('settlement', 'Settlement'),
        ('contract_completion', 'Contract Completion'),
        ('other', 'Other'),
    )
    
    INITIATED_BY_CHOICES = (
        ('department_head', 'Department Head'),
        ('hr_department', 'HR Department'),
        ('management', 'Management'),
    )
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE)
    termination_type = models.CharField(max_length=30, choices=TERMINATION_TYPE_CHOICES)
    termination_reason = models.CharField(max_length=30, choices=TERMINATION_REASONS)
    reason_details = models.TextField(null=True, blank=True)
    
    initiated_by = models.CharField(max_length=20, choices=INITIATED_BY_CHOICES)
    initiated_by_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="initiated_terminations")
    
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='initiated')
    initiation_date = models.DateField(default=date.today)
    
    # Notice Period Management
    notice_period_type = models.ForeignKey(CompanyTerminationPolicySettings,on_delete=models.PROTECT,related_name='company_termination')
    standard_notice_period_days = models.IntegerField(default=30)
    actual_notice_period_days = models.IntegerField(null=True, blank=True)
    notice_period_start_date = models.DateField(null=True, blank=True)
    last_working_day = models.DateField(null=True, blank=True)
    effective_date = models.DateField(null=True, blank=True)
    payment_in_lieu_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    
    termination_letter = models.FileField(upload_to=getTerminationDocumentPath, null=True, blank=True)
    supporting_documents = models.FileField(upload_to=getTerminationDocumentPath, null=True, blank=True)
    
    # For mutual agreements
    settlement_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    employee_agreement = models.BooleanField(default=False)
    employee_agreement_date = models.DateTimeField(null=True, blank=True)
    employee_comments = models.TextField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Company Termination"
        verbose_name_plural = "Company Terminations"
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.get_termination_type_display()} ({self.status})"
    
    def save(self, *args, **kwargs):
        # Set default notice period start date if not provided
        if not self.notice_period_start_date:
            self.notice_period_start_date = self.initiation_date

        # The company policy owns the standard notice length. Copy it only when the
        # policy is first set or swapped, so editing a policy later does not move the
        # last working day of terminations already filed under it.
        if self.notice_period_type_id and self._notice_period_type_changed():
            self.standard_notice_period_days = self.notice_period_type.notice_period_days

        # An agreed actual notice length (0 means leaving immediately) overrides the policy.
        if self.actual_notice_period_days is not None:
            notice_days = self.actual_notice_period_days
        else:
            notice_days = self.standard_notice_period_days or 0

        if self.notice_period_start_date:
            self.last_working_day = self.notice_period_start_date + timedelta(days=notice_days)
            # With no notice the termination takes effect the same day, otherwise the day after the last working day.
            self.effective_date = self.last_working_day + timedelta(days=1) if notice_days else self.last_working_day

        super().save(*args, **kwargs)

    def _notice_period_type_changed(self):
        if self._state.adding or not self.pk:
            return True
        return not CompanyTermination.objects.filter(
            pk=self.pk, notice_period_type_id=self.notice_period_type_id
        ).exists()

    def _get_line_managers(self, employee):
        line_manager_relations = EmployeeReportingHierarchy.objects.filter(
            employee=employee,
            is_active=True,
            manager__isnull=False
        ).select_related('manager').order_by('hierarchy_level')

        if not line_manager_relations.exists():
            return None

        line_managers = [relation.manager for relation in line_manager_relations]
        line_managers = [manager for manager in line_managers if (manager != employee and manager.employee_status == 'Active')]

        return line_managers if line_managers else None
    
    def _get_department_heads(self, employee):
        from django.db.models import Max

        if not employee.employee_department:
            return None

        department_employees = EmployeeBasicInformation.objects.filter(
            employee_status = 'Active',
            employee_department=employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')

        if not department_employees.exists():
            return None

        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']

        if highest_weight is None:
            return None

        department_heads = list(department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        ).exclude(pk=employee.pk))

        return department_heads if department_heads else None


class EmployeeReportingHierarchy(models.Model):
    """
    One reporting relationship: `employee` reports to `manager` at `hierarchy_level`.

    An employee legitimately holds SEVERAL active rows -- one per level, each with a
    different manager -- and leave, loan and salary-advance approvals fan out to all
    of them in `hierarchy_level` order. That is the whole reason this is a table
    rather than a `manager` FK on the employee, so the multi-row shape is load
    bearing: see `LeaveRequest.get_line_managers` and the two payroll
    `_get_line_managers` implementations.

    `is_primary` names the single line manager of record among those rows. It is
    reporting metadata -- the org chart draws it as a solid edge and the secondary
    rows as dashed -- and deliberately does NOT narrow who approves anything.
    """
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='reporting_hierarchy')
    manager = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='managed_employees', null=True, blank=True)
    hierarchy_level = models.IntegerField(
        default=1,
        help_text="Hierarchy level to define the level of reporting. Higher values indicate higher levels."
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Indicates if this reporting relationship is currently active"
    )

    # Denormalised from `employee.employee_company`. Every read of this table is
    # scoped to a company, and joining through the employee to do it meant the
    # scoping was easy to forget -- which is exactly what happened: the tree and
    # analytics endpoints returned every company's org chart to anyone who could
    # see one. A column here makes the filter cheap enough that there is no excuse.
    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='employee_hierarchies',
        help_text="Company this reporting line belongs to, denormalised from the employee for scoping"
    )
    is_primary = models.BooleanField(
        default=False,
        help_text="Marks the line manager of record among an employee's active reporting lines"
    )
    effective_from = models.DateField(
        null=True,
        blank=True,
        help_text="Date this reporting line took effect"
    )
    effective_to = models.DateField(
        null=True,
        blank=True,
        help_text="Date this reporting line ended. Set when the line is deactivated."
    )

    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    class Meta:
        verbose_name = "Employee Reporting Hierarchy"
        verbose_name_plural = "Employee Reporting Hierarchies"
        constraints = [
            # All three uniqueness rules are scoped to `is_active` so that
            # deactivated rows stay as history instead of blocking a re-assignment.
            models.UniqueConstraint(
                fields=['employee', 'hierarchy_level'],
                condition=models.Q(is_active=True),
                name='uniq_active_employee_level',
            ),
            models.UniqueConstraint(
                fields=['employee', 'manager'],
                condition=models.Q(is_active=True),
                name='uniq_active_employee_manager',
            ),
            models.UniqueConstraint(
                fields=['employee'],
                condition=models.Q(is_active=True, is_primary=True),
                name='uniq_active_primary_manager',
            ),
            # `manager` is nullable and NULL != anything is NULL, so a row with no
            # manager passes this check rather than tripping it.
            models.CheckConstraint(
                check=~models.Q(employee=models.F('manager')),
                name='hierarchy_no_self_report',
            ),
        ]
        indexes = [
            models.Index(fields=['manager', 'is_active'], name='emp_hier_manager_active_idx'),
            models.Index(fields=['company', 'is_active'], name='emp_hier_company_active_idx'),
            models.Index(fields=['employee', 'is_active'], name='emp_hier_employee_active_idx'),
        ]

    def __str__(self):
        return f"{self.employee.employee_id} reports to {self.manager.employee_id if self.manager else 'No Manager'} - Hierarchy Level {self.hierarchy_level}"

    def save(self, *args, **kwargs):
        # Keep the denormalised column honest without making every caller pass it.
        # Callers that set `company` explicitly (the bulk importer, tests pinning a
        # cross-company row) are left alone.
        if self.company_id is None and self.employee_id:
            self.company_id = self.employee.employee_company_id
        super().save(*args, **kwargs)

# Models for employee investments (approvals run on the ERP signatory engine)
def get_fiscal_year_choices():
    current_year = datetime.datetime.now().year
    return [(str(year), f"{year}-{year + 1}") for year in range(current_year - 10, current_year + 1)]

def getEmployeeInvestmentsDocumentPath(instance,filename):
    return f'emloyee_documents/investment_documents/{instance.employee_id}/{filename}'
class EmployeeInvestments(models.Model):
    """
    Model to store employee investment information
    """
    INVESTMENT_TYPE_CHOICES = (
        ('Stocks', 'Stocks (Equities)'),
        ('Bonds', 'Bonds (Fixed Income)'),
        ('Mutual Funds', 'Mutual Funds'),
        ('Real Estate', 'Real Estate'),
        ('Retirement Accounts', 'Retirement Accounts'),
        ('Commodities', 'Commodities (e.g., Gold, Silver)'),
        ('Savings Account', 'Savings Account'),
        ('Fixed Deposit', 'Fixed Deposit'),
        ('Other', 'Other'),
    )
    
    DECLARATION_STATUS_CHOICES = (
        ('Draft', 'Draft'),
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    )
        
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='investments')
    
    fiscal_year = models.CharField(max_length=15, null=False, blank=False, verbose_name="Fiscal Year")
    investment_type = models.CharField(max_length=50,choices=INVESTMENT_TYPE_CHOICES, null=False, blank=False, verbose_name="Investment Type")
    investment_amount = models.DecimalField(max_digits=10, decimal_places=2, null=False, blank=False, verbose_name="Investment Amount")
    investment_description = models.TextField(null=True, blank=True, verbose_name="Investment Description")
    investment_date = models.DateField(null=False, blank=False, verbose_name="Investment Date")
    maturity_date = models.DateField(null=True, blank=True, verbose_name="Maturity Date")
    investment_document = models.FileField(upload_to=getEmployeeInvestmentsDocumentPath, null=True, blank=True, verbose_name="Investment Document")
    
    declaration_date = models.DateField(auto_now_add=True, verbose_name="Declaration Date")
    declaration_status= models.CharField(max_length=20, choices=DECLARATION_STATUS_CHOICES, default='Draft', verbose_name="Declaration Status")

    # Filed by HR through investment management rather than by the employee.
    created_by_hr = models.BooleanField(default=False)
    class Meta:
        verbose_name = "Employee Investment"
        verbose_name_plural = "Employee Investments"
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.investment_type} - {self.investment_amount}"

    def _get_line_managers(self, employee):
        line_manager_relations = EmployeeReportingHierarchy.objects.filter(
            employee=employee,
            is_active=True,
            manager__isnull=False
        ).select_related('manager').order_by('hierarchy_level')

        if not line_manager_relations.exists():
            return None

        line_managers = [relation.manager for relation in line_manager_relations]
        line_managers = [manager for manager in line_managers if (manager != employee and manager.employee_status == 'Active')]

        return line_managers if line_managers else None

    def _get_department_heads(self, employee):
        from django.db.models import Max

        if not employee.employee_department:
            return None

        department_employees = EmployeeBasicInformation.objects.filter(
            employee_status = 'Active',
            employee_department=employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')

        if not department_employees.exists():
            return None

        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']

        if highest_weight is None:
            return None

        department_heads = list(department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        ).exclude(pk=employee.pk))

        return department_heads if department_heads else None

class EmployeeSpecificHoliday(models.Model):

    DAY_CHOICES = [
        ('monday', 'Monday'),
        ('tuesday', 'Tuesday'),
        ('wednesday', 'Wednesday'),
        ('thursday', 'Thursday'),
        ('friday', 'Friday'),
        ('saturday', 'Saturday'),
        ('sunday', 'Sunday'),
    ]

    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    holiday_days = MultiSelectField(max_length=200, choices=DAY_CHOICES)

    created_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,related_name='employee_specific_holiday_created_by',on_delete=models.DO_NOTHING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,related_name='employee_specific_holiday_updated_by',on_delete=models.DO_NOTHING)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name='Employee Specific Holidays'

    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()}({self.employee.employee_id}) has holidays on {self.holiday_days}"
    
    def clean(self):
        super().clean()

        if EmployeeSpecificHoliday.objects.filter(employee=self.employee).exclude(pk=self.pk).exists():
            raise ValidationError(f"Employee Already has an assigned specific holidays.")
    
    
    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)
    
class EmployeeWorkingLocationTransferRequest(models.Model):

    STATUS_CHOICES = [
        ('Draft','Draft'),
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]

    employee  = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    current_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,related_name='employee_current_working_location')
    transferred_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,related_name='employee_transferred_working_location')
    reason = models.TextField()
    transfer_date = models.DateField()
    status = models.CharField(max_length=50,default='Draft',choices=STATUS_CHOICES)
    initiated_by = models.ForeignKey(EmployeeBasicInformation,on_delete=models.DO_NOTHING,related_name='employee_working_location_transfer_request_initiated_by')
    
    transfer_applied = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Employee Working Location Transfer Request'

    def __str__(self):
        return f"Employee Working Transfer Request for: {self.employee.employee_full_name()}({self.employee.employee_id}). Location transfer from {self.current_location.name} to {self.transferred_location.name}. Transfer initiated by {self.initiated_by.employee_full_name()}({self.initiated_by.employee_id})"

    def _get_line_managers(self, employee):
        line_manager_relations = EmployeeReportingHierarchy.objects.filter(
            employee=employee,
            is_active=True,
            manager__isnull=False
        ).select_related('manager').order_by('hierarchy_level')

        if not line_manager_relations.exists():
            return None

        line_managers = [relation.manager for relation in line_manager_relations]
        line_managers = [manager for manager in line_managers if (manager != employee and manager.employee_status == 'Active')]

        return line_managers if line_managers else None

    def _get_department_heads(self, employee):
        from django.db.models import Max

        if not employee.employee_department:
            return None

        department_employees = EmployeeBasicInformation.objects.filter(
            employee_status = 'Active',
            employee_department=employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')

        if not department_employees.exists():
            return None

        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']

        if highest_weight is None:
            return None

        department_heads = list(department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        ).exclude(pk=employee.pk))

        return department_heads if department_heads else None
    
# ==========================================================================
# Skills / Competencies (consumed by ERP Resource Planning — Phase 2)
# Minimal viable model: a per-company skill catalogue + an employee skill
# mapping with proficiency. Exposed to the ERP via sync_provider/skills/.
# ==========================================================================
class EmployeeSkillCatalogue(models.Model):
    """Company-scoped skill / competency catalogue."""

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='skill_catalogue',
        null=True, blank=True, verbose_name="Company",
    )
    name = models.CharField(max_length=150, verbose_name="Skill Name")
    code = models.CharField(max_length=50, verbose_name="Skill Code")
    category = models.CharField(max_length=100, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Employee Skill (Catalogue)"
        verbose_name_plural = "Employee Skills (Catalogue)"
        unique_together = [['company', 'code']]
        ordering = ['company', 'name']

    def __str__(self):
        return f"{self.name} ({self.code})"


class EmployeeSkill(models.Model):
    """An employee's proficiency in a catalogued skill."""

    PROFICIENCY_CHOICES = (
        ('beginner', 'Beginner'),
        ('intermediate', 'Intermediate'),
        ('advanced', 'Advanced'),
        ('expert', 'Expert'),
    )

    employee = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.CASCADE, related_name='skills',
        verbose_name="Employee",
    )
    skill = models.ForeignKey(
        EmployeeSkillCatalogue, on_delete=models.CASCADE, related_name='employee_skills',
        verbose_name="Skill",
    )
    proficiency = models.CharField(max_length=15, choices=PROFICIENCY_CHOICES, default='intermediate')
    proficiency_score = models.SmallIntegerField(default=3, help_text="1-5 scale")
    certified = models.BooleanField(default=False)
    certified_until = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Employee Skill"
        verbose_name_plural = "Employee Skills"
        unique_together = [['employee', 'skill']]
        ordering = ['employee', 'skill']

    def __str__(self):
        return f"{self.employee_id} · {self.skill.name} ({self.proficiency})"


class EmployeeStatusChangeAudit(models.Model):
    """
    One row per employment-status transition: which employee moved from which
    status to which, when, and who did it.

    Exit statuses (Resigned / Terminated / Retired) carry a date on the
    employee record. That date is captured on both sides of the transition, so
    moving *into* an exit status records the date that was set, and moving back
    *out* of one records the date that was cleared.

    Written by ``EmployeeUtils.update_employee_basic_information`` — the single
    path through which an employee's status is edited.
    """

    employee = models.ForeignKey(
        EmployeeBasicInformation,
        on_delete=models.CASCADE,
        related_name='status_change_audits',
        verbose_name="Employee",
    )
    old_status = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        verbose_name="Previous Status",
    )
    new_status = models.CharField(
        max_length=20,
        verbose_name="New Status",
    )

    # The exit date attached to each side of the transition. Both are null for
    # a transition between two non-exit statuses.
    old_status_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="Previous Status Date",
        help_text="Exit date the employee carried before the change; cleared by this change.",
    )
    new_status_date = models.DateField(
        null=True,
        blank=True,
        verbose_name="New Status Date",
        help_text="Exit date set by this change.",
    )

    # Who made the change. ``changed_by`` is the authenticated account and
    # ``changed_by_employee`` its employee profile, with the name kept
    # denormalised so the history still reads correctly once either is gone.
    changed_by = models.ForeignKey(
        'authentication.HRMUser',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='employee_status_changes_made',
        verbose_name="Changed By",
    )
    changed_by_employee = models.ForeignKey(
        EmployeeBasicInformation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='employee_status_changes_initiated',
        verbose_name="Changed By Employee",
    )
    changed_by_name = models.CharField(
        max_length=150,
        null=True,
        blank=True,
        verbose_name="Changed By (snapshot)",
        help_text="Name captured at the time of the change; 'System' for unattended changes.",
    )

    changed_at = models.DateTimeField(auto_now_add=True, verbose_name="Changed At")

    class Meta:
        verbose_name = "Employee Status Change Audit"
        verbose_name_plural = "Employee Status Change Audits"
        ordering = ['-changed_at']
        indexes = [
            models.Index(fields=['employee', '-changed_at']),
            models.Index(fields=['-changed_at']),
        ]

    def __str__(self):
        return (
            f"{self.employee_id}: {self.old_status or 'N/A'} -> {self.new_status} "
            f"by {self.changed_by_name or 'System'}"
        )


def getEmployeeOnboardingDocumentPath(instance, filename):
    return f'employee_onboarding/{instance.request_id}/{filename}'


class EmployeeOnboardingRequest(models.Model):
    """
    A new employee, or a change to an existing one, waiting for the "Employee
    Onboarding" signatories.

    The employee tables are only touched on approval: a pending row there would be
    paid, rostered, synced to ERP and given a login. Until then everything entered
    lives here:

    * ``operations`` -- what to do, in order: ``{index, section, handler, action,
      object_id, data}``. Uploaded files are ``EmployeeOnboardingDocument`` rows.
    * ``changes`` -- what that does to each field, for the approver:
      ``{index, section, label, action, fields: [{name, label, old, new}]}``.
    """

    TYPE_NEW = 'New'
    TYPE_UPDATE = 'Update'
    TYPE_CHOICES = (
        (TYPE_NEW, 'New'),
        (TYPE_UPDATE, 'Update'),
    )

    SOURCE_ADD_EMPLOYEE = 'add_employee'
    SOURCE_BULK_UPLOAD = 'bulk_upload'
    SOURCE_EMPLOYEE_PROFILE = 'employee_profile'
    SOURCE_SALARY_STRUCTURES = 'salary_structures'
    SOURCE_CHOICES = (
        (SOURCE_ADD_EMPLOYEE, 'Add Employee'),
        (SOURCE_BULK_UPLOAD, 'Bulk Upload'),
        (SOURCE_EMPLOYEE_PROFILE, 'Employee Profile'),
        (SOURCE_SALARY_STRUCTURES, 'Employee Salary Structures'),
    )

    STATUS_PENDING = 'Pending'
    STATUS_APPROVED = 'Approved'
    STATUS_REJECTED = 'Rejected'
    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending'),
        (STATUS_APPROVED, 'Approved'),
        (STATUS_REJECTED, 'Rejected'),
    )

    request_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    source = models.CharField(max_length=30, choices=SOURCE_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)

    # The code and name are kept as text: a New request has no employee yet, and an
    # Update must still read correctly after the employee is deleted.
    employee_code = models.CharField(max_length=20, db_index=True, verbose_name="Employee ID")
    employee_name = models.CharField(max_length=310, blank=True, default='')
    employee = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='onboarding_requests',
    )
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='employee_onboarding_requests')
    working_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='employee_onboarding_requests',
    )

    operations = models.JSONField(default=list)
    changes = models.JSONField(default=list)

    submitted_by = models.ForeignKey(
        'authentication.HRMUser', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='submitted_onboarding_requests',
    )
    submitted_by_name = models.CharField(max_length=310, blank=True, default='')
    submitted_at = models.DateTimeField(auto_now_add=True)
    resubmitted_at = models.DateTimeField(null=True, blank=True)
    bulk_job = models.ForeignKey(
        'bulk_operations.BulkUploadJob', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='employee_onboarding_requests',
    )

    # When ERP accepted the approval chain, or why it did not.
    routed_at = models.DateTimeField(null=True, blank=True)
    routing_error = models.TextField(blank=True, default='')

    decided_by_code = models.CharField(max_length=20, blank=True, default='')
    decided_by_name = models.CharField(max_length=310, blank=True, default='')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_comment = models.TextField(blank=True, default='')
    # Set when the signatories approved but the change could not be written; the
    # request then stays Pending until it is applied.
    apply_error = models.TextField(blank=True, default='')
    # Signatory decisions already written to the audit log, so a repeated ERP
    # callback adds nothing: {'seen': [...], 'bulk_by': '<employee id>'}.
    signatory_log = models.JSONField(default=dict, blank=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Employee Onboarding Request'
        verbose_name_plural = 'Employee Onboarding Requests'
        ordering = ['-submitted_at', '-id']
        indexes = [
            models.Index(fields=['company', 'status', '-submitted_at']),
            models.Index(fields=['employee', 'status']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['employee_code'],
                condition=models.Q(status='Pending', request_type='New'),
                name='unique_pending_new_employee_code',
            ),
        ]

    def __str__(self):
        return f'{self.request_type} request #{self.pk} - {self.employee_code} ({self.status})'

    @classmethod
    def reserved_employee_codes(cls, company):
        """Employee IDs held by requests that may still become employees."""
        return cls.objects.filter(
            company=company, request_type=cls.TYPE_NEW,
            status__in=(cls.STATUS_PENDING, cls.STATUS_REJECTED),
        ).values_list('employee_code', flat=True)


class EmployeeOnboardingDocument(models.Model):
    """A file submitted with an onboarding request, for one field of one operation."""

    request = models.ForeignKey(
        EmployeeOnboardingRequest, on_delete=models.CASCADE, related_name='documents')
    operation_index = models.PositiveIntegerField(default=0)
    field_name = models.CharField(max_length=80)
    file = models.FileField(upload_to=getEmployeeOnboardingDocumentPath, max_length=255)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True, default='')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Employee Onboarding Document'
        verbose_name_plural = 'Employee Onboarding Documents'
        ordering = ['operation_index', 'id']

    def __str__(self):
        return f'{self.request_id}: {self.field_name}'
