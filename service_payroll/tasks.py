from celery import shared_task
from datetime import date
from .models import PayrollSettings
import logging
from utils.services.email.automated_email_service import AutomatedEmailService
logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=3, autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True, rate_limit='10/m')
def send_payroll_email(self, to_emails, subject, template_name, context_data, purpose):
    try:
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails=to_emails,
            subject=subject,
            template_name=template_name,
            context_data=context_data,
            purpose=purpose
        )

    except Exception as exc:
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_jitter=True)
def send_payroll_email_chunk(self, email_chunk):
    """
    Send a batch of payroll emails through a single reused SMTP connection.
    email_chunk: list of email payload dicts (to_emails, subject, template_name, context_data, purpose).
    """
    try:
        AutomatedEmailService.send_bulk_emails(email_chunk, delay_between=0.3)
    except Exception as exc:
        raise self.retry(exc=exc)

# Exponential backoff (seconds) indexed by attempt, capped at the last value — the same
# shape sync_provider.tasks.deliver_sync_event uses for the outbox.
_ACCRUAL_BACKOFF = [30, 120, 300, 900, 3600]


def settle_after_accrual(payroll_run, response):
    """
    Close the records the accrual has just paid in full by deduction (net salary zero).

    Never raises: the accrual is in ERP by now, and a failure here must not make the task
    retry a posting that already succeeded. ``settle_zero_net_records --run`` repeats it.
    """
    from datetime import date as _date

    from .utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils

    try:
        voucher_date = response.get('voucher_date')
        settled_on = _date.fromisoformat(voucher_date) if voucher_date else None
        settled = PayrollDisbursementUtils.settle_zero_net_records(payroll_run, settled_on=settled_on)
        if settled:
            logger.info("Run %s: settled %s zero-net record(s) by deduction", payroll_run.pk, len(settled))
    except Exception:
        logger.exception("Run %s: settling zero-net records failed", payroll_run.pk)


@shared_task(bind=True, max_retries=5)
def post_payroll_accrual(self, payroll_run_id, submitted_by_employee_id=None,
                         attempt_offset=0):
    """
    Post the salary accrual voucher for an approved payroll run.

    **Why this is a task and not an inline call.** ``on_approved`` runs inside an HTTP
    request that ERP itself made (``notify_hrm`` is a blocking ERP -> HRM call made while
    ERP processes the approval). Posting from there would call back into ERP and need a
    second free ERP worker to answer; a single-worker ERP would deadlock outright, and a
    multi-worker one would nest a 45s HRM timeout inside ERP's 30s one, so ERP would give up
    and log a warning while HRM was still posting. Queueing breaks that cycle.

    The cost of being asynchronous is that nobody is watching when it fails, which is what
    the ERPVoucherReference row is for: every attempt leaves either a POSTED row or a FAILED
    row carrying ERP's own message, and the payroll run detail response surfaces it.

    Retries cover both transport failures and ERP refusals. A refusal looks permanent but
    frequently is not — "these twelve employees need a cost center" is fixed by an admin
    doing exactly that, and the next retry then succeeds without anyone re-approving the run.

    The automatic budget is five attempts over roughly eighty minutes, which covers a
    transport blip but not a configuration fix somebody makes the next morning. Once it is
    spent the FAILED row is final and nothing re-posts on its own, so the run's detail page
    offers a manual retry (``PayrollRunViewSet.retry_vouchers``) that re-queues this task.
    ``attempt_offset`` carries the attempts already made into that fresh budget, so the
    recorded count keeps climbing across manual retries instead of restarting at 1 and
    losing the history of how often this run has been refused.
    """
    from django.core.exceptions import ValidationError

    from .models import ERPVoucherReference, PayrollRun
    from .utils._utils_erp_accounting.utils_erp_accounting_client import (
        ERPAccountingClient, ERPAccountingError,
    )
    from .utils._utils_erp_accounting.utils_payroll_accounting import build_accrual_payload
    from .utils._utils_erp_accounting.utils_voucher_reference import (
        is_already_posted, record_failed, record_posted,
    )

    source_type = ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL

    payroll_run = (
        PayrollRun.objects
        .select_related('company', 'pay_period')
        .filter(pk=payroll_run_id)
        .first()
    )
    if not payroll_run:
        logger.warning("post_payroll_accrual: payroll run %s no longer exists", payroll_run_id)
        return

    if payroll_run.status not in ('APPROVED', 'PAID'):
        # Approval was undone between queueing and running. Accruing salary for a run that
        # is no longer approved would put a liability in the ledger nobody authorised.
        logger.info(
            "post_payroll_accrual: payroll run %s is %s, not posting",
            payroll_run_id, payroll_run.status,
        )
        return

    if is_already_posted(source_type, payroll_run.pk):
        return

    try:
        payload = build_accrual_payload(
            payroll_run, submitted_by_employee_id=submitted_by_employee_id,
        )
        response = ERPAccountingClient().post_accrual(payload)
    except (ERPAccountingError, ValidationError) as e:
        message = getattr(e, 'message', None) or getattr(e, 'messages', [None])[0] or str(e)
        attempts = self.request.retries + 1 + (attempt_offset or 0)
        record_failed(
            source_type=source_type, source_id=payroll_run.pk, error=message,
            company=payroll_run.company, attempts=attempts,
        )
        logger.error(
            "Payroll accrual for run %s failed (attempt %s): %s",
            payroll_run_id, attempts, message,
        )
        if getattr(e, 'is_instance_mismatch', False) or self.request.retries >= self.max_retries:
            # Stop retrying automatically, but leave the FAILED row: it is what tells anyone
            # this run never reached the ledger, and it is what the run page's manual retry
            # acts on once the cause named in `last_error` has been fixed.
            return
        raise self.retry(
            exc=e, countdown=_ACCRUAL_BACKOFF[min(self.request.retries, len(_ACCRUAL_BACKOFF) - 1)],
        )

    record_posted(
        source_type=source_type, source_id=payroll_run.pk, response=response,
        company=payroll_run.company,
    )
    settle_after_accrual(payroll_run, response)
    logger.info(
        "Payroll accrual posted for run %s: voucher %s for %s (%s) — %s",
        payroll_run_id, response.get('voucher_no'), response.get('amount'),
        response.get('status'), response.get('approval_detail') or 'no approval routing',
    )
    return response.get('voucher_no')


@shared_task
def auto_update_fiscal_years(company_id=None):
    """
    Automatically update fiscal year dates if current date is past fiscal_end.
    Can run for all companies or one company.
    """
    today = date.today()
    settings = PayrollSettings.objects.all()

    if company_id:
        settings = settings.filter(company__id=company_id)

    updated = 0
    for setting in settings:
        if today > setting.fiscal_end:
            setting.fiscal_start = setting.fiscal_start.replace(year=setting.fiscal_start.year + 1)
            setting.fiscal_end = setting.fiscal_end.replace(year=setting.fiscal_end.year + 1)
            setting.save()
            updated += 1
            logger.info(f"Fiscal year updated for company {setting.company.name} to {setting.fiscal_start} - {setting.fiscal_end}")

    return {'updated_companies': updated}


@shared_task(bind=True, max_retries=5)
def post_payroll_cost_center_reclass(self, change_id):
    """
    Post the cost-centre reclass for one ``PayrollRecordLocationChange``.

    Queued on commit by ``payroll_location_change.change_record_payroll_location`` when the
    run's accrual is already in ERP. Retried like the accrual: a refusal is often fixed by an
    admin (a location with no cost centre) and the next attempt then succeeds. The outcome is
    written onto the change row, so the admin page shows whether the ledger followed.
    """
    from django.core.exceptions import ValidationError

    from .models import ERPVoucherReference, PayrollRecordLocationChange
    from .utils._utils_erp_accounting.utils_erp_accounting_client import (
        ERPAccountingClient, ERPAccountingError,
    )
    from .utils._utils_erp_accounting.utils_voucher_reference import record_posted
    from .utils.utils_payroll.payroll_location_change import build_reclass_payload

    change = (PayrollRecordLocationChange.objects
              .select_related('payroll_record', 'payroll_run', 'payroll_run__pay_period',
                              'payroll_run__company', 'changed_by')
              .filter(pk=change_id).first())
    if change is None or change.erp_status in (PayrollRecordLocationChange.ERP_POSTED,
                                               PayrollRecordLocationChange.ERP_NO_CHANGE):
        return

    change.attempts += 1
    try:
        response = ERPAccountingClient().post_cost_center_reclass(build_reclass_payload(change))
    except (ERPAccountingError, ValidationError) as e:
        message = getattr(e, 'message', None) or getattr(e, 'messages', [None])[0] or str(e)
        change.erp_status = PayrollRecordLocationChange.ERP_FAILED
        change.last_error = message
        change.save(update_fields=['erp_status', 'last_error', 'attempts'])
        logger.error("Cost centre reclass for location change %s failed: %s", change_id, message)
        if getattr(e, 'is_instance_mismatch', False) or self.request.retries >= self.max_retries:
            return
        raise self.retry(
            exc=e, countdown=_ACCRUAL_BACKOFF[min(self.request.retries, len(_ACCRUAL_BACKOFF) - 1)],
        )

    outcome = response.get('outcome')
    if outcome == 'POSTED':
        record_posted(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS,
            source_id=change.erp_source_id, response=response,
            company=change.payroll_run.company,
        )
        change.erp_status = PayrollRecordLocationChange.ERP_POSTED
        change.erp_voucher_no = response.get('voucher_no') or ''
    elif outcome == 'NO_CHANGE':
        change.erp_status = PayrollRecordLocationChange.ERP_NO_CHANGE
    else:
        change.erp_status = PayrollRecordLocationChange.ERP_NOT_REQUIRED
    change.last_error = response.get('detail') or ''
    change.save(update_fields=['erp_status', 'erp_voucher_no', 'last_error', 'attempts'])
    return change.erp_voucher_no
