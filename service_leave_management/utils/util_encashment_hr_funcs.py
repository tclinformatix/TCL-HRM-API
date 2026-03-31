from ..models import (EncashmentRequest,CompanyLeavePolicy,EmployeeLeaveBalance)
from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeBasicInformationSerializer
from business_company.models import Company
from decimal import Decimal,ROUND_HALF_UP
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EncashmentRequestSerializer
from django.utils import timezone
from .utils_encashment_funcs import EncashmentUtils
from django.db.models import Sum, Count
from system_manager.utils.private_user_data import PrivateUserData

class EncashmentHRUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)

    def fetch_encashments(self,year):
        try:
            companies,locations = self.get_user_allowed_data(self.request)
            encashments = EncashmentRequest.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).order_by('-pk','-created_at__year')
            if year:
                encashments = encashments.filter(created_at__year = year).order_by('-pk')
            encashment_serializer = EncashmentRequestSerializer(encashments,many=True)
            return encashment_serializer.data
        
        except Exception as e:
            return Response({'error':f'Error fetching encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def create_encashment(self):
        try:
            data = self.request.data
            serializer = EncashmentRequestSerializer(data=data,context={'request': self.request})
            if serializer.is_valid():
                encashment = serializer.save()
                encashment.status='Approved'

                encashment_utils = EncashmentUtils(self.request)
                employee_salary_per_day = encashment_utils.fetch_employee_salary_per_day(encashment.employee)
                encashment.total_amount_encashed = Decimal( employee_salary_per_day * encashment.number_of_days_requested )
                encashment.save()
                return serializer.data
            else:
                return {'error': serializer.errors}

        except Exception as e:
            return {'error':f'Error creating encashments: {str(e)}'}
        
    def update_encashment(self,pk):
        try:
            data = self.request.data
            instance = EncashmentRequest.objects.get(pk=pk)
            old_number_of_days = instance.number_of_days_requested
            serializer = EncashmentRequestSerializer(instance=instance,data=data,partial=True)
            if serializer.is_valid():
                updated_encashment = serializer.save()
                new_days = data.get('number_of_days_requested')
                updated_encashment.number_of_days_requested = new_days

                encashment_policy = CompanyLeavePolicy.objects.get(include_earned_leave=True)
                employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=updated_encashment.employee,
                                                                          year=timezone.now().year,
                                                                          leave_policy=encashment_policy)

                employee_leave_balance.leave_balance += int(old_number_of_days)
                employee_leave_balance.leave_balance -= int(new_days)
                employee_leave_balance.save()
                
                encashment_utils = EncashmentUtils(self.request)
                employee_salary_per_day = encashment_utils.fetch_employee_salary_per_day(updated_encashment.employee)

                updated_encashment.total_amount_encashed = Decimal(employee_salary_per_day * new_days)
                updated_encashment.save()


                serializer = EncashmentRequestSerializer(updated_encashment)
                return serializer.data

        except Exception as e:
            return Response({'error':f'Error updating encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def delete_encashment(self,pk):
        try:
            instance = EncashmentRequest.objects.get(pk=pk)
            encashment_policy = CompanyLeavePolicy.objects.get(include_earned_leave=True)
            employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=instance.employee,
                                                                        year=timezone.now().year,
                                                                        leave_policy=encashment_policy)
            employee_leave_balance.leave_balance += int(instance.number_of_days_requested)
            employee_leave_balance.save()
            instance.delete()
            return True
        except Exception as e:
            return Response({'error':f'Error deleting encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def earned_leave_balance_summary(self,year,employee_id):
        try:
            companies,locations = self.get_user_allowed_data(self.request)
            encashment_policy = CompanyLeavePolicy.objects.get(include_earned_leave=True,company__in=companies)
            query = EmployeeLeaveBalance.objects.filter(leave_policy=encashment_policy)
            if year:
                query = query.filter(year=year)
            if employee_id:
                query = query.filter(employee__employee_id=employee_id)
            summary = []
            for balance in query:
                summary.append({
                    'employee_id': balance.employee.employee_id,
                    'employee_name': balance.employee.employee_full_name(),
                    'year': balance.year,
                    'leave_balance': balance.leave_balance,
                    'total_used_days': balance.total_used_days,
                    'department': balance.employee.employee_department.name if balance.employee.employee_department else None,
                })
            return summary
        except Exception as e:
            return Response({'error':f'Error fetching earned leave summary: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def encashment_summary(self,year,employee_id):
        try:

            companies,locations = self.get_user_allowed_data(self.request)
            query = EncashmentRequest.objects.filter(status='Approved',employee__employee_company__in=companies,employee__employee_working_location__in=locations)
            if year:
                query = query.filter(created_at__year=year)
            if employee_id:
                query = query.filter(employee__employee_id=employee_id)
            
            if employee_id:
                summary = query.values(
                    'employee__employee_id',
                    'employee__employee_first_name',
                    'employee__employee_last_name',
                    'created_at__year'
                ).annotate(
                    total_days_encashed=Sum('number_of_days_requested'),
                    total_amount=Sum('total_amount_encashed'),
                    encashment_count=Count('id')
                ).order_by('-created_at__year')
            else:
                summary = query.values(
                    'employee__employee_id',
                    'employee__employee_first_name',
                    'employee__employee_last_name',
                    'created_at__year'
                ).annotate(
                    total_days_encashed=Sum('number_of_days_requested'),
                    total_amount=Sum('total_amount_encashed'),
                    encashment_count=Count('id')
                ).order_by('employee__employee_id', '-created_at__year')
            
            result = []
            for item in summary:
                result.append({
                    'employee_id': item['employee__employee_id'],
                    'employee_name': f"{item['employee__employee_first_name']} {item['employee__employee_last_name']}",
                    'year': item['created_at__year'],
                    'total_days_encashed': item['total_days_encashed'],
                    'total_amount': float(item['total_amount']) if item['total_amount'] else 0,
                    'encashment_count': item['encashment_count']
                })
            return result
        except Exception as e:
            return Response({'error':f'Error fetching encashment summary: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def fetch_all_employee(self):
        try:
            companies,locations = self.get_user_allowed_data(self.request)
            queryset = EmployeeBasicInformation.objects.filter(employee_company__in=companies,employee_working_location__in=locations).order_by('employee_id')
            company_id = self.request.query_params.get('company_id')

            if company_id:
                try:
                    company = Company.objects.get(pk=company_id)
                    queryset = queryset.filter(employee_company=company).order_by('employee_id')
                except:
                    queryset = queryset.order_by('employee_id')
                    pass

            serializer = EmployeeBasicInformationSerializer(queryset, many=True,context={'request': self.request})
            return serializer.data
        
        except Exception as e:
            return {'error':f'Error fetching employees: {str(e)}'}