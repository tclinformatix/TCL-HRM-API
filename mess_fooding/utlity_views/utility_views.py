from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..util.mess_fooding_util import MessFoodingUtil
from ..util.mess_fooding_header_util import MessFoodingHeaderUtil
from ..util.mess_fooding_credited_util import MessFoodingCreditedUtil
from ..util.mess_fooding_debited_util import MessFoodingDebitedUtil
import logging

logger=logging.getLogger(__name__)

class MessFoodingUtlityViewset(viewsets.ViewSet):


    @property
    def mess_fooding_utils(self):
        return MessFoodingUtil(self.request)
    
    @property
    def mess_fooding_header_utils(self):
        return MessFoodingHeaderUtil(self.request)
    
    @property
    def mess_fooding_credited_utils(self):
        return MessFoodingCreditedUtil(self.request)
    
    @property
    def mess_fooding_debited_utils(self):
        return MessFoodingDebitedUtil(self.request)
    
    @action(detail=False,methods=['GET'],url_path='util',permission_classes=[IsAuthenticated])
    def get_mess_fooding_utility_informations(self,request):
        try:
            informations=self.mess_fooding_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching mess fooding utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @action(detail=False,methods=['GET'],url_path='mess-fooding-header-util',permission_classes=[IsAuthenticated])
    def get_mess_fooding_header_utility_informations(self,request):
        try:
            informations=self.mess_fooding_header_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding header utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching mess fooding header utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @action(detail=False,methods=['GET'],url_path='mess-fooding-credited-util',permission_classes=[IsAuthenticated])
    def get_mess_fooding_credited_utility_informations(self,request):
        try:
            informations=self.mess_fooding_credited_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding credited utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching mess fooding credited utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @action(detail=False,methods=['GET'],url_path='mess-fooding-debited-util',permission_classes=[IsAuthenticated])
    def get_mess_fooding_debited_utility_informations(self,request):
        try:
            informations=self.mess_fooding_debited_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding debited utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching mess fooding debited utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        