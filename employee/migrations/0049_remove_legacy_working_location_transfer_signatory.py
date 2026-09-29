from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0048_backfill_working_location_transfer_erp_signatory'),
    ]

    operations = [
        migrations.DeleteModel(
            name='EmployeeWorkingLocationTransferSignatoryApprovalLayer',
        ),
        migrations.RemoveField(
            model_name='employeeworkinglocationtransfersignatorylayer',
            name='company',
        ),
        migrations.RemoveField(
            model_name='employeeworkinglocationtransfersignatorylayer',
            name='signatory',
        ),
        migrations.DeleteModel(
            name='EmployeeWorkingLocationTransferSignatoryLayer',
        ),
    ]
