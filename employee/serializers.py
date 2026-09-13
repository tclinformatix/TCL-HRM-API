from rest_framework import serializers
from .models import (
    EmployeeBasicInformation,
    EmployeePersonalInformation,
    EmployeeEducationalInformation,
    EmployeeWorkExperience,
    EmployeeNationalityInformation,
    EmployeeContactInformation,
    EmployeeMedicalHistory,
    EmployeePoliceCaseInformation,
    EmployeeBankInformation,
    EmployeeWorkSchedule,EmployeeResignation,CompanyTermination,TerminationApproval,TerminationSignatoryLayer,EmployeeReportingHierarchy,
    EmployeeAdditionalDocuments, InvestmentSignatoryLayer, InvestmentSignatoryApproval, EmployeeEmergencyContactInformation,
    EmployeeSpecificHoliday,
    EmployeeWorkingLocationTransferRequest,EmployeeWorkingLocationTransferSignatoryApprovalLayer,
    EmployeeWorkingLocationTransferSignatoryLayer
)
from datetime import timezone
import os
from datetime import date
from decimal import Decimal
from core_hr.models import DocumentRequest
from django.utils.translation import gettext_lazy as _
from django.db.models import Max

# Columns on EmployeeBasicInformation that exist purely to make the employee
# list searchable (normalised name + soundex codes, maintained by a database
# trigger). They are never part of an API payload, so serializers that would
# otherwise pick up every model field exclude them.
SEARCH_INDEX_FIELDS = ('search_full_name', 'search_phonetic')

class EmployeeBasicInformationSerializer(serializers.ModelSerializer):
    employee_full_name = serializers.SerializerMethodField()
    employee_formatted_name = serializers.SerializerMethodField()
    employee_company_name = serializers.SerializerMethodField()
    employee_department_name = serializers.SerializerMethodField()
    employee_designation_name = serializers.SerializerMethodField()
    employee_photo_url = serializers.SerializerMethodField() 
    employee_contact_number = serializers.SerializerMethodField()
    employee_email = serializers.SerializerMethodField()
    employee_working_location_name = serializers.CharField(source='employee_working_location.name', read_only=True)

    # Exit statuses and the date field each one requires
    EXIT_STATUS_DATE_FIELDS = {
        'Resigned': 'employee_resigned_date',
        'Terminated': 'employee_termination_date',
        'Retired': 'employee_retired_date',
    }

    class Meta:
        model = EmployeeBasicInformation
        # See SEARCH_INDEX_FIELDS — trigger-maintained search columns.
        exclude = SEARCH_INDEX_FIELDS

    def validate(self, data):

        if not data.get('employee_salary_location'):
            data['employee_salary_location'] = None
        self._validate_exit_status_dates(data)
        return data

    def _validate_exit_status_dates(self, data):
        """
        Require the matching exit date when the status is Resigned/Terminated/Retired,
        and clear any exit date that no longer matches the status.
        """
        employee_status = data.get('employee_status')
        if employee_status is None:
            if self.instance is None or 'employee_status' not in self.initial_data:
                employee_status = getattr(self.instance, 'employee_status', None)

        required_field = self.EXIT_STATUS_DATE_FIELDS.get(employee_status)

        if required_field:
            if required_field in data:
                exit_date = data[required_field]
            elif self.partial and self.instance is not None:
                exit_date = getattr(self.instance, required_field)
            else:
                exit_date = None

            if not exit_date:
                raise serializers.ValidationError({
                    required_field: [
                        _(f"This field is required when the employment status is '{employee_status}'.")
                    ]
                })
            data[required_field] = exit_date

        for date_field in self.EXIT_STATUS_DATE_FIELDS.values():
            if date_field != required_field:
                data[date_field] = None

    def update(self, instance, validated_data):
        if 'employee_photo' in validated_data and validated_data['employee_photo']:
            if instance.employee_photo:
                old_photo_path = instance.employee_photo.path 
                if os.path.isfile(old_photo_path):
                    try:
                        os.remove(old_photo_path)
                    except OSError as e:
                        print(f"Error deleting old photo: {e}")

        
        return super().update(instance, validated_data)
    
    def get_employee_contact_number(self,obj):
        try:
            employee_personal_information = EmployeeContactInformation.objects.get(employee_id=obj)
            return employee_personal_information.employee_personal_contact_no if employee_personal_information else ''
        except:
            return None
        
    def get_employee_email(self,obj):
        try:
            employee_personal_information = EmployeeContactInformation.objects.get(employee_id=obj)
            return employee_personal_information.employee_office_email if employee_personal_information else ''
        except:
            return None
        
    def get_employee_full_name(self, obj):
        return obj.employee_full_name()
    
    def get_employee_formatted_name(self, obj):
        return obj.employee_formatted_name()
    
    def get_employee_company_name(self, obj):
        return obj.employee_company.name if obj.employee_company else None
    
    def get_employee_department_name(self, obj):
        return obj.employee_department.name if obj.employee_department else None
    
    def get_employee_designation_name(self, obj):
        return obj.employee_designation.title if obj.employee_designation else None
    
    def get_employee_photo_url(self,obj):
        request = self.context.get('request')
        if obj.employee_photo and request:
            return request.build_absolute_uri(obj.employee_photo.url)
        else:
            return None
        
class EmployeeBasicInformationListSerializer(serializers.ModelSerializer):
    employee_full_name = serializers.SerializerMethodField()
    employee_department_name = serializers.SerializerMethodField()
    employee_designation_name = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeBasicInformation
        fields = ['employee_id','employee_full_name','employee_department_name',
                  'employee_designation_name']

        
    def get_employee_full_name(self, obj):
        return obj.employee_full_name()
    
    def get_employee_department_name(self, obj):
        return obj.employee_department.name if obj.employee_department else None
    
    def get_employee_designation_name(self, obj):
        return obj.employee_designation.title if obj.employee_designation else None

class EmployeePersonalInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeePersonalInformation
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


class EmployeeEducationalInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    employee_jsc_certificate_url = serializers.SerializerMethodField()
    employee_psc_certificate_url = serializers.SerializerMethodField()
    employee_ssc_certificate_url = serializers.SerializerMethodField()
    employee_hsc_certificate_url = serializers.SerializerMethodField()
    employee_diploma_certificate_url = serializers.SerializerMethodField()
    employee_bachelor_certificate_url = serializers.SerializerMethodField()
    employee_master_certificate_url = serializers.SerializerMethodField()
    employee_phd_certificate_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeEducationalInformation
        fields = '__all__'

    def update(self, instance, validated_data):
        certificate_fields = [
            'employee_jsc_certificate',
            'employee_psc_certiticate',
            'employee_ssc_certificate',
            'employee_hsc_certificate',
            'employee_diploma_certificate',
            'employee_bachelor_certificate',
            'employee_master_certificate',
            'employee_phd_certificate'
        ]
        
        for field_name in certificate_fields:
            if field_name in validated_data and validated_data[field_name]:
                old_file = getattr(instance, field_name)
                if old_file:
                    old_file_path = old_file.path
                    if os.path.isfile(old_file_path):
                        try:
                            os.remove(old_file_path)
                        except OSError as e:
                            print(f"Error deleting old {field_name}: {e}")
        
        return super().update(instance, validated_data)
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }

    def get_employee_jsc_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_jsc_certificate and request:
            return request.build_absolute_uri(obj.employee_jsc_certificate.url)
        else:
            return None
    
    def get_employee_psc_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_psc_certificate and request:
            return request.build_absolute_uri(obj.employee_psc_certificate.url)
        else:
            return None
    
    def get_employee_ssc_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_ssc_certificate and request:
            return request.build_absolute_uri(obj.employee_ssc_certificate.url)
        else:
            return None
        
    def get_employee_hsc_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_hsc_certificate and request:
            return request.build_absolute_uri(obj.employee_hsc_certificate.url)
        else:
            return None
        
    def get_employee_diploma_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_diploma_certificate and request:
            return request.build_absolute_uri(obj.employee_diploma_certificate.url)
        else:
            return None
        
    def get_employee_bachelor_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_bachelor_certificate and request:
            return request.build_absolute_uri(obj.employee_bachelor_certificate.url)
        else:
            return None
        
    def get_employee_master_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_master_certificate and request:
            return request.build_absolute_uri(obj.employee_master_certificate.url)
        else:
            return None
        
    def get_employee_phd_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_phd_certificate and request:
            return request.build_absolute_uri(obj.employee_phd_certificate.url)
        else:
            return None
    

class EmployeeWorkExperienceSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    employee_previous_organization_experience_certificate_url = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeWorkExperience
        fields = '__all__'

    def update(self, instance, validated_data):
        if 'employee_previous_organization_experience_certificate' in validated_data and validated_data['employee_previous_organization_experience_certificate']:
            if instance.employee_previous_organization_experience_certificate:
                old_file_path = instance.employee_previous_organization_experience_certificate.path
                if os.path.isfile(old_file_path):
                    try:
                        os.remove(old_file_path)
                    except OSError as e:
                        print(f"Error deleting old experience certificate: {e}")
        
        return super().update(instance, validated_data)
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }
    
    def get_employee_previous_organization_experience_certificate_url(self,obj):
        request = self.context.get('request')
        if obj.employee_previous_organization_experience_certificate and request:
            return request.build_absolute_uri(obj.employee_previous_organization_experience_certificate.url)
        else:
            return None


class EmployeeNationalityInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    employee_national_id_scanned_copy_url = serializers.SerializerMethodField()
    employee_passport_scanned_copy_url = serializers.SerializerMethodField()
    employee_other_nationality_document_url = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeNationalityInformation
        fields = '__all__'

    def update(self, instance, validated_data):
        document_fields = [
            'employee_national_id_scanned_copy',
            'employee_passport_scanned_copy',
            'employee_other_nationality_document'
        ]
        for field_name in document_fields:
            if field_name in validated_data and validated_data[field_name]:
                old_file = getattr(instance, field_name)
                if old_file:
                    old_file_path = old_file.path
                    if os.path.isfile(old_file_path):
                        try:
                            os.remove(old_file_path)
                        except OSError as e:
                            print(f"Error deleting old {field_name}: {e}")
        
        return super().update(instance, validated_data)
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }
    
    def get_employee_national_id_scanned_copy_url(self,obj):
        request = self.context.get('request')
        if obj.employee_national_id_scanned_copy and request:
            return request.build_absolute_uri(obj.employee_national_id_scanned_copy.url)
        else:
            return None
        
    def get_employee_passport_scanned_copy_url(self,obj):
        request = self.context.get('request')
        if obj.employee_passport_scanned_copy and request:
            return request.build_absolute_uri(obj.employee_passport_scanned_copy.url)
        else:
            return None
        
    def get_employee_other_nationality_document_url(self,obj):
        request = self.context.get('request')
        if obj.employee_other_nationality_document and request:
            return request.build_absolute_uri(obj.employee_other_nationality_document.url)
        else:
            return None


class EmployeeContactInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeContactInformation
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


class EmployeeMedicalHistorySerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeMedicalHistory
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


class EmployeePoliceCaseInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeePoliceCaseInformation
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


class EmployeeBankInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeBankInformation
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


# Detail serializer with all nested employee information
class EmployeeDetailSerializer(serializers.ModelSerializer):
    personal_information = serializers.SerializerMethodField()
    educational_information = serializers.SerializerMethodField()
    work_experience = serializers.SerializerMethodField()
    nationality_information = serializers.SerializerMethodField()
    contact_information = serializers.SerializerMethodField()
    medical_history = serializers.SerializerMethodField()
    police_case_information = serializers.SerializerMethodField()
    bank_information = serializers.SerializerMethodField()
    employee_photo = serializers.SerializerMethodField()
    employee_full_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeBasicInformation
        # search_full_name / search_phonetic are trigger-maintained search
        # indexes, not employee data — keep them out of the API payload.
        exclude = SEARCH_INDEX_FIELDS

    def get_personal_information(self, obj):
        request = self.context.get('request')
        try:
            personal_info = EmployeePersonalInformation.objects.get(employee_id=obj)
            return EmployeePersonalInformationSerializer(personal_info,context={'request': request}).data
        except EmployeePersonalInformation.DoesNotExist:
            return None
    
    def get_educational_information(self, obj):
        request = self.context.get('request')
        try:
            education_info = EmployeeEducationalInformation.objects.get(employee_id=obj)
            return EmployeeEducationalInformationSerializer(education_info,context={'request': request}).data
        except EmployeeEducationalInformation.DoesNotExist:
            return None
    
    def get_work_experience(self, obj):
        request = self.context.get('request')
        try:
            work_exp = EmployeeWorkExperience.objects.get(employee_id=obj)
            return EmployeeWorkExperienceSerializer(work_exp,context={'request': request}).data
        except EmployeeWorkExperience.DoesNotExist:
            return None
    
    def get_nationality_information(self, obj):
        request = self.context.get('request')
        try:
            nationality_info = EmployeeNationalityInformation.objects.get(employee_id=obj)
            return EmployeeNationalityInformationSerializer(nationality_info,context={'request': request}).data
        except EmployeeNationalityInformation.DoesNotExist:
            return None
    
    def get_contact_information(self, obj):
        try:
            contact_info = EmployeeContactInformation.objects.get(employee_id=obj)
            return EmployeeContactInformationSerializer(contact_info).data
        except EmployeeContactInformation.DoesNotExist:
            return None
    
    def get_medical_history(self, obj):
        try:
            medical_info = EmployeeMedicalHistory.objects.get(employee_id=obj)
            return EmployeeMedicalHistorySerializer(medical_info).data
        except EmployeeMedicalHistory.DoesNotExist:
            return None
    
    def get_police_case_information(self, obj):
        try:
            police_case_info = EmployeePoliceCaseInformation.objects.get(employee_id=obj)
            return EmployeePoliceCaseInformationSerializer(police_case_info).data
        except EmployeePoliceCaseInformation.DoesNotExist:
            return None
    
    def get_bank_information(self, obj):
        try:
            bank_info = EmployeeBankInformation.objects.get(employee_id=obj)
            return EmployeeBankInformationSerializer(bank_info).data
        except EmployeeBankInformation.DoesNotExist:
            return None
        
    def get_employee_photo(self,obj):
        request = self.context.get('request')
        if obj.employee_photo and request:
            return request.build_absolute_uri(obj.employee_photo.url)
        else:
            return None
    
    def get_employee_full_name(self,obj):
        return obj.employee_full_name()


class EmployeeWorkScheduleSerializer(serializers.ModelSerializer):
    """
    Serializer for the EmployeeWorkSchedule model.
    """
    employee_name = serializers.SerializerMethodField(read_only=True)
    workshift_name = serializers.SerializerMethodField(read_only=True)
    
    class Meta:
        model = EmployeeWorkSchedule
        fields = [
            'id',
            'employee',
            'employee_name',
            'workshift',
            'workshift_name',
            'effective_from',
            'effective_to',
            'is_current',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def get_employee_name(self, obj):
        """Get formatted employee name."""
        first_name = obj.employee.employee_first_name or ""
        middle_name = obj.employee.employee_middle_name or ""
        last_name = obj.employee.employee_last_name or ""
        
        if middle_name:
            full_name = f"{first_name} {middle_name} {last_name}".strip()
        else:
            full_name = f"{first_name} {last_name}".strip()
            
        return full_name if full_name else "Employee Name Not Available"
    
    def get_workshift_name(self, obj):
        """Get workshift name."""
        return obj.workshift.name if obj.workshift else "No Workshift"
    
    def validate(self, data):
        """Validate the employee work schedule data."""
        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')
        
        # Validate effective date range (only if both dates are provided)
        if effective_from and effective_to:
            if effective_from > effective_to:
                raise serializers.ValidationError(
                    "Effective from date must be before effective to date"
                )
        
        # Validate overlapping schedules for the same employee
        employee = data.get('employee')
        
        if employee and effective_from:
            # Get instance for update case
            instance_id = self.instance.id if self.instance else None
            
            # Build overlap query with proper None handling
            from django.db.models import Q
            
            overlapping_schedules = EmployeeWorkSchedule.objects.filter(
                employee=employee
            )
            
            # Exclude current instance if we're updating
            if instance_id:
                overlapping_schedules = overlapping_schedules.exclude(id=instance_id)
            
            # Check for overlaps with proper None handling
            if effective_to is not None:
                # New schedule has an end date
                overlap_filter = (
                    Q(effective_to__isnull=True, effective_from__lte=effective_to) |  
                    Q(effective_to__gte=effective_from, effective_from__lte=effective_to)  
                )
            else:
                # New schedule is open-ended (no end date)
                overlap_filter = (
                    Q(effective_to__isnull=True) |  # Other open-ended schedules
                    Q(effective_to__gte=effective_from)  # Schedules ending after new start
                )
            
            overlapping_schedules = overlapping_schedules.filter(overlap_filter)
            
            if overlapping_schedules.exists():
                raise serializers.ValidationError(
                    "This schedule overlaps with an existing schedule for this employee"
                )
        
        # Set is_current based on effective dates
        from django.utils import timezone
        today = timezone.now().date()
        
        if effective_from:
            if effective_to:
                # Both dates provided
                data['is_current'] = effective_from <= today <= effective_to
            else:
                # No end date (open-ended schedule)
                data['is_current'] = effective_from <= today
        else:
            data['is_current'] = False
        
        return data

class EmployeeAdditionalDocumentsSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source='employee_id.employee_full_name', read_only=True)
    document_url = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeAdditionalDocuments
        fields = ['id', 'employee_id', 'employee_name', 'document', 'document_url']
        extra_kwargs = {
            'document': {'write_only': False}
        }
    
    def get_document_url(self, obj):
        """Return the full URL for the document file"""
        if obj.document:
            request = self.context.get('request')
            if request:
                return request.build_absolute_uri(obj.document.url)
            return obj.document.url
        return None
class EmployeeResignationSerializer(serializers.ModelSerializer):
    """
    Serializer for Employee Resignation model
    """
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    resignation_reason_display = serializers.CharField(source='get_resignation_reason_display', read_only=True)
    notice_period_type_display = serializers.CharField(source='get_notice_period_type_display', read_only=True)
    
    class Meta:
        model = EmployeeResignation
        fields = [
            'id', 'employee', 'employee_name', 'employee_id_display',
            'resignation_reason', 'resignation_reason_display', 'reason_details',
            'status', 'status_display', 'submission_date',
            'notice_period_type', 'notice_period_type_display',
            'standard_notice_period_days', 'actual_notice_period_days',
            'notice_period_start_date', 'last_working_day',
            'payment_in_lieu_amount', 'resignation_letter',
            'employee_comments', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'last_working_day']
    
    def validate_submission_date(self, value):
        """Validate submission date is not in the future"""
        if value > date.today():
            raise serializers.ValidationError("Submission date cannot be in the future.")
        return value
    
    def validate_notice_period_start_date(self, value):
        """Validate notice period start date"""
        if value and value < date.today():
            raise serializers.ValidationError("Notice period start date cannot be in the past.")
        return value
    
    def validate_actual_notice_period_days(self, value):
        """Validate actual notice period days"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Notice period days cannot be negative.")
        if value is not None and value > 365:
            raise serializers.ValidationError("Notice period cannot exceed 365 days.")
        return value
    
    def validate_payment_in_lieu_amount(self, value):
        """Validate payment in lieu amount"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Payment amount cannot be negative.")
        if value is not None and value > Decimal('999999.99'):
            raise serializers.ValidationError("Payment amount is too large.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        notice_period_type = data.get('notice_period_type')
        payment_in_lieu_amount = data.get('payment_in_lieu_amount')
        
        # Payment in lieu amount required for payment_in_lieu type
        if notice_period_type == 'payment_in_lieu' and not payment_in_lieu_amount:
            raise serializers.ValidationError({
                'payment_in_lieu_amount': 'Payment amount is required for payment in lieu notice type.'
            })
        
        # Payment in lieu amount should not be set for other types
        if notice_period_type != 'payment_in_lieu' and payment_in_lieu_amount:
            raise serializers.ValidationError({
                'payment_in_lieu_amount': 'Payment amount should only be set for payment in lieu notice type.'
            })
        
        # Status validation
        status = data.get('status', 'initiated')
        if self.instance and self.instance.status == 'completed':
            raise serializers.ValidationError("Cannot modify completed resignation.")
        
        return data


class CompanyTerminationSerializer(serializers.ModelSerializer):
    """
    Serializer for Company Termination model
    """
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    employee_id_display = serializers.CharField(source='employee.employee_id', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    termination_type_display = serializers.CharField(source='get_termination_type_display', read_only=True)
    termination_reason_display = serializers.CharField(source='get_termination_reason_display', read_only=True)
    initiated_by_display = serializers.CharField(source='get_initiated_by_display', read_only=True)
    notice_period_type_display = serializers.CharField(source='get_notice_period_type_display', read_only=True)
    
    class Meta:
        model = CompanyTermination
        fields = [
            'id', 'employee', 'employee_name', 'employee_id_display',
            'termination_type', 'termination_type_display','initiated_by',
            'termination_reason', 'termination_reason_display', 'reason_details',
            'initiated_by_display', 'initiated_by_user',
            'status', 'status_display', 'initiation_date',
            'notice_period_type', 'notice_period_type_display',
            'standard_notice_period_days', 'actual_notice_period_days',
            'notice_period_start_date', 'last_working_day', 'effective_date',
            'payment_in_lieu_amount', 'termination_letter', 'supporting_documents',
            'settlement_amount', 'employee_agreement', 'employee_agreement_date',
            'employee_comments', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at', 'last_working_day', 'effective_date']
    
    def validate_initiation_date(self, value):
        """Validate initiation date"""
        if value > date.today():
            raise serializers.ValidationError("Initiation date cannot be in the future.")
        return value
    
    def validate_notice_period_start_date(self, value):
        """Validate notice period start date"""
        if value and value < date.today():
            raise serializers.ValidationError("Notice period start date cannot be in the past.")
        return value
    
    def validate_actual_notice_period_days(self, value):
        """Validate actual notice period days"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Notice period days cannot be negative.")
        if value is not None and value > 365:
            raise serializers.ValidationError("Notice period cannot exceed 365 days.")
        return value
    
    def validate_payment_in_lieu_amount(self, value):
        """Validate payment in lieu amount"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Payment amount cannot be negative.")
        if value is not None and value > Decimal('999999.99'):
            raise serializers.ValidationError("Payment amount is too large.")
        return value
    
    def validate_settlement_amount(self, value):
        """Validate settlement amount"""
        if value is not None and value < 0:
            raise serializers.ValidationError("Settlement amount cannot be negative.")
        if value is not None and value > Decimal('9999999.99'):
            raise serializers.ValidationError("Settlement amount is too large.")
        return value
    
    def validate_employee_agreement_date(self, value):
        """Validate employee agreement date"""
        if value and value > timezone.now():
            raise serializers.ValidationError("Employee agreement date cannot be in the future.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        termination_type = data.get('termination_type')
        settlement_amount = data.get('settlement_amount')
        employee_agreement = data.get('employee_agreement')
        notice_period_type = data.get('notice_period_type')
        payment_in_lieu_amount = data.get('payment_in_lieu_amount')
        
        # Settlement amount validation for mutual agreements
        mutual_agreement_types = ['mutual_agreement', 'early_retirement', 'voluntary_redundancy']
        if termination_type in mutual_agreement_types and settlement_amount is None:
            raise serializers.ValidationError({
                'settlement_amount': 'Settlement amount is required for mutual agreement types.'
            })
        
        # Employee agreement required for mutual agreements
        if termination_type in mutual_agreement_types and not employee_agreement:
            raise serializers.ValidationError({
                'employee_agreement': 'Employee agreement is required for mutual agreement types.'
            })
        
        # Payment in lieu validation
        if notice_period_type == 'payment_in_lieu' and not payment_in_lieu_amount:
            raise serializers.ValidationError({
                'payment_in_lieu_amount': 'Payment amount is required for payment in lieu notice type.'
            })
        
        # Status validation
        status = data.get('status', 'initiated')
        if self.instance and self.instance.status == 'completed':
            raise serializers.ValidationError("Cannot modify completed termination.")
        
        return data


class TerminationApprovalSerializer(serializers.ModelSerializer):
    """
    Serializer for Termination Approval model
    """
    approval_type_display = serializers.CharField(source='get_approval_type_display', read_only=True)
    approval_status_display = serializers.CharField(source='get_approval_status_display', read_only=True)
    approved_by = serializers.SerializerMethodField()
    employee_name = serializers.SerializerMethodField()
    employee_id = serializers.SerializerMethodField()
    termination_type = serializers.SerializerMethodField()
    
    class Meta:
        model = TerminationApproval
        fields = [
            'id', 'employee_resignation', 'company_termination',
            'approval_type', 'approval_type_display',
            'approval_status', 'approval_status_display',
            'approved_by', 'approved_by', 'approval_date',
            'comments', 'is_required', 'sequence_order',
            'employee_name', 'employee_id', 'termination_type',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def get_approved_by(self, obj):
        """Get approved by user's full name - handles custom user model"""
        if obj.approved_by:
            try:
                user = obj.approved_by
                employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
                return {'employee_full_name':employee.employee_full_name(),
                        'employee_id':employee.employee_id}
            except AttributeError:
                return str(obj.approved_by)
        return None
    
    def get_employee_name(self, obj):
        """Get employee name from related termination"""
        try:
            if obj.employee_resignation:
                employee = obj.employee_resignation.employee
                if hasattr(employee, 'employee_full_name') and callable(getattr(employee, 'employee_full_name')):
                    return employee.employee_full_name()
                elif hasattr(employee, 'get_full_name') and callable(getattr(employee, 'get_full_name')):
                    return employee.get_full_name()
                elif hasattr(employee, 'employee_first_name') and hasattr(employee, 'employee_last_name'):
                    return f"{employee.employee_first_name or ''} {employee.employee_last_name or ''}".strip()
                else:
                    return str(employee)
            elif obj.company_termination:
                employee = obj.company_termination.employee
                if hasattr(employee, 'employee_full_name') and callable(getattr(employee, 'employee_full_name')):
                    return employee.employee_full_name()
                elif hasattr(employee, 'get_full_name') and callable(getattr(employee, 'get_full_name')):
                    return employee.get_full_name()
                elif hasattr(employee, 'employee_first_name') and hasattr(employee, 'employee_last_name'):
                    return f"{employee.employee_first_name or ''} {employee.employee_last_name or ''}".strip()
                else:
                    return str(employee)
        except AttributeError:
            pass
        return None
    
    def get_employee_id(self, obj):
        """Get employee ID from related termination"""
        try:
            if obj.employee_resignation:
                return obj.employee_resignation.employee.employee_id
            elif obj.company_termination:
                return obj.company_termination.employee.employee_id
        except AttributeError:
            pass
        return None
    
    def get_termination_type(self, obj):
        """Get termination type"""
        try:
            if obj.employee_resignation:
                return 'Employee Resignation'
            elif obj.company_termination:
                if hasattr(obj.company_termination, 'get_termination_type_display'):
                    return obj.company_termination.get_termination_type_display()
                else:
                    return 'Company Termination'
        except AttributeError:
            pass
        return None
    
    def validate_approval_date(self, value):
        """Validate approval date"""
        if value and value > timezone.now():
            raise serializers.ValidationError("Approval date cannot be in the future.")
        return value
    
    def validate_sequence_order(self, value):
        """Validate sequence order"""
        if value < 1:
            raise serializers.ValidationError("Sequence order must be at least 1.")
        if value > 10:
            raise serializers.ValidationError("Sequence order cannot exceed 10.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        employee_resignation = data.get('employee_resignation')
        company_termination = data.get('company_termination')
        approval_status = data.get('approval_status')
        approved_by = data.get('approved_by')
        approval_date = data.get('approval_date')
        
        # Must have either employee_resignation or company_termination, but not both
        if not employee_resignation and not company_termination:
            raise serializers.ValidationError("Either employee_resignation or company_termination must be specified.")
        
        if employee_resignation and company_termination:
            raise serializers.ValidationError("Cannot specify both employee_resignation and company_termination.")
        
        # Approval status validation
        if approval_status in ['approved', 'rejected']:
            if not approved_by:
                raise serializers.ValidationError({
                    'approved_by': 'Approved by is required when status is approved or rejected.'
                })
            if not approval_date:
                data['approval_date'] = timezone.now()
        
        # Cannot change status from approved/rejected back to pending
        if self.instance and self.instance.approval_status in ['approved', 'rejected']:
            if approval_status == 'pending':
                raise serializers.ValidationError("Cannot change status back to pending once approved or rejected.")
        
        return data

class TerminationSignatoryLayerSerializer(serializers.ModelSerializer):
    """
    Serializer for Termination Signatory Layer model
    """
    signatory_name = serializers.CharField(source='signatory.employee_full_name', read_only=True)
    signatory_employee_id = serializers.CharField(source='signatory.employee_id', read_only=True)
    department_name = serializers.CharField(source='signatory_department.name', read_only=True)
    
    class Meta:
        model = TerminationSignatoryLayer
        fields = [
            'id', 'signatory_layer', 'signatory_department', 'department_name',
            'signatory', 'signatory_name', 'signatory_employee_id',
            'is_dept_head', 'is_hr', 'is_management',
            'comments', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    
    def validate_signatory_layer(self, value):
        """Validate signatory layer"""
        if value < 1:
            raise serializers.ValidationError("Signatory layer must be at least 1.")
        if value > 5:
            raise serializers.ValidationError("Signatory layer cannot exceed 5.")
        return value

    
    def validate(self, data):
        """Cross-field validation"""
        is_dept_head = data.get('is_dept_head', False)
        is_hr = data.get('is_hr', False)
        is_management = data.get('is_management', False)
        signatory = data.get('signatory')
        signatory_department = data.get('signatory_department')
        
        # At least one role must be specified
        if not any([is_dept_head, is_hr, is_management]):
            raise serializers.ValidationError("At least one role (dept_head, hr, or management) must be specified.")
        
        # Signatory is required
        if not signatory:
            raise serializers.ValidationError({
                'signatory': 'Signatory is required.'
            })
        
        # Department required for dept_head
        if is_dept_head and not signatory_department:
            raise serializers.ValidationError({
                'signatory_department': 'Department is required for department head signatories.'
            })
        
        
        return data

class EmployeeReportingHierarchySerializer(serializers.ModelSerializer):
    """
    A single reporting line, with the validation the whole module funnels through.

    `create` and `update` on the viewset AND every row of a bulk assign are
    validated here -- the bulk path used to write rows directly with
    `get_or_create`, which is how it could create cycles and duplicate levels that
    the single-record endpoint rejected.
    """
    employee_full_name = serializers.SerializerMethodField()
    manager_full_name = serializers.SerializerMethodField()
    employee_designation = serializers.SerializerMethodField()
    manager_designation = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeReportingHierarchy
        fields = [
            'id', 'employee', 'manager', 'hierarchy_level', 'is_active',
            'company', 'is_primary', 'effective_from', 'effective_to',
            'employee_full_name', 'manager_full_name',
            'employee_designation', 'manager_designation', 'department_name',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']
        extra_kwargs = {
            # Derived from the employee in `Model.save`; accepting it from the
            # client would let a caller file a reporting line under a company the
            # employee does not belong to, which is precisely what the scoping
            # this column exists for is meant to prevent.
            'company': {'required': False, 'read_only': True},
        }
        # DRF derives a UniqueTogetherValidator from each of the model's
        # UniqueConstraints. Both of ours are conditional on `is_active`, and that
        # is a problem twice over:
        #
        #   * the generated validator runs before `validate()` and reports
        #     "The fields employee, hierarchy_level must make a unique set",
        #     where `validate()` says which manager holds that level already;
        #   * a conditional constraint makes DRF require its condition field in
        #     the payload, so any PATCH that omits `is_active` fails outright.
        #
        # `validate()` below covers the same ground with usable messages, and the
        # database constraints remain the actual guarantee, so the generated ones
        # add nothing but the two failure modes above.
        validators = []

    # `obj.employee` and `obj.manager` are already loaded objects. The previous
    # implementation issued `EmployeeBasicInformation.objects.get(...)` for each
    # of these on every row -- two extra queries per record in every list.
    def get_employee_full_name(self, obj):
        return obj.employee.employee_full_name() if obj.employee else None

    def get_manager_full_name(self, obj):
        return obj.manager.employee_full_name() if obj.manager else None

    def get_employee_designation(self, obj):
        if obj.employee and obj.employee.employee_designation:
            return obj.employee.employee_designation.title
        return None

    def get_manager_designation(self, obj):
        if obj.manager and obj.manager.employee_designation:
            return obj.manager.employee_designation.title
        return None

    def get_department_name(self, obj):
        if obj.employee and obj.employee.employee_department:
            return obj.employee.employee_department.name
        return None

    def validate(self, data):
        from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import HierarchyGraphBuilder

        # On a PATCH only the changed keys arrive, so fall back to the instance.
        instance = self.instance
        employee = data.get('employee', getattr(instance, 'employee', None))
        manager = data.get('manager', getattr(instance, 'manager', None))
        hierarchy_level = data.get('hierarchy_level', getattr(instance, 'hierarchy_level', 1))
        is_active = data.get('is_active', getattr(instance, 'is_active', True))
        is_primary = data.get('is_primary', getattr(instance, 'is_primary', False))
        effective_from = data.get('effective_from', getattr(instance, 'effective_from', None))
        effective_to = data.get('effective_to', getattr(instance, 'effective_to', None))

        if employee is None:
            raise serializers.ValidationError("An employee is required.")

        if manager and manager.employee_id == employee.employee_id:
            raise serializers.ValidationError("An employee cannot report to themselves.")

        if hierarchy_level is None or hierarchy_level < 1:
            raise serializers.ValidationError("Hierarchy level must be at least 1.")

        if effective_from and effective_to and effective_to < effective_from:
            raise serializers.ValidationError(
                "The effective-to date cannot be earlier than the effective-from date."
            )

        if manager and employee.employee_company_id and manager.employee_company_id \
                and manager.employee_company_id != employee.employee_company_id:
            raise serializers.ValidationError(
                f"{manager.employee_full_name()} belongs to a different company and "
                f"cannot manage {employee.employee_full_name()}."
            )

        if is_active:
            self._validate_no_active_clash(employee, manager, hierarchy_level, is_primary, instance)

        if manager and HierarchyGraphBuilder.would_create_cycle(
            employee, manager, exclude_record_id=getattr(instance, 'id', None),
        ):
            raise serializers.ValidationError(
                f"{manager.employee_full_name()} already reports to "
                f"{employee.employee_full_name()}, directly or indirectly. "
                f"This reporting line would create a loop."
            )

        return data

    @staticmethod
    def _validate_no_active_clash(employee, manager, hierarchy_level, is_primary, instance):
        """
        Pre-empt the database constraints with messages a person can act on.

        The constraints are the real guarantee; these checks exist so the user sees
        "already reports to Jane at level 2" instead of a raw IntegrityError.
        """
        siblings = EmployeeReportingHierarchy.objects.filter(employee=employee, is_active=True)
        if instance is not None and instance.pk:
            siblings = siblings.exclude(pk=instance.pk)

        clash_on_level = siblings.filter(hierarchy_level=hierarchy_level).select_related('manager').first()
        if clash_on_level:
            existing = (
                f"{clash_on_level.manager.employee_full_name()} ({clash_on_level.manager.employee_id})"
                if clash_on_level.manager else "no manager"
            )
            raise serializers.ValidationError(
                f"{employee.employee_full_name()} already has a reporting line at level "
                f"{hierarchy_level}, to {existing}. Choose a different level."
            )

        if manager:
            clash_on_manager = siblings.filter(manager=manager).first()
            if clash_on_manager:
                raise serializers.ValidationError(
                    f"{employee.employee_full_name()} already reports to "
                    f"{manager.employee_full_name()} at level "
                    f"{clash_on_manager.hierarchy_level}. Choose a different manager."
                )

        if is_primary:
            clash_on_primary = siblings.filter(is_primary=True).select_related('manager').first()
            if clash_on_primary:
                raise serializers.ValidationError(
                    f"{employee.employee_full_name()} already has a primary line manager "
                    f"({clash_on_primary.manager.employee_full_name() if clash_on_primary.manager else 'unset'}). "
                    f"Clear that one first, or file this line as secondary."
                )


class EmployeeReportingHierarchyListSerializer(EmployeeReportingHierarchySerializer):
    """
    The list representation.

    Subclasses rather than duplicates the detail serializer: the two previously
    carried identical field lists and identical (separately buggy) name lookups,
    so they drifted independently.
    """

    class Meta(EmployeeReportingHierarchySerializer.Meta):
        fields = [
            'id', 'employee', 'manager', 'hierarchy_level', 'is_active',
            'company', 'is_primary', 'effective_from', 'effective_to',
            'employee_full_name', 'manager_full_name',
            'employee_designation', 'manager_designation', 'department_name',
        ]


class HierarchyGraphNodeSerializer(serializers.Serializer):
    """One employee in a rendered org graph. Documents the flat payload's shape."""
    id = serializers.CharField()
    name = serializers.CharField(allow_null=True)
    photo = serializers.CharField(allow_null=True)
    status = serializers.CharField(allow_null=True)
    designation = serializers.CharField(allow_null=True)
    department = serializers.CharField(allow_null=True)
    company = serializers.CharField(allow_null=True)
    working_location = serializers.CharField(allow_null=True)
    appointment_location = serializers.CharField(allow_null=True)
    depth = serializers.IntegerField()
    relation = serializers.ChoiceField(choices=['self', 'manager', 'report'])
    is_focus = serializers.BooleanField()
    direct_reports = serializers.IntegerField()
    total_reports = serializers.IntegerField()


class HierarchyGraphEdgeSerializer(serializers.Serializer):
    """One reporting line in a rendered org graph."""
    id = serializers.CharField()
    source = serializers.CharField()
    target = serializers.CharField()
    hierarchy_level = serializers.IntegerField()
    is_primary = serializers.BooleanField()
    record_id = serializers.IntegerField()


class BulkHierarchyAssignRowSerializer(serializers.Serializer):
    """A single row of a bulk assign."""
    employee_id = serializers.CharField()
    manager_id = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    hierarchy_level = serializers.IntegerField(required=False, default=1, min_value=1)
    is_primary = serializers.BooleanField(required=False, default=False)
    effective_from = serializers.DateField(required=False, allow_null=True)


class BulkHierarchyAssignSerializer(serializers.Serializer):
    """
    Bulk manager assignment.

    Only shape and referential checks happen here; each row is then run through
    `EmployeeReportingHierarchySerializer` so bulk and single-record writes cannot
    diverge in what they accept.
    """
    assignments = serializers.ListField(
        child=BulkHierarchyAssignRowSerializer(),
        allow_empty=False,
        help_text="Reporting lines to create or update.",
    )

    def validate_assignments(self, value):
        seen = set()
        for row in value:
            key = (row['employee_id'], row.get('hierarchy_level', 1))
            if key in seen:
                raise serializers.ValidationError(
                    f"Employee {row['employee_id']} appears more than once at level "
                    f"{row.get('hierarchy_level', 1)} in this request."
                )
            seen.add(key)

        employee_ids = {row['employee_id'] for row in value}
        manager_ids = {row['manager_id'] for row in value if row.get('manager_id')}
        known = set(
            EmployeeBasicInformation.objects.filter(
                employee_id__in=employee_ids | manager_ids,
            ).values_list('employee_id', flat=True)
        )

        missing_employees = sorted(employee_ids - known)
        if missing_employees:
            raise serializers.ValidationError(
                f"These employees do not exist: {', '.join(missing_employees)}"
            )

        missing_managers = sorted(manager_ids - known)
        if missing_managers:
            raise serializers.ValidationError(
                f"These managers do not exist: {', '.join(missing_managers)}"
            )

        return value


class HierarchyAnalyticsSerializer(serializers.Serializer):
    """
    Serializer for hierarchy analytics data
    """
    total_employees = serializers.IntegerField()
    total_managers = serializers.IntegerField()
    hierarchy_levels = serializers.DictField()
    employees_without_manager = serializers.IntegerField()
    managers_with_most_subordinates = serializers.ListField(child=serializers.DictField())
    average_span_of_control = serializers.FloatField()


# Serializers for document upload
class DocumentUploadSerializer(serializers.Serializer):
    """Serializer for handling document upload requests"""
    
    document_request_id = serializers.IntegerField(
        help_text="ID of the document request"
    )
    files = serializers.ListField(
        child=serializers.FileField(),
        min_length=1,
        max_length=10,
        help_text="List of files to upload (max 10 files)"
    )
    notes = serializers.CharField(
        max_length=500,
        required=False,
        allow_blank=True,
        help_text="Optional notes for the upload"
    )

    def validate_document_request_id(self, value):
        """Validate that document request exists and is accessible"""
        try:
            document_request = DocumentRequest.objects.get(id=value)
        except DocumentRequest.DoesNotExist:
            raise serializers.ValidationError(
                _("Document request with this ID does not exist")
            )
        
        # Check if request is assigned to current user
        # request = self.context.get('request')
        # if request and hasattr(request, 'user'):
        #     if document_request.assigned_to != request.user:
        #         raise serializers.ValidationError(
        #             _("You are not authorized to upload documents for this request")
        #         )
        
        return value

    def validate_files(self, files):
        """Validate uploaded files"""
        allowed_extensions = ['pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png', 'gif', 'bmp']
        max_file_size = 10 * 1024 * 1024  # 10MB
        
        for file in files:
            # Check file extension
            file_extension = os.path.splitext(file.name)[1][1:].lower()
            if file_extension not in allowed_extensions:
                raise serializers.ValidationError(
                    _("File '{}' has invalid extension. Allowed: {}").format(
                        file.name, ', '.join(allowed_extensions)
                    )
                )
            
            # Check file size
            if file.size > max_file_size:
                raise serializers.ValidationError(
                    _("File '{}' is too large. Maximum size is 10MB").format(file.name)
                )
            
            # Check if file is not empty
            if file.size == 0:
                raise serializers.ValidationError(
                    _("File '{}' is empty").format(file.name)
                )
        
        return files

    # def validate(self, attrs):
    #     """Cross-field validation"""
    #     document_request_id = attrs.get('document_request_id')
        
    #     # Check if user has already uploaded documents for this request
    #     request = self.context.get('request')
    #     if request and hasattr(request, 'user'):
    #         existing_upload = DocumentRecieved.objects.filter(
    #             document_request_id=document_request_id,
    #             uploaded_by=request.user
    #         ).exists()
            
    #         if existing_upload:
    #             raise serializers.ValidationError(
    #                 _("You have already uploaded documents for this request")
    #             )
        
    #     return attrs

from rest_framework import serializers
from django.utils import timezone
from datetime import datetime
from .models import EmployeeInvestments, EmployeeBasicInformation


class EmployeeInvestmentsSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    employee_id_display = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    investment_type_display = serializers.CharField(source='get_investment_type_display', read_only=True)
    declaration_status_display = serializers.CharField(source='get_declaration_status_display', read_only=True)
    investment_document_url = serializers.SerializerMethodField()
    days_to_maturity = serializers.SerializerMethodField()
    is_matured = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeInvestments
        fields = '__all__'
        read_only_fields = ('declaration_date',)
    
    def get_employee_name(self, obj):
        """Get the full name of the employee"""
        if obj.employee:
            return obj.employee.employee_full_name()
        return None
    
    def get_employee_id_display(self, obj):
        """Get the employee ID"""
        if obj.employee:
            return obj.employee.employee_id
        return None
    
    def get_company_name(self, obj):
        """Get the company name of the employee"""
        if obj.employee and obj.employee.employee_company:
            return obj.employee.employee_company.name
        return None
    
    def get_investment_document_url(self, obj):
        """Get the full URL of the investment document"""
        if obj.investment_document:
            request = self.context.get('request')
            if request:
                return request.build_absolute_uri(obj.investment_document.url)
            return obj.investment_document.url
        return None
    
    def get_days_to_maturity(self, obj):
        """Calculate days remaining to maturity"""
        if obj.maturity_date:
            today = timezone.now().date()
            delta = obj.maturity_date - today
            return delta.days
        return None
    
    def get_is_matured(self, obj):
        """Check if the investment has matured"""
        if obj.maturity_date:
            today = timezone.now().date()
            return obj.maturity_date <= today
        return None
    
    def validate_investment_amount(self, value):
        """Validate investment amount"""
        if value <= 0:
            raise serializers.ValidationError("Investment amount must be greater than 0.")
        if value > 99999999.99:  # Based on max_digits=10, decimal_places=2
            raise serializers.ValidationError("Investment amount is too large.")
        return value
    
    def validate_investment_date(self, value):
        """Validate investment date"""
        today = timezone.now().date()
        
        # Investment date should not be in the future
        if value > today:
            raise serializers.ValidationError("Investment date cannot be in the future.")
        
        return value

    
    
    def validate(self, data):
        """Cross-field validation"""
        investment_date = data.get('investment_date')
        maturity_date = data.get('maturity_date')
        employee = data.get('employee')
        fiscal_year = data.get('fiscal_year')
        investment_type = data.get('investment_type')
        investment_amount = data.get('investment_amount')
        
        # Maturity date should be after investment date
        if investment_date and maturity_date:
            if maturity_date <= investment_date:
                raise serializers.ValidationError({
                    'maturity_date': 'Maturity date must be after investment date.'
                })
        
        # Check if employee belongs to a company
        if employee and not employee.employee_company:
            raise serializers.ValidationError({
                'employee': 'Employee must be associated with a company.'
            })
        
        # Validate fiscal year against investment date
        if investment_date and fiscal_year:
            try:
                # Extract start year from fiscal year (assuming format like "2023-24")
                start_year = int(fiscal_year)
                investment_year = investment_date.year
                
                # Investment year should be within the fiscal year range
                if not (start_year <= investment_year <= start_year + 1):
                    raise serializers.ValidationError({
                        'fiscal_year': 'Fiscal year should match the investment date year.'
                    })
            except (ValueError, IndexError):
                pass  # Let fiscal year validation handle format errors
        
        # Check for duplicate investments (same employee, type, amount, date)
        if employee and investment_type and investment_amount and investment_date:
            existing_query = EmployeeInvestments.objects.filter(
                employee=employee,
                investment_type=investment_type,
                investment_amount=investment_amount,
                investment_date=investment_date
            )
            
            # Exclude current instance if updating
            if self.instance:
                existing_query = existing_query.exclude(pk=self.instance.pk)
            
            if existing_query.exists():
                raise serializers.ValidationError({
                    'non_field_errors': 'An investment with the same details already exists for this employee.'
                })
        
        return data
    
    def create(self, validated_data):
        """Override create to handle any custom logic"""
        # Set declaration_status to 'Pending' by default if not provided
        if 'declaration_status' not in validated_data:
            validated_data['declaration_status'] = 'Pending'
        
        return super().create(validated_data)
    
    def update(self, instance, validated_data):
        """Override update to handle status change logic"""
        # If changing from 'Pending' to 'Approved' or 'Rejected', might want to log this
        old_status = instance.declaration_status
        new_status = validated_data.get('declaration_status', old_status)
        
        # Prevent changing status back to pending once approved/rejected (business rule)
        if old_status in ['Approved', 'Rejected'] and new_status == 'Pending':
            raise serializers.ValidationError({
                'declaration_status': 'Cannot change status back to pending once approved or rejected.'
            })
        
        return super().update(instance, validated_data)

class InvestmentSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.SerializerMethodField()
    
    class Meta:
        model = InvestmentSignatoryLayer
        fields = '__all__'

    
    def get_company_name(self, obj):
        if obj.company:
            return obj.company.name
        return None
    
    def validate_signatory_layer(self, value):
        """Validate signatory layer"""
        if value < 1:
            raise serializers.ValidationError("Signatory layer must be at least 1.")
        if value > 10:
            raise serializers.ValidationError("Signatory layer cannot exceed 10.")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        company = data.get('company')
        signatory_layer = data.get('signatory_layer')
        signatory_employee = data.get('signatory_employee')
        
        # Check for duplicate layer in same company
        if company and signatory_layer:
            existing_query = InvestmentSignatoryLayer.objects.filter(
                company=company,
                signatory_layer=signatory_layer
            )
            
            # Exclude current instance if updating
            if self.instance:
                existing_query = existing_query.exclude(pk=self.instance.pk)
            
            if existing_query.exists():
                raise serializers.ValidationError({
                    'signatory_layer': f'A signatory layer with number {signatory_layer} already exists for this company.'
                })
        
        # Signatory employee is required
        if not signatory_employee:
            raise serializers.ValidationError({
                'signatory_employee': 'Signatory employee is required.'
            })
        
        # Validate that signatory employee belongs to the same company
        if signatory_employee and company:
            for employee in signatory_employee:
                print(f"Employee: {employee}")
                if employee.employee_company != company:
                    raise serializers.ValidationError({
                        'signatory_employee': 'Signatory employee must belong to the same company.'
                    })
        
        return data
    
class InvestmentSignatoryApprovalSerializer(serializers.ModelSerializer):
    signatory_layer_number = serializers.SerializerMethodField()
    signatory_name = serializers.SerializerMethodField()
    investment_details = serializers.SerializerMethodField()
    highest_layer_number = serializers.SerializerMethodField()
    approval_status_display = serializers.CharField(source='get_approval_status_display', read_only=True)
    
    class Meta:
        model = InvestmentSignatoryApproval
        fields = '__all__'
        read_only_fields = ('approval_date',)
    
    def get_signatory_layer_number(self, obj):
        """Get the signatory layer number"""
        if obj.signatory_layer:
            return obj.signatory_layer.signatory_layer
        return None
    
    def get_signatory_name(self, obj):
        """Get the names of people who need to approve"""
        if obj.signatory_layer and obj.signatory_layer.signatory_employee.exists():
            employees = obj.signatory_layer.signatory_employee.all()
            names = [emp.employee_full_name() for emp in employees]
            return ", ".join(names)  # Return comma-separated names
        return None
    
    def get_investment_details(self, obj):
        """Get detailed information about the investment"""
        investment = obj.investment
        return {
            "id": investment.id,
            "employee_id": investment.employee.employee_id,
            "employee_name": investment.employee.employee_full_name(),
            "investment_type": investment.investment_type,
            "investment_amount": investment.investment_amount,
            "investment_date": investment.investment_date,
            "maturity_date": investment.maturity_date,
            "fiscal_year": investment.fiscal_year,
            "declaration_status": investment.declaration_status,
            "declaration_date": investment.declaration_date,
            "description": investment.investment_description
        }
    
    def get_highest_layer_number(self, obj):
        """Get the highest layer number for this company"""
        if not obj.investment:
            return None
            
        highest_layer = InvestmentSignatoryLayer.objects.filter(
            company=obj.investment.employee.employee_company
        ).aggregate(Max('signatory_layer'))['signatory_layer__max']
        
        return highest_layer
    
    def validate_approval_status(self, value):
        """Validate approval status"""
        valid_statuses = ['Pending', 'Approved', 'Rejected']
        if value not in valid_statuses:
            raise serializers.ValidationError(f"Approval status must be one of: {', '.join(valid_statuses)}")
        return value
    
    def validate(self, data):
        """Cross-field validation"""
        approval_status = data.get('approval_status')
        comments = data.get('comments')
        
        # Comments required for rejection
        if approval_status == 'rejected' and not comments:
            raise serializers.ValidationError({
                'comments': 'Comments are required when rejecting an investment.'
            })
        
        # Cannot change status from approved/rejected back to pending
        if self.instance and self.instance.approval_status in ['approved', 'rejected']:
            if approval_status == 'pending':
                raise serializers.ValidationError("Cannot change status back to pending once approved or rejected.")
        
        return data
    
class EmployeeEmergencyContactInformationSerializer(serializers.ModelSerializer):
    
    class Meta:
        model = EmployeeEmergencyContactInformation
        fields = [
            'id','employee_id','employee_emergency_contact_name',
            'employee_emergency_contact_relationship','employee_emergency_contact_no',
            'employee_emergency_contact_address'
        ]
    
class EmployeeSpecificHolidaySerializer(serializers.ModelSerializer):
    employee_details = serializers.SerializerMethodField()
    created_by_details = serializers.SerializerMethodField()
    updated_by_details = serializers.SerializerMethodField()
    
    holiday_days = serializers.ListField(
        child=serializers.ChoiceField(choices=EmployeeSpecificHoliday.DAY_CHOICES),
        required=False
    )
    
    class Meta:
        model = EmployeeSpecificHoliday
        fields = '__all__'

    def get_created_by_details(self,obj):
        if obj.created_by:
            return {
                'employee_name':obj.created_by.employee_full_name(),
                'employee_id':obj.created_by.employee_id,
                'department':obj.created_by.employee_department.name,
                'designation':obj.created_by.employee_designation.title,
                
            }

    def get_updated_by_details(self,obj):
        if obj.updated_by:
            return {
                'employee_name':obj.updated_by.employee_full_name(),
                'employee_id':obj.updated_by.employee_id,
                'department':obj.updated_by.employee_department.name,
                'designation':obj.updated_by.employee_designation.title,
                
            }

    def get_employee_details(self,obj):
        if obj.employee:
            return {
                'employee_name':obj.employee.employee_full_name(),
                'designation':obj.employee.employee_designation.title if obj.employee.employee_designation else None,
                'department':obj.employee.employee_department.name if obj.employee.employee_department else  None,
                'location':obj.employee.employee_working_location.name,
                'company':obj.employee.employee_company.name,
                'company_id':obj.employee.employee_company.pk
            }
    
    def to_internal_value(self, data):
        """Don't let the ListField process the data yet"""
        return super(serializers.ModelSerializer, self).to_internal_value(data)
    
    def create(self, validated_data):
        """Convert list to comma-separated string before saving"""
        if 'holiday_days' in validated_data and isinstance(validated_data['holiday_days'], list):
            validated_data['holiday_days'] = ','.join(validated_data['holiday_days'])
        return super().create(validated_data)
    
    def update(self, instance, validated_data):
        """Convert list to comma-separated string before updating"""
        if 'holiday_days' in validated_data and isinstance(validated_data['holiday_days'], list):
            validated_data['holiday_days'] = ','.join(validated_data['holiday_days'])
        return super().update(instance, validated_data)
    
    def to_representation(self, instance):
        """Get representation without calling field's to_representation for holiday_days"""
        ret = {}
        
        # Handle all fields
        for field in self.fields.values():
            if field.field_name == 'holiday_days':
                # Handle holiday_days specially
                value = getattr(instance, 'holiday_days', '')
                if value:
                    ret['holiday_days'] = value.split(',') if isinstance(value, str) else value
                else:
                    ret['holiday_days'] = []
            else:
                # Use default behavior for other fields
                attribute = field.get_attribute(instance)
                ret[field.field_name] = field.to_representation(attribute)
        
        return ret
    
class EmployeeWorkingLocationTransferRequestSerializer(serializers.ModelSerializer):
    approvals = serializers.SerializerMethodField()
    employee_details = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeWorkingLocationTransferRequest
        fields = '__all__'

    def get_employee_details(self,obj):
        if obj.employee:
            employee = obj.employee
            return {
                'employee_id':employee.employee_id,
                'employee_full_name':employee.employee_full_name(),
                'company_name':employee.employee_company.name,
                'designation':employee.employee_designation.title,
                'department':employee.employee_department.name
            }

    def to_internal_value(self, data):
        request = self.context.get('request')
        if not request.data.get('employee'):
            if request and request.user.is_authenticated:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    data = data.copy()
                    data['employee'] = employee.pk
                except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.ValidationError({'employee': 'No employee matching query'})
        else:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.data.get('employee'))
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                    raise serializers.Validation
        return super().to_internal_value(data)
    
    def validate(self, data):
        instance = self.instance
        pending_query = EmployeeWorkingLocationTransferRequest.objects.filter(
            employee=data.get('employee'),
            status='Pending'
        )
        if instance:
            pending_query = pending_query.exclude(pk=instance.pk)
        
        if pending_query.exists():
            raise serializers.ValidationError(f"One Transfer Request already exists in Pending status.")
        
        return data

    def get_approvals(self, obj):

        approval_layers = []
        company = obj.employee.employee_company
        
        # Check which layer the requester belongs to
        requester_layers = EmployeeWorkingLocationTransferSignatoryLayer.get_employee_signatory_layers(
            obj.employee, 
            company
        )
        
        # Determine the starting layer to display
        if requester_layers.exists():
            requester_layer_number = requester_layers.first().signatory_layer
            
            # If requester is in highest layer, no approvals to show
            if EmployeeWorkingLocationTransferSignatoryLayer.is_employee_in_highest_layer(obj.employee, company):
                return []
            
            starting_layer_number = requester_layer_number + 1
        else:
            starting_layer_number = 1
        
        all_approval_layers = obj.approval_layers.filter(
            signatory__signatory_layer__gte=starting_layer_number
        ).order_by('signatory__signatory_layer')
        
        for approval_layer in all_approval_layers:
            signatories = []
            
            # Get all signatories in this layer
            all_layer_signatories = approval_layer.signatory.signatory.all()
            
            for signatory_employee in all_layer_signatories:
                signatory_data = {
                    'employee_id': signatory_employee.employee_id,
                    'employee_name': signatory_employee.employee_full_name(),
                    'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                }
                signatories.append(signatory_data)
            
            action_by_data = None
            if approval_layer.action_by:
                action_by_data = {
                    'employee_id': approval_layer.action_by.employee_id,
                    'employee_name': approval_layer.action_by.employee_full_name(),
                    'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                }
            
            approval_layers.append({
                'layer_type': 'Signatory',
                'layer_number': approval_layer.signatory.signatory_layer,
                'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                'all_signatories': signatories,
                'total_signatories': len(signatories),
                'layer_status': approval_layer.status,
                'action_by': action_by_data,
                'comments': approval_layer.comments,
                'action_date': approval_layer.updated_at,
            })
        
        return approval_layers[::-1]

    
class EmployeeWorkingLocationTransferSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_count = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeWorkingLocationTransferSignatoryLayer
        fields = ['id', 'company', 'company_name', 'signatory_layer', 
                 'signatory', 'signatory_details', 'signatory_count', 
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_signatory_details(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None
            }
            for emp in obj.signatory.all()
        ]
    
    def get_signatory_count(self, obj):
        return obj.signatory.count()
    
    def validate(self, attrs):
        """Validate before save - check layer uniqueness"""
        company = attrs.get('company')
        signatory_layer = attrs.get('signatory_layer')
        
        instance = self.instance
        
        if EmployeeWorkingLocationTransferSignatoryLayer.objects.filter(
            company=company,
            signatory_layer=signatory_layer
        ).exclude(pk=instance.pk if instance else None).exists():
            raise serializers.ValidationError({
                'signatory_layer': f"A signatory layer with number {signatory_layer} already exists for this company."
            })
        
        existing_layers = EmployeeWorkingLocationTransferSignatoryLayer.objects.filter(
            company=company
        ).exclude(pk=instance.pk if instance else None).order_by('signatory_layer')

        if existing_layers.exists():
            existing_layer_numbers = list(existing_layers.values_list('signatory_layer', flat=True))
            
            # If this is not the first layer, check sequential order
            if signatory_layer != 1:
                expected_layer = max(existing_layer_numbers) + 1
                if signatory_layer != expected_layer and signatory_layer not in existing_layer_numbers:
                    raise serializers.ValidationError({
                        'signatory_layer': f"Signatory layer must be sequential. Expected layer {expected_layer}, but got {signatory_layer}."
                    })
        
        return attrs
    
    def validate_employees_not_in_other_layers(self, employees):
        """Validate that employees are not in other layers"""
        for employee in employees:
            existing_layers = EmployeeWorkingLocationTransferSignatoryLayer.objects.filter(
                company=self.company,
                signatory=employee
            ).exclude(pk=self.pk)
            
            if existing_layers.exists():
                from django.core.exceptions import ValidationError
                raise ValidationError(
                    f"Employee {employee} is already assigned to another signatory layer for this company."
                )

class EmployeeWorkingLocationTransferSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='transfer_request.employee.employee_company.name', read_only=True)
    signatory_layer_number = serializers.IntegerField(source='signatory.signatory_layer', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='transfer_request.status', read_only=True)
    action_by = serializers.SerializerMethodField()
    transfer_request_details = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeWorkingLocationTransferSignatoryApprovalLayer
        fields = ['id', 'transfer_request',
                 'company_name', 'signatory', 'signatory_layer_number', 'transfer_request_details',
                 'signatory_details','approvals', 'status', 'status_display', 'comments','action_by',
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_transfer_request_details(self,obj):
        return {
            "employee_id": obj.transfer_request.employee.employee_id,
            "employee_full_name":obj.transfer_request.employee.employee_full_name(),
            "current_working_location":obj.transfer_request.current_location.name,
            "tranferred_location":obj.transfer_request.transferred_location.name,
            "transfer_date":obj.transfer_request.transfer_date,
            "reason":obj.transfer_request.reason
        }
    
    def get_signatory_details(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None
            }
            for emp in obj.signatory.signatory.all()
        ]
    
    def get_action_by(self,obj):
        if obj.action_by:
            return f"{obj.action_by.employee_id} - {obj.action_by.employee_full_name()}"
        
    def get_approvals(self, obj):
        """Get detailed approval information with all signatories in each layer"""
        approval_layers = []
        
        # Get all approval layers ordered by layer number
        all_approval_layers = obj.transfer_request.approval_layers.all().order_by('signatory__signatory_layer')
        
        for approval_layer in all_approval_layers:
            signatories = []
            
            # Get all signatories in this layer
            all_layer_signatories = approval_layer.signatory.signatory.all()
            
            for signatory_employee in all_layer_signatories:
                signatory_data = {
                    'employee_id': signatory_employee.employee_id,
                    'employee_name': signatory_employee.employee_full_name(),
                    'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                }
                signatories.append(signatory_data)
            
            action_by_data = None
            if approval_layer.action_by:
                action_by_data = {
                    'employee_id': approval_layer.action_by.employee_id,
                    'employee_name': approval_layer.action_by.employee_full_name(),
                    'designation': approval_layer.action_by.employee_designation.title if approval_layer.action_by.employee_designation else None,
                }
            
            approval_layers.append({
                'layer_type': 'Signatory',
                'layer_number': approval_layer.signatory.signatory_layer,
                'layer_name': f'Signatory Layer {approval_layer.signatory.signatory_layer}',
                'all_signatories': signatories,
                'total_signatories': len(signatories),
                'layer_status': approval_layer.status,
                'action_by': action_by_data,
                'comments': approval_layer.comments,
                'action_date': approval_layer.updated_at,
            })
        
        return approval_layers[::-1]