from django.db import models
from django_resized import ResizedImageField
from business_company.models import *
from attendance.models import WorkShift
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
        default='default.jpg',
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
        verbose_name="Resignation/Termination Date"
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
    employee_blood_group = models.CharField(max_length=5, choices=BLOOD_GROUP_CHOICE_LIST, default='A+', null=False, blank=False, verbose_name="Employee Blood Group")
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
    employee_previous_organization_name = models.CharField(max_length=100, null=True, blank=True, name="Employee_Previous_Organization_Name")
    employee_previous_organization_designation = models.CharField(max_length=100, null=True, blank=True, verbose_name="Employee Previous Organization Designation")
    employee_previous_organization_joining_date = models.DateField(null=True, blank=True, verbose_name="Employee Previous Organization Joining Date")
    employee_previous_organization_leaving_date = models.DateField(null=True, blank=True, verbose_name="Employee Previous Organization Leaving Date")
    employee_previous_organization_experience_certificate = models.FileField(upload_to=getEmployeeWorkDocumentPath, verbose_name="Employee Previous Organization Experience Certificate",null=True,blank=True)
    
    class Meta:
        verbose_name = 'Employee Work Experience'
        verbose_name_plural = 'Employee Work Experience'
    
    def __str__(self):
        return str(self.employee_id.employee_id)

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
    bank_name=models.CharField(max_length=100,null=False,blank=False,verbose_name="Bank Name")
    branch_name=models.CharField(max_length=100,null=False,blank=False,verbose_name="Branch Name")
    bank_address=models.TextField(null=True,blank=True,verbose_name="Bank Address")
    
    account_holder_name=models.CharField(max_length=100,null=True,blank=True,verbose_name="Account Holder Name")
    account_number=models.CharField(max_length=50,null=False,blank=False,verbose_name="Account Number")
    account_type=models.CharField(max_length=20,choices=ACCOUNT_TYPE,default='Salary',verbose_name="Account Type")
    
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