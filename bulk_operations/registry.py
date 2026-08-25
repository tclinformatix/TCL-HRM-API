"""
Registry of bulk upload specs.

Registration is about *lookup* only — a job stores a `spec_key` and its body
needs the matching spec back. It deliberately does **not** declare
permissions: those are declared by `@require_permission` on each feature's
bulk viewset actions, which is both the house convention and what keeps
`manage_permissions`'s requirement registry accurate.

A spec module registers its instance and exports it for its viewset to
reference::

    class EmployeeBulkUploadSpec(BulkUploadSpec):
        ...

    employee_bulk_spec = register_spec(EmployeeBulkUploadSpec())
"""
import logging

logger = logging.getLogger(__name__)

#: spec key -> BulkUploadSpec instance
_SPECS = {}


class SpecNotFound(KeyError):
    """Raised when an unknown spec key is requested."""


def register_spec(spec):
    """Register a spec instance and return it, so it can be bound in one line."""
    if not spec.key:
        raise ValueError(f'{type(spec).__name__} is missing a `key`.')
    if not spec.feature:
        raise ValueError(f'{type(spec).__name__} is missing a `feature`.')

    existing = _SPECS.get(spec.key)
    if existing is not None and type(existing) is not type(spec):
        raise ValueError(
            f'Bulk spec key {spec.key!r} is already registered by '
            f'{type(existing).__name__}.'
        )

    _SPECS[spec.key] = spec
    return spec


def get_spec(key):
    try:
        return _SPECS[str(key)]
    except KeyError:
        raise SpecNotFound(f'No bulk upload spec registered under {key!r}.')


def has_spec(key):
    return str(key) in _SPECS


def specs_for_feature(feature):
    """Every spec belonging to one permission feature, in registration order."""
    return [spec for spec in _SPECS.values() if spec.feature == feature]


def all_specs():
    return dict(_SPECS)


def unregister_spec(key):
    """Test helper — drop one spec again. Do not call from application code."""
    return _SPECS.pop(str(key), None)


def clear_registry():
    """Test helper. Do not call from application code."""
    _SPECS.clear()
