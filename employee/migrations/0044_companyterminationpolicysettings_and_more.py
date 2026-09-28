from django.db import migrations, models
import django.db.models.deletion


# Labels of the old NOTICE_PERIOD_TYPE_CHOICES, used to name the policies
# created for terminations that were saved with a plain string type.
LEGACY_NOTICE_PERIOD_NAMES = {
    'standard': 'Standard Notice Period',
    'payment_in_lieu': 'Payment in Lieu of Notice',
    'immediate': 'Immediate Termination',
    'extended': 'Extended Notice Period',
    'negotiated': 'Negotiated Notice Period',
}


def forwards_copy_notice_period_type(apps, schema_editor):
    """
    Point every existing termination at a company policy that matches its old
    string notice period type, creating that policy when the company has none.
    """
    CompanyTermination = apps.get_model('employee', 'CompanyTermination')
    CompanyTerminationPolicySettings = apps.get_model('employee', 'CompanyTerminationPolicySettings')

    policies = {}
    terminations = CompanyTermination.objects.select_related('employee').exclude(
        legacy_notice_period_type__isnull=True
    )
    for termination in terminations.iterator():
        company_id = termination.employee.employee_company_id
        if company_id is None:
            raise RuntimeError(
                f"CompanyTermination {termination.pk} belongs to employee "
                f"{termination.employee_id} who has no company, so no termination policy "
                f"can be assigned to it. Assign the employee a company and migrate again."
            )
        legacy_type = termination.legacy_notice_period_type or 'standard'
        key = (company_id, legacy_type)
        if key not in policies:
            name = LEGACY_NOTICE_PERIOD_NAMES.get(legacy_type, legacy_type.replace('_', ' ').title())[:30]
            days = 0 if legacy_type == 'immediate' else (termination.standard_notice_period_days or 30)
            policies[key], _ = CompanyTerminationPolicySettings.objects.get_or_create(
                company_id=company_id,
                notice_period_name=name,
                defaults={'notice_period_days': days},
            )
        # update() skips the model's save(), so the stored dates are left as they were.
        CompanyTermination.objects.filter(pk=termination.pk).update(notice_period_type=policies[key])


def backwards_copy_notice_period_type(apps, schema_editor):
    CompanyTermination = apps.get_model('employee', 'CompanyTermination')
    names_to_legacy = {name[:30]: key for key, name in LEGACY_NOTICE_PERIOD_NAMES.items()}
    for termination in CompanyTermination.objects.select_related('notice_period_type').iterator():
        policy = termination.notice_period_type
        legacy_type = names_to_legacy.get(policy.notice_period_name, 'standard') if policy else 'standard'
        CompanyTermination.objects.filter(pk=termination.pk).update(legacy_notice_period_type=legacy_type)


class Migration(migrations.Migration):

    dependencies = [
        ('business_company', '0051_alter_company_status'),
        ('employee', '0043_employeeresignation_created_by_hr'),
    ]

    operations = [
        migrations.CreateModel(
            name='CompanyTerminationPolicySettings',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('description', models.TextField(blank=True, null=True)),
                ('notice_period_name', models.CharField(max_length=30)),
                ('notice_period_days', models.PositiveIntegerField(default=30)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='company_termination_policy_settings', to='business_company.company')),
            ],
            options={
                'verbose_name': 'Company Termination Policy Setting',
                'verbose_name_plural': 'Company Termination Policy Settings',
                'ordering': ['-created_at'],
            },
        ),
        # The old column holds strings such as "standard", which cannot be cast to a
        # bigint foreign key. Keep it aside, add the FK as nullable, and copy across.
        migrations.RenameField(
            model_name='companytermination',
            old_name='notice_period_type',
            new_name='legacy_notice_period_type',
        ),
        migrations.AddField(
            model_name='companytermination',
            name='notice_period_type',
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='company_termination', to='employee.companyterminationpolicysettings'),
        ),
        migrations.RunPython(forwards_copy_notice_period_type, backwards_copy_notice_period_type),
    ]
