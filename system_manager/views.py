from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.response import Response
from PIL import Image
from .utils.common import Common

MAX_PROFILE_PICTURE_SIZE = 5 * 1024 * 1024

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

    @action(detail=False, methods=['PATCH'],url_path='my-profile/picture',parser_classes=[MultiPartParser, FormParser])
    def update_my_profile_picture(self,request):
        picture = request.FILES.get('picture')
        if not picture:
            return Response({'error':"'picture' file is required"},status=status.HTTP_400_BAD_REQUEST)
        if not (picture.content_type or '').startswith('image/'):
            return Response({'error':"Uploaded file must be an image"},status=status.HTTP_400_BAD_REQUEST)
        if picture.size > MAX_PROFILE_PICTURE_SIZE:
            return Response({'error':"Image must be 5MB or smaller"},status=status.HTTP_400_BAD_REQUEST)
        try:
            Image.open(picture).verify()
            picture.seek(0)
        except Exception:
            return Response({'error':"Uploaded file is not a valid image"},status=status.HTTP_400_BAD_REQUEST)

        try:
            result = self._utils(request).update_my_profile_picture(picture)
            if result is None:
                return Response({'error':"No employee profile found for this user"},status=status.HTTP_404_NOT_FOUND)
            return Response(result,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f"Error updating profile picture: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['GET'],url_path='view-permissions')
    def fetch_view_permissions(self,request):
        try:
            return Response(self._utils(request).employee_permission_feature_and_view_list())
        except Exception as e:
            return Response({'error':f"Error fetching employee permission feature and view list: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)