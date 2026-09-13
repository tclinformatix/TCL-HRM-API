"""
Typo-tolerant ("fuzzy") search shared by the HRM list endpoints.

Uses the PostgreSQL pg_trgm extension (system_manager migration 0002) and,
where a caller supplies a phonetic column, fuzzystrmatch's soundex (employee
migration 0039).
"""
import operator
from functools import reduce

from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.search import TrigramWordSimilarity
from django.db.models import (
    Case, ExpressionWrapper, F, FloatField, Func, Q, Subquery, TextField, Value,
    When,
)
from django.db.models.functions import Coalesce, Greatest


class SoundexArray(Func):
    """``ARRAY[soundex(<expr>)]`` — the right-hand side of an array overlap.

    Built in SQL rather than by reimplementing soundex in Python, so the codes
    can never drift from the ones the database stored.
    """

    template = 'ARRAY[soundex(%(expressions)s)]'
    output_field = ArrayField(TextField())


class FuzzySearch:
    """
    Reusable typo-tolerant search for any queryset/field combination.

    Every token of the query must match something (AND across tokens), and a
    token matches if *any* of these hold:

      - it is contained in one of `fields` / `extra_fields` (icontains), or
      - its soundex code is one of the codes stored in `phonetic_field`.

    AND across tokens keeps results tight; the alternatives within a token are
    what make each token forgiving. That is what lets "toton roy" find
    "Tutan Kumar Roy" — "toton" matches Tutan phonetically, "roy" literally —
    and it is why one mistyped word no longer sinks the whole query.

    Why phonetics and not just trigrams: trigram similarity cannot see that
    "toton" and "Tutan" are the same name. They share no trigram (tot/oto/ton
    vs tut/uta/tan) and score 0.167, far below any threshold that isn't also
    matching everything else. soundex collapses both to T350.

    Why trigrams are not used for matching: `word_similarity(...) >= x` in a
    WHERE clause cannot use an index. Measured over 50k rows it costs ~200ms
    per token and forces a sequential scan, whereas icontains and the phonetic
    overlap both run off GIN indexes in single-digit milliseconds. Trigram
    similarity is therefore computed only for *ranking*, over the rows that
    already matched — except in the fallback described below.

    `fields` are icontains-matched and trigram-scored — free-text columns
    people mistype. `extra_fields` are icontains-only — values that are either
    right or wrong (IDs, statuses, phone numbers, emails), where a near-miss is
    noise rather than a helpful guess.

    `related_fields` covers text that lives on a related table, as
    ``{fk_id_field: (queryset, text_fields)}``. Each becomes
    ``fk_id IN (SELECT pk FROM related WHERE name ILIKE ...)`` rather than an
    ILIKE against the joined row. The subquery is uncorrelated, so it is
    evaluated once and each candidate row then costs an integer hash probe
    instead of several string comparisons. Measured over 50k employees, moving
    the three lookup tables (location, department, designation) to this form
    cut the search from ~350ms to ~165ms — they were the single largest cost
    in the query. Only worth it for small tables; a big one is better matched
    directly.

    Ranking — `apply()` annotates `_relevance`, the sum over tokens of:

        best trigram similarity across `fields`   (0.0 – 1.0)
      + CONTAINS_BONUS   if the token matched literally
      + PHONETIC_BONUS   if the token matched by sound
      + EXACT_BONUS      once, if the whole query equals `exact_field`

    so literal hits outrank sound-alikes, which outrank trigram near-misses,
    and a pasted employee ID lands first without hiding anything else.

    Trigram fallback — soundex keys on the first letter, so it cannot repair a
    typo there ("Bahman" for "Rahman"). `apply_fallback()` retries the search
    with trigram matching in the WHERE clause. It is the slow path, so the
    caller invokes it only once it knows the indexed pass returned nothing —
    typically off the count the paginator already had to compute, which keeps
    the common case at the same number of queries as a plain filter.

    Usage:
        fuzzy = FuzzySearch(fields=['search_full_name'],
                            extra_fields=['employee_id', 'employee_status'],
                            phonetic_field='search_phonetic',
                            exact_field='employee_id')
        queryset = fuzzy.apply(scoped, search)
        if fuzzy.relevance_applied:
            queryset = queryset.order_by('-_relevance', 'employee_id')
        ...
        if total == 0 and fuzzy.has_fallback:
            queryset = fuzzy.apply_fallback(scoped, search)

    Always pair `-_relevance` with a unique tiebreaker, otherwise rows with
    equal scores can shuffle between pages.

    `distinct` defaults to True because an OR across a multi-valued join
    duplicates rows. Pass False when every searched relation is single-valued
    (forward FK or reverse one-to-one): DISTINCT over a wide select list costs
    a dedup pass, and it also forces the paginator's COUNT to wrap the query in
    a subquery, which makes it evaluate the similarity scores for every matched
    row just to count them.
    """

    DEFAULT_THRESHOLD = 0.4
    # Below three characters a token has too few trigrams for a similarity
    # score to mean anything, and a soundex code is far too coarse, so short
    # tokens ("md", "hr", "01") are matched literally only.
    MIN_FUZZY_TOKEN_LENGTH = 3
    # Each scored token costs one trigram annotation per field, so only the
    # leading tokens get similarity scoring. Later tokens still have to match —
    # dropping them outright would *widen* an AND search, quietly returning
    # rows the operator excluded by typing more words.
    MAX_SCORED_TOKENS = 6
    # Hard ceiling, so a pasted paragraph can't build an unbounded expression
    # tree. Well past any real query.
    MAX_TOKENS = 24
    # Punctuation people type around words ("Md.", "(Rahim)") but that is not
    # stored in the data. Hyphens and slashes are left alone — they are part of
    # structured codes like TCL-001.
    TOKEN_STRIP_CHARS = ".,;:!?'\"()[]{}"
    CONTAINS_BONUS = 2.0
    PHONETIC_BONUS = 1.0
    EXACT_BONUS = 10.0

    def __init__(
        self,
        fields,
        extra_fields=None,
        threshold=DEFAULT_THRESHOLD,
        exact_field=None,
        phonetic_field=None,
        related_fields=None,
        distinct=True,
    ):
        if not fields:
            raise ValueError("FuzzySearch requires at least one field")
        self.fields = list(fields)
        self.extra_fields = list(extra_fields or [])
        self.threshold = threshold
        self.exact_field = exact_field
        self.phonetic_field = phonetic_field
        self.related_fields = dict(related_fields or {})
        self.distinct = distinct
        # True once apply() annotates the queryset with `_relevance`.
        self.relevance_applied = False
        # True once apply() ran on a query with at least one usable token, i.e.
        # there is a slower trigram pass left to try.
        self.has_fallback = False

    def apply(self, queryset, search):
        """
        Filter `queryset` by `search` using only index-backed matching.

        Returns the queryset unchanged when the query has no usable tokens.
        """
        tokens = self._tokenize(search)
        if not tokens:
            return queryset

        self.has_fallback = True
        return self._build(queryset, tokens, trigram_matching=False)

    def apply_fallback(self, queryset, search):
        """
        Retry `search` with trigram matching in the WHERE clause.

        Catches misspellings that soundex cannot, above all a wrong first
        letter. Pass the same queryset `apply()` was given — not its result —
        so the caller's scoping and filters are preserved but the narrower
        indexed conditions are not.
        """
        tokens = self._tokenize(search)
        if not tokens:
            return queryset
        return self._build(queryset, tokens, trigram_matching=True)

    def _build(self, queryset, tokens, trigram_matching):
        """Assemble the filtered, relevance-annotated queryset."""
        similarity_annotations = {}
        token_conditions = []
        token_scores = []

        for token_index, token in enumerate(tokens):
            scored = (
                len(token) >= self.MIN_FUZZY_TOKEN_LENGTH
                and token_index < self.MAX_SCORED_TOKENS
            )

            contains_q = self._contains_q(token)
            phonetic_q = self._phonetic_q(token) if scored else None

            condition = contains_q
            if phonetic_q is not None:
                condition |= phonetic_q

            aliases = []
            if scored:
                for field_index, field in enumerate(self.fields):
                    alias = f"_fuzzy_sim_{token_index}_{field_index}"
                    similarity_annotations[alias] = TrigramWordSimilarity(
                        token, Coalesce(field, Value(''))
                    )
                    aliases.append(alias)
                    if trigram_matching:
                        condition |= Q(**{f"{alias}__gte": self.threshold})

            token_conditions.append(condition)
            token_scores.append(self._token_score(aliases, contains_q, phonetic_q))

        if similarity_annotations:
            queryset = queryset.annotate(**similarity_annotations)

        queryset = queryset.filter(reduce(operator.and_, token_conditions))
        queryset = queryset.annotate(
            _relevance=ExpressionWrapper(
                self._relevance_expression(token_scores, tokens),
                output_field=FloatField(),
            )
        )
        self.relevance_applied = True

        return queryset.distinct() if self.distinct else queryset

    def _tokenize(self, search):
        """Split the raw query into the tokens that must each match."""
        if not search or not search.strip():
            return []

        tokens = []
        for raw in search.strip().split():
            token = raw.strip(self.TOKEN_STRIP_CHARS)
            if token:
                tokens.append(token)
        return tokens[:self.MAX_TOKENS]

    def _contains_q(self, token):
        """OR of icontains on every searchable field."""
        condition = Q()
        for field in self.fields + self.extra_fields:
            condition |= Q(**{f"{field}__icontains": token})

        for fk_field, (queryset, text_fields) in self.related_fields.items():
            related_q = Q()
            for text_field in text_fields:
                related_q |= Q(**{f"{text_field}__icontains": token})
            condition |= Q(**{
                f"{fk_field}__in": Subquery(queryset.filter(related_q).values('pk')),
            })

        return condition

    def _phonetic_q(self, token):
        """Does this token sound like any word of the stored name?"""
        if not self.phonetic_field:
            return None
        return Q(**{
            f"{self.phonetic_field}__overlap": SoundexArray(Value(token)),
        })

    def _token_score(self, aliases, contains_q, phonetic_q):
        """Per-token contribution to `_relevance`."""
        score = Case(
            When(contains_q, then=Value(self.CONTAINS_BONUS)),
            default=Value(0.0),
            output_field=FloatField(),
        )

        if phonetic_q is not None:
            score = score + Case(
                When(phonetic_q, then=Value(self.PHONETIC_BONUS)),
                default=Value(0.0),
                output_field=FloatField(),
            )

        if aliases:
            # Greatest() needs at least two expressions; with a single scored
            # field the alias itself is already the best score.
            if len(aliases) == 1:
                best_similarity = F(aliases[0])
            else:
                best_similarity = Greatest(*aliases, output_field=FloatField())
            score = score + best_similarity

        return score

    def _relevance_expression(self, token_scores, tokens):
        """Sum the per-token scores, plus the one-off exact-match bonus."""
        relevance = reduce(operator.add, token_scores)

        if self.exact_field:
            relevance = relevance + Case(
                When(
                    **{f"{self.exact_field}__iexact": ' '.join(tokens)},
                    then=Value(self.EXACT_BONUS),
                ),
                default=Value(0.0),
                output_field=FloatField(),
            )

        return relevance
