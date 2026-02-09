from employee.models import (EmployeeBasicInformation)
from rest_framework.response import Response
from rest_framework import status
from ...serializers import (SalaryAdvanceSerializer,SalaryAdvanceSignatoryApprovalLayerSerializer,PayPeriodSerializer,
                            SalaryAdvanceUpdateSerializer)
from ...models import (SalaryAdvance,SalaryAdvanceSignatoryApprovalLayer,SalaryAdvanceSignatoryLayer,
                       AdvanceRecovery,PayPeriod)
from notification.utils.service import notification_service
from system_manager.utils import PrivateUserData
from business_company.models import CompanyLocation,Company
from business_company.serializers import CompanySerializer,CompanyLocationSerializer
from employee.serializers import EmployeeBasicInformationSerializer
from django.db.models import Q
from django.utils import timezone

class SalaryAdvanceUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_employee_utils(self):
        try:
            companies = PrivateUserData._get_user_company_and_location(self.request)[0]
            today = timezone.now().date()
            pay_periods = PayPeriod.objects.filter(
                company__in=companies,
                end_date__gte=today
            ).order_by('start_date')


            data = {
                'pay_periods':PayPeriodSerializer(pay_periods,many=True).data
            }
            return data

        except Exception as e:
            return {'error':'Error fetching employee utils'}
    
    def fetch_utils(self):
        try:
            #employee,company, locations
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            companies_pk = [i.pk for i in companies]

            company = Company.objects.filter(pk__in=companies_pk)
            employee = EmployeeBasicInformation.objects.filter(employee_company__in=companies)
            locations = CompanyLocation.objects.filter(company__in=companies)

            data = {
                'companies':CompanySerializer(company,many=True).data,
                'locations':CompanyLocationSerializer(locations,many=True).data,
                'employees':EmployeeBasicInformationSerializer(employee,many=True).data
            }
            return data

        except Exception as e:
            return {'error':'Error fetching utils'}

    def create_salary_advance_request(self):
        try:
            data = self.request.data
            serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                salary_advance_data = serializer.data
                self.create_request_to_signatory(salary_advance_data['id'])
                return salary_advance_data
            else:
                return serializer.errors

        except Exception as e:
            return Response({'error':f'Error creating salary advance request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def create_employee_salary_advance_request(self):
        try:
            data = self.request.data
            data['employee'] = self.request.user.username
            serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                salary_advance_data = serializer.data
                self.create_request_to_signatory(salary_advance_data['id'])
                return salary_advance_data
            else:
                return serializer.errors

        except Exception as e:
            return Response({'error':f'Error creating salary advance request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def update_employee_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            data['employee'] = self.request.user.username
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING' or SalaryAdvanceSignatoryApprovalLayer.objects.filter(salary_advance=instance,status__in=['Approved','Rejected','Bypassed']).exists():
                return {'error': 'Cannot update, as not in pending status'}
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def update_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING' or SalaryAdvanceSignatoryApprovalLayer.objects.filter(salary_advance=instance,status__in=['Approved','Rejected','Bypassed']).exists():
                return {'error': 'Cannot update, as not in pending status'}
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def can_update_salary_advance_in_signatory(self,salary_advance_pk):
        try:
            if self.can_approve_or_reject(salary_advance_pk) or self.can_override():
                return True
            return False
        
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error checking if salary advance can be updated in signatory layers: {str(e)}'}
        
    def update_salary_advance_request_in_signatory(self, salary_advance_pk):
        try:
            if not (self.can_approve_or_reject(salary_advance_pk) or self.can_override()):
                return {'error':'You cannot edit now'}
            data = self.request.data
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)

            if instance.status in ['APPROVED','REJECTED']:
                return {'error':f'Already {instance.status}. Cannot edit now'}
            serializer = SalaryAdvanceUpdateSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def delete_salary_advance_request(self,salary_advance_pk):
        try:
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING' or SalaryAdvanceSignatoryApprovalLayer.objects.filter(salary_advance=instance,status__in=['Approved','Rejected','Bypassed']).exists():
                return {'error':'Cannot cancel, as not in pending status'}
            instance.delete()
            return {'id':f'id:{salary_advance_pk} deleted'}
        except Exception as e:
            return {'error':f'Error deleting salary advance: {str(e)}'}
        
    def fetch_signatory_approvals(self):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error': 'No employee matching query'}, status=status.HTTP_400_BAD_REQUEST)
            
            signatory_requests = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                Q(signatory__signatory__in=[employee]) |
                Q(line_manager_lead=employee) |
                Q(department_lead=employee)
            ).order_by('-pk').distinct()
            
            serializer = SalaryAdvanceSignatoryApprovalLayerSerializer(signatory_requests, many=True)
            return serializer.data
        except Exception as e:
            return Response({'error': f'Error fetching requests of signatories: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    def fetch_a_signatory_approval(self,pk):
        try:
            signatory_requests = SalaryAdvanceSignatoryApprovalLayer.objects.filter(pk=pk)
            serializer = SalaryAdvanceSignatoryApprovalLayerSerializer(signatory_requests,many=True)
            return serializer.data
        except Exception as e:
            return Response({'error':f'Error fetching requests of signatories: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def can_approve_or_reject(self, salary_advance_id):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error': 'No employee matching query'}, status=status.HTTP_400_BAD_REQUEST)

            salary_advance = SalaryAdvance.objects.get(pk=salary_advance_id)
            return SalaryAdvanceSignatoryApprovalLayer.can_approve_or_reject(employee, salary_advance)
        except Exception as e:
            return Response({'error': f'Error processing if user can approve or reject: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    def can_override(self):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error': 'No employee matching query'}, status=status.HTTP_400_BAD_REQUEST)
            
            if SalaryAdvanceSignatoryLayer.is_employee_in_highest_layer(employee, employee.employee_company):
                return True
            else:
                return False
        except Exception as e:
            return Response({'error': f'Error fetching requests of signatories: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    
    def create_request_to_signatory(self, salary_advance_id):
        try:
            salary_advance = SalaryAdvance.objects.get(pk=salary_advance_id)
            get_or_create = salary_advance.get_or_create_current_approval_layer()
            if type(get_or_create) is dict and 'error' in get_or_create:
                return Response(get_or_create, status=status.HTTP_400_BAD_REQUEST)
            elif type(get_or_create) is dict and 'success' in get_or_create:
                message = self.all_layer_approved(salary_advance)
                return {'success': f'Salary advance Approved and {message}'}
            
            self._notify_current_approval_layer(salary_advance)

        except Exception as e:
            return Response({'error': f'Error creating request to signatory: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    def override_salary_advance_by_highest_layer(self, salary_advance_id):
        try:
            approval = SalaryAdvanceSignatoryApprovalLayer.objects.get(pk=salary_advance_id)
            salary_advance = SalaryAdvance.objects.select_related('employee').get(pk=approval.salary_advance.pk)
            status_ = self.request.data.get('status')
            comments = self.request.data.get('comments')

            if not comments:
                comments = {}
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error': 'Employee matching query does not exists'}, status=status.HTTP_400_BAD_REQUEST)
            
            if not SalaryAdvanceSignatoryLayer.is_employee_in_highest_layer(employee, employee.employee_company):
                return Response({'error': 'You do not have permission to do this'}, status=status.HTTP_400_BAD_REQUEST)
            
            # Find or create highest layer approval
            highest_layer = SalaryAdvanceSignatoryLayer.objects.filter(
                company=employee.employee_company
            ).order_by('-signatory_layer').first()
            
            highest_layer_approval = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                salary_advance=salary_advance,
                signatory=highest_layer,
                layer_type='SIGNATORY'
            ).first()
            
            if highest_layer_approval:
                highest_layer_approval.status = status_
                highest_layer_approval.comments = comments
                highest_layer_approval.action_by = employee
                highest_layer_approval.save()
            
            if status_ == 'Approved':
                if salary_advance.status == 'APPROVED':
                    return Response({'error': f'Already approved, you may reject it'}, status=status.HTTP_400_BAD_REQUEST)
                self.all_layer_approved(salary_advance)
            else:
                if salary_advance.status == 'REJECTED':
                    return Response({'error': f'Already rejected, you may approve it'}, status=status.HTTP_400_BAD_REQUEST)
                else:
                    link = notification_service.generate_link(f'employees/employee-salary-advance-request?id={salary_advance.pk}')
                    notification = notification_service.create_notification(
                        title=f"Salary Advance Rejected",
                        description=f"Your salary advance of amount {salary_advance.advance_amount} has been rejected.",
                        link=link,
                        company=salary_advance.employee.employee_company
                    )
                    notification_service.send_to_user(notification, salary_advance.employee.employee_id)
                    salary_advance.status = 'REJECTED'
                    salary_advance.save()
            return True
        except Exception as e:
            return Response({'error': f'Error overriding salary advance: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    def approve_salary_advance(self, approve_id):
        try:
            salary_advance_approve = SalaryAdvanceSignatoryApprovalLayer.objects.get(pk=approve_id)
            if salary_advance_approve.salary_advance.status != 'PENDING':
                return Response({'error': 'Cannot Approve Now'}, status=status.HTTP_400_BAD_REQUEST)
            data = self.request.data
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error': 'You cannot approve'}, status=status.HTTP_400_BAD_REQUEST)
            
            if not salary_advance_approve.is_previous_layer_approved():
                return Response({'error': 'Previous layer did not approve yet, cannot accept'}, status=status.HTTP_400_BAD_REQUEST)
            
            if not SalaryAdvanceSignatoryApprovalLayer.can_approve_or_reject(employee, salary_advance_approve.salary_advance):
                return Response({'error': 'You do not have permission to approve'}, status=status.HTTP_400_BAD_REQUEST)
            
            comments = data.get('comments', '')
            
            # Handle approval based on layer type
            layer_type = salary_advance_approve.layer_type
            current_order = salary_advance_approve.layer_order
            
            if layer_type in ['LINE_MANAGER', 'DEPARTMENT_HEAD']:
                # For line manager and department head, approve the specific layer for this employee
                if layer_type == 'LINE_MANAGER':
                    employee_layer = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                        salary_advance=salary_advance_approve.salary_advance,
                        layer_type='LINE_MANAGER',
                        layer_order=current_order,
                        line_manager_lead=employee,
                        status='Pending'
                    ).first()
                else:
                    employee_layer = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                        salary_advance=salary_advance_approve.salary_advance,
                        layer_type='DEPARTMENT_HEAD',
                        layer_order=current_order,
                        department_lead=employee,
                        status='Pending'
                    ).first()
                
                if not employee_layer:
                    return Response({'error': 'You do not have permission to approve this layer'}, status=status.HTTP_400_BAD_REQUEST)
                
                employee_layer.comments = comments
                employee_layer.status = 'Approved'
                employee_layer.action_by = employee
                employee_layer.save()
                
                # Bypass other pending layers at the same level
                same_level_pending = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                    salary_advance=salary_advance_approve.salary_advance,
                    layer_type=layer_type,
                    layer_order=current_order,
                    status='Pending'
                ).exclude(pk=employee_layer.pk)
                
                same_level_pending.update(status='Approved')
            else:
                salary_advance_approve.comments = comments
                salary_advance_approve.status = 'Approved'
                salary_advance_approve.action_by = employee
                salary_advance_approve.save()

            # Create next layer request or complete
            self.create_request_to_signatory(salary_advance_approve.salary_advance.id)
            return True
        except Exception as e:
            return Response({'error': f'Error approving request by signatory: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    def reject_salary_advance(self, approve_id):
        try:
            salary_advance_reject = SalaryAdvanceSignatoryApprovalLayer.objects.get(pk=approve_id)
            data = self.request.data
            if salary_advance_reject.salary_advance.status != 'PENDING':
                return Response({'error': 'Cannot Reject Now'}, status=status.HTTP_400_BAD_REQUEST)

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error': 'You cannot reject'}, status=status.HTTP_400_BAD_REQUEST)
            
            if not salary_advance_reject.is_previous_layer_approved():
                return Response({'error': 'Previous layer did not approve yet, cannot reject'}, status=status.HTTP_400_BAD_REQUEST)
            
            if not SalaryAdvanceSignatoryApprovalLayer.can_approve_or_reject(employee, salary_advance_reject.salary_advance):
                return Response({'error': 'You do not have permission to reject'}, status=status.HTTP_400_BAD_REQUEST)

            comments = data.get('comments', '')
            layer_type = salary_advance_reject.layer_type
            current_order = salary_advance_reject.layer_order
            
            if layer_type in ['LINE_MANAGER', 'DEPARTMENT_HEAD']:
                if layer_type == 'LINE_MANAGER':
                    employee_layer = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                        salary_advance=salary_advance_reject.salary_advance,
                        layer_type='LINE_MANAGER',
                        layer_order=current_order,
                        line_manager_lead=employee,
                        status='Pending'
                    ).first()
                else:
                    employee_layer = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
                        salary_advance=salary_advance_reject.salary_advance,
                        layer_type='DEPARTMENT_HEAD',
                        layer_order=current_order,
                        department_lead=employee,
                        status='Pending'
                    ).first()
                
                if not employee_layer:
                    return Response({'error': 'You do not have permission to reject this layer'}, status=status.HTTP_400_BAD_REQUEST)
                
                employee_layer.comments = comments
                employee_layer.status = 'Rejected'
                employee_layer.action_by = employee
                employee_layer.save()
            else:
                salary_advance_reject.comments = comments
                salary_advance_reject.status = 'Rejected'
                salary_advance_reject.action_by = employee
                salary_advance_reject.save()

            salary_advance_reject.salary_advance.status = 'REJECTED'
            salary_advance_reject.salary_advance.save()

            # Notify user
            link = notification_service.generate_link(f'employees/employee-salary-advance-request?id={salary_advance_reject.salary_advance.pk}') 

            notification = notification_service.create_notification(
                title=f"Salary Advance Rejected",
                description=f"Salary Advance for employee, {salary_advance_reject.salary_advance.employee.employee_full_name()}({salary_advance_reject.salary_advance.employee.employee_id}) has been rejected.",
                link=link,
                company=salary_advance_reject.salary_advance.employee.employee_company
            )
            notification_service.send_to_user(notification, salary_advance_reject.salary_advance.employee.employee_id)
            return True
        except Exception as e:
            return Response({'error': f'Error rejecting request by signatory: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    def all_layer_approved(self, salary_advance):
        try:
            salary_advance.status = 'APPROVED'
            salary_advance.save()
            
            all_approval_layers = SalaryAdvanceSignatoryApprovalLayer.objects.filter(salary_advance=salary_advance)
            for layer in all_approval_layers:
                if layer.status == 'Pending':
                    layer.status = 'Bypassed'
                    layer.save()

            link = notification_service.generate_link(f'employees/employee-salary-advance-request?id={salary_advance.pk}')
            notification = notification_service.create_notification(
                title=f"Salary Advance Approved",
                description=f"Your salary advance of amount {salary_advance.advance_amount} has been approved.",
                link=link,
                company=salary_advance.employee.employee_company
            )
            notification_service.send_to_user(notification, salary_advance.employee.employee_id)
        except Exception as e:
            return Response({'error': f'Error approving effective request for salary advance: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    def _notify_current_approval_layer(self, salary_advance):
        current_approval_layer_people = SalaryAdvanceSignatoryApprovalLayer.get_current_approval_layer_people(salary_advance)
        current_layer = SalaryAdvanceSignatoryApprovalLayer.get_current_approval_layer(salary_advance)
        
        if not current_layer:
            return
        
        link = notification_service.generate_link(f'salary-advance/salary-advance-approval?id={current_layer.pk}')
        
        for person in current_approval_layer_people:
            title = f"Approval Required for Salary Advance Request"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"Employee, {salary_advance.employee.employee_full_name()}({salary_advance.employee.employee_id}), has a salary advance request of amount: {salary_advance.advance_amount}",
                company=salary_advance.employee.employee_company
            )
            notification_service.send_to_user(notification, person.employee_id)



    