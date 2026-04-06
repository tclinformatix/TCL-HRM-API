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
from system_manager.utils.private_user_data import PrivateUserData
from service_payroll.models import (PayrollSignatoryLayer)
from service_payroll.serializers import PayrollSignatoryLayerSerializer
from business_company.models import Company
from manage_permissions.manage_permission_decorators import require_permission

class PayrollSignatoryLayerViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollSignatoryLayer.objects.filter(company__in=companies).order_by('-signatory_layer')
    
    @require_permission(['payroll-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll signatory layers"""
        queryset = self.get_queryset(request)

        serializer = PayrollSignatoryLayerSerializer(queryset,many=True)

        self.log_action(
            request=request,
            action='READ',
            model_name='PayrollSignatoryLayer',
            record_id='all'
        )

        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_signatory_layer(self,request,pk=None):

        try:
            signatory_layer = get_object_or_404(PayrollSignatoryLayer,pk=pk)
            serializer = PayrollSignatoryLayerSerializer(signatory_layer,many=False)
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollSignatoryLayer',
                record_id=pk
            )
            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['payroll-signatory'],['create'])
    @action(detail=False,methods=['post'])
    def create_payroll_signatory_layer(self,request):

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
            created_signatory_layer = PayrollSignatoryLayer.objects.create(
                company = company,
                signatory_layer = signatory_layer
            )

            created_signatory_layer.set_signatories(employee_list)
            created_signatory_layer.save()

            serializer = PayrollSignatoryLayerSerializer(created_signatory_layer)

            self.log_action(
                request=request,
                action='CREATE',
                model_name='PayrollSignatoryLayer',
                record_id=created_signatory_layer.pk
            )
            return Response(serializer.data,status=status.HTTP_201_CREATED)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

    @require_permission(['payroll-signatory'],['update'])
    @action(detail=True,methods=['put'])
    def update_payroll_signatory_layer(self,request,pk=None):
        try:
            signatory_layer_obj = get_object_or_404(PayrollSignatoryLayer,pk=pk)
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

            serializer = PayrollSignatoryLayerSerializer(signatory_layer_obj)

            self.log_action(
                request=request,
                action='UPDATE',
                model_name='PayrollSignatoryLayer',
                record_id=signatory_layer_obj.pk
            )

            return Response(serializer.data,status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['payroll-signatory'],['delete'])
    @action(detail=True,methods=['delete'])
    def delete_payroll_signatory_layer(self,request,pk=None):

        try:
            signatory_layer_obj = get_object_or_404(PayrollSignatoryLayer,pk=pk)
            
            self.log_action(
                request=request,
                action='DELETE',
                model_name='PayrollSignatoryLayer',
                record_id=signatory_layer_obj.pk
            )
            signatory_layer_obj.delete()
            return Response({"message":"Payroll signatory Layer deleted"},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    