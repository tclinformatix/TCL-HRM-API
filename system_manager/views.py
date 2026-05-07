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