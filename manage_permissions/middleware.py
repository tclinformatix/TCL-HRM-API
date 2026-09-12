"""
Response compression for the access-control API only.

The permission grid and the employee directory are large, highly repetitive
JSON (the full matrix was ~800KB), and they are fetched on every visit to the
permission pages. Scoped to this app's URL prefix so no other endpoint's
response handling changes.
"""
from django.middleware.gzip import GZipMiddleware


class PermissionApiGZipMiddleware(GZipMiddleware):
    PATH_PREFIX = '/api/service_permission/'

    def process_response(self, request, response):
        if not request.path.startswith(self.PATH_PREFIX):
            return response
        return super().process_response(request, response)
