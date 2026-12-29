"""
Catch HRM up with approval decisions ERP made but HRM never heard about.

ERP tells HRM a signatory chain resolved with one webhook (``notify_hrm``). ERP retries it a
few times, but if HRM is unreachable for longer than that — a deploy, a restart, a crash —
the decision stands in ERP and the HRM record sits PENDING (or FINALIZED) with nothing left
that would ever move it.

For every record HRM still considers awaiting a decision, this asks ERP where the chain
actually stands and, with ``--apply``, delivers the missing decision through the same
registered handler the webhook would have called. The handlers are status-guarded and lock
the row, so replaying a decision HRM already applied does nothing.

``--report-closed`` also lists records HRM has closed (approved, paid, disbursed) whose ERP
chain never resolved. Those are reported, never changed: HRM went ahead without ERP, and
deciding which side is right needs a person.
"""

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError

from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError, _breaker_reset
from signatory_bridge.registry import get_task_handler

#: task_type -> (app_label, model, statuses HRM holds while ERP decides, closed statuses)
WORKFLOWS = {
    'payroll_run': (
        'service_payroll', 'PayrollRun', ('FINALIZED',), ('APPROVED', 'PAID'),
    ),
    'employee_loan': (
        'service_payroll', 'EmployeeLoan', ('PENDING',),
        ('APPROVED', 'DISBURSED', 'ACTIVE', 'COMPLETED'),
    ),
    'loan_settlement': (
        'service_payroll', 'LoanSettlement', ('PENDING',),
        ('APPROVED', 'PARTIALLY_RECEIVED', 'COMPLETED'),
    ),
    'salary_advance': (
        'service_payroll', 'SalaryAdvance', ('PENDING',),
        ('APPROVED', 'PARTIALLY_DISBURSED', 'DISBURSED', 'PAID', 'RECOVERED'),
    ),
    'payroll_payment_collection': (
        'service_payroll', 'PayrollPaymentCollection', ('PENDING',), ('APPROVED', 'PAID'),
    ),
    'attendance_regularization_request': (
        'attendance', 'AttendanceRegularizationRequest', ('pending',), ('approved',),
    ),
    'salary_appraisal': (
        'salary_appraisal', 'SalaryAppraisal', ('pending',), ('approved',),
    ),
    'employee_onboarding': (
        'employee', 'EmployeeOnboardingRequest', ('Pending',), ('Approved',),
    ),
}

#: Workflows whose status is not held in a field called ``status``.
STATUS_FIELDS = {'salary_appraisal': 'approval_status'}

_EVENTS = {'Approved': 'approved', 'Rejected': 'rejected'}


class Command(BaseCommand):
    help = "Apply ERP signatory decisions that never reached HRM (dry-run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--task-type', dest='task_type', choices=sorted(WORKFLOWS))
        parser.add_argument('--id', dest='object_id', type=int)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--report-closed', action='store_true',
                            help='Also report closed HRM records whose ERP chain is unresolved.')

    def handle(self, *args, **options):
        if options.get('object_id') and not options.get('task_type'):
            raise CommandError('--id needs --task-type.')

        client = ERPSignatoryClient()
        counts = {'in_sync': 0, 'planned': 0, 'applied': 0, 'mismatched_closed': 0,
                  'not_submitted': 0, 'errors': 0}

        for task_type, (app_label, model_name, awaiting, closed) in WORKFLOWS.items():
            if options.get('task_type') and task_type != options['task_type']:
                continue
            model = apps.get_model(app_label, model_name)
            handler = get_task_handler(task_type)
            status_field = STATUS_FIELDS.get(task_type, 'status')
            statuses = awaiting + (closed if options['report_closed'] else ())
            records = model.objects.filter(**{f'{status_field}__in': statuses}).order_by('pk')
            if options.get('object_id'):
                records = records.filter(pk=options['object_id'])

            for record in records:
                record_status = getattr(record, status_field)
                overall, actor = self._erp_outcome(client, task_type, record, counts)
                if overall is None:
                    continue

                if record_status in closed:
                    if overall != 'Approved':
                        counts['mismatched_closed'] += 1
                        self.stdout.write(self.style.WARNING(
                            f"{task_type}:{record.pk} HRM={record_status} but ERP chain is "
                            f"{overall} — needs a person, not changed"
                        ))
                    else:
                        counts['in_sync'] += 1
                    continue

                event = _EVENTS.get(overall)
                if event is None:
                    counts['in_sync'] += 1
                    continue

                line = f"{task_type}:{record.pk} HRM={record_status} ERP={overall} -> {event}"
                if not options['apply']:
                    counts['planned'] += 1
                    self.stdout.write(f"[dry-run] {line}")
                    continue
                if handler is None:
                    counts['errors'] += 1
                    self.stderr.write(f"{line}: no handler registered")
                    continue

                payload = {
                    'task_type': task_type, 'hrm_object_id': str(record.pk), 'event': event,
                    'overall_status': overall, 'actor': actor, 'reconciled': True,
                }
                try:
                    if event == 'approved':
                        handler.on_approved(record.pk, payload)
                    else:
                        handler.on_rejected(record.pk, payload)
                    counts['applied'] += 1
                    self.stdout.write(self.style.SUCCESS(line))
                except Exception as e:
                    counts['errors'] += 1
                    self.stderr.write(f"{line} FAILED: {e}")

        self.stdout.write(' '.join(f"{key}={value}" for key, value in counts.items()))

    def _erp_outcome(self, client, task_type, record, counts):
        # One failed read must not short-circuit every record after it for a minute.
        _breaker_reset()
        try:
            response = client.get_signatory_details(task_type, record.pk, all_false=True) or {}
        except ERPSignatoryError as e:
            if 'No HRM task snapshot' in str(e):
                counts['not_submitted'] += 1
            else:
                counts['errors'] += 1
                self.stderr.write(f"{task_type}:{record.pk} ERP error: {e}")
            return None, None

        if 'overall_status' not in response:
            raise CommandError(
                "ERP does not report 'overall_status' on signatory-details. Deploy the ERP "
                "side of this change first."
            )
        return response.get('overall_status'), response.get('final_actor')
