"""
Tell ERP about HRM records that are already closed — paid, disbursed, completed, cancelled.

``signatory_bridge.status_sync`` pushes these as they happen. Records that closed before it
existed never were, which is why ERP reported every HRM task as ``pending`` and still offered
to approve or reject payroll runs that had already been paid. This backfills them.

Only closing statuses are sent: ERP owns ``pending``/``approved``/``rejected`` and writes them
itself. Dry-run unless ``--apply``. ``--inline`` delivers each event now instead of queueing
it on the outbox — what you want when no Celery worker is running.
"""

from django.core.management.base import BaseCommand, CommandError

from signatory_bridge import status_sync
from sync_provider.delivery import build_envelope, deliver_envelope


class Command(BaseCommand):
    help = "Push HRM's closing statuses (paid/disbursed/completed/cancelled) to ERP's task snapshots."

    def add_arguments(self, parser):
        parser.add_argument('--task-type', dest='task_type')
        parser.add_argument('--id', dest='object_id', type=int)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--inline', action='store_true',
                            help='Deliver immediately instead of via the outbox.')

    def handle(self, *args, **options):
        registrations = status_sync.registered_task_types()
        task_type = options.get('task_type')
        if task_type and task_type not in registrations:
            raise CommandError(
                f"'{task_type}' has no status sync. Known: {', '.join(sorted(registrations))}"
            )
        if options.get('object_id') and not task_type:
            raise CommandError('--id needs --task-type.')

        sent = failed = planned = 0
        for key, registration in sorted(registrations.items()):
            if task_type and key != task_type:
                continue
            closing = [
                hrm_status for hrm_status, erp_status in registration['mapping'].items()
                if erp_status in status_sync.CLOSING_ERP_STATUSES
            ]
            records = registration['model'].objects.filter(
                **{f"{registration['status_field']}__in": closing}
            ).order_by('pk')
            if options.get('object_id'):
                records = records.filter(pk=options['object_id'])

            for record in records:
                data = status_sync.status_event_data(key, record)
                line = f"{key}:{record.pk} {status_sync.status_of(key, record)} -> ERP '{data['status']}'"
                if not options['apply']:
                    self.stdout.write(f"[dry-run] {line}")
                    planned += 1
                    continue
                if options['inline']:
                    envelope = build_envelope('hrm_task', f"{key}:{record.pk}", 'updated', data)
                    ok, _code, error = deliver_envelope(envelope)
                    if ok:
                        sent += 1
                        self.stdout.write(line)
                    else:
                        failed += 1
                        self.stderr.write(f"{line} FAILED: {error}")
                else:
                    status_sync.push_status(key, record)
                    sent += 1
                    self.stdout.write(f"{line} (queued)")

        if options['apply']:
            self.stdout.write(self.style.SUCCESS(f"sent={sent} failed={failed}"))
        else:
            self.stdout.write(f"[dry-run] {planned} status(es) would be pushed. Re-run with --apply.")
