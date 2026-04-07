import os

class CommonUtils:

    LOCAL_HOST = 'http://localhost:8000'
    PRODUCTION_HOST = 'nexora.tclinformtix.com'

    def __init__(self,request):
        self.request = request

    def get_client_domain(self):
        try:
            if os.environ.get('PROJECT_ENVIRONMENT') == 'dev':
                return CommonUtils.LOCAL_HOST
            else:
                return CommonUtils.PRODUCTION_HOST
        except Exception:
            raise