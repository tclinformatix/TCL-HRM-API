from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from audit.models import CRUDLog
from django.db import transaction
from . models import Holiday
from . serializers import HolidaySerializer
from rest_framework.permissions import IsAuthenticated,AllowAny
import uuid
from django.utils import timezone

class HolidayViewset(viewsets.ModelViewSet):
    """
    ViewSet for Holiday model providing CRUD operations.
    All operations are logged for audit purposes
    """
    queryset=Holiday.objects.all()
    serializer_class=HolidaySerializer
    permission_classes=[AllowAny]

    def get_client_info(self,request):
        """Get client ip and user agent for logging"""
        x_forwarded_for=request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip=x_forwarded_for.split(',')[0]
        else:
            ip=request.META.get('REMOTE_ADDR')
        return{
            'ip_address':ip,
            'user_agent':request.META.get('HTTP_USER_AGENT','')
        }
    def create_log(self,request,action,model_name,record_id=None,changes=None):
        """Create a CRUD log entry"""
        client_info=self.get_client_info(request)

        #Only log if user is authenticated
        user=request.user if request.user.is_authenticated else None

        try:
            CRUDLog.objects.create(
                id=uuid.uuid4(),
                user=user,
                action=action,
                model_name=model_name,
                record_id=str(record_id) if record_id else None,
                timestamp=timezone.now(),
                ip_address=client_info['ip_address'],
                user_agent=client_info['user_agent'],
                changes=changes
            )
        except Exception as e:
            print(f"Error creating CRUD log :{str(e)}")
    
    @action(detail=False,methods=['get'],url_path='get-holiday')
    def get_holiday(self,request):
        """Get all holidays"""
        try:
            queryset=self.get_queryset()
            serializer=self.get_serializer(queryset,many=True)
            
            self.create_log(
                request=request,
                action='READ',
                model_name='Holiday',
                record_id=None,
                changes={'query_params':request.query_params.dict()}
            )
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail":str(e)},status=status.HTTP_400_BAD_REQUEST)
