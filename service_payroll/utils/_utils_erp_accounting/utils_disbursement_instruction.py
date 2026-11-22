"""
How a payroll batch is being paid — normalised, validated, and answerable per employee.

Disbursement used to have no instruction because it had no choices. ``mark_as_paid`` took a
date and a list of employees, and ``resolve_payment_method`` derived the rest: an employee
with bank details was paid by bank, everyone else in cash, and CHEQUE collapsed into BANK on
the way past. Nothing recorded *which* bank account, because there was only ever one — the
company default on ERP's payroll accounting config.

That is no longer what happens. A batch names a method, names the account behind it, and may
override both for individual employees; a cheque batch carries a cheque book and a date. This
module turns the request body into a single object that answers, for any employee in the
batch, "how is this person being paid and out of what" — so ``build_disbursement_payload``
can ask that question once per employee instead of re-deriving the precedence rules.

**The precedence, in one place, because it is the part that is easy to get subtly wrong:**

    per-employee override → batch method → company settings default → the employee's own
    recorded PaymentMethod → BANK

Reading downwards, each step is more specific about *this* payment than the one below it. The
employee's recorded PaymentMethod sits second-to-last on purpose: it is a standing preference,
not an instruction about today's batch, and a disburser who has explicitly chosen "everyone by
cheque this month" means it.

The last two steps are only reachable because ``PER_EMPLOYEE`` exists — a settings default
meaning "no batch-wide method, ask each employee", and the shipped default for exactly that
reason. Without it the company setting would always hold a real method, the employee's own
preference could never be consulted, and deploying this module would quietly re-route every
cash-paid employee's salary through a bank account.

**Refusals are loud.** A CHEQUE employee with no cheque book, an override naming somebody who
is not in the batch, an unknown method — each is refused here, with the offending value named,
rather than being coerced into something that posts. ERP would refuse most of them too, but a
round trip later and after the modal has closed.
"""

from django.core.exceptions import ValidationError

METHOD_BANK = 'BANK'
METHOD_CASH = 'CASH'
METHOD_CHEQUE = 'CHEQUE'

#: What ERP's ``payment_mechanism.normalise_method`` will accept. Kept as a literal tuple
#: rather than read from the model choices so that adding a method to one service without
#: teaching the other about it fails here, in HRM, with a message — instead of over the wire.
METHODS = (METHOD_BANK, METHOD_CASH, METHOD_CHEQUE)

#: "No batch-wide method — ask each employee." Accepted from the settings default and from
#: the modal; never sent to ERP, which only ever sees a resolved method per employee.
METHOD_PER_EMPLOYEE = 'PER_EMPLOYEE'

#: One cheque covering the whole batch, or one per employee.
CHEQUE_CONSOLIDATED = 'CONSOLIDATED'
CHEQUE_PER_EMPLOYEE = 'PER_EMPLOYEE'
CHEQUE_MODES = (CHEQUE_CONSOLIDATED, CHEQUE_PER_EMPLOYEE)


def normalise_method(value, *, context=''):
    """
    ``value`` as one of :data:`METHODS`, or a refusal naming what was wrong.

    ``MOBILE``, ``EWALLET`` and ``OTHER`` are real ``PaymentMethod`` choices in HRM with no
    counterpart in ERP's ledger — there is no mobile-money control account, and the money
    reaches the wallet out of a bank account like anything else. They settle as BANK, which
    is what already happened before this module existed, only now it is written down.
    """
    method = str(value or '').strip().upper()
    if not method or method == METHOD_PER_EMPLOYEE:
        # Both mean "nothing has been decided at this level"; the caller falls through.
        return ''
    if method in METHODS:
        return method
    if method in ('MOBILE', 'EWALLET', 'E_WALLET', 'OTHER'):
        return METHOD_BANK
    raise ValidationError(
        f"{context or 'Payment method'} {value!r} is not something payroll can pay out. "
        f"Choose one of: {', '.join(METHODS)}."
    )


class DisbursementInstruction:
    """
    One batch's payment instruction. Build it with :func:`build_instruction`.

    Immutable by convention — it is read once per employee while a payload is assembled, and
    nothing downstream should be able to change how a batch is paid halfway through building
    the voucher for it.
    """

    __slots__ = ('method', 'erp_bank_account_id', 'erp_cash_account_id', 'cheque',
                 'exception_cheque', 'overrides', 'bank_advice_ref', 'allow_override',
                 'recorded_methods')

    def __init__(self, *, method, erp_bank_account_id, erp_cash_account_id, cheque,
                 overrides, bank_advice_ref, allow_override, recorded_methods=None,
                 exception_cheque=None):
        self.method = method
        self.erp_bank_account_id = erp_bank_account_id
        self.erp_cash_account_id = erp_cash_account_id
        self.cheque = cheque
        #: The cheque book the *exceptions* are written from — the employees an override
        #: moves onto CHEQUE while the rest of the batch goes another way. Always one
        #: cheque per employee, because an exception is a named person.
        self.exception_cheque = exception_cheque or {}
        self.overrides = overrides
        self.bank_advice_ref = bank_advice_ref
        self.allow_override = allow_override
        #: ``{employee_id: method}`` from each employee's own PaymentMethod, read in one
        #: query when the batch has no method of its own. Empty when it has.
        self.recorded_methods = recorded_methods or {}

    def is_exception(self, employee):
        """Whether an override changes *how* this employee is paid, not just from where."""
        override = self.overrides.get(str(employee.employee_id)) or {}
        return bool(override.get('method'))

    def cheque_for(self, employee):
        """The cheque block that applies to this employee, if they are paid by cheque."""
        if self.is_exception(employee):
            return self.exception_cheque or self.cheque
        return self.cheque

    def for_employee(self, employee):
        """
        ``(method, erp_bank_account_id, erp_cash_account_id)`` for one employee.

        Account ids are returned as ``None`` rather than ``''`` when unset: ERP reads them as
        "fall through to the company default", and an empty string is a value, not an absence.

        A cheque exception with no account of its own is drawn on the account its cheque
        book belongs to, not on the batch's transfer account — the two are unrelated.
        """
        employee_id = str(employee.employee_id)
        override = self.overrides.get(employee_id) or {}
        method = (override.get('method')
                  or self.method
                  or self.recorded_methods.get(employee_id)
                  or METHOD_BANK)
        bank_id = override.get('erp_bank_account_id')
        if not bank_id and method == METHOD_CHEQUE and override.get('method'):
            bank_id = self.exception_cheque.get('erp_bank_account_id')
        return (
            method,
            bank_id or self.erp_bank_account_id or None,
            override.get('erp_cash_account_id') or self.erp_cash_account_id or None,
        )

    def as_payload(self):
        """The batch-level half of the ERP disbursement payload."""
        payload = {
            'erp_bank_account_id': self.erp_bank_account_id or None,
            'erp_cash_account_id': self.erp_cash_account_id or None,
        }
        if self.cheque:
            payload['cheque'] = dict(self.cheque)
        if self.exception_cheque:
            payload['exception_cheque'] = dict(self.exception_cheque)
        if self.bank_advice_ref:
            payload['bank_advice_ref'] = self.bank_advice_ref
        return payload

    def __repr__(self):
        return (f"<DisbursementInstruction {self.method or 'per-employee'} "
                f"overrides={len(self.overrides)}>")


def _recorded_methods(employees):
    """
    ``{employee_id: method}`` from each employee's own ``PaymentMethod``.

    This is the old ``resolve_payment_method``, with two changes. It no longer collapses
    CHEQUE into BANK — that was justified on the reasoning that a cheque is drawn on a bank
    account and credits the same GL account, true of the *ledger* and beside the point
    everywhere else: no cheque was written, no leaf consumed, nothing to print or reconcile.
    A batch that resolves anyone to CHEQUE now has to carry a cheque book, which
    :func:`_require_cheque_config` checks before the payload is built.

    And it reads the whole batch in one query instead of one per employee. The old one was
    called from inside the payload loop; four hundred people meant four hundred round trips
    while a user waited on a blocking post.
    """
    from service_payroll.models import PaymentMethod

    if not employees:
        return {}

    resolved = {}
    rows = (
        PaymentMethod.objects
        .filter(employee__in=employees, is_active=True)
        # Primary first, so the first row seen for an employee is the one that wins — the
        # same precedence the per-employee query had via `.order_by('-is_primary').first()`.
        .order_by('employee__employee_id', '-is_primary')
        .values_list('employee__employee_id', 'method_type')
    )
    for employee_id, method_type in rows:
        employee_id = str(employee_id)
        if employee_id in resolved:
            continue
        resolved[employee_id] = normalise_method(
            method_type, context=f"Recorded payment method for {employee_id}")
    return resolved


def build_instruction(payroll_run, raw, *, employees=None):
    """
    Validate a request body into a :class:`DisbursementInstruction`.

    ``raw`` is the disbursement block of the request::

        {
          # Batch default; optional. PER_EMPLOYEE (or omitted) means each employee is paid
          # by their own recorded method.
          'method':               'BANK' | 'CASH' | 'CHEQUE' | 'PER_EMPLOYEE',
          'erp_bank_account_id':  uuid,
          'erp_cash_account_id':  uuid,
          'cheque': {'mode', 'cheque_book_id', 'cheque_date', 'payee_name',
                     'is_post_dated', 'erp_cost_center_id'},
          'overrides': [{'employee_id', 'method', 'erp_bank_account_id',
                         'erp_cash_account_id'}],
          'bank_advice_ref':      str,
        }

    ``employees`` — the ``EmployeeBasicInformation`` rows actually being paid — is what makes
    the cheque and override checks meaningful. Pass it. Without it the method precedence is
    still resolved correctly, but an override naming somebody outside the batch cannot be
    caught, and neither can an employee who resolves to CHEQUE in a batch with no cheque book.
    """
    from service_payroll.models import PayrollDisbursementSettings

    raw = raw or {}
    settings = PayrollDisbursementSettings.for_company(payroll_run.company_id)

    method = normalise_method(raw.get('method'), context='Batch payment method')
    overrides = _build_overrides(raw.get('overrides'), employees)

    # `allow_method_override = False` is a company saying every payment goes through the
    # configured defaults. Honour it by refusing rather than by quietly discarding what the
    # user chose — a disburser who picked cash and watched it post to the bank would have no
    # way of telling that the setting is what did it.
    configured_default = normalise_method(
        settings.default_payment_method, context='Configured default payment method')

    if not settings.allow_method_override:
        if method and method != configured_default:
            raise ValidationError(
                f"This company requires payroll to be disbursed by "
                f"{settings.get_default_payment_method_display()}. Changing the method for "
                f"a batch is turned off in Payroll Disbursement Settings."
            )
        if overrides:
            raise ValidationError(
                "Per-employee payment overrides are turned off in Payroll Disbursement "
                "Settings for this company."
            )

    # Empty is meaningful: neither the batch nor the company named a method, so each
    # employee is paid by whatever their own PaymentMethod says. `recorded_methods` is what
    # answers that, and is only read in that case — hence only fetched in that case.
    method = method or configured_default

    instruction = DisbursementInstruction(
        method=method,
        erp_bank_account_id=(_clean_id(raw.get('erp_bank_account_id'))
                             or settings.default_erp_bank_account_id or ''),
        erp_cash_account_id=(_clean_id(raw.get('erp_cash_account_id'))
                             or settings.default_cash_account_id or ''),
        cheque=_build_cheque(raw.get('cheque')),
        exception_cheque=_build_exception_cheque(raw.get('exception_cheque')),
        overrides=overrides,
        bank_advice_ref=str(raw.get('bank_advice_ref') or '').strip(),
        allow_override=settings.allow_method_override,
        recorded_methods=({} if method else _recorded_methods(employees)),
    )

    _require_cheque_config(instruction, employees)
    return instruction


def _clean_id(value):
    """An ERP uuid as a string, or ``''``. Guards against a picker submitting ``null``."""
    text = str(value or '').strip()
    return '' if text.lower() in ('', 'none', 'null', 'undefined') else text


def _build_overrides(raw_overrides, employees):
    """
    ``{employee_id: {...}}`` from the request's override list.

    Keyed by employee id rather than left as a list because it is looked up once per employee
    while the payload is built, and a batch of four hundred should not scan a list four
    hundred times.
    """
    if not raw_overrides:
        return {}

    known = ({str(e.employee_id) for e in employees} if employees is not None else None)
    overrides = {}

    for entry in raw_overrides:
        employee_id = str((entry or {}).get('employee_id') or '').strip()
        if not employee_id:
            raise ValidationError(
                "A payment override was submitted without an employee_id, so there is no "
                "way to tell whose payment it changes."
            )
        if known is not None and employee_id not in known:
            raise ValidationError(
                f"Payment override names employee {employee_id}, who is not in this "
                f"payment batch."
            )
        if employee_id in overrides:
            raise ValidationError(
                f"Employee {employee_id} has two payment overrides in this batch. Only one "
                f"can apply, and guessing which is not something this should do."
            )
        overrides[employee_id] = {
            'method': normalise_method(
                entry.get('method'), context=f"Payment method for employee {employee_id}"),
            'erp_bank_account_id': _clean_id(entry.get('erp_bank_account_id')),
            'erp_cash_account_id': _clean_id(entry.get('erp_cash_account_id')),
        }
    return overrides


def _build_cheque(raw_cheque):
    """The cheque block, validated for shape. Whether it is *needed* is decided later."""
    if not raw_cheque:
        return {}

    mode = str(raw_cheque.get('mode') or CHEQUE_CONSOLIDATED).strip().upper()
    if mode not in CHEQUE_MODES:
        raise ValidationError(
            f"Unknown cheque mode {mode!r}. Choose {CHEQUE_CONSOLIDATED} for a single cheque "
            f"covering the batch, or {CHEQUE_PER_EMPLOYEE} for one cheque each."
        )

    cheque = {
        'mode': mode,
        'cheque_book_id': _clean_id(raw_cheque.get('cheque_book_id')),
        'cheque_date': str(raw_cheque.get('cheque_date') or '').strip(),
        'payee_name': str(raw_cheque.get('payee_name') or '').strip(),
        'is_post_dated': bool(raw_cheque.get('is_post_dated')),
        # No cost centre: one cheque can pay several locations, so ERP books each employee's
        # own cost centre and splits a consolidated cheque over them. A caller that still
        # sends ``erp_cost_center_id`` is accepted and the value dropped.
    }

    # Which cheque page(s) to write on — chosen in the disburse window. Absent means the
    # book's next free page, as it always did, so an older caller is unaffected.
    leaf_id = _clean_id(raw_cheque.get('cheque_leaf_id'))
    assignments = _clean_leaf_assignments(raw_cheque.get('leaf_assignments'))
    if leaf_id and mode != CHEQUE_CONSOLIDATED:
        raise ValidationError(
            "A single cheque page was chosen for a one-cheque-per-employee run. Choose a page "
            "for each employee instead.")
    if assignments and mode != CHEQUE_PER_EMPLOYEE:
        raise ValidationError(
            "Cheque pages were chosen per employee for a single consolidated cheque. Choose "
            "the one page that cheque is written on instead.")
    if leaf_id:
        cheque['cheque_leaf_id'] = leaf_id
    if assignments:
        cheque['leaf_assignments'] = assignments

    if mode == CHEQUE_PER_EMPLOYEE and cheque['payee_name']:
        raise ValidationError(
            "A per-employee cheque run is made out to each employee, so a single payee name "
            "cannot apply to it. Remove the payee, or switch to one consolidated cheque."
        )
    return cheque


def _clean_leaf_assignments(raw):
    """``{employee_id: leaf_id}`` as strings, refusing one page chosen twice."""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValidationError(
            "'leaf_assignments' must map employee ids to the cheque page each is written on.")
    cleaned = {}
    for employee_id, leaf_id in raw.items():
        employee_id = str(employee_id or '').strip()
        leaf_id = _clean_id(leaf_id)
        if employee_id and leaf_id:
            cleaned[employee_id] = leaf_id
    pages = list(cleaned.values())
    if len(pages) != len(set(pages)):
        raise ValidationError(
            "The same cheque page was chosen for more than one employee. Each cheque needs a "
            "page of its own.")
    return cleaned


def _build_exception_cheque(raw_cheque):
    """
    The cheque block for the batch's exceptions.

    Always one cheque per employee, made out to that employee: an exception is a named
    person paid differently from everyone else, so there is nobody to consolidate with.
    Carries the account its book belongs to, because a cheque exception draws on that
    account rather than on the batch's transfer account.
    """
    if not raw_cheque:
        return {}
    cheque = _build_cheque({**raw_cheque, 'mode': CHEQUE_PER_EMPLOYEE, 'payee_name': ''})
    cheque['erp_bank_account_id'] = _clean_id(raw_cheque.get('erp_bank_account_id'))
    return cheque


def _require_cheque_config(instruction, employees):
    """
    Refuse a batch that will pay somebody by cheque without the means to write one.

    Checked before the payload is built rather than left to ERP because of *when* the answer
    arrives: ERP refuses after the round trip, by which point the modal has closed and the
    disburser is looking at a toast. Here it is a validation error against the field they
    just left blank.

    Batch cheques and exception cheques come off different books, so each is checked on
    its own and the refusal says which book is missing.
    """
    if employees is None:
        # Nothing to check against. The caller chose not to pass the batch; ERP will still
        # refuse a cheque with no book, one round trip later.
        return

    batch_payees, exception_payees = [], []
    for employee in employees:
        if instruction.for_employee(employee)[0] != METHOD_CHEQUE:
            continue
        if instruction.is_exception(employee):
            exception_payees.append(employee)
        else:
            batch_payees.append(employee)

    if batch_payees and not (instruction.cheque or {}).get('cheque_book_id'):
        who = _name_a_few(batch_payees)
        raise ValidationError(
            f"{len(batch_payees)} employee(s) in this batch are being paid by cheque "
            f"({who}), but no cheque book was chosen. A cheque number comes off a book's "
            f"next free leaf, so one has to be named before any cheque can be written."
        )

    if exception_payees and not (
            instruction.cheque_for(exception_payees[0]) or {}).get('cheque_book_id'):
        who = _name_a_few(exception_payees)
        raise ValidationError(
            f"{len(exception_payees)} employee(s) are paid by cheque as exceptions ({who}), "
            f"but no cheque book was chosen for the exception cheques. Pick one on the "
            f"Exceptions step."
        )

    # Pages may only be chosen for people that book actually writes a cheque for.
    for label, block, payees in (
            ('batch', instruction.cheque or {}, batch_payees),
            ('exception', instruction.exception_cheque or {}, exception_payees)):
        assigned = set((block.get('leaf_assignments') or {}).keys())
        strangers = sorted(assigned - {str(e.employee_id) for e in payees})
        if strangers:
            raise ValidationError(
                f"Cheque pages were chosen on the {label} cheque book for "
                f"{', '.join(strangers[:5])}, who {'is' if len(strangers) == 1 else 'are'} "
                f"not paid from it in this batch.")

    batch_pages = set((instruction.cheque or {}).get('leaf_assignments', {}).values())
    if (instruction.cheque or {}).get('cheque_leaf_id'):
        batch_pages.add(instruction.cheque['cheque_leaf_id'])
    shared = batch_pages & set(
        (instruction.exception_cheque or {}).get('leaf_assignments', {}).values())
    if shared:
        raise ValidationError(
            "The same cheque page was chosen for a batch cheque and an exception cheque. Each "
            "cheque needs a page of its own.")


def _name_a_few(employees, limit=3):
    """``'TCL-0042, TCL-0043 and 8 others'`` — enough to recognise, short enough to read."""
    ids = [str(e.employee_id) for e in employees[:limit]]
    remainder = len(employees) - len(ids)
    listed = ', '.join(ids)
    return f"{listed} and {remainder} other(s)" if remainder > 0 else listed
