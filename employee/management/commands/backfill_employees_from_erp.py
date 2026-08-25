"""
Create employees that the old KGeCom ERP references but HRM does not know.

Part of the KGeCom → Nexora data migration. The ERP-side migrator
(``data_migrator.employee_migrator``) scans every actor column in the old
database, resolves each reference to an employee code, and writes the ones HRM
is missing to a JSON payload. This command creates them here, as ``Inactive``,
so ERP documents can be tagged to a real person instead of being dropped or
attributed to a placeholder.

The employees are created **Inactive** on purpose: they are historical actors
recovered from an old system, not current staff. HR can activate any that turn
out to still be employed.

    python manage.py backfill_employees_from_erp --payload <path-to-json> --apply

The payload is written by:

    python manage.py migrate_kgecom --module employee_backfill --dry-run

Run without ``--apply`` to preview. Re-running is safe: existing employee_ids
are left untouched unless ``--update-existing`` is passed.
"""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from business_company.models import Company
from employee.models import EmployeeBasicInformation

BACKFILL_STATUS = 'Inactive'


class Command(BaseCommand):
    help = "Create employees referenced by the old KGeCom ERP as Inactive HRM records"

    def add_arguments(self, parser):
        parser.add_argument('--payload', required=True,
                            help="Path to the JSON payload written by the ERP migrator")
        parser.add_argument('--apply', action='store_true',
                            help="Actually create records (default is a preview)")
        parser.add_argument('--update-existing', action='store_true',
                            help="Also refresh names on employees that already exist")
        parser.add_argument('--company-id', type=int, default=None,
                            help="Override the HRM company id from the payload")

    # ------------------------------------------------------------------ entry

    def handle(self, *args, **options):
        path = Path(options['payload'])
        if not path.exists():
            raise CommandError(f"Payload not found: {path}")

        payload = json.loads(path.read_text(encoding='utf-8'))
        employees = payload.get('employees') or []
        if not employees:
            self.stdout.write(self.style.WARNING("Payload contains no employees."))
            return

        company = self._resolve_company(payload, options['company_id'])
        self.stdout.write(
            f"Payload   : {path}\n"
            f"Company   : {company.id} - {company.name}\n"
            f"Employees : {len(employees)}\n"
            f"Mode      : {'APPLY' if options['apply'] else 'PREVIEW (pass --apply to write)'}\n"
        )

        existing = set(
            EmployeeBasicInformation.objects
            .filter(employee_id__in=[e['employee_id'] for e in employees])
            .values_list('employee_id', flat=True)
        )

        created, updated, skipped = [], [], []
        for entry in employees:
            code = entry['employee_id']
            if code in existing and not options['update_existing']:
                skipped.append(code)
                continue
            if options['apply']:
                if code in existing:
                    self._update(code, entry)
                    updated.append(code)
                else:
                    self._create(code, entry, company)
                    created.append(code)
            else:
                (updated if code in existing else created).append(code)

        self._report(created, updated, skipped, applied=options['apply'])

    # -------------------------------------------------------------- internals

    def _resolve_company(self, payload, override):
        company_id = override or payload.get('hrm_company_id')
        if company_id:
            company = Company.objects.filter(id=company_id).first()
            if company:
                return company
            raise CommandError(
                f"HRM company id {company_id} does not exist. "
                f"Known: {list(Company.objects.values_list('id', 'name'))}"
            )
        companies = list(Company.objects.all()[:2])
        if len(companies) == 1:
            return companies[0]
        raise CommandError(
            "Payload carries no hrm_company_id and HRM has multiple companies. "
            "Pass --company-id."
        )

    @staticmethod
    def _split_name(full_name):
        parts = (full_name or '').strip().split()
        if not parts:
            return '', '', ''
        if len(parts) == 1:
            return parts[0], '', ''
        return parts[0], ' '.join(parts[1:-1]), parts[-1]

    @transaction.atomic
    def _create(self, code, entry, company):
        first, middle, last = self._split_name(entry.get('full_name'))
        EmployeeBasicInformation.objects.create(
            employee_id=code,
            employee_first_name=first or code,
            employee_middle_name=middle or None,
            employee_last_name=last or None,
            employee_company=company,
            employee_status=BACKFILL_STATUS,
            employee_hiring_date=entry.get('joining_date') or None,
        )

    @transaction.atomic
    def _update(self, code, entry):
        first, middle, last = self._split_name(entry.get('full_name'))
        if not first:
            return
        EmployeeBasicInformation.objects.filter(employee_id=code).update(
            employee_first_name=first,
            employee_middle_name=middle or None,
            employee_last_name=last or None,
        )

    def _report(self, created, updated, skipped, *, applied):
        verb = '' if applied else 'would be '
        self.stdout.write(self.style.SUCCESS(
            f"  {verb}created : {len(created)}"
        ))
        if created:
            self.stdout.write('    ' + ', '.join(created[:30]) +
                              (f" ... (+{len(created) - 30})" if len(created) > 30 else ''))
        if updated:
            self.stdout.write(f"  {verb}updated : {len(updated)}")
        if skipped:
            self.stdout.write(f"  already present, untouched : {len(skipped)}")

        if applied:
            self.stdout.write(self.style.WARNING(
                "\nNow pull them into the ERP snapshot:\n"
                "  (ERP Backend) python manage.py migrate_kgecom --module employee_backfill"
            ))
        else:
            self.stdout.write(self.style.WARNING(
                "\nPreview only. Re-run with --apply to create these records."
            ))
