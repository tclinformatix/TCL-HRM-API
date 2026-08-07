from django.db import migrations, models


def update_status_values(apps, schema_editor):
    AttendanceRecord = apps.get_model('attendance', 'AttendanceRecord')
    AttendanceRecord.objects.filter(status='on leave').update(status='on_leave')
    AttendanceRecord.objects.filter(status='exchanged leave').update(status='exchanged_leave')


def reverse_status_values(apps, schema_editor):
    AttendanceRecord = apps.get_model('attendance', 'AttendanceRecord')
    AttendanceRecord.objects.filter(status='on_leave').update(status='on leave')
    AttendanceRecord.objects.filter(status='exchanged_leave').update(status='exchanged leave')


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0049_alter_attendancerecord_status'),
    ]

    operations = [
        migrations.RunPython(update_status_values, reverse_status_values),
        migrations.AlterField(
            model_name='attendancerecord',
            name='status',
            field=models.CharField(choices=[('present', 'Present'), ('absent', 'Absent'), ('late', 'Late'), ('half day', 'Half Day'), ('on_leave', 'On Leave'), ('exchanged_leave', 'Exchanged Leave'), ('holiday', 'Holiday')], max_length=255),
        ),
    ]
