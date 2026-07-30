from service_payroll.models import PayPeriod
from service_payroll.serializers import PayPeriodListSerializer,PayPeriodSerializer
from rest_framework.exceptions import ValidationError
from system_manager.utils.metadata_builder import MetadataBuilder

class PayrollUtils():

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")

        if static == "true":
            builder.add_choices("status",PayPeriod.STATUS_CHOICES)
        
        

        return builder.build()

    def fetch_pay_periods(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            
        except Exception:
            raise