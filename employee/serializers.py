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
    EmployeeWorkSchedule
)
from attendance.models import WorkShift
from datetime import timezone
import os

class EmployeeBasicInformationSerializer(serializers.ModelSerializer):
    employee_full_name = serializers.SerializerMethodField()
    employee_formatted_name = serializers.SerializerMethodField()
    employee_company_name = serializers.SerializerMethodField()
    employee_department_name = serializers.SerializerMethodField()
    employee_designation_name = serializers.SerializerMethodField()
    employee_photo_url = serializers.SerializerMethodField() 
    
    class Meta:
        model = EmployeeBasicInformation
        fields = '__all__'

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

    class Meta:
        model = EmployeeBasicInformation
        fields = '__all__'
    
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
        # Validate effective date range
        if 'effective_from' in data and 'effective_to' in data:
            if data['effective_from'] > data['effective_to']:
                raise serializers.ValidationError("Effective from date must be before effective to date")
        
        # Validate overlapping schedules for the same employee
        employee = data.get('employee')
        effective_from = data.get('effective_from')
        effective_to = data.get('effective_to')
        
        # Skip this validation if we don't have enough information
        if employee and effective_from and effective_to:
            # Get instance for update case
            instance_id = self.instance.id if self.instance else None
            
            # Check for overlapping schedules
            overlapping_schedules = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                effective_from__lte=effective_to,
                effective_to__gte=effective_from
            )
            
            # Exclude current instance if we're updating
            if instance_id:
                overlapping_schedules = overlapping_schedules.exclude(id=instance_id)
            
            if overlapping_schedules.exists():
                raise serializers.ValidationError(
                    "This schedule overlaps with an existing schedule for this employee"
                )
        
        # Fix the timezone usage issue
        from django.utils import timezone
        today = timezone.now().date()
        
        if effective_from and effective_to:
            data['is_current'] = effective_from <= today <= effective_to
        
        return data