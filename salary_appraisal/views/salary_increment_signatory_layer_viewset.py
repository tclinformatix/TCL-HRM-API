from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from service_leave_management.audit_utils import AuditLogMixin
from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeBasicInformationSerializer
from system_manager.utils.private_user_data import PrivateUserData
from ..models import (SalaryIncrementSignatoryLayer)
from ..serializer import (SalaryIncrementSignatoryLayerSerializer)
from business_company.models import Company
from business_company.serializers import CompanySerializer
from manage_permissions.manage_permission_decorators import require_permission

SALARY_INCREMENT_SIGNATORY_LAYER = 'SalaryIncrementSignatoryLayer'


class SalaryIncrementSignatoryLayerViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryIncrementSignatoryLayer.objects.filter(company__in=companies).order_by('-signatory_layer')
    
    @require_permission(['salary-increment-signatory-layer'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def fetch_utils(self,request):
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            company_id = request.query_params.get('company_id')
            if company_id:
                company = Company.objects.get(pk=company_id)
                employees= EmployeeBasicInformation.objects.filter(employee_company=company)
            else:
                employees = EmployeeBasicInformation.objects.filter(employee_company__in=companies)
            company_data = CompanySerializer(companies,many=True).data
            employee_data = EmployeeBasicInformationSerializer(employees,many=True).data

            data = {
                'companies':company_data,
                'employees':employee_data
            }
            return Response(data,status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['salary-increment-signatory-layer'],['view'])
    @action(detail=False, methods=['get'],url_name='fetch-all',url_path='fetch-all')
    def fetch_all(self, request):
        """Fetch all salary increment signatory layers"""
        queryset = self.get_queryset(request)

        serializer = SalaryIncrementSignatoryLayerSerializer(queryset,many=True)

        self.log_action(
            request=request,
            action='READ',
            model_name=SALARY_INCREMENT_SIGNATORY_LAYER,
            record_id='all'
        )

        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_signatory_layer(self,request,pk=None):

        try:
            signatory_layer = get_object_or_404(SalaryIncrementSignatoryLayer,pk=pk)
            serializer = SalaryIncrementSignatoryLayerSerializer(signatory_layer,many=False)
            self.log_action(
                request=request,
                action='READ',
                model_name=SALARY_INCREMENT_SIGNATORY_LAYER,
                record_id=pk
            )
            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['salary-increment-signatory-layer'],['create'])
    @action(detail=False,methods=['post'],url_path='create-salary-increment-signatory-layer')
    def create_salary_increment_signatory_layer(self,request):

        try:

            company_id = request.data.get('company_id')
            signatory_layer = int(request.data.get('signatory_layer'))
            employee_ids = request.data.get('employee_ids',[])

            if not company_id:
                return Response({'error':'Company id is required'},status=status.HTTP_400_BAD_REQUEST)
            if not signatory_layer:
                return Response({'error':'Signatory layer number is required'},status=status.HTTP_400_BAD_REQUEST)
            if not employee_ids:
                return Response({'error':'Employee list for signatory layer is required'},status=status.HTTP_400_BAD_REQUEST)


            employee_list = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
            company = Company.objects.get(id=company_id)
            created_signatory_layer = SalaryIncrementSignatoryLayer.objects.create(
                company = company,
                signatory_layer = signatory_layer
            )

            created_signatory_layer.set_signatories(employee_list)
            created_signatory_layer.save()

            serializer = SalaryIncrementSignatoryLayerSerializer(created_signatory_layer)

            self.log_action(
                request=request,
                action='CREATE',
                model_name= SALARY_INCREMENT_SIGNATORY_LAYER,
                record_id=created_signatory_layer.pk
            )
            return Response(serializer.data,status=status.HTTP_201_CREATED)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

    @require_permission(['salary-increment-signatory-layer'],['update'])
    @action(detail=True,methods=['put'],url_path='update-salary-increment-signatory-layer')
    def update_salary_increment_signatory_layer(self,request,pk=None):
        try:
            signatory_layer_obj = get_object_or_404(SalaryIncrementSignatoryLayer,pk=pk)
            employee_ids = request.data.get('employee_ids',[])
            signatory_layer = request.data.get('signatory_layer')
            company_id = request.data.get('company_id')

            if company_id:
                company = Company.objects.get(id=company_id)
                signatory_layer_obj.company = company
            if signatory_layer:
                signatory_layer_obj.signatory_layer = int(signatory_layer)
            if employee_ids:
                employee_list = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
                signatory_layer_obj.set_signatories(employee_list)
            
            signatory_layer_obj.save()

            serializer = SalaryIncrementSignatoryLayerSerializer(signatory_layer_obj)

            self.log_action(
                request=request,
                action='UPDATE',
                model_name=SALARY_INCREMENT_SIGNATORY_LAYER,
                record_id=signatory_layer_obj.pk
            )

            return Response(serializer.data,status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['salary-increment-signatory-layer'],['delete'])
    @action(detail=True,methods=['delete'],url_path='delete-salary-increment-signatory-layer')
    def delete_payroll_signatory_layer(self,request,pk=None):

        try:
            signatory_layer_obj = get_object_or_404(SalaryIncrementSignatoryLayer,pk=pk)
            
            self.log_action(
                request=request,
                action='DELETE',
                model_name=SALARY_INCREMENT_SIGNATORY_LAYER,
                record_id=signatory_layer_obj.pk
            )
            signatory_layer_obj.delete()
            return Response({"message":"Salary Increment signatory Layer deleted"},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    