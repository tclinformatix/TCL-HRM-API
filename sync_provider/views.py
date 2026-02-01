from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from authentication.utils.service_auth import ServiceAuthMixin
from .authentication import ServiceAuthentication
from .serializers import CompanySerializer, CompanyLocationSerializer, EmployeeSerializer,CompanyImageSerializer
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from rest_framework.permissions import AllowAny
from notification.utils.service import notification_service
import logging


logger = logging.getLogger(__name__)

@method_decorator(csrf_exempt, name='dispatch')
class BaseSyncView(APIView,ServiceAuthMixin):
    """
    Base view for sync operations with service authentication
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = [AllowAny]

class CompanySyncView(BaseSyncView):
    """
    GET: Returns all companies for full sync
    
    Authentication: Requires valid service authentication headers
    - X-Service-Name: Name of requesting service (e.g., 'erp')
    - X-Service-Signature: HMAC-SHA256 signature
    - X-Timestamp: Unix timestamp (within 5 minutes)
    """
    
    def get(self, request):
        try:
            companies = Company.objects.all()
            serializer = CompanySerializer(companies, many=True)
            
            logger.info(f"Company sync request successful. Count: {companies.count()}")
            
            return Response({
                'success': True,
                'data': serializer.data,
                'count': companies.count(),
                'entity_type': 'company'
            })
        
        except Exception as e:
            logger.error(f"Company sync failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch companies'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
class CompanyImageView(BaseSyncView):
    """
    GET: Returns all companies Or filtered company image.
    """
    def get(self, request):
        try:
            company_reference_id = request.query_params.get('company_reference_id',None)
            companies = Company.objects.all()
            if company_reference_id:
                companies  =companies.filter(id=company_reference_id)

            serializer = CompanyImageSerializer(companies, many=True,context={'request':request})
            logger.info(f"Company Image/Logo request successful. Count: {companies.count()}")
            return Response({
                'success': True,
                'data': serializer.data,
                'count': companies.count(),
                'entity_type': 'company'
            })
        
        except Exception as e:
            logger.error(f"Company Image/Logo request failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch companies Image/Logo'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class LocationSyncView(BaseSyncView):
    """
    GET: Returns all locations for full sync
    
    Authentication: Requires valid service authentication headers
    """
    
    def get(self, request):
        try:
            locations = CompanyLocation.objects.all()
            serializer = CompanyLocationSerializer(locations, many=True)
            
            logger.info(f"Location sync request successful. Count: {locations.count()}")
            
            return Response({
                'success': True,
                'data': serializer.data,
                'count': locations.count(),
                'entity_type': 'location'
            })
        
        except Exception as e:
            logger.error(f"Location sync failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch locations'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class EmployeeSyncView(BaseSyncView):
    """
    GET: Returns all employees for full sync
    
    Authentication: Requires valid service authentication headers
    """
    
    def get(self, request):
        try:
            employees = EmployeeBasicInformation.objects.all()
            serializer = EmployeeSerializer(employees, many=True)
            logger.info(f"Employee sync request successful. Count: {employees.count()}")
            
            return Response({
                'success': True,
                'data': serializer.data,
                'count': employees.count(),
                'entity_type': 'employee'
            })
        
        except Exception as e:
            logger.error(f"Employee sync failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch employees'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class HealthCheckView(APIView):
    """
    Health check endpoint (no authentication required)
    This allows ERP to check if HRM is alive before attempting sync
    """
    permission_classes=[AllowAny]
    def get(self, request):
        return Response({
            'status': 'healthy',
            'service': 'HRM Sync API'
        })
    
class NotificationView(BaseSyncView):
    """
    Sends notifications to user.
    This allows ERP to send notifications to HRM Users
    """
    def post(self,request):
        
        try:
            employee_id = request.data.get('employee_id')
            company_id = request.data.get('company_id')
            link = request.data.get('link',None)
            title = request.data.get('title')
            description = request.data.get('description')
            link = notification_service.generate_link(link) if link else ''        
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=link,
                company=Company.objects.get(id=company_id)
            )
            notification_service.send_to_user(notification,employee_id)
            return Response({'success':'Notification Sent'},status=status.HTTP_200_OK)
        
        except Exception:
            return Response({'error':'Notification could not be send'},status=status.HTTP_400_BAD_REQUEST)
