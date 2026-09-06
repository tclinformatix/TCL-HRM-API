"""
URL builders shared by the four workforce report modules.

Every report gets the same three endpoints under its slug::

    <slug>/preview/   JSON sections for the on-screen hub
    <slug>/pdf/       inline PDF (opens in a new browser tab)
    <slug>/excel/     .xlsx download (live formulas + charts)

plus the two hub metadata endpoints. Built from the ``{slug: viewset}`` mapping
rather than hand-written, so a URL triple cannot drift from the slug its
catalogue card advertises — which would render a card whose buttons 404.

Same shape as ``service_payroll.reports.urls``; that module predates this one
and is left alone, because changing four working URL modules to prove a
refactor is risk with no user-visible payoff.
"""

from django.urls import path


def report_routes(viewsets_by_slug):
    routes = []
    for slug, viewset in viewsets_by_slug.items():
        routes += [
            path(f'{slug}/preview/', viewset.as_view({'get': 'preview'}),
                 name=f'{slug}-preview'),
            path(f'{slug}/pdf/', viewset.as_view({'get': 'export_pdf'}),
                 name=f'{slug}-pdf'),
            path(f'{slug}/excel/', viewset.as_view({'get': 'export_excel'}),
                 name=f'{slug}-excel'),
        ]
    return routes


def catalogue_routes(viewset, prefix):
    return [
        path('catalogue/list/', viewset.as_view({'get': 'list_catalogue'}),
             name=f'{prefix}-catalogue-list'),
        path('catalogue/utils/', viewset.as_view({'get': 'utils'}),
             name=f'{prefix}-catalogue-utils'),
    ]


def module_routes(catalogue_viewset, prefix, viewsets_by_slug):
    """The whole module: its two hub endpoints, then its reports."""
    return catalogue_routes(catalogue_viewset, prefix) + report_routes(viewsets_by_slug)
