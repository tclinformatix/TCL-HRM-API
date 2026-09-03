"""
Resolving *which* ERP bank account a payroll document is drawn on.

A bank advice letter names a bank, a branch, a city and the company's own account
number. Every one of those already exists in ERP, on the ``BankAccount`` the company
pays salary from — so typing them again is an invitation to send the bank a letter
that disagrees with the ledger the payment posts to.

This resolves the account the same way ``build_instruction`` does, and for the same
reason: what the caller named, then the company's configured default, then ERP's own.
The one rule worth stating outright is what happens when ERP cannot be reached —
**nothing raises**. Bank correspondence is not a thing that should stop because an
accounting service is restarting; the letter falls back to whatever was typed, and
the caller is handed a note saying so.
"""

import logging

from django.core.exceptions import ValidationError

from ...models import PayrollDisbursementSettings
from .utils_disbursement_instruction import _clean_id
from .utils_erp_accounting_client import ERPAccountingClient

logger = logging.getLogger(__name__)


def resolve_bank_account(company, erp_bank_account_id=''):
    """
    Find the ERP bank account this document is drawn on.

    Returns ``(row, resolved_id, note)``:

    * ``row`` — the ERP account dict, or ``None`` when nothing could be resolved.
    * ``resolved_id`` — the id to store on the document. Kept even when ``row`` is
      ``None``, because an id the caller chose deliberately is still what they chose;
      losing it would quietly unlink the letter from the ledger.
    * ``note`` — a human-readable reason the row is missing, or ``''``.

    Raises only for an account the caller **named explicitly** that this company may
    not pay from. A stale *default* never raises: a setting nobody has looked at in a
    year must not be what stops today's payroll letter.
    """
    chosen = _clean_id(erp_bank_account_id)
    explicit = bool(chosen)

    if not chosen:
        settings = PayrollDisbursementSettings.for_company(company)
        chosen = _clean_id(settings.default_erp_bank_account_id)

    company_id = getattr(company, 'pk', company)
    try:
        payload = ERPAccountingClient().bank_accounts(company_id) or {}
    except Exception as e:
        # Includes the tripped circuit breaker. Deliberately broad: every failure
        # mode here has the same answer, which is to let the letter be typed.
        logger.warning('Bank account lookup for company %s failed: %s', company_id, e)
        return None, chosen, ('ERP accounting is unavailable, so the bank block was '
                              'not filled in from the account.')

    rows = payload.get('bank_accounts') or []
    if not chosen:
        chosen = _clean_id(payload.get('default_bank_account_id'))

    if not chosen:
        return None, '', ('No bank account is configured for payroll disbursement, so '
                          'the bank block was not filled in.')

    row = next((item for item in rows if str(item.get('id')) == str(chosen)), None)
    if row is None:
        if explicit:
            raise ValidationError(
                f"Bank account '{chosen}' is not one this company may pay salary "
                f"from. It may have been closed, or it has no ledger account tagged.")
        return None, chosen, ('The bank account configured for payroll disbursement is '
                              'no longer available in ERP.')
    return row, str(row.get('id')), ''


#: Advice field ← ERP row key. ``bank_short`` is **not** here, deliberately: it feeds
#: ``{bank_short}`` in the company's reference-number pattern, so deriving it from ERP
#: would silently change the shape of reference numbers a bank has been filing for
#: years. It stays derived from the bank name by ``generation.bank_short_code``.
BANK_BLOCK_FIELDS = {
    'bank_name': 'bank_name',
    'branch_name': 'branch_name',
    'branch_city': 'branch_city',
    'company_account_no': 'account_number',
}


def fill_bank_block(row, values):
    """Back-fill blank bank fields in ``values`` from an ERP account row.

    Only blanks. A typed value always wins, because the advice snapshots these strings
    on purpose — the account can be renamed or retired, and a reprint of a letter the
    bank already holds has to match it word for word.
    """
    if not row:
        return values
    for field, key in BANK_BLOCK_FIELDS.items():
        if not values.get(field):
            values[field] = str(row.get(key) or '')
    return values
