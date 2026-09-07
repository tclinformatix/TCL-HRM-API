"""
Per-company settings for the loan, salary advance and payroll disbursement modules.

Each of these is one row per company, absent until somebody saves the form, with
the model's own field defaults standing in until then. That is enough shape in
common for one base viewset to serve all three — bound to a model by a subclass
rather than the file being copied, which is how the loan and advance report
modules came to be two byte-identical thousand-line files in the first place.

``LoanSettings`` and ``SalaryAdvanceSettings`` existed as models since the
modules were written but never had an API, so ``enforce_default_template`` —
which decides whether a user may pick a non-default application template when
downloading — was reachable only through Django admin.
``PayrollDisbursementSettings`` is new, and says which method and account the
disbursement modal opens on.

**Approval routing is deliberately not here.** Who signs a loan or an advance,
and in what order, belongs to ERP's signatory engine; these endpoints have no
say in it and must not grow one, or a company would have two places claiming to
configure the same chain.

    GET    loan/settings/?company_id=      the row, or defaults with configured=false
    POST   loan/settings/create/
    PATCH  loan/settings/<pk>/update/
    DELETE loan/settings/<pk>/delete/      reverts the company to the defaults

and the same six routes under ``salary-advances/settings/`` and
``payroll/disbursement-settings/``, built by ``_module_settings_routes`` in
``service_payroll/urls.py``.
"""

import logging

from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from business_company.serializers import CompanyListSerializer
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from ..models import (LoanSettings, PayrollDisbursementSettings,
                      PayrollPaymentCollectionSettings, SalaryAdvanceSettings)
from ..serializers import (LoanSettingsSerializer,
                           PayrollDisbursementSettingsSerializer,
                           PayrollPaymentCollectionSettingsSerializer,
                           SalaryAdvanceSettingsSerializer)

logger = logging.getLogger(__name__)


class BaseModuleSettingsViewSet(viewsets.ViewSet):
    """Shared CRUD for a one-row-per-company settings model."""

    permission_classes = [IsAuthenticated]

    model = None
    serializer_class = None
    feature = None
    label = 'Settings'

    #: Fields returned in the defaults payload. None derives them from the model, which is
    #: what every subclass wants — a hardcoded list silently stops reporting any field added
    #: afterwards, so a new setting would read as absent until someone remembered this file.
    settings_fields = None

    #: Never part of the settings themselves.
    _META_FIELDS = frozenset({'id', 'company', 'created_at', 'updated_at'})

    # ── helpers ─────────────────────────────────────────────────────────────
    def _handle(self, fn, label):
        try:
            return fn()
        except ValidationError as e:
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error in %s: %s', label, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _record(self, pk):
        record = self.model.objects.select_related('company').filter(pk=pk).first()
        if record is None:
            raise ValidationError(f'{self.label} "{pk}" does not exist.')
        PrivateUserData.can_action(
            self.request, record.company_id,
            message=f"You do not have permission to manage this company's settings.")
        return record

    def _defaults_payload(self, company_id):
        """
        What a company that has never opened this page gets.

        The model's own field defaults are the answer, not an empty object: the
        rest of the system already behaves as if they were set — an absent row
        means "no decision recorded", and every reader falls back to exactly
        these values.
        """
        fields = self.settings_fields or [
            field.name for field in self.model._meta.concrete_fields
            if field.name not in self._META_FIELDS
        ]
        blank = self.model()
        return {
            'id': None,
            'company': int(company_id),
            'company_name': None,
            'configured': False,
            **{name: getattr(blank, name) for name in fields},
            'created_at': None,
            'updated_at': None,
        }

    # ── read ────────────────────────────────────────────────────────────────
    def utils(self, request):
        """
        The company list for this page's selector.

        Gated on the settings feature rather than borrowed from
        ``loan/utils/``: somebody granted only ``loan-settings`` must still be
        able to pick a company, and the loan utils endpoint is gated on
        ``loan-management``.
        """
        def run():
            companies, _ = PrivateUserData._get_user_company_and_location(request)
            return Response(
                {'companies': CompanyListSerializer(companies, many=True).data},
                status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{self.label} utils')

    def fetch_company_settings(self, request):
        def run():
            company_id = request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("'company_id' is required.")
            PrivateUserData.can_action(request, company_id)
            record = self.model.objects.select_related('company').filter(
                company_id=company_id).first()
            if record is None:
                return Response(self._defaults_payload(company_id),
                                status=STATUS.HTTP_200_OK)
            return Response(self.serializer_class(record).data,
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{self.label} fetch')

    # ── write ───────────────────────────────────────────────────────────────
    def create_settings(self, request):
        def run():
            company_id = request.data.get('company')
            if not company_id:
                raise ValidationError("'company' is required.")
            PrivateUserData.can_action(request, company_id)
            existing = self.model.objects.filter(company_id=company_id).first()
            if existing:
                # One row per company. Treating a second POST as an update is
                # kinder than a 400 the user can do nothing about — the page
                # they are looking at only ever shows one row.
                serializer = self.serializer_class(existing, data=request.data,
                                                   partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save()
                return Response(serializer.data, status=STATUS.HTTP_200_OK)
            serializer = self.serializer_class(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data, status=STATUS.HTTP_201_CREATED)
        return self._handle(run, f'{self.label} create')

    def update_settings(self, request, pk=None):
        def run():
            record = self._record(pk)
            serializer = self.serializer_class(record, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{self.label} update')

    def delete_settings(self, request, pk=None):
        def run():
            record = self._record(pk)
            record.delete()
            return Response(
                {'success': f'{self.label} reset to defaults.'},
                status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{self.label} delete')

    # ── audit ───────────────────────────────────────────────────────────────
    def record_history(self, request, pk=None):
        def run():
            record = self._record(pk)
            return Response(
                get_instance_history(model_name=self.model.__name__,
                                     record_id=record.pk, label=self.label),
                status=STATUS.HTTP_200_OK)
        return self._handle(run, f'{self.label} history')

    def model_history(self, request):
        return self._handle(
            lambda: Response(get_model_history(self.model, request),
                             status=STATUS.HTTP_200_OK),
            f'{self.label} model history')


class LoanSettingsViewSet(BaseModuleSettingsViewSet):
    model = LoanSettings
    serializer_class = LoanSettingsSerializer
    feature = 'loan-settings'
    label = 'Loan Settings'

    @require_permission(['loan-settings'], ['view'])
    def utils(self, request):
        return super().utils(request)

    @require_permission(['loan-settings'], ['view'])
    def fetch_company_settings(self, request):
        return super().fetch_company_settings(request)

    @require_permission(['loan-settings'], ['create'])
    def create_settings(self, request):
        return super().create_settings(request)

    @require_permission(['loan-settings'], ['update'])
    def update_settings(self, request, pk=None):
        return super().update_settings(request, pk)

    @require_permission(['loan-settings'], ['delete'])
    def delete_settings(self, request, pk=None):
        return super().delete_settings(request, pk)

    @require_permission(['loan-settings'], ['audit-view'])
    def record_history(self, request, pk=None):
        return super().record_history(request, pk)

    @require_permission(['loan-settings'], ['audit-view-model'])
    def model_history(self, request):
        return super().model_history(request)


class AdvanceSettingsViewSet(BaseModuleSettingsViewSet):
    model = SalaryAdvanceSettings
    serializer_class = SalaryAdvanceSettingsSerializer
    feature = 'salary-advance-settings'
    label = 'Salary Advance Settings'

    @require_permission(['salary-advance-settings'], ['view'])
    def utils(self, request):
        return super().utils(request)

    @require_permission(['salary-advance-settings'], ['view'])
    def fetch_company_settings(self, request):
        return super().fetch_company_settings(request)

    @require_permission(['salary-advance-settings'], ['create'])
    def create_settings(self, request):
        return super().create_settings(request)

    @require_permission(['salary-advance-settings'], ['update'])
    def update_settings(self, request, pk=None):
        return super().update_settings(request, pk)

    @require_permission(['salary-advance-settings'], ['delete'])
    def delete_settings(self, request, pk=None):
        return super().delete_settings(request, pk)

    @require_permission(['salary-advance-settings'], ['audit-view'])
    def record_history(self, request, pk=None):
        return super().record_history(request, pk)

    @require_permission(['salary-advance-settings'], ['audit-view-model'])
    def model_history(self, request):
        return super().model_history(request)


class PayrollPaymentCollectionSettingsViewSet(BaseModuleSettingsViewSet):
    model = PayrollPaymentCollectionSettings
    serializer_class = PayrollPaymentCollectionSettingsSerializer
    feature = 'payroll-payment-collection-settings'
    label = 'Payroll Payment Collection Settings'

    @require_permission(['payroll-payment-collection-settings'], ['view'])
    def utils(self, request):
        return super().utils(request)

    @require_permission(['payroll-payment-collection-settings'], ['view'])
    def fetch_company_settings(self, request):
        return super().fetch_company_settings(request)

    @require_permission(['payroll-payment-collection-settings'], ['create'])
    def create_settings(self, request):
        return super().create_settings(request)

    @require_permission(['payroll-payment-collection-settings'], ['update'])
    def update_settings(self, request, pk=None):
        return super().update_settings(request, pk)

    @require_permission(['payroll-payment-collection-settings'], ['delete'])
    def delete_settings(self, request, pk=None):
        return super().delete_settings(request, pk)

    @require_permission(['payroll-payment-collection-settings'], ['audit-view'])
    def record_history(self, request, pk=None):
        return super().record_history(request, pk)

    @require_permission(['payroll-payment-collection-settings'], ['audit-view-model'])
    def model_history(self, request):
        return super().model_history(request)


class PayrollDisbursementSettingsViewSet(BaseModuleSettingsViewSet):
    """
    The defaults the payroll disbursement modal opens on.

    Gated on ``payroll-settings`` rather than a feature of its own: this is the
    Disbursement tab of the payroll settings page, and whoever may configure how
    payroll is calculated is the same person who says which account it is paid
    from. A separate key would mean granting two permissions to open one page.
    """

    model = PayrollDisbursementSettings
    serializer_class = PayrollDisbursementSettingsSerializer
    feature = 'payroll-settings'
    label = 'Payroll Disbursement Settings'

    @require_permission(['payroll-settings'], ['view'])
    def utils(self, request):
        return super().utils(request)

    @require_permission(['payroll-settings'], ['view'])
    def fetch_company_settings(self, request):
        return super().fetch_company_settings(request)

    @require_permission(['payroll-settings'], ['create'])
    def create_settings(self, request):
        return super().create_settings(request)

    @require_permission(['payroll-settings'], ['update'])
    def update_settings(self, request, pk=None):
        return super().update_settings(request, pk)

    @require_permission(['payroll-settings'], ['delete'])
    def delete_settings(self, request, pk=None):
        return super().delete_settings(request, pk)

    @require_permission(['payroll-settings'], ['audit-view'])
    def record_history(self, request, pk=None):
        return super().record_history(request, pk)

    @require_permission(['payroll-settings'], ['audit-view-model'])
    def model_history(self, request):
        return super().model_history(request)
