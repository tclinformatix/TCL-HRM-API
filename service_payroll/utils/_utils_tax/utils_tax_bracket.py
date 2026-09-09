import logging
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import ValidationError
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.pagination import Pagination
from service_payroll.models import TaxBracket
from service_payroll.serializers import TaxBracketSerializer,TaxBracketCreateUpdateSerializer,TaxBracketDetailSerializer
from django.db import transaction
from django.db.models import Q
from system_manager.utils.audit_log import AuditLogMixin
from django.shortcuts import get_object_or_404

logger = logging.getLogger(__name__)

class TaxBracketUtil(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get('static', 'false')

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)

        return builder.build()

    
    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")
            PrivateUserData.can_action(self.request,company_id)
            gender = self.request.query_params.get('gender')
            search = self.request.query_params.get('search')

            queryset = TaxBracket.objects.filter(company__id=company_id).order_by('-created_at')
            if gender:
                queryset = queryset.filter(gender=gender)
            if search:
                queryset = queryset.filter(Q(bracket_name__icontains=search) |
                                           Q(gender__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = TaxBracketSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='TaxBracket',
                record_id='all',
                changes={'filters': self.request.query_params.dict(), 'count': queryset.count()}
            )
            return data

        except Exception:
            raise

    def detail(self,pk):
        try:
            bracket = TaxBracket.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request,bracket.company.pk)
            serializer = TaxBracketSerializer(bracket)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='TaxBracket',
                record_id=str(bracket.id),
                changes=serializer.data
            )
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get('company'))
            serializer = TaxBracketCreateUpdateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            tax_bracket = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='TaxBracket',
                record_id=str(tax_bracket.id),
                changes=serializer.data
            )
            return TaxBracketDetailSerializer(tax_bracket).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            PrivateUserData.can_action(self.request,tax_bracket.company.pk)
            old_data = TaxBracketSerializer(tax_bracket).data
            serializer = TaxBracketCreateUpdateSerializer(tax_bracket, data=self.request.data)
            serializer.is_valid(raise_exception=True)
            updated_tax_bracket = serializer.save()
            updated_tax_bracket.updated_at = timezone.now()
            updated_tax_bracket.save()
            new_data = TaxBracketSerializer(updated_tax_bracket).data
            changes = self._get_changes(old_data, new_data)

            # Log the update action
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='TaxBracket',
                record_id=str(pk),
                changes=changes
            )
            return TaxBracketDetailSerializer(updated_tax_bracket).data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            PrivateUserData.can_action(self.request,tax_bracket.company.pk)
            tax_bracket_data = TaxBracketSerializer(tax_bracket).data
            tax_bracket.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='TaxBracket',
                record_id=str(pk),
                changes=tax_bracket_data
            )
            return {'success': f'Tax bracket with ID {pk} has been deleted.'}
        except Exception:
            raise