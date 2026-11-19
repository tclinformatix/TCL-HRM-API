"""
Bank advice letters and the templates they are rendered from.

    GET/POST      payroll/bank-advice-templates/
    GET/PATCH/DEL payroll/bank-advice-templates/<id>/
    GET           payroll/bank-advice-templates/placeholders/
    POST          payroll/bank-advice-templates/preview/          draft, JSON
    GET           payroll/bank-advice-templates/<id>/preview/     JSON, sample data
    GET           payroll/bank-advice-templates/<id>/preview/pdf/ inline PDF
    POST          payroll/bank-advice-templates/<id>/set-default/
    POST          payroll/bank-advice-templates/<id>/duplicate/

    GET           payroll/bank-advice/
    POST          payroll/bank-advice/generate/
    GET/PATCH/DEL payroll/bank-advice/<id>/
    GET           payroll/bank-advice/<id>/pdf/
    POST          payroll/bank-advice/<id>/issue/
    POST          payroll/bank-advice/<id>/cancel/

Templates are gated on ``payroll-settings`` rather than on a feature of their
own, for the same reason application templates are gated on ``loan-settings``:
they are configured from that page, and a feature no menu item declares is an
orphan the reconciler correctly reports — nothing could ever grant it.

Advices are gated on ``bank-advice`` OR ``payroll-run-management`` (reading also on
``payroll-disbursement``, whose users pay against them). The letter is
raised from a payroll run, so anyone who can disburse a run can raise one for it;
the separate feature exists for a finance user who handles bank correspondence
and has no business inside payroll itself.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils.timezone import now
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from business_company.models import Company
from manage_permissions.manage_permission_decorators import require_permission
from manage_permissions.utils.util_audit_log import AuditLogMixin
from report_engine.formatting import parse_date
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from ...models import (
    BankAdvice, BankAdviceTemplate, PayrollRecordPayment, PayrollRun,
)
from ...utils._utils_erp_accounting.utils_lookup_proxy import ERPLookupProxyBase
from ...utils.bank_advice_templates import blocks as block_schema
from ...utils.bank_advice_templates import generation
from ...utils.bank_advice_templates import placeholders as placeholder_lib
from ...utils.bank_advice_templates.context import (
    BankAdviceContextBuilder, resolve_template,
)
from ...utils.bank_advice_templates.renderer import (
    BankAdvicePDFRenderer, BankAdviceRenderer,
)
from ...utils.bank_advice_templates.sample import sample_context
from ...utils.bank_advice_templates.serializers import (
    BankAdviceListSerializer, BankAdviceSerializer,
    BankAdviceTemplateSerializer, DraftBankAdviceTemplateSerializer,
)

logger = logging.getLogger(__name__)

TEMPLATE_FEATURES = ['payroll-settings']
ADVICE_FEATURES = ['bank-advice', 'payroll-run-management']
#: Reading an advice is also open to ``payroll-disbursement``: a disburser pays against the
#: letter, and the disbursement window lists and opens it to do so. Raising, issuing and
#: cancelling one stay with the two features above.
ADVICE_VIEW_FEATURES = ADVICE_FEATURES + ['payroll-disbursement']


def _name_list(lines, limit=5):
    """``'Ada Lovelace (E001), Alan Turing (E002) and 3 more'`` — for warnings."""
    names = ', '.join(f'{line.employee_name} ({line.employee_code})'
                      for line in lines[:limit])
    more = f' and {len(lines) - limit} more' if len(lines) > limit else ''
    return f'{names}{more}'


class _AdviceViewSetBase(viewsets.ViewSet):
    """Shared error handling and actor resolution."""

    def _handle(self, fn, label):
        try:
            return fn()
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error in %s: %s', label, e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @staticmethod
    def _actor(request):
        return getattr(getattr(request, 'user', None), 'employee_profile', None)

    def _companies(self, request):
        companies, _ = PrivateUserData._get_user_company_and_location(
            request, only_id=True)
        return companies


class BankAdviceTemplateViewSet(AuditLogMixin, _AdviceViewSetBase):
    """CRUD and preview for a company's bank advice templates."""

    def _template(self, pk):
        template = (BankAdviceTemplate.objects
                    .select_related('company').filter(pk=pk).first())
        if template is None:
            raise ValidationError(f"Bank advice template '{pk}' does not exist.")
        PrivateUserData.can_action(
            self.request, template.company_id,
            message="You do not have permission to manage this company's templates.")
        return template

    # ── list / retrieve ─────────────────────────────────────────────────────
    @require_permission(TEMPLATE_FEATURES, ['view'])
    def fetch_all(self, request):
        def run():
            queryset = BankAdviceTemplate.objects.select_related('company')
            company_id = request.query_params.get('company_id')
            if company_id:
                PrivateUserData.can_action(request, company_id)
                queryset = queryset.filter(company_id=company_id)
            else:
                queryset = queryset.filter(company_id__in=self._companies(request))
            return Response(BankAdviceTemplateSerializer(queryset, many=True).data,
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice template list')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def fetch_one(self, request, pk=None):
        return self._handle(
            lambda: Response(BankAdviceTemplateSerializer(self._template(pk)).data,
                             status=STATUS.HTTP_200_OK),
            'bank advice template fetch')

    # ── write ───────────────────────────────────────────────────────────────
    @require_permission(TEMPLATE_FEATURES, ['create'])
    def create_template(self, request):
        def run():
            company_id = request.data.get('company')
            if not company_id:
                raise ValidationError("'company' is required.")
            PrivateUserData.can_action(request, company_id)
            serializer = BankAdviceTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            template = serializer.save(created_by=self._actor(request))
            self.log_action('CREATE', template)
            return Response(serializer.data, status=STATUS.HTTP_201_CREATED)
        return self._handle(run, 'bank advice template create')

    @require_permission(TEMPLATE_FEATURES, ['update'])
    def update_template(self, request, pk=None):
        def run():
            template = self._template(pk)
            serializer = BankAdviceTemplateSerializer(
                template, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save(updated_by=self._actor(request))
            self.log_action('UPDATE', template)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice template update')

    @require_permission(TEMPLATE_FEATURES, ['delete'])
    def delete_template(self, request, pk=None):
        def run():
            template = self._template(pk)
            # An advice regenerates its PDF from its template every time it is
            # opened, so deleting one that letters point at would change how an
            # already-issued letter reprints. The FK is SET_NULL, which falls
            # back to the built-in blocks — quietly a different document.
            issued = BankAdvice.objects.filter(
                template=template, status__in=BankAdvice.LOCKED_STATUSES).count()
            if issued:
                raise ValidationError(
                    f'{issued} issued advice(s) are rendered from this template. '
                    f'Deactivate it instead — deleting it would change how those '
                    f'letters reprint.')
            if template.is_default:
                siblings = BankAdviceTemplate.objects.filter(
                    company=template.company, is_active=True).exclude(pk=template.pk)
                if siblings.exists():
                    raise ValidationError(
                        'This is the default template. Make another template the '
                        'default before deleting it.')
            self.log_action('DELETE', template)
            template.delete()
            return Response({'success': 'Bank advice template deleted.'},
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice template delete')

    @require_permission(TEMPLATE_FEATURES, ['update'])
    def set_default(self, request, pk=None):
        def run():
            template = self._template(pk)
            if not template.is_active:
                raise ValidationError(
                    'An inactive template cannot be made the default.')
            template.is_default = True
            template.save()
            BankAdviceTemplateSerializer._settle_default(template)
            self.log_action('UPDATE', template)
            return Response(BankAdviceTemplateSerializer(template).data,
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice template set-default')

    @require_permission(TEMPLATE_FEATURES, ['create'])
    def duplicate(self, request, pk=None):
        def run():
            source = self._template(pk)
            name = (request.data.get('name') or f'{source.name} (copy)').strip()
            copy = BankAdviceTemplate(
                company=source.company, name=name, description=source.description,
                is_default=False, is_active=source.is_active,
                show_letterhead=source.show_letterhead,
                accent_color=source.accent_color,
                body_font_size=source.body_font_size,
                number_format=source.number_format,
                blocks=source.blocks, created_by=self._actor(request))
            copy.full_clean(exclude=['created_by', 'updated_by'])
            copy.save()
            self.log_action('CREATE', copy)
            return Response(BankAdviceTemplateSerializer(copy).data,
                            status=STATUS.HTTP_201_CREATED)
        return self._handle(run, 'bank advice template duplicate')

    # ── editor support ──────────────────────────────────────────────────────
    @require_permission(TEMPLATE_FEATURES, ['view'])
    def placeholder_catalogue(self, request):
        def run():
            return Response({
                'placeholders': placeholder_lib.catalogue(),
                'block_types': sorted(block_schema.BLOCK_SCHEMA),
                'singleton_blocks': sorted(block_schema.SINGLETON_BLOCKS),
                'block_schema': {
                    name: {key: default
                           for key, (_, default) in fields.items()}
                    for name, fields in block_schema.BLOCK_SCHEMA.items()},
                'schedule_columns': [{'key': key, 'label': label}
                                     for key, label in block_schema.SCHEDULE_COLUMNS],
                'default_blocks': block_schema.default_blocks(),
            }, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice placeholder catalogue')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def preview(self, request, pk=None):
        """Live editor preview.

        Renders against a real advice when ``advice_id`` is given, and against
        representative sample data otherwise — so a company can design its
        template before it has raised a single letter.
        """
        return self._handle(
            lambda: Response(self._renderer_for(request, self._template(pk)).preview(),
                             status=STATUS.HTTP_200_OK),
            'bank advice template preview')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def preview_pdf(self, request, pk=None):
        def run():
            renderer = self._renderer_for(request, self._template(pk))
            return BankAdvicePDFRenderer(request, renderer).render_response()
        return self._handle(run, 'bank advice template preview pdf')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def preview_draft(self, request):
        """Preview blocks the editor is still holding, before any save.

        The editor re-previews as the author types, which save cannot serve: it
        would write an audit entry per keystroke and would reject a name that
        clashes only because it is half-typed. The draft goes through the same
        block validation and the same renderer, so nothing here can show an
        author a document the saved template would not produce.
        """
        def run():
            company_id = request.data.get('company')
            if not company_id:
                raise ValidationError("'company' is required.")
            PrivateUserData.can_action(request, company_id)
            company = Company.objects.filter(pk=company_id).first()
            if company is None:
                raise ValidationError(f"Company '{company_id}' does not exist.")

            serializer = DraftBankAdviceTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            template = serializer.build(company)
            return Response(self._renderer_for(request, template).preview(),
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice template draft preview')

    def _renderer_for(self, request, template):
        advice_id = request.query_params.get('advice_id')
        if advice_id:
            advice = _advice_queryset().filter(pk=advice_id).first()
            if advice is None:
                raise ValidationError(f'No bank advice found with id {advice_id}.')
            PrivateUserData.can_action(request, advice.company_id)
            context = BankAdviceContextBuilder(advice, template).build()
        else:
            context = sample_context(template.company, template)
        return BankAdviceRenderer(template, context)


def _advice_queryset():
    return (BankAdvice.objects
            .select_related('company', 'payroll_run', 'payroll_run__pay_period',
                            'template')
            .prefetch_related('locations'))


class BankAdviceViewSet(AuditLogMixin, ERPLookupProxyBase, _AdviceViewSetBase):
    """Raising, listing, printing and retiring salary advice letters."""

    def _advice(self, pk, *, with_lines=False):
        queryset = _advice_queryset()
        if with_lines:
            queryset = queryset.prefetch_related('lines', 'lines__employee')
        advice = queryset.filter(pk=pk).first()
        if advice is None:
            raise ValidationError(f"Bank advice '{pk}' does not exist.")
        PrivateUserData.can_action(
            self.request, advice.company_id,
            message="You do not have permission to view this company's advices.")
        return advice

    # ── list / retrieve ─────────────────────────────────────────────────────
    @require_permission(ADVICE_VIEW_FEATURES, ['view'])
    def fetch_all(self, request):
        def run():
            params = request.query_params
            queryset = _advice_queryset().annotate(line_count=Count('lines'))

            company_id = params.get('company_id')
            if company_id:
                PrivateUserData.can_action(request, company_id)
                queryset = queryset.filter(company_id=company_id)
            else:
                queryset = queryset.filter(company_id__in=self._companies(request))

            if params.get('payroll_run_id'):
                queryset = queryset.filter(payroll_run_id=params['payroll_run_id'])
            if params.get('status'):
                queryset = queryset.filter(status=params['status'].upper())
            if params.get('location_id'):
                queryset = queryset.filter(locations__id=params['location_id'])
            if params.get('from_date'):
                queryset = queryset.filter(
                    advice_date__gte=parse_date(params['from_date'], 'from_date'))
            if params.get('to_date'):
                queryset = queryset.filter(
                    advice_date__lte=parse_date(params['to_date'], 'to_date'))
            search = (params.get('search') or '').strip()
            if search:
                queryset = queryset.filter(reference_no__icontains=search)

            return Response(
                BankAdviceListSerializer(queryset.distinct(), many=True).data,
                status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice list')

    @require_permission(ADVICE_VIEW_FEATURES, ['view'])
    def fetch_one(self, request, pk=None):
        return self._handle(
            lambda: Response(
                BankAdviceSerializer(self._advice(pk, with_lines=True)).data,
                status=STATUS.HTTP_200_OK),
            'bank advice fetch')

    # ── the picker's data ───────────────────────────────────────────────────
    @require_permission(ADVICE_VIEW_FEATURES, ['view'])
    def eligible_employees(self, request):
        """
        Who this run could be advised for, with the reasons they might not be.

        Answered from the payroll records, which is the same place ``generate`` reads
        from — a picker fed by the run's employee roster instead would offer people
        who have no record to pay and silently drop them at generation.
        """
        def run():
            run_id = (request.query_params.get('payroll_run_id')
                      or request.query_params.get('payroll_run'))
            if not run_id:
                raise ValidationError("'payroll_run_id' is required.")

            payroll_run = (PayrollRun.objects
                           .select_related('company', 'pay_period')
                           .filter(pk=run_id).first())
            if payroll_run is None:
                raise ValidationError(f'No payroll run found with id {run_id}.')
            PrivateUserData.can_action(
                request, payroll_run.company_id,
                message="You do not have permission to view this run's employees.")

            employees, locations, totals = generation.selection_options(payroll_run)
            advisable = payroll_run.status in generation.ADVISABLE_RUN_STATUSES
            return Response({
                'payroll_run': {
                    'id': payroll_run.pk,
                    'run_name': payroll_run.run_name,
                    'company_id': payroll_run.company_id,
                    'pay_period_name': getattr(payroll_run.pay_period, 'period_name', ''),
                    'status': payroll_run.status,
                    'status_display': payroll_run.get_status_display(),
                    'can_generate': advisable,
                    # The generator's own wording, so the modal and the server never
                    # give two different accounts of the same refusal.
                    'reason': '' if advisable else (
                        f'A bank advice can only be raised for an approved payroll '
                        f'run. "{payroll_run.run_name}" is '
                        f'{payroll_run.get_status_display()}.'),
                },
                'totals': totals,
                'locations': locations,
                'employees': employees,
            }, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice eligible employees')

    @require_permission(ADVICE_VIEW_FEATURES, ['view'])
    def erp_bank_accounts(self, request):
        """
        Bank accounts salary may be paid from, for the letter's account picker.

        Gated on the advice features rather than on ``mark-as-pay``: a finance user who
        handles bank correspondence and never touches payroll still has to be able to
        say which account a letter is drawn on.
        """
        return self._bank_accounts(request)

    # ── generation ──────────────────────────────────────────────────────────
    @require_permission(ADVICE_FEATURES, ['create'])
    def generate(self, request):
        """Raise an advice for a selection within a payroll run."""
        def run():
            data = request.data
            run_id = data.get('payroll_run_id') or data.get('payroll_run')
            if not run_id:
                raise ValidationError("'payroll_run_id' is required.")

            payroll_run = (PayrollRun.objects
                           .select_related('company', 'pay_period')
                           .filter(pk=run_id).first())
            if payroll_run is None:
                raise ValidationError(f'No payroll run found with id {run_id}.')
            PrivateUserData.can_action(
                request, payroll_run.company_id,
                message='You do not have permission to raise an advice for this run.')

            template = resolve_template(payroll_run.company,
                                        data.get('template_id') or data.get('template'))
            amounts = data.get('amounts') or None
            if amounts is not None and not isinstance(amounts, dict):
                raise ValidationError(
                    "'amounts' must map employee ids to the amount to advise.")
            advice = generation.generate_advice(
                payroll_run,
                company=payroll_run.company,
                template=template,
                location_ids=data.get('location_ids') or None,
                employee_ids=data.get('employee_ids') or None,
                bank_name=(data.get('bank_name') or '').strip(),
                bank_short=(data.get('bank_short') or '').strip(),
                branch_name=(data.get('branch_name') or '').strip(),
                branch_city=(data.get('branch_city') or '').strip(),
                recipient_designation=(data.get('recipient_designation')
                                       or 'The Manager').strip(),
                company_account_no=(data.get('company_account_no') or '').strip(),
                erp_bank_account_id=(data.get('erp_bank_account_id') or '').strip(),
                signatory_name=(data.get('signatory_name') or '').strip(),
                signatory_designation=(data.get('signatory_designation') or '').strip(),
                purpose=(data.get('purpose') or 'Salary').strip(),
                advice_date=parse_date(data.get('advice_date'), 'advice_date'),
                reference_no=(data.get('reference_no') or '').strip(),
                notes=(data.get('notes') or '').strip(),
                amounts=amounts,
                actor=self._actor(request))

            self.log_action('CREATE', advice)
            return Response(
                {**BankAdviceSerializer(advice).data,
                 'warnings': self._warnings(advice)},
                status=STATUS.HTTP_201_CREATED)
        return self._handle(run, 'bank advice generate')

    @staticmethod
    def _warnings(advice):
        """What a person must know before walking this letter to the branch."""
        warnings = []

        missing = generation.missing_account_numbers(advice)
        if missing:
            warnings.append(
                f'{len(missing)} employee(s) have no bank account number on record: '
                f'{_name_list(missing)}. The bank cannot credit those rows.')

        duplicates = generation.duplicate_advice_warnings(advice)
        if duplicates:
            references = sorted({other['reference_no'] for _, other in duplicates})
            warnings.append(
                f'{len(duplicates)} employee(s) are already on another advice for this '
                f'run ({", ".join(references)}): '
                f'{_name_list([line for line, _ in duplicates])}. Paying both would '
                f'credit them twice.')
        return warnings

    # ── amendment ───────────────────────────────────────────────────────────
    @require_permission(ADVICE_FEATURES, ['update'])
    def update_advice(self, request, pk=None):
        """Correct a draft's letter details — never its figures.

        The schedule comes from payroll and is regenerated, not edited: a letter
        whose amounts could be typed over by hand would stop being evidence of
        what payroll calculated, which is the whole reason it is stored as data.
        Delete the draft and raise it again to change who is on it.
        """
        def run():
            advice = self._advice(pk)
            if advice.is_locked:
                raise ValidationError(
                    f'This advice is {advice.get_status_display()} — the bank has '
                    f'already been given these figures. Cancel it and raise a new '
                    f'one instead.')
            serializer = BankAdviceSerializer(advice, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            self.log_action('UPDATE', advice)
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice update')

    @require_permission(ADVICE_FEATURES, ['delete'])
    def delete_advice(self, request, pk=None):
        def run():
            advice = self._advice(pk)
            if advice.is_locked:
                raise ValidationError(
                    'An issued advice cannot be deleted — the bank holds a copy. '
                    'Cancel it instead, which keeps the record and the reference '
                    'number.')
            self.log_action('DELETE', advice)
            advice.delete()
            return Response({'success': 'Bank advice deleted.'},
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice delete')

    @require_permission(ADVICE_FEATURES, ['update'])
    def issue(self, request, pk=None):
        """Mark the advice as handed to the bank, freezing its figures."""
        def run():
            with transaction.atomic():
                advice = self._advice(pk, with_lines=True)
                if advice.status == BankAdvice.STATUS_CANCELLED:
                    raise ValidationError('A cancelled advice cannot be issued.')
                if advice.is_locked:
                    return Response(BankAdviceSerializer(advice).data,
                                    status=STATUS.HTTP_200_OK)
                advice.status = BankAdvice.STATUS_ISSUED
                advice.issued_at = now()
                advice.save(update_fields=['status', 'issued_at', 'updated_at'])
                self.log_action('UPDATE', advice)
                return Response(
                    {**BankAdviceSerializer(advice).data,
                     'warnings': self._warnings(advice)},
                    status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice issue')

    @require_permission(ADVICE_FEATURES, ['update'])
    def cancel(self, request, pk=None):
        def run():
            advice = self._advice(pk)
            if advice.status == BankAdvice.STATUS_DISBURSED:
                raise ValidationError(
                    'This advice covers a batch that has already been paid. '
                    'Reverse the payroll disbursement first.')
            # An advice is only marked DISBURSED once *every* line on it has been paid,
            # so a letter paid in two batches sits at ISSUED in between. Checking the
            # status alone would let somebody withdraw a letter that half its employees
            # have already been paid under.
            #
            # Counted from the payment ledger: a payment made *against this letter*. Someone
            # on it who was paid part of their salary another way does not make the letter
            # untouchable — that is exactly when it needs cancelling and raising again for
            # the smaller amount. Payments from before the ledger existed only carry the
            # advice when their batch settled it, so those still count by employee, the
            # way this check always did.
            line_employees = advice.lines.values_list('employee_id', flat=True)
            paid = (PayrollRecordPayment.objects
                    .filter(status=PayrollRecordPayment.STATUS_POSTED)
                    .filter(Q(bank_advice=advice)
                            | Q(is_backfilled=True,
                                payroll_run_id=advice.payroll_run_id,
                                employee_id__in=line_employees))
                    .values('employee_id').distinct().count())
            if paid:
                raise ValidationError(
                    f'{paid} employee(s) on this advice have already been paid against '
                    f'it. Reverse the payroll disbursement first.')
            advice.status = BankAdvice.STATUS_CANCELLED
            advice.save(update_fields=['status', 'updated_at'])
            self.log_action('UPDATE', advice)
            return Response(BankAdviceSerializer(advice).data,
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice cancel')

    # ── the document ────────────────────────────────────────────────────────
    @require_permission(ADVICE_VIEW_FEATURES, ['view'])
    def download(self, request, pk=None):
        """The letter itself, regenerated from the stored rows every time.

        ``template_id`` lets somebody print the same advice under a different
        layout without re-raising it — the figures are the advice's, only the
        wrapper changes.
        """
        def run():
            advice = self._advice(pk, with_lines=True)
            template = (resolve_template(advice.company,
                                         request.query_params.get('template_id'))
                        if request.query_params.get('template_id')
                        else advice.template or resolve_template(advice.company))
            context = BankAdviceContextBuilder(advice, template).build()
            renderer = BankAdviceRenderer(template, context)
            return BankAdvicePDFRenderer(request, renderer).render_response()
        return self._handle(run, 'bank advice pdf')

    @require_permission(ADVICE_VIEW_FEATURES, ['view'])
    def templates(self, request):
        """Which layouts the generate modal may offer for a company."""
        def run():
            company_id = request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("'company_id' is required.")
            PrivateUserData.can_action(request, company_id)
            queryset = BankAdviceTemplate.objects.filter(
                company_id=company_id, is_active=True).order_by('-is_default', 'name')
            chosen = resolve_template(
                Company.objects.filter(pk=company_id).first())
            return Response({
                'selected_id': chosen.pk if chosen else None,
                'templates': [{'id': t.pk, 'name': t.name, 'is_default': t.is_default}
                              for t in queryset],
            }, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'bank advice template options')
