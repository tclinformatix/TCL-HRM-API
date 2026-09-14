from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    # Every synced business save writes to this table; a plain CREATE INDEX would
    # block those saves for the whole build. CONCURRENTLY cannot run in a transaction.
    atomic = False

    dependencies = [
        ('sync_provider', '0002_syncoutbox'),
    ]

    operations = [
        migrations.AddField(
            model_name='syncoutbox',
            name='payload_hash',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        AddIndexConcurrently(
            model_name='syncoutbox',
            index=models.Index(fields=['entity_type', 'entity_id', '-created_at'],
                               name='sync_outbox_entity_latest_idx'),
        ),
    ]
