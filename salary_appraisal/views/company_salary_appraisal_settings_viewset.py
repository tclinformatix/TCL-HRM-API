from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db import transaction
from system_manager.utils.private_user_data import PrivateUserData
from service_leave_management.audit_utils import AuditLogMixin
from ..models import CompanySalaryAppraisalSettings
from ..serializer import CompanySalaryAppraisalSettingsSerializer
from business_company.models import Company
from business_company.serializers import CompanySerializer
from manage_permissions.manage_permission_decorators import require_permission

COMPANY_SALARY_APPRAISAL_SETTINGS = 'CompanySalaryAppraisalSettings'

class CompanySalaryAppraisalSettingsViewSet(AuditLogMixin, viewsets.ViewSet):
    
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self, request):

        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return CompanySalaryAppraisalSettings.objects.filter(company__in=companies).select_related('company')
    
    @require_permission(['company-salary-appraisal-settings'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def fetch_utils(self,request):
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            company_data = CompanySerializer(companies,many=True).data

            data = {
                'companies':company_data
            }
            return Response(data,status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    
    @require_permission(['company-salary-appraisal-settings'],['view'])
    @action(detail=False, methods=['get'], url_path='fetch-all')
    def fetch_all(self, request):
        """Fetch all salary appraisal settings for user's companies"""
        try:
            queryset = self.get_queryset(request)
            serializer = CompanySalaryAppraisalSettingsSerializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='READ',
                model_name=COMPANY_SALARY_APPRAISAL_SETTINGS,
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-salary-appraisal-settings'],['view'])
    @action(detail=False, methods=['get'], url_path='fetch-by-company')
    def fetch_by_company(self, request):
        """Fetch salary appraisal settings for a specific company"""
        try:
            company_id = request.query_params.get('company_id')
            
            if not company_id:
                return Response(
                    {"error": "company_id is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                settings = self.get_queryset(request).get(company_id=company_id)
            except CompanySalaryAppraisalSettings.DoesNotExist:
                return Response(
                    {"error": "Settings not found for this company"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            serializer = CompanySalaryAppraisalSettingsSerializer(settings)
            
            self.log_action(
                request=request,
                action='READ',
                model_name=COMPANY_SALARY_APPRAISAL_SETTINGS,
                record_id=settings.id
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-salary-appraisal-settings'],['view'])
    @action(detail=True, methods=['get'], url_path='fetch-one')
    def fetch_one(self, request, pk=None):
        """Fetch a single salary appraisal settings record"""
        try:
            settings = get_object_or_404(
                self.get_queryset(request), 
                pk=pk
            )
            serializer = CompanySalaryAppraisalSettingsSerializer(settings)
            
            self.log_action(
                request=request,
                action='READ',
                model_name=COMPANY_SALARY_APPRAISAL_SETTINGS,
                record_id=pk
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-salary-appraisal-settings'],['create'])
    @action(detail=False, methods=['post'], url_path='create')
    def create_settings(self, request):
        """Create salary appraisal settings for a company"""
        try:
            company_id = request.data.get('company')
            
            if not company_id:
                return Response(
                    {"error": "company_id is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check if settings already exist for this company
            if CompanySalaryAppraisalSettings.objects.filter(company_id=company_id).exists():
                return Response(
                    {"error": "Settings already exist for this company. Use update instead."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(pk=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                serializer = CompanySalaryAppraisalSettingsSerializer(data=request.data)
                
                if serializer.is_valid():
                    settings = serializer.save()
                    
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name=COMPANY_SALARY_APPRAISAL_SETTINGS,
                        record_id=settings.id,
                        changes={
                            'company': company.name,
                            'policy': settings.policy,
                            'date': str(settings.date) if settings.date else None,
                            'is_department_lead_first_signatory': settings.is_department_lead_first_signatory
                        }
                    )
                    
                    return Response(
                        {
                            "message": "Salary appraisal settings created successfully",
                            "data": serializer.data
                        }, 
                        status=status.HTTP_201_CREATED
                    )
                else:
                    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-salary-appraisal-settings'],['update'])
    @action(detail=True, methods=['put', 'patch'], url_path='update')
    def update_settings(self, request, pk=None):
        """Update salary appraisal settings"""
        try:
            settings = get_object_or_404(
                self.get_queryset(request), 
                pk=pk
            )
            
            # Store old values for logging
            old_values = {
                'policy': settings.policy,
                'date': str(settings.date) if settings.date else None,
                'month':str(settings.month) if settings.month else None,
                'is_department_lead_first_signatory': settings.is_department_lead_first_signatory
            }
            
            with transaction.atomic():
                serializer = CompanySalaryAppraisalSettingsSerializer(
                    settings, 
                    data=request.data, 
                    partial=request.method == 'PATCH'
                )
                
                if serializer.is_valid():
                    updated_settings = serializer.save()
                    
                    # Log changes
                    new_values = {
                        'policy': updated_settings.policy,
                        'date': str(updated_settings.date) if updated_settings.date else None,
                        'month':str(updated_settings.month) if updated_settings.month else None,
                        'is_department_lead_first_signatory': updated_settings.is_department_lead_first_signatory
                    }
                    
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name=COMPANY_SALARY_APPRAISAL_SETTINGS,
                        record_id=pk,
                        changes={
                            'old_values': old_values,
                            'new_values': new_values
                        }
                    )
                    
                    return Response(
                        {
                            "message": "Salary appraisal settings updated successfully",
                            "data": serializer.data
                        }, 
                        status=status.HTTP_200_OK
                    )
                else:
                    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['company-salary-appraisal-settings'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete')
    def delete_settings(self, request, pk=None):
        """Delete salary appraisal settings"""
        try:
            settings = get_object_or_404(self.get_queryset(request), pk=pk)
            
            company_name = settings.company.name
            
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name=COMPANY_SALARY_APPRAISAL_SETTINGS,
                    record_id=pk,
                    changes={'company': company_name}
                )
                
                settings.delete()
                
                return Response(
                    {"message": "Salary appraisal settings deleted successfully"}, 
                    status=status.HTTP_200_OK
                )
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)