from django.db import migrations


class Migration(migrations.Migration):
    """Joins the setting added on production with this branch's own migrations."""

    dependencies = [
        ('service_payroll', '0147_payrolldisbursementsettings_bank_advice_follows_approval'),
        ('service_payroll', '0148_employee_salary_document'),
    ]

    operations = []
