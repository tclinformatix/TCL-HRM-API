import traceback
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from service_leave_management.audit_utils import AuditLogMixin
from employee.models import (EmployeeBasicInformation,InvestmentSignatoryLayer)
from system_manager.utils.private_user_data import PrivateUserData
from employee.serializers import InvestmentSignatoryLayerSerializer
from business_company.models import Company
from manage_permissions.manage_permission_decorators import require_permission


class InvestmentSignatoryLayerViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return InvestmentSignatoryLayer.objects.filter(company__in=companies).order_by('-signatory_layer')
    
    @require_permission(['investment-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all investment signatory layers"""
        queryset = self.get_queryset(request)

        serializer = InvestmentSignatoryLayerSerializer(queryset,many=True)

        self.log_action(
            request=request,
            action='READ',
            model_name='InvestmentSignatoryLayer',
            record_id='all'
        )

        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_signatory_layer(self,request,pk=None):

        try:
            signatory_layer = get_object_or_404(InvestmentSignatoryLayer,pk=pk)
            serializer = InvestmentSignatoryLayerSerializer(signatory_layer,many=False)
            self.log_action(
                request=request,
                action='READ',
                model_name='InvestmentSignatoryLayer',
                record_id=pk
            )
            return Response(serializer.data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['investment-signatory'],['create'])
    @action(detail=False,methods=['post'])
    def create_investment_signatory_layer(self,request):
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
            
            serializer_data = {
                'company': company.id,   
                'signatory_layer': signatory_layer,
                'signatory_employee': list(employee_list.values_list('employee_id', flat=True))
            }


            serializer = InvestmentSignatoryLayerSerializer(data=serializer_data)
            if serializer.is_valid():
                instance=serializer.save()
            else:
                print("errors: ",serializer.errors)
            
            self.log_action(
                request=request,
                action='CREATE',
                model_name='InvestmentSignatoryLayer',
                record_id=instance.pk
            )
            return Response(serializer.data,status=status.HTTP_201_CREATED)
        
        except Exception as e:
            print(e)
            traceback.print_exc()
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

    @require_permission(['investment-signatory'],['update'])
    @action(detail=True,methods=['put'])
    def update_investment_signatory_layer(self,request,pk=None):
        try:
            signatory_layer_obj = get_object_or_404(InvestmentSignatoryLayer,pk=pk)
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

            serializer = InvestmentSignatoryLayerSerializer(signatory_layer_obj)

            self.log_action(
                request=request,
                action='UPDATE',
                model_name='InvestmentSignatoryLayer',
                record_id=signatory_layer_obj.pk
            )

            return Response(serializer.data,status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['investment-signatory'],['delete'])
    @action(detail=True,methods=['delete'])
    def delete_investment_signatory_layer(self,request,pk=None):

        try:
            signatory_layer_obj = get_object_or_404(InvestmentSignatoryLayer,pk=pk)
            
            self.log_action(
                request=request,
                action='DELETE',
                model_name='InvestmentSignatoryLayer',
                record_id=signatory_layer_obj.pk
            )
            signatory_layer_obj.delete()
            return Response({"message":"Investment signatory Layer deleted"},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
  