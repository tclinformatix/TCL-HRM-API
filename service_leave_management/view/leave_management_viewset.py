from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.http import FileResponse
import mimetypes
import os
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from ..utils.leave_management import LeaveManagement
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from ..report_generators.generate_pdf_leave_requests import LeaveRequestPDFGenerator
from ..report_generators.generate_leave_summary import LeaveSummaryPDFGenerator
from service_leave_management.models import LeaveRequest
from business_company.models import Company
from datetime import datetime

class LeaveManagementViewset(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee-leave-management"

    @property
    def leave_management(self):
        return LeaveManagement(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utility_information(self, request):
        try:
            return Response(self.leave_management.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['create', 'update'])
    @action(detail=False, methods=["GET"], url_path="eligible-leave-policies")
    def eligible_leave_policies(self, request):
        try:
            return Response(self.leave_management.fetch_employee_eligible_leave_policies(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['create','update'])
    @action(detail=False, methods=["GET"], url_path="leave-policy-breakdown")
    def employee_leave_policy_breakdown(self, request):
        try:
            return Response(self.leave_management.get_employee_leave_policy_breakdown(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create','update'])
    @action(detail=False, methods=["GET"], url_path="leave-request-preview")
    def employee_leave_request_preview(self, request):
        try:
            return Response(self.leave_management.get_leave_request_preview(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="fetch")
    def fetch(self, request):
        try:
            return Response(self.leave_management.fetch_leaves(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="detail")
    def get_details(self, request, pk=None):
        try:
            return Response(self.leave_management.get_leave_details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path=r"documents/(?P<document_id>\d+)/preview")
    def preview_document(self, request, pk=None, document_id=None):
        try:
            document = self.leave_management.get_leave_document(pk, document_id)
            file_name = os.path.basename(document.document.name)
            content_type = mimetypes.guess_type(file_name)[0] or 'application/octet-stream'
            response = FileResponse(document.document.open('rb'), content_type=content_type)
            response['Content-Disposition'] = f'inline; filename="{file_name}"'
            response['Cache-Control'] = 'no-store'
            response['X-Content-Type-Options'] = 'nosniff'
            response['Access-Control-Expose-Headers'] = 'Content-Disposition'
            return response
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="leave-history")
    def leave_history(self, request, pk=None):
        try:
            return Response(self.leave_management.get_employee_leave_history(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="leave-availability")
    def leave_availability(self, request, pk=None):
        try:
            return Response(self.leave_management.get_employee_leave_availability(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_leave_request(self, request):
        try:
            return Response(self.leave_management.create_request(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_leave_request(self, request, pk=None):
        try:
            return Response(self.leave_management.update_request(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['cancel'])
    @action(detail=True, methods=["PATCH"], url_path="cancel")
    def cancel_leave_request(self, request, pk=None):
        try:
            return Response(self.leave_management.cancel_request(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="pending-approvals")
    def pending_approvals(self, request):
        try:
            return Response(self.leave_management.pending_approvals(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['approve'])
    @action(detail=True, methods=["POST"], url_path="approve")
    def approve(self, request, pk=None):
        try:
            resp, http_status = self.leave_management.approve(pk)
            return Response(resp, status=http_status)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['reject'])
    @action(detail=True, methods=["POST"], url_path="reject")
    def reject(self, request, pk=None):
        try:
            resp, http_status = self.leave_management.reject(pk)
            return Response(resp, status=http_status)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['override'])
    @action(detail=True, methods=["POST"], url_path="override-approve")
    def override_approve(self, request, pk=None):
        try:
            resp, http_status = self.leave_management.override_approve(pk)
            return Response(resp, status=http_status)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['override'])
    @action(detail=True, methods=["POST"], url_path="override-reject")
    def override_reject(self, request, pk=None):
        try:
            resp, http_status = self.leave_management.override_reject(pk)
            return Response(resp, status=http_status)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['bulk'])
    @action(detail=False, methods=["POST"], url_path="bulk-action")
    def bulk_action(self, request):
        try:
            return Response(self.leave_management.bulk_approve_reject(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'service_leave_management.LeaveRequest', company='employee__employee_company', location='employee__employee_working_location', model_name='LeaveRequest',record_id=pk,label='Leave Request')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from service_leave_management.models import LeaveRequest
            history = get_model_history(LeaveRequest,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching leave request model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['export'])
    @action(detail=True, methods=['get'])
    def download_leave_request_pdf(self,request,pk=None):
        try:
            leave_request=LeaveRequest.objects.get(id=pk)
            pdf_generator = LeaveRequestPDFGenerator(request=request)
            response=pdf_generator.generate_pdf(leave_request=leave_request)
            return response
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission([permission_name],['export'])
    @action(detail=False, methods=['get'])
    def download_leave_request_summary(self, request):
        try:
            selected_date = self.request.query_params.get('selected_date')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            company_id = self.request.query_params.get('company_id')
            leave_status = self.request.query_params.get('leave_status',[])
            location_ids = self.request.query_params.get('location_ids')
            if location_ids:
                location_ids = [
                    int(location_id.strip())
                    for location_id in location_ids.split(",")
                    if location_id.strip().isdigit()
                ]
            else:
                location_ids = []

            if not leave_status:
                leave_status = ['Pending','Approved','Rejected','Cancelled']
            
            # Get company if provided
            company = None
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                except Company.DoesNotExist:
                    return Response({"error": "Company not found"}, status=status.HTTP_404_NOT_FOUND)
            
            # Convert date strings to date objects if provided
            if selected_date:
                try:
                    selected_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
                except ValueError:
                    return Response({"error": "Invalid selected_date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
            
            if start_date:
                try:
                    start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                except ValueError:
                    return Response({"error": "Invalid start_date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
                    
            if end_date:
                try:
                    end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                except ValueError:
                    return Response({"error": "Invalid end_date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Generate PDF
            pdf_generator = LeaveSummaryPDFGenerator(request=request)
            response = pdf_generator.generate_leave_summary_pdf(
                leave_status=leave_status,
                selected_date=selected_date,
                start_date=start_date,
                end_date=end_date,
                company=company, 
                location_ids=location_ids
            )
            return response
        
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
