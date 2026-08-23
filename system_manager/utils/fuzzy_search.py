from django.db.models import Q, Value, FloatField
from django.db.models.functions import Coalesce, Greatest
from django.contrib.postgres.search import TrigramWordSimilarity


class FuzzySearch:
    """
    Reusable typo-tolerant search for any queryset/field combination.

    Backed by Postgres pg_trgm (see the 0002_enable_pg_trgm migration on
    system_manager). Two-mode strategy selected by whether the query has
    whitespace:

    - Multi-token ("john doe"): AND semantics — every token must icontains-match
      at least one of `fields`/`extra_fields`. Strict on purpose, so structured
      multi-word searches don't drag in unrelated fuzzy matches.
    - Single-token ("jhon"): icontains across all fields, OR'd with
      TrigramWordSimilarity >= threshold on `fields` (typo tolerance), OR'd
      with icontains on `extra_fields`. Annotates `_relevance` for ordering
      best-match-first.

    `fields` get trigram similarity scoring; `extra_fields` are icontains-only
    (e.g. FK lookups, status/choice fields where "fuzzy" doesn't make sense).

    Usage:
        fuzzy = FuzzySearch(fields=['employee_first_name', 'employee_last_name'],
                             extra_fields=['employee_id', 'employee_status'],
                             threshold=0.3)
        queryset = fuzzy.apply(queryset, search)
        # optionally: queryset = queryset.order_by('-_relevance') if fuzzy.relevance_applied else queryset
    """

    DEFAULT_THRESHOLD = 0.3

    def __init__(self, fields, extra_fields=None, threshold=DEFAULT_THRESHOLD, exact_field=None):
        if not fields:
            raise ValueError("FuzzySearch requires at least one field")
        self.fields = list(fields)
        self.extra_fields = list(extra_fields or [])
        self.threshold = threshold
        self.exact_field = exact_field
        # True once apply() annotates the queryset with `_relevance`.
        self.relevance_applied = False

    def apply(self, queryset, search):
        """Filter `queryset` by `search` across the configured fields."""
        if not search or not search.strip():
            return queryset

        tokens = search.strip().split()

        if len(tokens) > 1:
            for token in tokens:
                queryset = queryset.filter(self._icontains_q(token))
            return queryset.distinct()

        token = tokens[0]

        if self.exact_field:
            exact_match = queryset.filter(**{f"{self.exact_field}__iexact": token})
            if exact_match.exists():
                return exact_match

        similarity_aliases = {
            f"_fuzzy_sim_{index}": TrigramWordSimilarity(token, Coalesce(field, Value('')))
            for index, field in enumerate(self.fields)
        }
        queryset = queryset.annotate(**similarity_aliases)

        condition = self._icontains_q(token)
        for alias in similarity_aliases:
            condition |= Q(**{f"{alias}__gte": self.threshold})
        queryset = queryset.filter(condition)

        queryset = queryset.annotate(
            _relevance=Greatest(*similarity_aliases.keys(), output_field=FloatField())
        )
        self.relevance_applied = True

        return queryset.distinct()

    def _icontains_q(self, token):
        condition = Q()
        for field in self.fields + self.extra_fields:
            condition |= Q(**{f"{field}__icontains": token})
        return condition
