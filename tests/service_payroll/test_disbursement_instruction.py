"""
How a payroll batch resolves the way each employee is paid.

The precedence — override → batch → company default → the employee's own recorded method →
BANK — is four fallbacks deep and decides which bank account real money leaves from. It is
also the kind of logic that keeps working while being subtly wrong: every path returns a
valid-looking method, so a broken one pays people successfully out of the wrong place. These
cases pin each rung of the ladder separately.

The regression that motivated most of them: making the settings model's
``default_payment_method`` an ordinary method (BANK) rather than ``PER_EMPLOYEE`` would make
the company default *always* present, so the two rungs below it become unreachable — and
every cash-paid employee would silently start being paid by bank transfer the day the
settings screen shipped. See ``test_absent_settings_row_preserves_legacy_behaviour``.
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import PaymentMethod, PayrollDisbursementSettings
from service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction import (
    build_instruction,
    normalise_method,
)


class _Run:
    """Stands in for a PayrollRun. ``build_instruction`` reads only the company."""

    def __init__(self, company):
        self.company = company
        self.company_id = company.pk


class DisbursementInstructionTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(
            name='Instruction Test Co', short_name='ITC', company_type='LLC',
            email='instruction@test.com', status='ACTIVE',
        )
        self.run = _Run(self.company)
        self.bank_employee = self._employee('INS001')
        self.cash_employee = self._employee('INS002')
        self.silent_employee = self._employee('INS003')

        PaymentMethod.objects.create(
            employee=self.bank_employee, method_type=PaymentMethod.MethodType.BANK,
            is_primary=True)
        PaymentMethod.objects.create(
            employee=self.cash_employee, method_type=PaymentMethod.MethodType.CASH,
            is_primary=True)
        # self.silent_employee deliberately has none.

        self.employees = [self.bank_employee, self.cash_employee, self.silent_employee]

    def _employee(self, employee_id):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name='Instruction',
            employee_last_name=employee_id,
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=400),
        )

    # ── the fallback ladder ─────────────────────────────────────────────────

    def test_absent_settings_row_preserves_legacy_behaviour(self):
        """
        With nothing configured, each employee is paid by their own recorded method.

        This is what payroll did before any of this existed, and a company that never opens
        the settings screen must keep doing it.
        """
        instruction = build_instruction(self.run, None, employees=self.employees)

        self.assertEqual(instruction.method, '', 'no batch-wide method should be imposed')
        self.assertEqual(instruction.for_employee(self.bank_employee)[0], 'BANK')
        self.assertEqual(instruction.for_employee(self.cash_employee)[0], 'CASH')

    def test_employee_with_no_recorded_method_falls_back_to_bank(self):
        instruction = build_instruction(self.run, None, employees=self.employees)
        self.assertEqual(instruction.for_employee(self.silent_employee)[0], 'BANK')

    def test_company_default_outranks_the_employees_own_method(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company,
            default_payment_method=PayrollDisbursementSettings.METHOD_BANK)

        instruction = build_instruction(self.run, None, employees=self.employees)

        self.assertEqual(instruction.for_employee(self.cash_employee)[0], 'BANK')
        self.assertEqual(
            instruction.recorded_methods, {},
            'recorded methods should not be queried when the batch has a method of its own')

    def test_batch_method_outranks_the_company_default(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company,
            default_payment_method=PayrollDisbursementSettings.METHOD_BANK)

        instruction = build_instruction(
            self.run, {'method': 'CASH'}, employees=self.employees)

        self.assertEqual(instruction.for_employee(self.bank_employee)[0], 'CASH')

    def test_override_outranks_the_batch_method(self):
        instruction = build_instruction(
            self.run,
            {'method': 'BANK', 'erp_bank_account_id': 'BATCH-ACCOUNT',
             'overrides': [{'employee_id': 'INS002', 'method': 'CASH',
                            'erp_cash_account_id': 'SITE-FLOAT'}]},
            employees=self.employees,
        )

        self.assertEqual(
            instruction.for_employee(self.bank_employee),
            ('BANK', 'BATCH-ACCOUNT', None))
        self.assertEqual(
            instruction.for_employee(self.cash_employee),
            ('CASH', 'BATCH-ACCOUNT', 'SITE-FLOAT'))

    # ── exceptions ──────────────────────────────────────────────────────────

    def test_cheque_exception_without_an_exception_cheque_book_is_refused(self):
        """A bank batch carries no cheque book, so an employee moved onto cheque needs one."""
        with self.assertRaises(ValidationError) as caught:
            build_instruction(
                self.run,
                {'method': 'BANK', 'erp_bank_account_id': 'BATCH-ACCOUNT',
                 'overrides': [{'employee_id': 'INS002', 'method': 'CHEQUE'}]},
                employees=self.employees,
            )

        message = caught.exception.messages[0]
        self.assertIn('cheque book', message)
        self.assertIn('INS002', message)

    def test_cheque_exception_is_drawn_on_its_own_books_account(self):
        instruction = build_instruction(
            self.run,
            {'method': 'BANK', 'erp_bank_account_id': 'BATCH-ACCOUNT',
             'overrides': [{'employee_id': 'INS002', 'method': 'CHEQUE'}],
             'exception_cheque': {'cheque_book_id': 'EXC-BOOK',
                                  'erp_bank_account_id': 'CHEQUE-ACCOUNT',
                                  'payee_name': 'Ignored for a per-employee cheque'}},
            employees=self.employees,
        )

        self.assertEqual(
            instruction.for_employee(self.cash_employee), ('CHEQUE', 'CHEQUE-ACCOUNT', None))
        self.assertEqual(
            instruction.for_employee(self.bank_employee), ('BANK', 'BATCH-ACCOUNT', None))
        self.assertTrue(instruction.is_exception(self.cash_employee))
        self.assertFalse(instruction.is_exception(self.bank_employee))

        exception_cheque = instruction.as_payload()['exception_cheque']
        self.assertEqual(exception_cheque['mode'], 'PER_EMPLOYEE')
        self.assertEqual(exception_cheque['payee_name'], '')
        self.assertEqual(exception_cheque['cheque_book_id'], 'EXC-BOOK')

    def test_an_account_only_override_is_not_an_exception(self):
        """Changing where the money leaves from, not how, keeps the batch's cheque rules."""
        instruction = build_instruction(
            self.run,
            {'method': 'BANK', 'overrides': [
                {'employee_id': 'INS001', 'erp_bank_account_id': 'OTHER-ACCOUNT'}]},
            employees=self.employees,
        )
        self.assertFalse(instruction.is_exception(self.bank_employee))
        self.assertEqual(
            instruction.for_employee(self.bank_employee), ('BANK', 'OTHER-ACCOUNT', None))

    # ── refusals ────────────────────────────────────────────────────────────

    def test_cheque_batch_without_a_cheque_book_is_refused(self):
        """
        A CHEQUE batch with nowhere to draw the cheques from cannot be written, and saying so
        here means saying it under the field the user left blank rather than after a round
        trip to ERP with the modal already closed.
        """
        with self.assertRaises(ValidationError) as caught:
            build_instruction(self.run, {'method': 'CHEQUE'}, employees=self.employees)

        message = caught.exception.messages[0]
        self.assertIn('cheque book', message)
        self.assertIn('INS001', message, 'the refusal should name who is affected')

    def test_cheque_from_an_employees_own_recorded_method_is_also_caught(self):
        """The employee, not the batch, chose CHEQUE — the book is just as necessary."""
        PaymentMethod.objects.filter(employee=self.bank_employee).update(
            method_type=PaymentMethod.MethodType.CHEQUE)

        with self.assertRaises(ValidationError):
            build_instruction(self.run, None, employees=self.employees)

    def test_override_for_somebody_outside_the_batch_is_refused(self):
        with self.assertRaises(ValidationError) as caught:
            build_instruction(
                self.run, {'overrides': [{'employee_id': 'NOT-IN-BATCH', 'method': 'CASH'}]},
                employees=self.employees)

        self.assertIn('NOT-IN-BATCH', caught.exception.messages[0])

    def test_locked_down_company_refuses_a_different_method(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company,
            default_payment_method=PayrollDisbursementSettings.METHOD_BANK,
            allow_method_override=False)

        with self.assertRaises(ValidationError):
            build_instruction(self.run, {'method': 'CASH'}, employees=self.employees)

    def test_locked_down_company_refuses_per_employee_overrides(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company,
            default_payment_method=PayrollDisbursementSettings.METHOD_BANK,
            allow_method_override=False)

        with self.assertRaises(ValidationError):
            build_instruction(
                self.run, {'overrides': [{'employee_id': 'INS001', 'method': 'CASH'}]},
                employees=self.employees)

    def test_locked_down_company_still_accepts_its_own_method(self):
        """Restating the configured method is not an override, and must not read as one."""
        PayrollDisbursementSettings.objects.create(
            company=self.company,
            default_payment_method=PayrollDisbursementSettings.METHOD_BANK,
            allow_method_override=False)

        instruction = build_instruction(
            self.run, {'method': 'BANK'}, employees=self.employees)
        self.assertEqual(instruction.method, 'BANK')

    # ── method normalisation ────────────────────────────────────────────────

    def test_methods_erp_cannot_pay_out_settle_through_the_bank(self):
        """
        MOBILE and EWALLET are real HRM choices with no ERP control account: the money
        reaches the wallet out of a bank account like anything else.
        """
        for value in ('MOBILE', 'EWALLET', 'OTHER'):
            self.assertEqual(normalise_method(value), 'BANK', value)

    def test_an_unknown_method_is_refused_rather_than_guessed(self):
        with self.assertRaises(ValidationError):
            normalise_method('CRYPTO')


class RecordedMethodQueryTests(TestCase):
    """The per-employee lookup used to be one query per employee, inside the payload loop."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Batch Query Co', short_name='BQC', company_type='LLC',
            email='batch@test.com', status='ACTIVE')
        self.run = _Run(self.company)
        self.employees = []
        for index in range(25):
            employee = EmployeeBasicInformation.objects.create(
                employee_id=f'BQ{index:03d}',
                employee_first_name='Batch', employee_last_name=str(index),
                employee_company=self.company, employee_status='Active',
                employee_joining_date=date.today() - timedelta(days=400))
            PaymentMethod.objects.create(
                employee=employee,
                method_type=(PaymentMethod.MethodType.CASH if index % 2
                             else PaymentMethod.MethodType.BANK),
                is_primary=True)
            self.employees.append(employee)

    def test_recorded_methods_are_read_in_a_single_query(self):
        # One for the settings row, one for the recorded methods. Nothing per employee.
        with self.assertNumQueries(2):
            instruction = build_instruction(self.run, None, employees=self.employees)

        self.assertEqual(len(instruction.recorded_methods), 25)
        self.assertEqual(instruction.for_employee(self.employees[0])[0], 'BANK')
        self.assertEqual(instruction.for_employee(self.employees[1])[0], 'CASH')

    def test_primary_method_wins_over_a_secondary_one(self):
        employee = self.employees[0]
        PaymentMethod.objects.filter(employee=employee).update(is_primary=False)
        PaymentMethod.objects.create(
            employee=employee, method_type=PaymentMethod.MethodType.CASH, is_primary=True)

        instruction = build_instruction(self.run, None, employees=self.employees)
        self.assertEqual(instruction.for_employee(employee)[0], 'CASH')


class ChequeLeafChoiceInstructionTests(TestCase):
    """The cheque pages chosen in the disburse window reach ERP, and only sensible ones do."""

    # The same three-employee company, without re-running the precedence tests.
    setUp = DisbursementInstructionTests.setUp
    _employee = DisbursementInstructionTests._employee

    def _cheque(self, **cheque):
        return {'method': 'CHEQUE',
                'cheque': {'cheque_book_id': 'BOOK', **cheque}}

    def test_a_consolidated_page_reaches_the_payload(self):
        instruction = build_instruction(
            self.run, self._cheque(mode='CONSOLIDATED', cheque_leaf_id=17),
            employees=self.employees)
        self.assertEqual(instruction.as_payload()['cheque']['cheque_leaf_id'], '17')

    def test_per_employee_pages_reach_the_payload(self):
        assignments = {'INS001': 11, 'INS002': 12, 'INS003': 13}
        instruction = build_instruction(
            self.run, self._cheque(mode='PER_EMPLOYEE', leaf_assignments=assignments),
            employees=self.employees)
        self.assertEqual(instruction.as_payload()['cheque']['leaf_assignments'],
                         {'INS001': '11', 'INS002': '12', 'INS003': '13'})

    def test_a_named_cheque_cost_center_is_dropped(self):
        """ERP books each payee's own cost centre and splits a consolidated cheque over them;
        an older caller still naming one is accepted, and the value is not forwarded."""
        instruction = build_instruction(
            self.run, self._cheque(mode='CONSOLIDATED', erp_cost_center_id='CC-9'),
            employees=self.employees)
        self.assertNotIn('erp_cost_center_id', instruction.as_payload()['cheque'])

    def test_no_choice_sends_no_leaf_keys(self):
        instruction = build_instruction(
            self.run, self._cheque(mode='CONSOLIDATED'), employees=self.employees)
        cheque = instruction.as_payload()['cheque']
        self.assertNotIn('cheque_leaf_id', cheque)
        self.assertNotIn('leaf_assignments', cheque)

    def test_a_single_page_on_a_per_employee_run_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'for each employee'):
            build_instruction(
                self.run, self._cheque(mode='PER_EMPLOYEE', cheque_leaf_id=17),
                employees=self.employees)

    def test_per_employee_pages_on_a_consolidated_cheque_are_refused(self):
        with self.assertRaisesMessage(ValidationError, 'the one page'):
            build_instruction(
                self.run, self._cheque(mode='CONSOLIDATED', leaf_assignments={'INS001': 1}),
                employees=self.employees)

    def test_one_page_for_two_employees_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'more than one employee'):
            build_instruction(
                self.run,
                self._cheque(mode='PER_EMPLOYEE',
                             leaf_assignments={'INS001': 5, 'INS002': 5}),
                employees=self.employees)

    def test_a_page_for_somebody_outside_the_batch_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'NOBODY'):
            build_instruction(
                self.run,
                self._cheque(mode='PER_EMPLOYEE', leaf_assignments={'NOBODY': 5}),
                employees=self.employees)

    def test_exception_pages_reach_the_payload(self):
        instruction = build_instruction(
            self.run,
            {'method': 'BANK', 'erp_bank_account_id': 'BATCH-ACCOUNT',
             'overrides': [{'employee_id': 'INS002', 'method': 'CHEQUE'}],
             'exception_cheque': {'cheque_book_id': 'EXC-BOOK',
                                  'leaf_assignments': {'INS002': 44}}},
            employees=self.employees)
        self.assertEqual(instruction.as_payload()['exception_cheque']['leaf_assignments'],
                         {'INS002': '44'})

    def test_a_batch_and_an_exception_cheque_cannot_share_a_page(self):
        with self.assertRaisesMessage(ValidationError, 'batch cheque and an exception'):
            build_instruction(
                self.run,
                {'method': 'CHEQUE',
                 'cheque': {'mode': 'CONSOLIDATED', 'cheque_book_id': 'BOOK',
                            'cheque_leaf_id': 9},
                 'overrides': [{'employee_id': 'INS002', 'method': 'BANK'},
                               {'employee_id': 'INS003', 'method': 'CHEQUE'}],
                 'exception_cheque': {'cheque_book_id': 'BOOK',
                                      'leaf_assignments': {'INS003': 9}}},
                employees=self.employees)
