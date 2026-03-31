from ..models import (EncashmentRequest,CompanyLeavePolicy,EmployeeLeaveBalance,
                      EncashmentSignatoryLayer,EncashmentSignatoryApprovalLayer)
from employee.models import EmployeeBasicInformation
from decimal import Decimal,ROUND_HALF_UP
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EncashmentRequestSerializer,EncashmentSignatoryApprovalLayerSerializer
from django.utils import timezone
from notification.utils.service import notification_service
from service_payroll.models import EmployeeSalaryStructure,PayrollSettings
import calendar
from system_manager.utils.private_user_data import PrivateUserData


class EncashmentUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)

    def fetch_employee_salary_per_day(self,employee):

        try:
            today = timezone.now().date()
            month_start = today.replace(day=1)
            last_day = calendar.monthrange(today.year, today.month)[1]
            month_end = today.replace(day=last_day)

            employee_salary_structure = EmployeeSalaryStructure.objects.filter(employee=employee).first()
            employee_salary = employee_salary_structure.salary_amount
            payroll_settings = PayrollSettings.objects.filter(company=employee.employee_company).first()

            if payroll_settings.use_fixed_30_days:
                total_working_days_in_the_current_month = 30 #according to labor law in BD
            else:
                total_working_days_in_the_current_month = (month_end - month_start).days + 1

            salary_per_day_this_month = Decimal(employee_salary / total_working_days_in_the_current_month).quantize(Decimal('1'), rounding=ROUND_HALF_UP) if total_working_days_in_the_current_month > 0 else 0
            return salary_per_day_this_month
        except Exception as e:
            return Response({'error':f'Error fetching employee per day salary: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)

    def fetch_my_earned_leave_balance(self):

        try:
            companies,locations = self.get_user_allowed_data(self.request)
            employee_username = self.request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return 0
            earned_leave  = CompanyLeavePolicy.objects.filter(include_earned_leave=True,is_active=True,company__in=companies).first()
            my_balance = EmployeeLeaveBalance.objects.filter(employee=employee,year=timezone.now().year,leave_policy=earned_leave).first()
            if my_balance:
                return my_balance.leave_balance
            else:
                return 0
        except Exception as e:
            return Response({'error':f'Error fetching my earned leave balance: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)

    def fetch_my_encashment_requests(self):

        try:
            employee_username = self.request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return {}
            employee_encashment_requests = EncashmentRequest.objects.filter(employee=employee).order_by('-pk')
            encashment_serializer = EncashmentRequestSerializer(employee_encashment_requests,many=True)
            return encashment_serializer.data

        except Exception as e:
            return {'error':f'Error fetching my encashment requests: {str(e)}'}

    def create_encashment_request(self):

        try:
            data = self.request.data
            serializer = EncashmentRequestSerializer(data=data,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                encashment_data = serializer.data
                self.create_request_to_signatory(encashment_data['id'])
                return encashment_data
            else:
                return serializer.errors

        except Exception as e:
            return Response({'error':f'Error creating encashment request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def update_encashment_request(self, encashment_pk):
        try:
            data = self.request.data
            instance = EncashmentRequest.objects.get(pk=encashment_pk)
            if instance.status != 'Pending':
                return {'error': 'Cannot update, as not in pending status'}
            serializer = EncashmentRequestSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}
                
        except EncashmentRequest.DoesNotExist:
            return {'error': 'Encashment request not found'}
        except Exception as e:
            return {'error': f'Error updating encashment request: {str(e)}'}
        
    def cancel_encashment_request(self,encashment_pk):
        try:
            instance = EncashmentRequest.objects.get(pk=encashment_pk)
            if instance.status=='Cancelled':
                return {'error':'Already in cancelled status'}
            if instance.status != 'Pending':
                return {'error':'Cannot cancel, as not in pending status'}
            instance.status = 'Cancelled'
            instance.save()
            return EncashmentRequestSerializer(instance).data
        except Exception as e:
            return Response({'error':f'Error cancelling encashment request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def fetch_signatory_approvals(self):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error':'No employee matching query'},status=status.HTTP_400_BAD_REQUEST)
            
            signatory_requests = EncashmentSignatoryApprovalLayer.objects.filter(signatory__signatory__in=[employee]).order_by('-pk')
            serializer = EncashmentSignatoryApprovalLayerSerializer(signatory_requests,many=True)
            return serializer.data
        except Exception as e:
            return Response({'error':f'Error fetching requests of signatories: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def can_approve_or_reject(self,enchasment_id):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error':'No employee matching query'},status=status.HTTP_400_BAD_REQUEST)

            encashment_request = EncashmentRequest.objects.get(pk=enchasment_id)
            current_approval_layer_people = EncashmentSignatoryApprovalLayer.get_current_approval_layer_people(encashment_request)
            if employee in current_approval_layer_people:
                return True
            return False
        except Exception as e:
            return Response({'error':f'Error processing if user can approve or reject: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    def can_override(self):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error':'No employee matching query'},status=status.HTTP_400_BAD_REQUEST)
            
            if EncashmentSignatoryLayer.is_employee_in_highest_layer(employee,employee.employee_company):
                return True
            else:
                return False
        except Exception as e:
            return Response({'error':f'Error fetching requests of signatories: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    
    def create_request_to_signatory(self,encashment_id):
        try:
            encashment_request = EncashmentRequest.objects.get(pk=encashment_id)
            get_or_create = encashment_request.get_or_create_current_approval_layer()
            if type(get_or_create) is dict and 'error' in get_or_create:
                return Response(get_or_create,status=status.HTTP_400_BAD_REQUEST)
            elif type(get_or_create) is dict and 'success' in get_or_create:
                #all layer approved, notify user and change status
                self.all_layer_approved(encashment_request)
                return {'success':'Encashment approved'}
            
            self._notify_current_approval_layer(encashment_request)

        except Exception as e:
            print(f'Error creating request to signatory: {str(e)}')
            return Response({'error':f'Error creating request to signatory: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def override_encashment_request_by_highest_layer(self,encashment_approval_request_id):
        try:
            approval = EncashmentSignatoryApprovalLayer.objects.get(pk=encashment_approval_request_id)
            encashment_request = EncashmentRequest.objects.get(pk=approval.encashment_request.pk)
            status_ = self.request.data.get('status')
            comments = self.request.data.get('comments')

            if not comments:
                comments = {}
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id = self.request.user.username)
            except:
                return Response({'error':'Employee matching query does not exists'},status=status.HTTP_400_BAD_REQUEST)
            
            if not EncashmentSignatoryLayer.is_employee_in_highest_layer(employee,employee.employee_company):
                return Response({'error':'You do not have permission to do this'},status=status.HTTP_400_BAD_REQUEST)
            
            highest_layer = EncashmentSignatoryLayer.objects.filter(company=employee.employee_company).order_by('-signatory_layer').first()
            highest_layer_approval,created = EncashmentSignatoryApprovalLayer.objects.get_or_create(
                encashment_request = encashment_request,
                signatory = highest_layer,
                action_by = employee
            )
            highest_layer_approval.status = status_
            highest_layer_approval.comments = comments
            highest_layer_approval.save()
            if status_ == 'Approved':
                self.all_layer_approved(encashment_request)
            elif status_ == 'Rejected':
                if encashment_request.status == 'Approved':
                    balance = encashment_request.number_of_days_requested
                    leave_policy = CompanyLeavePolicy.objects.filter(include_earned_leave=True,is_active=True).first()
                    employee_earned_leave_balance = EmployeeLeaveBalance.objects.filter(employee=encashment_request.employee,
                                                                                        year = timezone.now().year,
                                                                                        leave_policy=leave_policy).first()
                    employee_earned_leave_balance.leave_balance += balance
                    employee_earned_leave_balance.save()
                    encashment_request.status = 'Rejected'
                    encashment_request.save()
                    link = notification_service.generate_link(f'leave-management/employee-encashment?id={encashment_request.pk}')

                    notification = notification_service.create_notification(title=f"Encashment request rejected",description=f"Your encashment request for {encashment_request.number_of_days_requested} days got rejected.",
                                                                        link=link,company=encashment_request.employee.employee_company)
                    notification_service.send_to_user(notification,encashment_request.employee.employee_id)
            return True
        except Exception as e:
            return Response({'error':f'Error overriding request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def approve_encashment_request(self,approve_id):
        try:

            encashment_approve = EncashmentSignatoryApprovalLayer.objects.get(pk=approve_id)
            if encashment_approve.encashment_request.status != 'Pending':
                return Response({'error':'Cannot Approve Now'},status=status.HTTP_400_BAD_REQUEST)
            data = self.request.data
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id = self.request.user.username)
            except:
                return Response({'error':'You cannot approve'},status=status.HTTP_400_BAD_REQUEST)
            if not encashment_approve.is_previous_layer_approved():
                return Response({'error':'Previous layer did not approve yet, cannot accept'},status=status.HTTP_400_BAD_REQUEST)
            if not EncashmentSignatoryApprovalLayer.can_approve_or_reject(employee,encashment_approve.encashment_request):
                return Response({'error':'You do have permission to approve'},status=status.HTTP_400_BAD_REQUEST)
            
            comments = data.get('comments','')
            status_ = 'Approved'
            action_by = employee

            encashment_approve.comments = comments
            encashment_approve.status = status_
            encashment_approve.action_by = action_by
            encashment_approve.save()

            #create next layer request
            self.create_request_to_signatory(encashment_approve.encashment_request.id)
            return True
        except Exception as e:
            return Response({'error':f'Error approving request by signatory: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def reject_encashment_request(self,approve_id):
        try:

            encashment_reject = EncashmentSignatoryApprovalLayer.objects.get(pk=approve_id)
            data = self.request.data
            if encashment_reject.encashment_request.status != 'Pending':
                return Response({'error':'Cannot Reject Now'},status=status.HTTP_400_BAD_REQUEST)

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id = self.request.user.username)
            except:
                return Response({'error':'You cannot approve'},status=status.HTTP_400_BAD_REQUEST)
            if not encashment_reject.is_previous_layer_approved():
                return Response({'error':'Previous layer did not approve yet, cannot reject'},status=status.HTTP_400_BAD_REQUEST)
            if not EncashmentSignatoryApprovalLayer.can_approve_or_reject(employee,encashment_reject.encashment_request):
                return Response({'error':'You do have permission to reject'},status=status.HTTP_400_BAD_REQUEST)

            comments = data.get('comments','')
            status_ = 'Rejected'
            action_by = employee

            encashment_reject.comments = comments
            encashment_reject.status = status_
            encashment_reject.action_by = action_by
            encashment_reject.save()

            encashment_reject.encashment_request.status = 'Rejected'
            encashment_reject.encashment_request.save()

            #notify user
            link = notification_service.generate_link(f'leave-management/employee-encashment?id={encashment_reject.encashment_request.pk}')

            notification = notification_service.create_notification(title=f"Encashment request rejected",description=f"Your encashment request for {encashment_reject.encashment_request.number_of_days_requested} days got rejected.",
                                                                link=link,company=encashment_reject.encashment_request.employee.employee_company)
            notification_service.send_to_user(notification,encashment_reject.encashment_request.employee.employee_id)
            return True
        except Exception as e:
            return Response({'error':f'Error rejecting request by signatory: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def all_layer_approved(self,encashment_request):

        try:
            encashment_request.status='Approved'
            encashment_request.save()
            leave_policy = CompanyLeavePolicy.objects.filter(include_earned_leave=True,is_active=True).first()
            employee_earned_leave_balance = EmployeeLeaveBalance.objects.filter(employee=encashment_request.employee,
                                                                                year = timezone.now().year,
                                                                                leave_policy=leave_policy).first()
            employee_earned_leave_balance.leave_balance -= encashment_request.number_of_days_requested
            employee_earned_leave_balance.save()

            employee_salary_per_day = self.fetch_employee_salary_per_day(encashment_request.employee)
            encashment_request.total_amount_encashed = employee_salary_per_day * encashment_request.number_of_days_requested
            encashment_request.save()

            link = notification_service.generate_link(f'leave-management/employee-encashment?id={encashment_request.pk}')

            notification = notification_service.create_notification(title=f"Encashment request approved",description=f"Your encashment request for {encashment_request.number_of_days_requested} days got approved.",
                                                                link=link,company=encashment_request.employee.employee_company)
            notification_service.send_to_user(notification,encashment_request.employee.employee_id)
        except Exception as e:
            return Response({'error':f'Error approving effective request for encashment: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def _notify_current_approval_layer(self, encashment_request):

        current_approval_layer = EncashmentSignatoryApprovalLayer.get_current_approval_layer_people(encashment_request)
        current_layer = EncashmentSignatoryApprovalLayer.get_current_approval_layer(encashment_request)
        
        link = notification_service.generate_link(f'leave-management/encashment-approval?id={current_layer.pk}')
        
        for person in current_approval_layer:
            title = f"Encashment Approval Required"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"Encashment request requires approval for {encashment_request.employee.employee_full_name()}({encashment_request.employee.employee_id}).",
                company=encashment_request.employee.employee_company
            )
            notification_service.send_to_user(notification, person.employee_id)