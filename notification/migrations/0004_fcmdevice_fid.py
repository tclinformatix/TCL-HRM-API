"""
FCM devices are addressed by Firebase Installation ID only.

Registration tokens are deprecated by Firebase and no longer accepted, so
every existing row (all tokens) is dropped; clients re-register with their
FID on next login or token refresh.
"""
from django.db import migrations, models


def drop_token_devices(apps, schema_editor):
    apps.get_model('notification', 'FCMDevice').objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('notification', '0003_schedule_fcm_device_purge'),
    ]

    operations = [
        migrations.RunPython(drop_token_devices, migrations.RunPython.noop),
        migrations.RenameField(model_name='fcmdevice', old_name='token', new_name='fid'),
        migrations.AlterField(
            model_name='fcmdevice',
            name='fid',
            field=models.CharField(max_length=255, unique=True),
        ),
        migrations.AlterField(
            model_name='fcmdevice',
            name='device_id',
            field=models.CharField(blank=True, db_index=True, max_length=255, null=True),
        ),
    ]
