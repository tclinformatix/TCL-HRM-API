from employee.models import (EmployeeBasicInformation,EmployeeWorkingLocationTransferRequest,
                            EmployeeWorkingLocationTransferSignatoryApprovalLayer,
                            EmployeeWorkingLocationTransferSignatoryLayer)
from rest_framework.response import Response
from rest_framework import status
from ..serializers import (EmployeeWorkingLocationTransferRequestSerializer,EmployeeWorkingLocationTransferSignatoryApprovalLayerSerializer,
                           EmployeeBasicInformationSerializer)
from django.utils import timezone
from notification.utils.service import notification_service
from django_celery_beat.models import PeriodicTask, ClockedSchedule
import json
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData
from datetime import datetime, time
from business_company.models import CompanyLocation,Company
from employee.tasks import update_employee_working_location
from business_company.serializers import CompanySerializer,CompanyLocationSerializer

class EmployeeWorkingLocationTransferUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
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


    def fetch_initiator_requests(self):

        try:
            _status = self.request.query_params.get('status',None)
            employee_username = self.request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            except:
                return {}
            if _status:
                initiator_requests = EmployeeWorkingLocationTransferRequest.objects.filter(initiated_by=employee,status=_status).order_by('-pk')
            else:
                initiator_requests = EmployeeWorkingLocationTransferRequest.objects.filter(initiated_by=employee).order_by('-pk')
            serializer = EmployeeWorkingLocationTransferRequestSerializer(initiator_requests,many=True)
            return serializer.data

        except Exception as e:
            return {'error':f'Error fetching requests made by {employee.employee_full_name()}({employee.employee_id}): {str(e)}'}
        
    def fetch_location_transfer_history_requests(self):

        '''Fetches whoe were transferred from the given location to another location'''

        try:
            location_id = self.request.query_params.get('location_id')
            _status = self.request.query_params.get('status',None)
            if not location_id:
                return {'error':'Location Id is required'}
            location = CompanyLocation.objects.get(pk=location_id)

            if _status:
                location_requests = EmployeeWorkingLocationTransferRequest.objects.filter(current_location=location,status=_status).order_by('-pk')
            else:
                location_requests = EmployeeWorkingLocationTransferRequest.objects.filter(current_location=location).order_by('-pk')
            serializer = EmployeeWorkingLocationTransferRequestSerializer(location_requests,many=True)
            return serializer.data

        except Exception as e:
            return {'error':f'Error fetching requests employee working location transfer history: {str(e)}'}
        
    def fetch_request(self,pk):

        try:
            request = EmployeeWorkingLocationTransferRequest.objects.get(pk=pk)
            serializer = EmployeeWorkingLocationTransferRequestSerializer(request)
            return serializer.data
        except Exception as e:
            return {'error':f'Error fetching request of id - {pk}: {str(e)}'}

    def create_transfer_request(self):

        try:
            data = self.request.data
            serializer = EmployeeWorkingLocationTransferRequestSerializer(data=data,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                transfer_data = serializer.data
                self.create_request_to_signatory(transfer_data['id'])
                return transfer_data
            else:
                return serializer.errors

        except Exception as e:
            return Response({'error':f'Error creating transfer request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def update_transfer_request(self, transfer_request_pk):
        try:
            data = self.request.data
            instance = EmployeeWorkingLocationTransferRequest.objects.get(pk=transfer_request_pk)
            if instance.status != 'Pending':
                return {'error': 'Cannot update, as not in pending status'}
            serializer = EmployeeWorkingLocationTransferRequestSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except EmployeeWorkingLocationTransferRequest.DoesNotExist:
            return {'error': 'Employee Working Location Transfer request not found'}
        except Exception as e:
            return {'error': f'Error updating Employee Working Location Transfer  request: {str(e)}'}
        
    def delete_transfer_request(self,tranfer_request_pk):
        try:
            instance = EmployeeWorkingLocationTransferRequest.objects.get(pk=tranfer_request_pk)
            if instance.status != 'Pending':
                return {'error':'Cannot cancel, as not in pending status'}
            self.delete_celery_task(instance)
            instance.delete()
            return {'id':f'id:{tranfer_request_pk} deleted'}
        except Exception as e:
            return {'error':f'Error deleting transfer request: {str(e)}'}
        
    def fetch_signatory_approvals(self):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error':'No employee matching query'},status=status.HTTP_400_BAD_REQUEST)
            
            companies,locations = self.get_user_allowed_data(self.request)
            signatory_requests = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.filter(transfer_request__current_location__in=locations,
                                                                                                      transfer_request__employee__employee_company__in=companies,
                                                                                                      signatory__signatory__in=[employee]).order_by('-pk')
            serializer = EmployeeWorkingLocationTransferSignatoryApprovalLayerSerializer(signatory_requests,many=True)
            return serializer.data
        except Exception as e:
            return Response({'error':f'Error fetching requests of signatories: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def fetch_a_signatory_approval(self,pk):
        try:
            signatory_requests = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.filter(pk=pk)
            serializer = EmployeeWorkingLocationTransferSignatoryApprovalLayerSerializer(signatory_requests,many=True)
            return serializer.data
        except Exception as e:
            return Response({'error':f'Error fetching requests of signatories: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def can_approve_or_reject(self,trasnfer_request_id):
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                return Response({'error':'No employee matching query'},status=status.HTTP_400_BAD_REQUEST)

            transfer_request = EmployeeWorkingLocationTransferRequest.objects.get(pk=trasnfer_request_id)
            current_approval_layer_people = EmployeeWorkingLocationTransferSignatoryApprovalLayer.get_current_approval_layer_people(transfer_request)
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
            
            if EmployeeWorkingLocationTransferSignatoryLayer.is_employee_in_highest_layer(employee,employee.employee_company):
                return True
            else:
                return False
        except Exception as e:
            return Response({'error':f'Error fetching requests of signatories: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    
    def create_request_to_signatory(self,transfer_request_id):
        try:
            transfer_request = EmployeeWorkingLocationTransferRequest.objects.get(pk=transfer_request_id)
            get_or_create = transfer_request.get_or_create_current_approval_layer()
            if type(get_or_create) is dict and 'error' in get_or_create:
                return Response(get_or_create,status=status.HTTP_400_BAD_REQUEST)
            elif type(get_or_create) is dict and 'success' in get_or_create:
                #all layer approved, notify user and change status
                message = self.all_layer_approved(transfer_request)
                return {'success':f'Transfer Request Approved and {message}'}
            
            self._notify_current_approval_layer(transfer_request)

        except Exception as e:
            print(f'Error creating request to signatory: {str(e)}')
            return Response({'error':f'Error creating request to signatory: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def override_transfer_request_by_highest_layer(self,transfer_approval_request_id):
        try:
            approval = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.get(pk=transfer_approval_request_id)
            transfer_request = EmployeeWorkingLocationTransferRequest.objects.select_related('employee','employee__employee_working_location','initiated_by').get(pk=approval.transfer_request.pk)
            status_ = self.request.data.get('status')
            comments = self.request.data.get('comments')

            if not comments:
                comments = {}
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id = self.request.user.username)
            except:
                return Response({'error':'Employee matching query does not exists'},status=status.HTTP_400_BAD_REQUEST)
            
            if not EmployeeWorkingLocationTransferSignatoryLayer.is_employee_in_highest_layer(employee,employee.employee_company):
                return Response({'error':'You do not have permission to do this'},status=status.HTTP_400_BAD_REQUEST)
            
            highest_layer = EmployeeWorkingLocationTransferSignatoryLayer.objects.filter(company=employee.employee_company).order_by('-signatory_layer').first()
            highest_layer_approval = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.get(
                transfer_request = transfer_request,
                signatory = highest_layer
            )
            highest_layer_approval.status = status_
            highest_layer_approval.comments = comments
            highest_layer_approval.save()
            if status_ == 'Approved':
                if transfer_request.status == 'Approved':
                    return Response({'error':f'Already approved, you may reject it'},status=status.HTTP_400_BAD_REQUEST)
                self.all_layer_approved(transfer_request)
            else:
                if transfer_request.status == 'Rejected':
                    return Response({'error':f'Already rejected, you may approve it'},status=status.HTTP_400_BAD_REQUEST)
                
                if transfer_request.status == 'Approved' and transfer_request.transfer_applied:
                    employee = transfer_request.employee
                    employee.employee_working_location = transfer_request.current_location
                    employee.save()
                    self.delete_celery_task(transfer_request)
                    link = notification_service.generate_link(f'employees/employee-working-location-transfer?id={transfer_request.pk}')
                    notification = notification_service.create_notification(title=f"Working Location Trasnfer Request Rejected",description=f"Working Location Transfer Request for employee, {transfer_request.employee.employee_full_name()}({transfer_request.employee.employee_id}) has been rejected.",
                                                                        link=link,company=transfer_request.employee.employee_company)
                    notification_service.send_to_user(notification,transfer_request.initiated_by.employee_id)
                    transfer_request.status = 'Rejected'
                    transfer_request.save()
                else:
                    self.delete_celery_task(transfer_request)
                    link = notification_service.generate_link(f'employees/employee-working-location-transfer?id={transfer_request.pk}')
                    notification = notification_service.create_notification(title=f"Working Location Trasnfer Request Rejected",description=f"Working Location Transfer Request for employee, {transfer_request.employee.employee_full_name()}({transfer_request.employee.employee_id}) has been rejected.",
                                                                        link=link,company=transfer_request.employee.employee_company)
                    notification_service.send_to_user(notification,transfer_request.initiated_by.employee_id)
                    transfer_request.status = 'Rejected'
                    transfer_request.save()
            return True
        except Exception as e:
            return Response({'error':f'Error overriding request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def approve_transfer_request(self,approve_id):
        try:

            trasnfer_approve = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.get(pk=approve_id)
            if trasnfer_approve.transfer_request.status != 'Pending':
                return Response({'error':'Cannot Approve Now'},status=status.HTTP_400_BAD_REQUEST)
            data = self.request.data
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id = self.request.user.username)
            except:
                return Response({'error':'You cannot approve'},status=status.HTTP_400_BAD_REQUEST)
            if not trasnfer_approve.is_previous_layer_approved():
                return Response({'error':'Previous layer did not approve yet, cannot accept'},status=status.HTTP_400_BAD_REQUEST)
            if not EmployeeWorkingLocationTransferSignatoryApprovalLayer.can_approve_or_reject(employee,trasnfer_approve.transfer_request):
                return Response({'error':'You do have permission to approve'},status=status.HTTP_400_BAD_REQUEST)
            
            comments = data.get('comments','')
            status_ = 'Approved'
            action_by = employee

            trasnfer_approve.comments = comments
            trasnfer_approve.status = status_
            trasnfer_approve.action_by = action_by
            trasnfer_approve.save()

            #create next layer request
            self.create_request_to_signatory(trasnfer_approve.transfer_request.id)
            return True
        except Exception as e:
            return Response({'error':f'Error approving request by signatory: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def reject_transfer_request(self,approve_id):
        try:

            transfer_reject = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.select_related('transfer_request','transfer_request__initiated_by').get(pk=approve_id)
            data = self.request.data
            if transfer_reject.transfer_request.status != 'Pending':
                return Response({'error':'Cannot Reject Now'},status=status.HTTP_400_BAD_REQUEST)

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id = self.request.user.username)
            except:
                return Response({'error':'You cannot approve'},status=status.HTTP_400_BAD_REQUEST)
            if not transfer_reject.is_previous_layer_approved():
                return Response({'error':'Previous layer did not approve yet, cannot reject'},status=status.HTTP_400_BAD_REQUEST)
            if not EmployeeWorkingLocationTransferSignatoryApprovalLayer.can_approve_or_reject(employee,transfer_reject.transfer_request):
                return Response({'error':'You do have permission to reject'},status=status.HTTP_400_BAD_REQUEST)

            comments = data.get('comments','')
            status_ = 'Rejected'
            action_by = employee

            transfer_reject.comments = comments
            transfer_reject.status = status_
            transfer_reject.action_by = action_by
            transfer_reject.save()

            transfer_reject.transfer_request.status = 'Rejected'
            transfer_reject.transfer_request.save()

            #notify user
            link = notification_service.generate_link(f'employees/employee-working-location-transfer?id={transfer_reject.pk}') 

            notification = notification_service.create_notification(title=f"Working Location Trasnfer Request Rejected",description=f"Working Location Transfer Request for employee, {transfer_reject.transfer_request.employee.employee_full_name()}({transfer_reject.transfer_request.employee.employee_id}) has been rejected.",
                                                                link=link,company=transfer_reject.transfer_request.employee.employee_company)
            notification_service.send_to_user(notification,transfer_reject.transfer_request.initiated_by.employee_id)
            return True
        except Exception as e:
            return Response({'error':f'Error rejecting request by signatory: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def all_layer_approved(self,transfer_request):

        try:
            transfer_request.status='Approved'
            transfer_request.save()
            self.create_celery_task(transfer_request)
        except Exception as e:
            return Response({'error':f'Error approving effective request for employee working location transfer: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    def _notify_current_approval_layer(self, transfer_request):

        current_approval_layer = EmployeeWorkingLocationTransferSignatoryApprovalLayer.get_current_approval_layer_people(transfer_request)
        current_layer = EmployeeWorkingLocationTransferSignatoryApprovalLayer.get_current_approval_layer(transfer_request)
        
        link = notification_service.generate_link(f'employees/employee-working-location-transfer-approval?id={current_layer.pk}')
        
        for person in current_approval_layer:
            title = f"Approval Required for Working Location Transfer Request"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"Employee, {transfer_request.employee.employee_full_name()}({transfer_request.employee.employee_id}), has a working location transfer request from {transfer_request.current_location.name} to {transfer_request.transferred_location.name} by {transfer_request.initiated_by.employee_full_name()}({transfer_request.initiated_by.employee_id})",
                company=transfer_request.employee.employee_company
            )
            notification_service.send_to_user(notification, person.employee_id)

    def create_celery_task(self,transfer_request):

        today = timezone.localdate()
        transfer_date = transfer_request.transfer_date

        if transfer_date <= today:
            update_employee_working_location.delay(
                str(transfer_request.pk),
                str(transfer_request.employee.employee_id),
                str(transfer_request.transferred_location.pk)
            )
            return "Applied Immediately"

        run_at = timezone.make_aware(datetime(
            year=transfer_request.transfer_date.year,
            month=transfer_request.transfer_date.month,
            day=transfer_request.transfer_date.day,
            hour=1,
            minute=0
        ))

        clocked, created = ClockedSchedule.objects.get_or_create(
            clocked_time=run_at
        )
        task_name = f"PK:{transfer_request.pk}-{transfer_request.employee.employee_full_name()}: Transfer Request"
        PeriodicTask.objects.update_or_create(
            name=task_name,
            defaults={
                'task': 'employee.tasks.update_employee_working_location',
                'clocked':clocked,
                'args': json.dumps([str(transfer_request.employee.employee_id),str(transfer_request.pk),str(transfer_request.transferred_location.pk)]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,
                'description': f'Update Employee Working Location: {transfer_request}'
            }
        )

        return "Scheduled"

    def delete_celery_task(self,transfer_request):

        task_name = f"PK:{transfer_request.pk}-{transfer_request.employee.employee_full_name()}: Transfer Request"
        task = PeriodicTask.objects.filter(name=task_name).first()
        if task:
            task.delete()

    