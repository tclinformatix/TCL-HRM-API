from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from core_hr.utils.text_handler import BengaliTextHandler

class Test(viewsets.ModelViewSet):
    
    @action(detail=False,methods=['get'])
    
    def test(self,request):
        text=request.query_params.get('bijoy_text')
        
        return Response(
            BengaliTextHandler.convert_bijoy_to_unicode(text),
            status=status.HTTP_200_OK
        )