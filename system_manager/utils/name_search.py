from django.db.models import Q, Value, CharField
from django.db.models.functions import Concat, Coalesce


class NameSearch:
    """
    Full name search across first/middle/last name fields.

    Searching the name fields one by one fails as soon as the user types the
    name together ("John Doe"), because no single field holds the whole name.
    This helper concatenates the three name fields into one annotation and
    matches every word of the search term against it, so a missing middle name
    or a different word order still matches.

    Usage:
        queryset = NameSearch.annotate(queryset)
        queryset = queryset.filter(NameSearch.build_q(search) | Q(...other fields...))
    """

    DEFAULT_NAME_FIELDS = (
        'employee_first_name',
        'employee_middle_name',
        'employee_last_name',
    )
    # Must not collide with a real model field: EmployeeBasicInformation has a
    # trigger-maintained `search_full_name` column, and Django refuses an
    # annotation that shadows a field.
    DEFAULT_ALIAS = '_name_search_full_name'

    @classmethod
    def annotate(cls, queryset, name_fields=None, alias=DEFAULT_ALIAS):
        """Annotate the queryset with the concatenated full name."""
        name_fields = name_fields or cls.DEFAULT_NAME_FIELDS

        parts = []
        for index, field in enumerate(name_fields):
            if index:
                parts.append(Value(' '))
            parts.append(Coalesce(field, Value('')))

        return queryset.annotate(
            **{alias: Concat(*parts, output_field=CharField())}
        )

    @classmethod
    def build_q(cls, search, alias=DEFAULT_ALIAS):
        """
        Q object matching every word of `search` against the annotated name.

        Requires `annotate()` to have been applied with the same alias.
        """
        condition = Q()
        if not search or not search.strip():
            return condition

        for word in search.split():
            condition &= Q(**{f"{alias}__icontains": word})
        return condition

    @classmethod
    def filter(cls, queryset, search, name_fields=None, alias=DEFAULT_ALIAS):
        """Shortcut for annotating and filtering on the name alone."""
        if not search or not search.strip():
            return queryset

        queryset = cls.annotate(queryset, name_fields=name_fields, alias=alias)
        return queryset.filter(cls.build_q(search, alias=alias))
