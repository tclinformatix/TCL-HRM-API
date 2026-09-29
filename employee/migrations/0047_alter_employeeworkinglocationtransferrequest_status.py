from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0046_remove_legacy_termination_approval_and_signatory'),
    ]

    operations = [
        migrations.AlterField(
            model_name='employeeworkinglocationtransferrequest',
            name='status',
            field=models.CharField(choices=[('Draft', 'Draft'), ('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected'), ('Cancelled', 'Cancelled')], default='Draft', max_length=50),
        ),
    ]
