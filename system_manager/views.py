from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from .utils.common import Common
# Create your views here.
class  CommonViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def _utils(self, request):
        return Common(request)

    @action(detail=False, methods=['GET'],url_path='common-properties')
    def fetch_common_properties(self,request):
        try:
            return Response(self._utils(request).common_details())
        except Exception as e:
            return Response({'error':f"Error fetching common properties: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['GET'],url_path='my-profile')
    def fetch_my_profile(self,request):
        try:
            return Response(self._utils(request).my_profile_details())
        except Exception as e:
            return Response({'error':f"Error fetching my profile: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['GET'],url_path='view-permissions')
    def fetch_view_permissions(self,request):
        try:
            return Response(self._utils(request).employee_permission_feature_and_view_list())
        except Exception as e:
            return Response({'error':f"Error fetching employee permission feature and view list: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)