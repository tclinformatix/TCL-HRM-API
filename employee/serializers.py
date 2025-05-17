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
    EmployeeBankInformation
)

class EmployeeBasicInformationSerializer(serializers.ModelSerializer):
    employee_full_name = serializers.SerializerMethodField()
    employee_formatted_name = serializers.SerializerMethodField()
    employee_company_name = serializers.SerializerMethodField()
    employee_department_name = serializers.SerializerMethodField()
    employee_designation_name = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeBasicInformation
        fields = '__all__'
        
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
    
    class Meta:
        model = EmployeeEducationalInformation
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


class EmployeeWorkExperienceSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeWorkExperience
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


class EmployeeNationalityInformationSerializer(serializers.ModelSerializer):
    employee_id_details = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeNationalityInformation
        fields = '__all__'
    
    def get_employee_id_details(self, obj):
        return {
            'employee_id': obj.employee_id.employee_id,
            'employee_full_name': obj.employee_id.employee_full_name()
        }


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
    
    class Meta:
        model = EmployeeBasicInformation
        fields = '__all__'
    
    def get_personal_information(self, obj):
        try:
            personal_info = EmployeePersonalInformation.objects.get(employee_id=obj)
            return EmployeePersonalInformationSerializer(personal_info).data
        except EmployeePersonalInformation.DoesNotExist:
            return None
    
    def get_educational_information(self, obj):
        try:
            education_info = EmployeeEducationalInformation.objects.get(employee_id=obj)
            return EmployeeEducationalInformationSerializer(education_info).data
        except EmployeeEducationalInformation.DoesNotExist:
            return None
    
    def get_work_experience(self, obj):
        try:
            work_exp = EmployeeWorkExperience.objects.get(employee_id=obj)
            return EmployeeWorkExperienceSerializer(work_exp).data
        except EmployeeWorkExperience.DoesNotExist:
            return None
    
    def get_nationality_information(self, obj):
        try:
            nationality_info = EmployeeNationalityInformation.objects.get(employee_id=obj)
            return EmployeeNationalityInformationSerializer(nationality_info).data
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