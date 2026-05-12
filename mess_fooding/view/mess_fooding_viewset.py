import os
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework import viewsets, status
from ..util.mess_fooding_util import MessFoodingUtil
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from system_manager.utils.error_handler import flatten_error
import logging

logger=logging.getLogger(__name__)

class MessFoodingViewSet(viewsets.ViewSet):
    
    def _util(self, request):
        return MessFoodingUtil(request)
    
    @require_permission(['mess-fooding-settings'],['view'])
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_mess_fooding(self, request):
        try:
            data = self._util(request).fetch_mess_fooding()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing mess fooding: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['mess-fooding-settings'],['view'])
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_mess_fooding(self, request,pk=None):
        try:
            data = self._util(request).get_mess_fooding(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting mess fooding with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-settings'],['create'])   
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_mess_fooding(self, request):
        try:
            data = self._util(request).create_mess_fooding()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating mess fooding: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-settings'],['update'])  
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_mess_fooding(self, request,pk=None):
        try:
            data = self._util(request).update_mess_fooding(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating mess fooding wiht pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-settings'],['delete'])  
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_mess_fooding(self, request,pk=None):
        try:
            self._util(request).delete_mess_fooding(pk)
            return Response({'success':True,'message':f'Mess Fooding with pk: {pk} Deleted Successfully'}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deletingg mess fooding wiht pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    