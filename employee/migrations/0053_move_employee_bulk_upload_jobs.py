from django.db import migrations

# Employee bulk upload moved from Employee List to Add Employee. A job is only visible
# under the feature it was created with, so past uploads move along with it.


def move(apps, old, new):
    apps.get_model('bulk_operations', 'BulkUploadJob').objects.filter(
        spec_key='employee', feature=old).update(feature=new)


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0052_employee_onboarding_requests'),
        ('bulk_operations', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(
            lambda apps, schema_editor: move(apps, 'employee', 'add-employee'),
            lambda apps, schema_editor: move(apps, 'add-employee', 'employee'),
        ),
    ]
