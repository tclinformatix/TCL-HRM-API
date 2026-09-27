"""
Put feature permissions on a ModelViewSet's default routes.

A ModelViewSet registered on a router serves list/retrieve/create/update/
destroy whether or not anyone meant to expose them. Several viewsets guarded
their custom actions with ``require_permission`` but left those defaults behind
``IsAuthenticated`` alone, so every employee could list, edit or delete the
records directly. ``permission_gated_crud`` wraps each default the class does
not override with the matching permission.
"""

from .manage_permission_decorators import require_permission

DEFAULT_ACTION_PERMISSIONS = {
    'list': 'view',
    'retrieve': 'view',
    'create': 'create',
    'update': 'update',
    'partial_update': 'update',
    'destroy': 'delete',
}


def permission_gated_crud(feature, overrides=None):
    """
    Class decorator. ``overrides`` maps a default action to a different
    permission action, e.g. {'list': 'export'}.
    """
    actions = dict(DEFAULT_ACTION_PERMISSIONS, **(overrides or {}))

    def decorate(cls):
        for name, permission_action in actions.items():
            if name in cls.__dict__ or not hasattr(cls, name):
                continue

            def make(name):
                def method(self, request, *args, **kwargs):
                    return getattr(super(cls, self), name)(request, *args, **kwargs)
                method.__name__ = name
                method.__qualname__ = f"{cls.__qualname__}.{name}"
                method.__module__ = cls.__module__
                return method

            setattr(cls, name, require_permission([feature], [permission_action])(make(name)))
        return cls

    return decorate
