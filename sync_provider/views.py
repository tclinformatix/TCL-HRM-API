from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from authentication.utils.service_auth import ServiceAuthMixin
from .authentication import ServiceAuthentication
from .serializers import CompanySerializer, CompanyLocationSerializer, EmployeeSerializer
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from rest_framework.permissions import AllowAny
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
            print("Hitting here")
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