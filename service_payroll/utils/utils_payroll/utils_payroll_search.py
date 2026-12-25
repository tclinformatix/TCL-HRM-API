"""
Typo-tolerant search and paging for the payroll list endpoints.

The employee list already searches with ``FuzzySearch`` — trigram-indexed ``icontains`` on
the whole name, soundex so "toton" finds Tutan, and a slower trigram pass only when the
indexed one finds nobody. Payroll lists search the same people through a foreign key
(``PayrollRecord.employee``, ``PayrollRecordHold.employee``, …), so this module configures
the same engine once, with the path to the employee as a prefix, instead of each list
restating the fields, the threshold and the fallback dance.

Runs are searched the same way on their name, with the pay period as a literal field.

Usage::

    fuzzy = PayrollSearch.employee()
    page, paginator = PayrollSearch.paginate(request, queryset, fuzzy, search,
                                             tiebreak=('employee__employee_id',))
    ...
    return paginator.get_paginated_response(rows)
"""

from business_company.models import CompanyDepartment, CompanyLocation, Designation
from system_manager.utils.fuzzy_search import FuzzySearch
from system_manager.utils.pagination import Pagination


class PayrollSearch:

    #: Same calibration as the employee list (see ``EmployeeUtils.SEARCH_FUZZY_THRESHOLD``).
    THRESHOLD = 0.4

    @classmethod
    def employee(cls, prefix='employee__', extra_fields=()):
        """
        A ``FuzzySearch`` over the employee at ``prefix``.

        Name is fuzzy and phonetic; the employee ID is literal (every ID shares the company
        prefix, so a trigram score on it is noise) and ranks an exact paste first. Location,
        department and designation are matched by name through the small lookup tables, as
        the employee list does, so "rahim head office" narrows to one site.
        """
        return cls._employee_search(prefix, extra_fields, {
            f'{prefix}employee_salary_location_id': (CompanyLocation.objects.all(), ('name',)),
            f'{prefix}employee_working_location_id': (CompanyLocation.objects.all(), ('name',)),
            f'{prefix}employee_department_id': (CompanyDepartment.objects.all(), ('name',)),
            f'{prefix}employee_designation_id': (Designation.objects.all(), ('title',)),
        })

    @classmethod
    def record(cls, prefix='', extra_fields=()):
        """
        :meth:`employee`, for payroll records at ``prefix``.

        Location, department and designation are matched against what the record snapshotted
        when it was calculated, not the employee's current values — the same columns the sheet
        shows, so a search never finds a row under a location it does not display.
        """
        return cls._employee_search(f'{prefix}employee__', extra_fields, {
            f'{prefix}payroll_location_id': (CompanyLocation.objects.all(), ('name',)),
            f'{prefix}working_location_id': (CompanyLocation.objects.all(), ('name',)),
            f'{prefix}department_id': (CompanyDepartment.objects.all(), ('name',)),
            f'{prefix}designation_id': (Designation.objects.all(), ('title',)),
        })

    @classmethod
    def _employee_search(cls, prefix, extra_fields, related_fields):
        return FuzzySearch(
            fields=[f'{prefix}search_full_name'],
            extra_fields=[f'{prefix}employee_id', *extra_fields],
            phonetic_field=f'{prefix}search_phonetic',
            related_fields=related_fields,
            threshold=cls.THRESHOLD,
            exact_field=f'{prefix}employee_id',
            # Every path above is a forward FK, so no join can duplicate a row.
            distinct=False,
        )

    @classmethod
    def run(cls, prefix=''):
        """A ``FuzzySearch`` over a payroll run's name, with its pay period literal."""
        return FuzzySearch(
            fields=[f'{prefix}run_name'],
            extra_fields=[f'{prefix}pay_period__period_name'],
            threshold=cls.THRESHOLD,
            # Run querysets are already ``distinct()`` over their location join.
            distinct=False,
        )

    @staticmethod
    def filter(queryset, fuzzy, search, tiebreak=('pk',)):
        """
        ``queryset`` narrowed to ``search``, best match first — without paging.

        Only the indexed pass: callers that need the trigram fallback should use
        :meth:`paginate`, which gets the empty-result signal for free from its count.
        """
        if not (search or '').strip():
            return queryset
        searched = fuzzy.apply(queryset, search)
        if fuzzy.relevance_applied:
            searched = searched.order_by('-_relevance', *tiebreak)
        return searched

    @staticmethod
    def matches(queryset, fuzzy, search):
        """Everything :meth:`paginate` would list for ``search``, without paging or ranking."""
        if not (search or '').strip():
            return queryset
        found = fuzzy.apply(queryset, search)
        if fuzzy.has_fallback and not found.order_by().exists():
            found = fuzzy.apply_fallback(queryset, search)
        return found

    @classmethod
    def paginate(cls, request, queryset, fuzzy, search, tiebreak=('pk',)):
        """
        One page of ``queryset`` narrowed to ``search``: ``(page, paginator)``.

        With a search, rows are ranked best match first with ``tiebreak`` keeping pages
        stable. When the indexed pass finds nobody, the trigram pass is tried once — the
        paginator's count has already said the set is empty, so the common case costs no
        extra query. ``paginator.matched`` is the whole matched queryset, for totals.
        """
        paginator = Pagination()
        has_search = bool((search or '').strip())
        searched = cls.filter(queryset, fuzzy, search, tiebreak) if has_search else queryset
        page = paginator.paginate_queryset(searched, request)
        if has_search and not page and fuzzy.has_fallback:
            searched = fuzzy.apply_fallback(queryset, search).order_by('-_relevance', *tiebreak)
            page = paginator.paginate_queryset(searched, request)
        # Every row that matched, not just this page — for totals over the whole result.
        paginator.matched = searched
        return page, paginator

    @staticmethod
    def wants_page(request):
        """Did the caller ask for a page? Lists that predate paging answer in full otherwise."""
        params = request.query_params
        return 'page' in params or 'page_size' in params
