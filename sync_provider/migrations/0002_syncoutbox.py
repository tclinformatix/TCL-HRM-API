import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sync_provider', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='SyncOutbox',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('entity_type', models.CharField(max_length=50)),
                ('entity_id', models.CharField(max_length=100)),
                ('action', models.CharField(max_length=20)),
                ('payload', models.JSONField()),
                ('status', models.CharField(choices=[('pending', 'Pending'), ('delivered', 'Delivered'), ('failed', 'Failed (dead-letter)')], default='pending', max_length=20)),
                ('attempts', models.IntegerField(default=0)),
                ('max_attempts', models.IntegerField(default=5)),
                ('last_error', models.TextField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('delivered_at', models.DateTimeField(blank=True, null=True)),
                ('next_retry_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'verbose_name': 'Sync Outbox Event',
                'verbose_name_plural': 'Sync Outbox Events',
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddIndex(
            model_name='syncoutbox',
            index=models.Index(fields=['status', 'created_at'], name='sync_provid_status_68e264_idx'),
        ),
        migrations.AddIndex(
            model_name='syncoutbox',
            index=models.Index(fields=['entity_type', 'entity_id'], name='sync_provid_entity__4c907e_idx'),
        ),
    ]
