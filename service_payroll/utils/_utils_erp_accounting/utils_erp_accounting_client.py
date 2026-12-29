"""
Client HRM calls to put payroll money into ERP's general ledger.

Talks to the seven ``sync_consumer/hrm-payroll/`` endpoints. Signing is imported from
``signatory_bridge.client`` rather than copied: the HMAC scheme must stay byte-identical to
``sync_provider/delivery.py`` (that is what ERP's ServiceAuthentication verifies), and two
copies of a signing function drift the moment one is edited.

**No circuit breaker on the writes.** ``ERPSignatoryClient`` trips its breaker only on
``read_only=True`` calls, for exactly the reason that applies here with more force: skipping
a financial post because an unrelated read failed a minute ago would silently drop a
voucher, and the money would already have left the business. Every write attempts the call
and fails loudly. The two reads — bank accounts and config status — feed a picker and a
warning banner, so they may use the breaker.

Errors carry ERP's own flattened message. That message was written to be acted on ("Set
PayrollAccountingConfig.salary_payable", the list of employees needing a cost center), so it
is surfaced to the HRM user verbatim rather than replaced with a generic failure string.
"""

import json
import logging

import requests
from django.core.cache import cache

from sync_provider import instance_pairing
from signatory_bridge.client import (
    _breaker_is_open,
    _breaker_reset,
    _breaker_trip,
    _erp_api_base,
    _sign,
)

logger = logging.getLogger(__name__)

# Writes get the long timeout: abandoning one risks HRM and ERP disagreeing about whether
# money moved, which is far worse than a slow request. Same value as ERPSignatoryClient's.
WRITE_TIMEOUT = 45

# Reads run inline in a request/response cycle, where what matters is how long a user waits.
READ_TIMEOUT = 8

_BASE = 'sync_consumer/hrm-payroll/'

# Bank/cash accounts and cost centers feed pickers that reopen constantly and change
# rarely. A minute of staleness is invisible to a user; a call to ERP per open is not.
# Cheque books are not cached: their free-leaf counts move with every cheque.
PICKER_CACHE_TTL = 60


class ERPAccountingError(Exception):
    """
    A voucher could not be posted.

    ``message`` is ERP's own text where ERP answered, and a transport description where it
    did not. ``status_code`` is None for transport failures — the distinction matters to the
    caller: a 400 is a decision ERP made about this payload, while no status at all means
    nobody knows whether the posting happened.
    """

    def __init__(self, message, status_code=None, response=None, code=None):
        self.message = message
        self.status_code = status_code
        self.response = response
        # ERP's machine-readable reason, where it gave one (``INSTANCE_MISMATCH``).
        self.code = code or (response.get('code') if isinstance(response, dict) else None)
        super().__init__(message)

    @property
    def is_instance_mismatch(self):
        """The two services are not each other's counterpart. Retrying cannot fix that."""
        return self.code == instance_pairing.CODE

    @property
    def is_transport_failure(self):
        return self.status_code is None


class ERPAccountingClient:

    def _call(self, method, endpoint, data=None, params=None, timeout=None, read_only=False):
        if read_only and _breaker_is_open():
            raise ERPAccountingError(
                "ERP accounting is unavailable (recent failure); not retrying yet."
            )

        url = _erp_api_base() + _BASE + endpoint.lstrip('/')
        body = json.dumps(data) if data else ''
        if method == 'get':
            headers = _sign(body, 'GET', params)
        else:
            headers = _sign(body)
        # Not part of the signature: it identifies the database, not the caller. ERP pairs
        # with the first HRM database it hears from and refuses any other.
        headers[instance_pairing.HEADER] = instance_pairing.own_instance_id()
        timeout = timeout or (READ_TIMEOUT if read_only else WRITE_TIMEOUT)

        try:
            if method == 'get':
                response = requests.get(url, headers=headers, params=params, timeout=timeout)
            else:
                response = requests.post(url, data=body, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException as e:
            logger.warning("ERP accounting transport error: %s %s -> %s", method, url, e)
            if read_only:
                _breaker_trip()
            raise ERPAccountingError(f"Could not reach ERP accounting: {e}")

        if read_only:
            # A 5xx means ERP is up but broken, which costs the caller the same wall clock
            # as being down. A 4xx is an answer about this request, not an outage.
            if response.status_code >= 500:
                _breaker_trip()
            else:
                _breaker_reset()

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        # And the other way round: answers from an ERP database this HRM is not paired
        # with are refused before anything is recorded from them.
        try:
            instance_pairing.check_peer(getattr(response, 'headers', {}).get(instance_pairing.HEADER))
        except instance_pairing.InstanceMismatch as e:
            logger.error("ERP accounting instance mismatch on %s %s: %s", method, url, e)
            raise ERPAccountingError(str(e), status_code=409, response=payload,
                                     code=instance_pairing.CODE)

        if not response.ok:
            error = payload.get('error') if isinstance(payload, dict) else None
            raise ERPAccountingError(
                error or f"ERP responded {response.status_code}: {response.text[:500]}",
                status_code=response.status_code, response=payload,
            )
        if isinstance(payload, dict) and payload.get('success') is False:
            raise ERPAccountingError(
                payload.get('error', 'ERP accounting request failed'),
                status_code=response.status_code, response=payload,
            )
        return payload

    # ------------------------------------------------------------------ writes

    def post_accrual(self, payload):
        """
        Recognise a month's salary expense and the liability to each employee.

        Idempotent on ``payroll_run_id``: a retry after a timeout returns the voucher
        already posted rather than posting a second one.
        """
        return self._call('post', 'post-accrual/', data=payload)

    def post_cost_center_reclass(self, payload):
        """
        Move one payroll record's posted lines to the cost centre of its corrected salary
        location. Idempotent on ``(payroll_run_id, payroll_record_id, change_id)``; answers
        ``outcome`` POSTED, NO_CHANGE or NOTHING_TO_RECLASS.
        """
        return self._call('post', 'post-cost-center-reclass/', data=payload)

    def post_disbursement(self, payload):
        """
        Settle the accrued liability and take the money out of the bank.

        Idempotent on ``(payroll_run_id, batch_seq)`` — see ``build_batch_seq`` for why that
        second component is derived from the batch's contents rather than counted.
        """
        return self._call('post', 'post-disbursement/', data=payload)

    def post_loan_disbursement(self, payload):
        """Pay out an approved employee loan. Idempotent on ``loan_disbursement_id``."""
        return self._call('post', 'post-loan-disbursement/', data=payload)

    def post_loan_settlement(self, payload):
        """Money an employee paid in against a loan. Idempotent on
        ``loan_settlement_receipt_id``."""
        return self._call('post', 'post-loan-settlement/', data=payload)

    def post_advance_disbursement(self, payload):
        """Pay out an approved salary advance. Idempotent on ``advance_disbursement_id``."""
        return self._call('post', 'post-advance-disbursement/', data=payload)

    def post_loan_disbursement_batch(self, payload):
        """
        Pay out several approved loans on **one** voucher.

        The single-disbursement call above is unchanged and remains right for one payment
        made deliberately; this is for paying out a batch, where a voucher each would mean
        hundreds of vouchers for one act of paying people. Employees are grouped by what
        actually pays them, so a batch mixing bank and cash credits each account correctly.

        ``payload``: the batch-wide method, account, cheque book and date, plus ``items[]``
        of per-disbursement payloads. The response's ``items`` carries each member's outcome
        and whatever instrument was created for it.
        """
        return self._call('post', 'post-loan-disbursement-batch/', data=payload)

    def post_advance_disbursement_batch(self, payload):
        """The advance counterpart, keyed on ``advance_disbursement_id``."""
        return self._call('post', 'post-advance-disbursement-batch/', data=payload)

    def post_loan_opening_balance(self, payload):
        """
        Bring a legacy loan's outstanding principal onto the ledger. Idempotent on ``loan_id``.

        For loans paid out before this integration existed. They carry no disbursement
        voucher, so their receivable was never raised — while payroll credits that same
        receivable every month as it recovers them. See ``utils_opening_balance``.
        """
        return self._call('post', 'post-loan-opening-balance/', data=payload)

    def post_advance_opening_balance(self, payload):
        """Same for a legacy advance. Idempotent on ``advance_id``."""
        return self._call('post', 'post-advance-opening-balance/', data=payload)

    def post_loan_opening_balance_batch(self, payload):
        """
        Bring a batch of legacy loans onto the ledger in **one** voucher.

        What the backfill actually calls. The single-loan endpoint posted a voucher per loan,
        which for a company of any size meant hundreds of them arriving in the same approval
        queue for what is one accounting event.

        ``payload``: ``{company_reference_id, as_of_date, reference?, batch_id?,
        items: [{loan_id, employee_id, amount, reference?}, ...]}``.

        Idempotent on a digest of the batch's members, and every member is additionally
        checked against the vouchers already standing — so neither a retry of this batch nor
        an overlapping one can bring the same loan forward twice. The response carries the
        per-member outcome in ``items``.
        """
        return self._call('post', 'post-loan-opening-balance-batch/', data=payload)

    def post_advance_opening_balance_batch(self, payload):
        """The advance counterpart, keyed on ``advance_id``."""
        return self._call('post', 'post-advance-opening-balance-batch/', data=payload)

    def reverse_voucher(self, company_reference_id, source_type=None, hrm_object_id=None,
                        batch_seq=None, reversal_date=None, reason=None, release_key=False,
                        journal_entry_id=None):
        """
        Undo a posted voucher by posting its mirror.

        Returns ``outcome`` as one of REVERSED / CANCELLED / DELETED / ALREADY_REVERSED. The
        last is not an error: HRM retries, and a second reversal request should confirm
        rather than fail.

        Address the voucher either by ``(source_type, hrm_object_id)`` — how a per-object
        voucher is named — or by ``journal_entry_id``, which is the only way to name a
        consolidated one: its key is a digest of its members, so no single member id
        identifies it, and it comes off the ledger as a whole in any case.
        """
        return self._call('post', 'reverse-voucher/', data={
            'company_reference_id': str(company_reference_id),
            'source_type': source_type,
            'hrm_object_id': str(hrm_object_id) if hrm_object_id else None,
            'journal_entry_id': str(journal_entry_id) if journal_entry_id else None,
            'batch_seq': batch_seq,
            'reversal_date': reversal_date,
            'reason': reason,
            'release_key': release_key,
        })

    # ------------------------------------------------------------------- reads

    def bank_accounts(self, company_reference_id):
        """Bank accounts salary may be paid from, for HRM's picker."""
        return self._cached_read('bank-accounts/', {'company_reference_id': str(company_reference_id)})

    def _cached_read(self, endpoint, params):
        key = f"erp_accounting:{endpoint}:{json.dumps(params, sort_keys=True)}"
        cached = cache.get(key)
        if cached is not None:
            return cached
        payload = self._call('get', endpoint, params=params, read_only=True)
        cache.set(key, payload, PICKER_CACHE_TTL)
        return payload

    def cash_accounts(self, company_reference_id):
        """
        Cash-on-hand accounts salary may be paid out of.

        The cash counterpart to ``bank_accounts``. A company with several floats has to say
        which one a payment came from, or neither can be counted against what it holds.
        """
        return self._cached_read('cash-accounts/', {'company_reference_id': str(company_reference_id)})

    def cheque_books(self, company_reference_id, bank_account_id=None):
        """
        Cheque books with leaves left, for the cheque flow's book picker.

        Books with nothing free are not returned at all: offering a book that cannot yield a
        cheque number is a worse answer than a shorter list.
        """
        params = {'company_reference_id': str(company_reference_id)}
        if bank_account_id:
            params['bank_account_id'] = str(bank_account_id)
        return self._call('get', 'cheque-books/', params=params, read_only=True)

    def cheque_leaves(self, company_reference_id, cheque_book_id):
        """The free pages of one cheque book, in page order — for choosing which page a
        cheque is written on rather than always the next free one."""
        return self._call('get', 'cheque-leaves/', params={
            'company_reference_id': str(company_reference_id),
            'cheque_book_id': str(cheque_book_id),
        }, read_only=True)

    def cost_centers(self, company_reference_id, location_reference_id=None):
        """
        Cost centers and the projects behind them.

        Needed twice over: to override where a payment is booked, and because ERP's Cheque
        requires a project, which is derived from the cost center.
        """
        params = {'company_reference_id': str(company_reference_id)}
        if location_reference_id:
            params['location_reference_id'] = str(location_reference_id)
        return self._cached_read('cost-centers/', params)

    def voucher_status(self, company_reference_id, journal_entry_ids):
        """
        Where these vouchers currently stand in ERP.

        The status HRM stored at posting time is the *least* durable fact about a payroll
        voucher: it is raised SUBMITTED and posted by a finance user later, in ERP, with
        nothing sent back. Without this the run page reports "awaiting posting" forever.
        """
        ids = [str(value) for value in journal_entry_ids if value]
        if not ids:
            return {'vouchers': []}
        return self._call(
            'get', 'voucher-status/',
            params={'company_reference_id': str(company_reference_id),
                    'journal_entry_ids': ','.join(ids)},
            read_only=True,
        )

    def run_vouchers(self, company_reference_id, payroll_run_id):
        """
        Every voucher ERP holds for one payroll run - live or undone, known to HRM or not.

        Not ``read_only``: the reconciliation that calls it must not be skipped because an
        unrelated picker tripped the breaker a minute ago.
        """
        return self._call(
            'get', 'run-vouchers/',
            params={'company_reference_id': str(company_reference_id),
                    'hrm_object_id': str(payroll_run_id)},
        )

    def cost_center_coverage(self, company_reference_id, employees):
        """
        Which of these employees ERP could not charge to a cost centre.

        ``employees`` is ``[{'employee_id', 'payroll_location_id'}]`` - the run's own
        population at the locations frozen on its records, leavers included.
        """
        return self._call('post', 'cost-center-coverage/', data={
            'company_reference_id': str(company_reference_id),
            'employees': list(employees),
        }, timeout=READ_TIMEOUT * 3)

    def config_status(self, company_reference_id):
        """
        Whether this company can post payroll at all, and what is missing if not.

        Called before the disburse button is offered, so the answer arrives during setup
        rather than at the moment of paying several hundred people.
        """
        return self._call(
            'get', 'config-status/',
            params={'company_reference_id': str(company_reference_id)}, read_only=True,
        )
