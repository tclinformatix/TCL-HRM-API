"""
Report ViewSet plumbing for the four workforce modules.

``SectionReportViewSetMixin`` in ``report_engine`` turns a failure into 400 or
500. A workforce report has a third answer: the caller named a company outside
their grant, which is 403 -- and must not be 404, because a 200/404 difference
across a range of ids enumerates the company table.

``report_engine/views.py`` is shared byte-for-byte with the ERP service's copy,
and ERP has no ``AnalyticsError``. So the extra branch lives here rather than
there: fifteen duplicated lines against widening a divergence that already costs
every future engine change twice.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from dashboard.core.errors import AnalyticsError
from report_engine.views import SectionReportViewSetMixin
from system_manager.utils.error_handler import flatten_error

logger = logging.getLogger(__name__)


class WorkforceReportViewSetMixin(SectionReportViewSetMixin):
    """``preview`` / ``pdf`` / ``excel`` with scope denial mapped to 403."""

    def _run(self, handler, request, label):
        try:
            return handler(self._params(request))
        except AnalyticsError as e:
            # Carries its own status and its own client-safe message; nothing
            # internal is interpolated into either.
            logger.warning('Refused %s: %s', label, e.detail)
            return Response(e.as_payload(), status=e.status_code)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected %s: %s', label, message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error generating %s: %s', label, message, exc_info=True)
            return Response({'error': f'Error generating {label}. {message}'},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
