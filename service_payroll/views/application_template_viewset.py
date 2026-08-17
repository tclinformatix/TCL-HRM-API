"""
Application template CRUD, preview, and the per-record document download.

    GET/POST      application-templates/
    GET/PATCH/DEL application-templates/<id>/
    GET           application-templates/placeholders/?module=
    GET           application-templates/<id>/preview/          JSON, live editor preview
    GET           application-templates/<id>/preview/pdf/      inline PDF (sample data)
    POST          application-templates/<id>/set-default/
    POST          application-templates/<id>/duplicate/

    GET           loan/<id>/application/pdf/?template_id=
    GET           salary-advances/<id>/application/pdf/?template_id=

The per-record download is gated on the record's own ``export`` permission
rather than on a separate reporting one: the button sits on a record the user
can already open, so a second permission would only ever be a way to make the
button 403 for someone looking straight at the data it prints.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from business_company.models import Company
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from ..models import ApplicationTemplate, EmployeeLoan, SalaryAdvance
from ..utils.application_templates import blocks as block_schema
from ..utils.application_templates import placeholders as placeholder_lib
from ..utils.application_templates.context import (
    ApplicationContextBuilder, MODULE_ADVANCE, MODULE_LOAN, resolve_template,
)
from ..utils.application_templates.renderer import (
    ApplicationPDFRenderer, ApplicationRenderer,
)
from ..utils.application_templates.sample import sample_context
from ..utils.application_templates.serializers import (
    ApplicationTemplateSerializer, DraftTemplateSerializer,
)

logger = logging.getLogger(__name__)

# Templates are configured on each module's settings page, so they are gated on
# that page's own feature rather than on a codename of their own. A feature no
# menu item declares is an orphan the permission reconciler correctly reports —
# it would deny every non-superuser, because nothing can ever grant it.
LOAN_TEMPLATE_FEATURE = 'loan-settings'
ADVANCE_TEMPLATE_FEATURE = 'salary-advance-settings'
TEMPLATE_FEATURES = [LOAN_TEMPLATE_FEATURE, ADVANCE_TEMPLATE_FEATURE]

MODULE_MODELS = {MODULE_LOAN: EmployeeLoan, MODULE_ADVANCE: SalaryAdvance}


def _valid_module(value):
    if value not in MODULE_MODELS:
        raise ValidationError(
            f"'module' must be one of: {', '.join(sorted(MODULE_MODELS))}.")
    return value


class ApplicationTemplateViewSet(viewsets.ViewSet):
    """CRUD and preview for a company's application templates."""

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

    def _template(self, pk):
        template = (ApplicationTemplate.objects
                    .select_related('company').filter(pk=pk).first())
        if template is None:
            raise ValidationError(f"Application template '{pk}' does not exist.")
        PrivateUserData.can_action(
            self.request, template.company_id,
            message='You do not have permission to manage this company\'s templates.')
        return template

    # ── list / retrieve ─────────────────────────────────────────────────────
    @require_permission(TEMPLATE_FEATURES, ['view'])
    def fetch_all(self, request):
        def run():
            queryset = ApplicationTemplate.objects.select_related('company')
            company_id = request.query_params.get('company_id')
            if company_id:
                PrivateUserData.can_action(request, company_id)
                queryset = queryset.filter(company_id=company_id)
            else:
                companies, _ = PrivateUserData._get_user_company_and_location(
                    request, only_id=True)
                queryset = queryset.filter(company_id__in=companies)
            module = request.query_params.get('module')
            if module:
                queryset = queryset.filter(module=_valid_module(module))
            return Response(
                ApplicationTemplateSerializer(queryset, many=True).data,
                status=STATUS.HTTP_200_OK)
        return self._handle(run, 'application template list')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def fetch_one(self, request, pk=None):
        return self._handle(
            lambda: Response(ApplicationTemplateSerializer(self._template(pk)).data,
                             status=STATUS.HTTP_200_OK),
            'application template fetch')

    # ── write ───────────────────────────────────────────────────────────────
    @require_permission(TEMPLATE_FEATURES, ['create'])
    def create_template(self, request):
        def run():
            company_id = request.data.get('company')
            if not company_id:
                raise ValidationError("'company' is required.")
            PrivateUserData.can_action(request, company_id)
            serializer = ApplicationTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save(created_by=self._actor(request))
            return Response(serializer.data, status=STATUS.HTTP_201_CREATED)
        return self._handle(run, 'application template create')

    @require_permission(TEMPLATE_FEATURES, ['update'])
    def update_template(self, request, pk=None):
        def run():
            template = self._template(pk)
            serializer = ApplicationTemplateSerializer(
                template, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save(updated_by=self._actor(request))
            return Response(serializer.data, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'application template update')

    @require_permission(TEMPLATE_FEATURES, ['delete'])
    def delete_template(self, request, pk=None):
        def run():
            template = self._template(pk)
            if template.is_default:
                siblings = ApplicationTemplate.objects.filter(
                    company=template.company, module=template.module, is_active=True
                ).exclude(pk=template.pk)
                if siblings.exists():
                    raise ValidationError(
                        'This is the default template. Make another template the '
                        'default before deleting it.')
            template.delete()
            return Response({'success': 'Application template deleted.'},
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'application template delete')

    @require_permission(TEMPLATE_FEATURES, ['update'])
    def set_default(self, request, pk=None):
        def run():
            template = self._template(pk)
            if not template.is_active:
                raise ValidationError(
                    'An inactive template cannot be made the default.')
            template.is_default = True
            template.save()
            ApplicationTemplateSerializer._settle_default(template)
            return Response(ApplicationTemplateSerializer(template).data,
                            status=STATUS.HTTP_200_OK)
        return self._handle(run, 'application template set-default')

    @require_permission(TEMPLATE_FEATURES, ['create'])
    def duplicate(self, request, pk=None):
        def run():
            source = self._template(pk)
            name = (request.data.get('name') or f'{source.name} (copy)').strip()
            copy = ApplicationTemplate(
                company=source.company, module=source.module, name=name,
                description=source.description, is_default=False,
                is_active=source.is_active,
                show_company_logo=source.show_company_logo,
                show_letterhead=source.show_letterhead,
                accent_color=source.accent_color,
                body_font_size=source.body_font_size,
                blocks=source.blocks, created_by=self._actor(request))
            copy.full_clean(exclude=['created_by', 'updated_by'])
            copy.save()
            return Response(ApplicationTemplateSerializer(copy).data,
                            status=STATUS.HTTP_201_CREATED)
        return self._handle(run, 'application template duplicate')

    # ── editor support ──────────────────────────────────────────────────────
    @require_permission(TEMPLATE_FEATURES, ['view'])
    def placeholder_catalogue(self, request):
        def run():
            module = request.query_params.get('module')
            if module:
                _valid_module(module)
            return Response({
                'placeholders': placeholder_lib.catalogue(module),
                'block_types': sorted(block_schema.BLOCK_SCHEMA),
                'singleton_blocks': sorted(block_schema.SINGLETON_BLOCKS),
                'request_fields': [
                    {'key': key, 'label': label}
                    for key, label in block_schema.REQUEST_DETAIL_FIELDS.get(
                        module or MODULE_LOAN, [])],
                'salary_fields': [{'key': key, 'label': label}
                                  for key, label in block_schema.SALARY_CONTEXT_FIELDS],
                'default_blocks': (block_schema.default_blocks(module)
                                   if module else []),
            }, status=STATUS.HTTP_200_OK)
        return self._handle(run, 'placeholder catalogue')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def preview(self, request, pk=None):
        """Live editor preview.

        Renders against a real record when ``record_id`` is given, and against
        representative sample data otherwise — so a company can design its
        template before anybody has raised an application.
        """
        def run():
            template = self._template(pk)
            renderer = self._renderer_for(request, template)
            return Response(renderer.preview(), status=STATUS.HTTP_200_OK)
        return self._handle(run, 'application template preview')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def preview_pdf(self, request, pk=None):
        def run():
            template = self._template(pk)
            renderer = self._renderer_for(request, template)
            return ApplicationPDFRenderer(request, renderer).render_response()
        return self._handle(run, 'application template preview pdf')

    @require_permission(TEMPLATE_FEATURES, ['view'])
    def preview_draft(self, request):
        """Preview blocks the editor is still holding, before any save.

        The editor re-previews as the author types, which save cannot serve:
        it would write an audit entry per keystroke and would reject a name
        that clashes only because it is half-typed. The draft goes through the
        same block validation and the same renderer, so nothing here can show
        an author a document the saved template would not produce.
        """
        def run():
            company_id = request.data.get('company')
            if not company_id:
                raise ValidationError("'company' is required.")
            PrivateUserData.can_action(request, company_id)
            company = Company.objects.filter(pk=company_id).first()
            if company is None:
                raise ValidationError(f"Company '{company_id}' does not exist.")

            serializer = DraftTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            template = serializer.build(company)

            renderer = self._renderer_for(request, template)
            return Response(renderer.preview(), status=STATUS.HTTP_200_OK)
        return self._handle(run, 'application template draft preview')

    def _renderer_for(self, request, template):
        record_id = request.query_params.get('record_id')
        if record_id:
            model = MODULE_MODELS[template.module]
            record = model.objects.filter(pk=record_id).first()
            if record is None:
                raise ValidationError(
                    f'No {template.get_module_display()} found with id {record_id}.')
            PrivateUserData.can_action(request, record.employee.employee_company_id)
            context = ApplicationContextBuilder(
                record, template.module, request).build()
        else:
            context = sample_context(template.module, template.company)
        return ApplicationRenderer(template, context, template.module)

    @staticmethod
    def _actor(request):
        return getattr(getattr(request, 'user', None), 'employee_profile', None)


class ApplicationDocumentViewSet(viewsets.ViewSet):
    """The Download Application button on a loan / advance details page."""

    module = MODULE_LOAN
    feature = 'loan-management'

    def _download(self, request, pk):
        try:
            model = MODULE_MODELS[self.module]
            record = (model.objects
                      .select_related('employee', 'employee__employee_company',
                                      'employee__employee_department',
                                      'employee__employee_designation')
                      .filter(pk=pk).first())
            if record is None:
                return Response({'error': f'No record found with id {pk}.'},
                                status=STATUS.HTTP_404_NOT_FOUND)
            company = record.employee.employee_company
            PrivateUserData.can_action(
                request, getattr(company, 'id', None),
                message='You do not have permission to download this application.')

            template = resolve_template(
                company, self.module, request.query_params.get('template_id'))
            context = ApplicationContextBuilder(record, self.module, request).build()
            renderer = ApplicationRenderer(template, context, self.module)
            return ApplicationPDFRenderer(request, renderer).render_response()
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error generating application document: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _options(self, request, pk):
        """Which templates this user may pick from for this record.

        The details page asks before showing a picker: with the company
        enforcing its default, or with only one template active, there is
        nothing to choose and the button should just open the document.
        """
        try:
            model = MODULE_MODELS[self.module]
            record = model.objects.select_related(
                'employee__employee_company').filter(pk=pk).first()
            if record is None:
                return Response({'error': f'No record found with id {pk}.'},
                                status=STATUS.HTTP_404_NOT_FOUND)
            company = record.employee.employee_company
            PrivateUserData.can_action(request, getattr(company, 'id', None))

            from ..utils.application_templates.context import _enforce_default_for
            enforced = _enforce_default_for(company, self.module)
            templates = ApplicationTemplate.objects.filter(
                company=company, module=self.module, is_active=True).order_by(
                '-is_default', 'name')
            chosen = resolve_template(company, self.module, None, enforced)
            return Response({
                'enforce_default': enforced,
                'selected_id': chosen.pk if chosen else None,
                'templates': [{'id': t.pk, 'name': t.name, 'is_default': t.is_default}
                              for t in templates],
            }, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': flatten_error(e)},
                            status=STATUS.HTTP_400_BAD_REQUEST)


class LoanApplicationDocumentViewSet(ApplicationDocumentViewSet):
    module = MODULE_LOAN

    @require_permission(['loan-management'], ['export', 'view'])
    def download(self, request, pk=None):
        return self._download(request, pk)

    @require_permission(['loan-management'], ['view'])
    def options(self, request, pk=None):
        return self._options(request, pk)


class EmployeeLoanApplicationDocumentViewSet(ApplicationDocumentViewSet):
    """Employee self-service: an applicant downloading their own application.

    Guarded by ``employee-loan-request`` OR ``my-loans`` for the same reason
    ``EmployeeLoanViewSet`` is: the /loan/my-loans portal drives these endpoints
    too, and a borrower who can open their own loan but gets a 403 on its
    application document holds the wrong half of one feature.
    """

    module = MODULE_LOAN

    # `view`, not `export`: the actions are OR-ed, and `my-loans:export` is not a
    # grantable pair — the reconciler reports it as enforced-but-ungrantable — so
    # naming it here would add a requirement no admin can satisfy while `view`
    # already lets every holder of the page through.
    @require_permission(['employee-loan-request', 'my-loans'], ['view'])
    def download(self, request, pk=None):
        return self._download(request, pk)

    @require_permission(['employee-loan-request', 'my-loans'], ['view'])
    def options(self, request, pk=None):
        return self._options(request, pk)


class AdvanceApplicationDocumentViewSet(ApplicationDocumentViewSet):
    module = MODULE_ADVANCE

    @require_permission(['salary-advance-management'], ['export', 'view'])
    def download(self, request, pk=None):
        return self._download(request, pk)

    @require_permission(['salary-advance-management'], ['view'])
    def options(self, request, pk=None):
        return self._options(request, pk)


class EmployeeAdvanceApplicationDocumentViewSet(ApplicationDocumentViewSet):
    """Employee self-service — see EmployeeLoanApplicationDocumentViewSet for why
    ``my-advances`` is accepted alongside the request feature."""

    module = MODULE_ADVANCE

    # `view` for the same reason as the loan viewset above.
    @require_permission(['employee-salary-advance-request', 'my-advances'], ['view'])
    def download(self, request, pk=None):
        return self._download(request, pk)

    @require_permission(['employee-salary-advance-request', 'my-advances'], ['view'])
    def options(self, request, pk=None):
        return self._options(request, pk)
