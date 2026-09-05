"""
Analytics providers.

Importing this package registers every provider. `DashboardConfig.ready()`
imports it, which is what makes `PROVIDERS` complete before the catalogue is
validated -- the same import-time-registration pattern
`manage_permissions/registry.py` uses for permission requirements.

Providers are added here as each dashboard tab lands. A tab whose providers are
not yet written simply has no widgets in the catalogue, so it is not offered.
"""

from . import payroll, self_service, workforce  # noqa: F401 - imported for their @register side effects

__all__ = ['payroll', 'self_service', 'workforce']
