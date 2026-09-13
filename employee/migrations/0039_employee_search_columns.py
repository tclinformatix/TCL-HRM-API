"""
Indexed search columns for the employee list.

Two problems drove this:

1. Trigram similarity cannot match transliterated names. "toton" and "Tutan"
   share no trigram whatsoever (tot/oto/ton vs tut/uta/tan), scoring 0.167 —
   below any usable threshold. soundex() collapses both to T350, and likewise
   pairs mijanur/Mizanur, rahaman/Rahman, mehdi/Mehedi, kabeer/Kabir.

2. word_similarity() in a WHERE clause cannot use an index. Measured on 50k
   rows it costs ~200ms per token and forces a sequential scan, which is the
   whole cost of the search. Both columns added here are indexed, so matching
   is index-driven and scoring runs only over the rows that already matched.

Only words of three or more characters are given a phonetic code. Without that
floor the honorific "Md" (soundex M300) shares a bucket with the whole
mehedi/mahadi family, and searching "mehdi" returns 324 of 537 employees. With
it, the largest bucket is 93 (the hasan/hossain family, which really are the
same name spelled differently) and the average is 3.

The columns are maintained by a trigger, not by Model.save(): employees are
written by bulk_create, bulk_update, queryset .update(), the admin, the
bulk-upload importer and external scripts, and a Python-side hook would miss
most of those and leave rows silently unsearchable.
"""
import django.contrib.postgres.fields
from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations, models

TABLE = 'employee_employeebasicinformation'

# IMMUTABLE so it can be used in an expression index if ever needed, and so the
# planner may fold it. Splits on any non-alphanumeric run, which handles the
# "Md." / "B.M." / hyphenated spellings already in the data.
CREATE_PHONETIC_FN = """
CREATE OR REPLACE FUNCTION employee_search_phonetic_codes(txt text)
RETURNS text[]
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT coalesce(array_agg(DISTINCT soundex(w)), ARRAY[]::text[])
    FROM unnest(regexp_split_to_array(lower(coalesce(txt, '')), '[^a-z0-9]+')) AS w
    WHERE length(w) >= 3;
$$;
"""

CREATE_NAME_FN = """
CREATE OR REPLACE FUNCTION employee_search_normalised_name(
    first_name text, middle_name text, last_name text
)
RETURNS text
LANGUAGE sql
IMMUTABLE
PARALLEL SAFE
AS $$
    SELECT btrim(regexp_replace(
        coalesce(first_name, '') || ' ' || coalesce(middle_name, '') || ' ' || coalesce(last_name, ''),
        '\\s+', ' ', 'g'
    ));
$$;
"""

CREATE_TRIGGER_FN = """
CREATE OR REPLACE FUNCTION employee_search_columns_sync()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.search_full_name := employee_search_normalised_name(
        NEW.employee_first_name, NEW.employee_middle_name, NEW.employee_last_name
    );
    NEW.search_phonetic := employee_search_phonetic_codes(NEW.search_full_name);
    RETURN NEW;
END;
$$;
"""

CREATE_TRIGGER = f"""
DROP TRIGGER IF EXISTS employee_search_columns_sync_trg ON {TABLE};
CREATE TRIGGER employee_search_columns_sync_trg
BEFORE INSERT OR UPDATE OF employee_first_name, employee_middle_name, employee_last_name
ON {TABLE}
FOR EACH ROW
EXECUTE FUNCTION employee_search_columns_sync();
"""

BACKFILL = f"""
UPDATE {TABLE} SET
    search_full_name = employee_search_normalised_name(
        employee_first_name, employee_middle_name, employee_last_name
    ),
    search_phonetic = employee_search_phonetic_codes(
        employee_search_normalised_name(
            employee_first_name, employee_middle_name, employee_last_name
        )
    );
"""

# UPPER(...) matches the SQL Django emits for __icontains, which is
# UPPER(col) LIKE UPPER(%s); an index on the bare column would not be used.
CREATE_INDEXES = f"""
CREATE INDEX IF NOT EXISTS employee_search_name_trgm_idx
    ON {TABLE} USING gin (UPPER(search_full_name) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS employee_search_phonetic_idx
    ON {TABLE} USING gin (search_phonetic);
"""

DROP_ALL = f"""
DROP INDEX IF EXISTS employee_search_phonetic_idx;
DROP INDEX IF EXISTS employee_search_name_trgm_idx;
DROP TRIGGER IF EXISTS employee_search_columns_sync_trg ON {TABLE};
DROP FUNCTION IF EXISTS employee_search_columns_sync();
DROP FUNCTION IF EXISTS employee_search_phonetic_codes(text);
DROP FUNCTION IF EXISTS employee_search_normalised_name(text, text, text);
"""


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0038_hierarchy_constraints'),
    ]

    operations = [
        TrigramExtension(),
        migrations.RunSQL(
            'CREATE EXTENSION IF NOT EXISTS fuzzystrmatch;',
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.AddField(
            model_name='employeebasicinformation',
            name='search_full_name',
            field=models.TextField(
                blank=True, editable=False, null=True,
                verbose_name='Search: Normalised Full Name',
            ),
        ),
        migrations.AddField(
            model_name='employeebasicinformation',
            name='search_phonetic',
            field=django.contrib.postgres.fields.ArrayField(
                base_field=models.TextField(), blank=True, default=list,
                editable=False, size=None, verbose_name='Search: Phonetic Codes',
            ),
        ),
        migrations.RunSQL(CREATE_NAME_FN, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(CREATE_PHONETIC_FN, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(CREATE_TRIGGER_FN, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(CREATE_TRIGGER, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(BACKFILL, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(CREATE_INDEXES, reverse_sql=DROP_ALL),
    ]
