"""
The Approval Center.

Importing this package registers every workflow descriptor, the same
import-time-registration pattern `manage_permissions/registry.py` uses for
permission requirements. Anything that reads `WORKFLOWS` should import the
package, not `registry` directly, or it will see an empty dict.
"""
from . import descriptors  # noqa: F401 - imported for its registration side effect
from .registry import WORKFLOWS, all_workflows, get

__all__ = ['WORKFLOWS', 'all_workflows', 'get']
