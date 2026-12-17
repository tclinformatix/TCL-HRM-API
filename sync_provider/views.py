from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.db.models import Q
from authentication.utils.service_auth import ServiceAuthMixin
from authentication.utils.service_auth import IsVerifiedService
from .authentication import ServiceAuthentication
from .serializers import (
    CompanySerializer, CompanyLocationSerializer, EmployeeSerializer, CompanyImageSerializer,
    EmployeeSkillSyncSerializer, EmployeeSalarySyncSerializer,
    LeaveSyncSerializer, AttendanceSyncSerializer, ShiftSyncSerializer, HolidaySyncSerializer,
)
from business_company.models import Company, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation, EmployeeSkill, EmployeeWorkSchedule
from service_payroll.models import EmployeeSalaryStructure
from service_leave_management.models import LeaveRequest
from attendance.models import AttendanceRecord
from rest_framework.permissions import AllowAny
from notification.utils.service import notification_service
from .pull_utils import paginate
import logging


logger = logging.getLogger(__name__)

@method_decorator(csrf_exempt, name='dispatch')
class BaseSyncView(APIView,ServiceAuthMixin):
    """
    Base view for sync operations with service authentication
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = [IsVerifiedService]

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
            page_list, meta = paginate(Company.objects.all(), request)
            serializer = CompanySerializer(page_list, many=True)

            logger.info(f"Company sync request successful. Count: {meta['count']}")

            return Response({
                'success': True,
                'data': serializer.data,
                'entity_type': 'company',
                **meta,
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

    ``company_reference_id`` is the HRM company id. ERP also holds companies HRM
    does not know, under references such as 'SL01'; those get an empty list, the
    same answer as an id that does not exist.
    """
    def get(self, request):
        try:
            company_reference_id = request.query_params.get('company_reference_id',None)
            companies = Company.objects.all()
            if company_reference_id:
                try:
                    companies = companies.filter(id=int(company_reference_id))
                except ValueError:
                    companies = companies.none()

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
            page_list, meta = paginate(CompanyLocation.objects.all(), request)
            serializer = CompanyLocationSerializer(page_list, many=True)

            logger.info(f"Location sync request successful. Count: {meta['count']}")

            return Response({
                'success': True,
                'data': serializer.data,
                'entity_type': 'location',
                **meta,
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
            page_list, meta = paginate(
                EmployeeBasicInformation.objects.all(), request, order='employee_id')
            serializer = EmployeeSerializer(page_list, many=True)
            logger.info(f"Employee sync request successful. Count: {meta['count']}")

            return Response({
                'success': True,
                'data': serializer.data,
                'entity_type': 'employee',
                **meta,
            })

        except Exception as e:
            logger.error(f"Employee sync failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch employees'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

class SkillSyncView(BaseSyncView):
    """
    GET: Returns all employee skills for full sync to ERP Resource Planning.

    Authentication: Requires valid service authentication headers.
    """

    def get(self, request):
        try:
            skills = EmployeeSkill.objects.select_related('employee', 'skill', 'skill__company').all()
            page_list, meta = paginate(skills, request)
            serializer = EmployeeSkillSyncSerializer(page_list, many=True)

            logger.info(f"Skill sync request successful. Count: {meta['count']}")

            return Response({
                'success': True,
                'data': serializer.data,
                'entity_type': 'skill',
                **meta,
            })

        except Exception as e:
            logger.error(f"Skill sync failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch employee skills'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class EmployeeSalarySyncView(BaseSyncView):
    """
    GET: Returns effective employee salary structures (base salary / hourly rate)
    for sync to ERP Resource Planning rates.

    Authentication: Requires valid service authentication headers.
    """

    def get(self, request):
        try:
            salaries = EmployeeSalaryStructure.objects.select_related(
                'employee', 'employee__employee_company', 'salary_structure'
            ).filter(is_active=True)
            page_list, meta = paginate(salaries, request)
            serializer = EmployeeSalarySyncSerializer(page_list, many=True)

            logger.info(f"Employee salary sync request successful. Count: {meta['count']}")

            return Response({
                'success': True,
                'data': serializer.data,
                'entity_type': 'pay_rate',
                **meta,
            })

        except Exception as e:
            logger.error(f"Employee salary sync failed: {str(e)}", exc_info=True)
            return Response({
                'success': False,
                'error': 'Failed to fetch employee salaries'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class LeaveSyncView(BaseSyncView):
    """
    GET: Returns approved leave windows for sync to ERP availability.
    Optional query params: from=YYYY-MM-DD, to=YYYY-MM-DD (overlap filter).
    """

    def get(self, request):
        try:
            qs = LeaveRequest.objects.select_related('employee', 'employee__employee_company', 'leave_policy').filter(status='Approved')
            date_from = request.query_params.get('from')
            date_to = request.query_params.get('to')
            if date_from:
                qs = qs.filter(leave_end_date__gte=date_from)
            if date_to:
                qs = qs.filter(leave_start_date__lte=date_to)
            page_list, meta = paginate(qs, request)
            serializer = LeaveSyncSerializer(page_list, many=True)
            logger.info(f"Leave sync request successful. Count: {meta['count']}")
            return Response({'success': True, 'data': serializer.data,
                             'entity_type': 'leave', **meta})
        except Exception as e:
            logger.error(f"Leave sync failed: {str(e)}", exc_info=True)
            return Response({'success': False, 'error': 'Failed to fetch leave'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class AttendanceSyncView(BaseSyncView):
    """
    GET: Returns attendance records for sync to ERP actual hours / availability.
    Optional query params: from=YYYY-MM-DD, to=YYYY-MM-DD (on the record date).
    """

    def get(self, request):
        try:
            qs = AttendanceRecord.objects.select_related('employee', 'employee__employee_company').all()
            date_from = request.query_params.get('from')
            date_to = request.query_params.get('to')
            if date_from:
                qs = qs.filter(date__gte=date_from)
            if date_to:
                qs = qs.filter(date__lte=date_to)
            page_list, meta = paginate(qs, request)
            serializer = AttendanceSyncSerializer(page_list, many=True)
            logger.info(f"Attendance sync request successful. Count: {meta['count']}")
            return Response({'success': True, 'data': serializer.data,
                             'entity_type': 'attendance', **meta})
        except Exception as e:
            logger.error(f"Attendance sync failed: {str(e)}", exc_info=True)
            return Response({'success': False, 'error': 'Failed to fetch attendance'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class ShiftSyncView(BaseSyncView):
    """
    GET: Returns current employee shift assignments for sync to ERP ResourceShift.
    """

    def get(self, request):
        try:
            qs = EmployeeWorkSchedule.objects.select_related(
                'employee', 'employee__employee_company', 'workshift').filter(is_current=True)
            page_list, meta = paginate(qs, request)
            serializer = ShiftSyncSerializer(page_list, many=True)
            logger.info(f"Shift sync request successful. Count: {meta['count']}")
            return Response({'success': True, 'data': serializer.data,
                             'entity_type': 'shift', **meta})
        except Exception as e:
            logger.error(f"Shift sync failed: {str(e)}", exc_info=True)
            return Response({'success': False, 'error': 'Failed to fetch shifts'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class HolidaySyncView(BaseSyncView):
    """
    GET: Returns company holidays for sync to ERP calendar module.
    Optional query params: company_id=<Company id>, year=<YYYY> (matches non-recurring
    holidays falling in that year; recurring holidays are always included).
    """

    def get(self, request):
        try:
            qs = Holiday.objects.select_related('company').all()
            company_id = request.query_params.get('company_id')
            year = request.query_params.get('year')
            if company_id:
                qs = qs.filter(company_id=company_id)
            if year:
                qs = qs.filter(
                    Q(is_recurring_weekly=True) | Q(is_recurring_monthly=True) |
                    Q(is_recurring_yearly=True) | Q(date__year=year)
                )
            serializer = HolidaySyncSerializer(qs, many=True)
            logger.info(f"Holiday sync request successful. Count: {qs.count()}")
            return Response({'success': True, 'data': serializer.data,
                             'count': qs.count(), 'entity_type': 'holiday'})
        except Exception as e:
            logger.error(f"Holiday sync failed: {str(e)}", exc_info=True)
            return Response({'success': False, 'error': 'Failed to fetch holidays'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)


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
