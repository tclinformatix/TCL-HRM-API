"""
Bank advice: the figures on the letter, and the letter itself.

An advice is an instruction to a bank to move real money out of a company
account, so the cases here concentrate on the two ways it can be wrong in a way
nobody notices until the branch counter:

* **the wrong people, or the wrong amount** — the selection rules and the
  amount-in-words that the bank pays against when the digits are disputed;
* **a document that does not render** — a template block set that the editor
  accepted but ReportLab cannot draw, discovered a month later by the person
  printing the letter.

The renderer tests build a real PDF rather than asserting on resolved blocks
alone. Resolution passing and drawing failing is exactly the failure mode a
block-shaped assertion misses.
"""

from datetime import date, timedelta
from decimal import Decimal

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APITestCase

from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBankInformation, EmployeeBasicInformation
from report_engine.formatting import (
    FORMAT_INTERNATIONAL, FORMAT_SOUTH_ASIAN, amount_in_words, fmt_lakh,
)
from service_payroll.models import (
    BankAdvice, BankAdviceTemplate, PaymentMethod, PayPeriod,
    PayrollDisbursementSettings, PayrollRecord, PayrollRun,
)
from service_payroll.utils.bank_advice_templates import blocks as block_schema
from service_payroll.utils.bank_advice_templates import generation
from service_payroll.utils.bank_advice_templates.context import (
    BankAdviceContextBuilder,
)
from service_payroll.utils.bank_advice_templates.renderer import (
    BankAdvicePDFRenderer, BankAdviceRenderer,
)
from service_payroll.utils.bank_advice_templates.sample import sample_context
from service_payroll.utils.bank_advice_templates.serializers import (
    BankAdviceTemplateSerializer,
)


class AmountInWordsTests(TestCase):
    """What the bank pays against when the digits are smudged."""

    def test_reference_figure_reads_in_lakh(self):
        self.assertEqual(fmt_lakh(2083301, decimals=0), '20,83,301')
        self.assertEqual(fmt_lakh(Decimal('2083301.00')), '20,83,301.00')

    def test_lakh_grouping_boundaries(self):
        self.assertEqual(fmt_lakh(999, decimals=0), '999')
        self.assertEqual(fmt_lakh(1000, decimals=0), '1,000')
        self.assertEqual(fmt_lakh(100000, decimals=0), '1,00,000')
        self.assertEqual(fmt_lakh(10000000, decimals=0), '1,00,00,000')
        self.assertEqual(fmt_lakh(-2083301, decimals=0), '-20,83,301')

    def test_reference_amount_spelled_out(self):
        self.assertEqual(
            amount_in_words(2083301),
            'Taka Twenty Lakh Eighty Three Thousand Three Hundred One Only')

    def test_paisa_are_spoken_only_when_present(self):
        self.assertNotIn('Paisa', amount_in_words(Decimal('1000.00')))
        self.assertIn('and Fifty Paisa Only', amount_in_words(Decimal('1000.50')))

    def test_international_format_uses_millions(self):
        self.assertIn('Million', amount_in_words(2083301,
                                                 number_format=FORMAT_INTERNATIONAL))
        self.assertIn('Lakh', amount_in_words(2083301,
                                              number_format=FORMAT_SOUTH_ASIAN))

    def test_zero_is_spoken_rather_than_blank(self):
        self.assertEqual(amount_in_words(0), 'Taka Zero Only')


class _AdviceFixture(APITestCase):
    """A two-location run with one unpayable employee in it."""

    def setUp(self):
        # Superuser so @require_permission short-circuits — this fixture grants no
        # permissions, and every advice endpoint is wrapped in the decorator.
        self.user = get_user_model().objects.create_superuser(
            username='ADVTEST', password='testpass123', email='advtest@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Tanvir Constructions Ltd', short_name='TCL', company_type='LLC',
            email='advice@test.com', status='ACTIVE')
        self.head_office = CompanyLocation.objects.create(
            company=self.company, name='Head Office', short_name='HO',
            location_type='HO', address_line1='Gulshan', city='Dhaka',
            country='BD')
        self.site = CompanyLocation.objects.create(
            company=self.company, name='Mirpur Site Project', short_name='MSP',
            location_type='SITE', address_line1='Mirpur', city='Dhaka',
            country='BD')

        self.period = PayPeriod.objects.create(
            company=self.company, period_name='June 2026',
            start_date=date(2026, 6, 1), end_date=date(2026, 6, 30),
            payment_date=date(2026, 7, 5))
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name='Regular Payroll - June 2026', status='APPROVED',
            fiscal_start_year=date(2025, 7, 1), fiscal_end_year=date(2026, 6, 30))

        self.ho_employee = self._employee('ADV001', self.head_office, '48500.00',
                                          account='0021021000123456')
        self.site_employee = self._employee('ADV002', self.site, '92500.00',
                                            account='0021021000998877')
        # No account number on file — shown in the picker, never put on a letter.
        self.no_account = self._employee('ADV003', self.site, '38900.00')
        # Nothing to pay — must be dropped, because a bank rejects a nil credit.
        self.zero_net = self._employee('ADV004', self.head_office, '0.00')

    def _employee(self, code, location, net, account=None):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=code, employee_first_name='Advice', employee_last_name=code,
            employee_company=self.company, employee_status='Active',
            employee_salary_location=location,
            employee_joining_date=date.today() - timedelta(days=400))
        # `PayrollRecord.save` recalculates gross and net from the components, so
        # the amount has to be set as base salary rather than written to `net_salary`.
        PayrollRecord.objects.create(
            payroll_run=self.run, employee=employee, base_salary=Decimal(net))
        if account:
            PaymentMethod.objects.create(
                employee=employee, method_type=PaymentMethod.MethodType.BANK,
                is_primary=True,
                credentials={'bank_name': 'Trust Bank Ltd', 'branch_name': 'Gulshan',
                             'account_number': account, 'routing_number': '',
                             'swift_code': ''})
        return employee

    def _generate(self, **overrides):
        kwargs = dict(company=self.company, bank_name='Trust Bank Ltd',
                      branch_name='Gulshan Corporate Branch', branch_city='Dhaka',
                      company_account_no='0021-0210-0012-3400',
                      signatory_name='Tanvir Ahmed',
                      signatory_designation='Managing Director',
                      location_ids=[self.head_office.pk, self.site.pk])
        kwargs.update(overrides)
        return generation.generate_advice(self.run, **kwargs)


class AdviceGenerationTests(_AdviceFixture):

    def test_selection_must_be_stated(self):
        """
        An advice that silently covered the whole run would be paid in full
        against a letter somebody thought covered one office.
        """
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None, employee_ids=None)
        self.assertIn('locations or the employees', str(caught.exception))

    def test_zero_net_employees_are_dropped(self):
        advice = self._generate()
        codes = list(advice.lines.values_list('employee_code', flat=True))
        self.assertNotIn('ADV004', codes, 'a bank rejects a nil credit instruction')
        self.assertEqual(len(codes), 2)   # ADV003 is also left off — no account

    def test_total_and_words_match_the_schedule(self):
        advice = self._generate()
        self.assertEqual(advice.total_amount, Decimal('141000.00'))
        self.assertEqual(
            advice.amount_in_words,
            'Taka One Lakh Forty One Thousand Only')

    def test_location_filter_uses_salary_location(self):
        advice = self._generate(location_ids=[self.site.pk])
        codes = set(advice.lines.values_list('employee_code', flat=True))
        self.assertEqual(codes, {'ADV002'})   # ADV003 is at the site but unbanked
        self.assertEqual(advice.location_names(), ['Mirpur Site Project'])

    def test_locations_recorded_from_the_schedule_not_the_request(self):
        """A location that matched nobody must not appear on the cover page."""
        empty = CompanyLocation.objects.create(
            company=self.company, name='Chattogram Depot', short_name='CTG',
            location_type='SITE', address_line1='Agrabad', city='Chattogram',
            country='BD')
        advice = self._generate(location_ids=[self.head_office.pk, empty.pk])
        self.assertEqual(advice.location_names(), ['Head Office'])

    def test_account_numbers_are_snapshotted(self):
        advice = self._generate()
        by_code = {line.employee_code: line for line in advice.lines.all()}
        self.assertEqual(by_code['ADV001'].account_number, '0021021000123456')
        self.assertEqual(generation.missing_account_numbers(advice), [])

    def test_a_location_selection_leaves_unbanked_employees_off(self):
        advice = self._generate(location_ids=[self.site.pk])
        self.assertNotIn('ADV003',
                         advice.lines.values_list('employee_code', flat=True))
        self.assertEqual(advice.total_amount, Decimal('92500.00'))

    def test_naming_an_unbanked_employee_is_refused_by_name(self):
        """The picker will not tick them, so a selection carrying one is stale."""
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None, employee_ids=['ADV002', 'ADV003'])
        self.assertIn('ADV003', str(caught.exception))
        self.assertIn('no bank account number', str(caught.exception))
        self.assertFalse(BankAdvice.objects.exists(), 'nothing half-written')

    def test_a_selection_with_nobody_bankable_is_refused(self):
        self.site_employee.payment_methods.all().delete()
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=[self.site.pk])
        self.assertIn('bank account number', str(caught.exception))

    def test_project_column_carries_the_short_name(self):
        """Cover page gets 'Head Office'; the schedule's Project column gets 'HO'."""
        advice = self._generate()
        by_code = {line.employee_code: line for line in advice.lines.all()}
        self.assertEqual(by_code['ADV001'].project_code, 'HO')
        self.assertIn('Head Office', advice.location_names())

    def test_reference_number_follows_the_company_pattern(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company,
            bank_advice_ref_pattern='{company_short}/{bank_short}/SAL/{fiscal_year}/{serial:04d}')
        advice = self._generate()
        self.assertEqual(advice.reference_no, 'TCL/TBL/SAL/2025-26/0001')

    def test_serial_advances_per_advice(self):
        first = self._generate(location_ids=[self.head_office.pk])
        second = self._generate(location_ids=[self.site.pk])
        self.assertNotEqual(first.reference_no, second.reference_no)
        self.assertTrue(second.reference_no.endswith('0002'))

    def test_unusable_pattern_falls_back_rather_than_blocking_the_advice(self):
        """
        A stored pattern that no longer formats must not make an advice
        impossible to raise — the person needs their letter today.
        """
        PayrollDisbursementSettings.objects.create(
            company=self.company, bank_advice_ref_pattern='{typo_key}/{serial}')
        advice = self._generate()
        self.assertIn('TCL/TBL/SALARY', advice.reference_no)

    def test_reference_number_can_be_overridden(self):
        advice = self._generate(reference_no='HAND/WRITTEN/0042')
        self.assertEqual(advice.reference_no, 'HAND/WRITTEN/0042')

    def test_duplicate_reference_is_refused(self):
        self._generate(reference_no='DUP/0001', location_ids=[self.head_office.pk])
        with self.assertRaises(ValidationError):
            self._generate(reference_no='DUP/0001', location_ids=[self.site.pk])

    def test_advice_dates_to_the_period_end_not_today(self):
        """
        Same rule as the payable voucher: a June advice raised in July is still
        a June advice.
        """
        advice = self._generate()
        self.assertEqual(advice.advice_date, date(2026, 6, 30))

    def test_unapproved_run_cannot_be_advised(self):
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])
        with self.assertRaises(ValidationError) as caught:
            self._generate()
        self.assertIn('approved payroll run', str(caught.exception))

    def test_fiscal_year_comes_from_the_run(self):
        self.assertEqual(
            generation.fiscal_year_label(self.run, date(2026, 7, 15)), '2025-26')

    def test_bank_short_code_is_initials(self):
        self.assertEqual(generation.bank_short_code('Trust Bank Ltd'), 'TBL')
        self.assertEqual(generation.bank_short_code('BRAC Bank PLC.'), 'BBP')


class AdviceRenderingTests(_AdviceFixture):
    """Resolution *and* drawing — a block set that resolves can still fail to draw."""

    def _renderer(self, template=None, advice=None):
        advice = advice or self._generate()
        context = BankAdviceContextBuilder(advice, template).build()
        return BankAdviceRenderer(template, context), advice

    def test_default_blocks_render_the_reference_letter(self):
        renderer, advice = self._renderer()
        preview = renderer.preview()
        types = [block['type'] for block in preview['blocks']]
        self.assertEqual(types, [block['type']
                                 for block in block_schema.default_blocks()])
        self.assertEqual(preview['unknown_placeholders'], [])
        self.assertEqual(preview['employee_count'], 2)

    def test_body_resolves_the_figures_it_quotes(self):
        renderer, advice = self._renderer()
        body = next(block for block in renderer.resolve()
                    if block['type'] == 'body')
        self.assertIn('1,41,000.00', body['rendered'])
        self.assertIn('Forty One Thousand', body['rendered'])
        self.assertIn('0021-0210-0012-3400', body['rendered'])

    def test_cover_page_names_locations_in_full(self):
        """'Head Office', never 'HO' — the bank files by the name on the mandate."""
        renderer, _ = self._renderer()
        body = next(block for block in renderer.resolve() if block['type'] == 'body')
        self.assertIn('Head Office', body['rendered'])
        self.assertNotIn('HO,', body['rendered'])

    def test_pdf_draws_without_a_letterhead_by_default(self):
        renderer, advice = self._renderer()
        self.assertFalse(renderer.style()['show_letterhead'],
                         'these print on company letterhead paper')
        response = BankAdvicePDFRenderer(_FakeRequest(), renderer).render_response()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_pdf_draws_for_every_block_type(self):
        """
        A block the editor offers but the renderer cannot draw is a template
        somebody saves and discovers is broken a month later.
        """
        template = BankAdviceTemplate.objects.create(
            company=self.company, name='Everything',
            blocks=[block_schema.normalise_block({'type': name})
                    for name in block_schema.BLOCK_SCHEMA])
        renderer, _ = self._renderer(template)
        response = BankAdvicePDFRenderer(_FakeRequest(), renderer).render_response()
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_grouped_schedule_draws_a_table_per_location(self):
        template = BankAdviceTemplate.objects.create(
            company=self.company, name='Grouped',
            blocks=[{'type': 'schedule_table', 'group_by_location': True,
                     'columns': ['serial', 'employee_name', 'account_number', 'amount'],
                     'heading': 'Schedule', 'show_totals': True}])
        renderer, _ = self._renderer(template)
        block = renderer.resolve()[0]
        self.assertEqual([group['location'] for group in block['groups']],
                         ['HO', 'MSP'])
        self.assertEqual(block['groups'][0]['subtotal'], '48,500.00')
        response = BankAdvicePDFRenderer(_FakeRequest(), renderer).render_response()
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_sample_context_renders_before_any_advice_exists(self):
        """A company designs its template before it has raised a letter."""
        template = BankAdviceTemplate.objects.create(
            company=self.company, name='Draft',
            blocks=block_schema.default_blocks())
        renderer = BankAdviceRenderer(template,
                                      sample_context(self.company, template))
        self.assertEqual(renderer.preview()['unknown_placeholders'], [])
        response = BankAdvicePDFRenderer(_FakeRequest(), renderer).render_response()
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_international_number_format_changes_the_figures(self):
        template = BankAdviceTemplate.objects.create(
            company=self.company, name='International',
            number_format=FORMAT_INTERNATIONAL,
            blocks=block_schema.default_blocks())
        renderer, _ = self._renderer(template)
        body = next(block for block in renderer.resolve() if block['type'] == 'body')
        self.assertIn('141,000.00', body['rendered'])


class AdviceTemplateValidationTests(TestCase):
    """The editor must refuse what the renderer cannot draw."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Template Test Co', short_name='TTC', company_type='LLC',
            email='template@test.com', status='ACTIVE')

    def _serializer(self, blocks):
        return BankAdviceTemplateSerializer(
            data={'company': self.company.pk, 'name': 'T', 'blocks': blocks})

    def test_unknown_block_type_is_refused(self):
        serializer = self._serializer([{'type': 'letterhead'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('unknown block type', str(serializer.errors))

    def test_two_schedules_are_refused(self):
        serializer = self._serializer([{'type': 'schedule_table'},
                                       {'type': 'schedule_table'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('only one', str(serializer.errors))

    def test_unknown_schedule_column_is_refused(self):
        serializer = self._serializer(
            [{'type': 'schedule_table', 'columns': ['serial', 'bonus']}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('not a schedule column', str(serializer.errors))

    def test_empty_schedule_column_list_is_refused(self):
        serializer = self._serializer([{'type': 'schedule_table', 'columns': []}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('at least one column', str(serializer.errors))

    def test_typo_placeholder_is_caught_at_save_time(self):
        serializer = self._serializer(
            [{'type': 'body', 'text': 'Debit {{compnay_account_no}} please.'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('compnay_account_no', str(serializer.errors))

    def test_new_template_starts_from_the_reference_letter(self):
        serializer = self._serializer([])
        self.assertTrue(serializer.is_valid(), serializer.errors)
        template = serializer.save()
        self.assertEqual([block['type'] for block in template.blocks],
                         [block['type'] for block in block_schema.default_blocks()])

    def test_letterhead_is_off_by_default(self):
        serializer = self._serializer([])
        serializer.is_valid(raise_exception=True)
        self.assertFalse(serializer.save().show_letterhead)

    def test_setting_a_default_demotes_the_previous_one(self):
        first = BankAdviceTemplate.objects.create(
            company=self.company, name='First', is_default=True)
        second = BankAdviceTemplate.objects.create(
            company=self.company, name='Second')
        second.is_default = True
        second.save()
        BankAdviceTemplateSerializer._settle_default(second)
        first.refresh_from_db()
        self.assertFalse(first.is_default)

    def test_inactive_template_cannot_be_the_default(self):
        template = BankAdviceTemplate.objects.create(
            company=self.company, name='Retired', is_default=True, is_active=False)
        self.assertFalse(template.is_default)


class AdviceLifecycleTests(_AdviceFixture):

    def test_issued_advice_is_locked(self):
        advice = self._generate()
        self.assertFalse(advice.is_locked)
        advice.status = BankAdvice.STATUS_ISSUED
        self.assertTrue(advice.is_locked)


class _FakeRequest:
    """`DocumentPDFExportUtil` reads only the user off the request."""

    user = None
    query_params = {}


# =============================================================================
# The picker, and the contract between it and the generator
# =============================================================================

class SelectionContractTests(_AdviceFixture):
    """
    Resolving a selection of employees into the records it names.

    The bug these lock: ``select_records`` filtered on the employee *code* only, so a
    caller passing primary keys matched nothing, fell through to "none of the selected
    employees has a net salary to pay", and sent everyone looking at salaries instead
    of at the ids.
    """

    def test_unknown_ids_are_named_rather_than_blamed_on_salaries(self):
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None, employee_ids=['ADV001', 'NOPE01'])
        message = str(caught.exception)
        self.assertIn('NOPE01', message)
        self.assertNotIn('net salary', message)

    def test_employees_win_over_locations_when_both_are_sent(self):
        advice = self._generate(location_ids=[self.head_office.pk, self.site.pk],
                                employee_ids=['ADV002'])
        self.assertEqual(list(advice.lines.values_list('employee_code', flat=True)),
                         ['ADV002'])

    def test_an_employee_with_no_record_is_not_in_the_run(self):
        """Added to the roster but never calculated — there is nothing to pay them."""
        outsider = EmployeeBasicInformation.objects.create(
            employee_id='ADV099', employee_first_name='Advice',
            employee_last_name='ADV099', employee_company=self.company,
            employee_status='Active', employee_salary_location=self.head_office,
            employee_joining_date=date.today() - timedelta(days=10))
        self.run.employees.add(outsider)

        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None, employee_ids=['ADV099'])
        self.assertIn('ADV099', str(caught.exception))


class SelectionOptionsTests(_AdviceFixture):
    """What the picker is told, and why somebody is or is not tickable."""

    def _rows(self):
        employees, locations, totals = generation.selection_options(self.run)
        return {row['employee_id']: row for row in employees}, locations, totals

    def test_every_record_is_offered_including_the_unpayable_ones(self):
        rows, _, _ = self._rows()
        self.assertEqual(set(rows), {'ADV001', 'ADV002', 'ADV003', 'ADV004'})

    def test_amounts_and_locations_come_through(self):
        rows, _, _ = self._rows()
        self.assertEqual(rows['ADV001']['net_salary'], '48500.00')
        self.assertEqual(rows['ADV001']['location_id'], self.head_office.pk)
        self.assertEqual(rows['ADV001']['location_short_name'], 'HO')
        self.assertEqual(rows['ADV001']['account_number'], '0021021000123456')
        self.assertTrue(rows['ADV001']['selectable'])
        self.assertEqual(rows['ADV001']['flags'], [])

    def test_a_missing_account_is_shown_but_hard_flagged(self):
        """Shown, so an omission reads as one — but never tickable onto a letter."""
        rows, _, _ = self._rows()
        row = rows['ADV003']
        self.assertIn('NO_ACCOUNT', row['flags'])
        self.assertFalse(row['eligible'], 'the generator refuses an unbanked line')
        self.assertFalse(row['selectable'])

    def test_zero_net_is_a_hard_flag_because_the_generator_drops_it(self):
        rows, _, _ = self._rows()
        row = rows['ADV004']
        self.assertIn('ZERO_NET', row['flags'])
        self.assertFalse(row['eligible'])

    def test_a_paid_employee_is_hard_flagged(self):
        record = PayrollRecord.objects.get(payroll_run=self.run,
                                           employee=self.ho_employee)
        record.is_paid = True
        record.save(update_fields=['is_paid'])

        rows, _, _ = self._rows()
        self.assertIn('ALREADY_PAID', rows['ADV001']['flags'])
        self.assertFalse(rows['ADV001']['eligible'])

    def test_a_cash_employee_is_flagged_but_keeps_a_bank_number(self):
        """A cash method marked primary must not hide bank details the advice needs."""
        PaymentMethod.objects.create(
            employee=self.ho_employee, method_type=PaymentMethod.MethodType.CASH,
            is_primary=True, credentials={})

        rows, _, _ = self._rows()
        row = rows['ADV001']
        self.assertEqual(row['payment_method'], PaymentMethod.MethodType.CASH)
        self.assertIn('NON_BANK_METHOD', row['flags'])
        self.assertEqual(row['account_number'], '0021021000123456')

    def test_already_advised_is_flagged_and_clears_when_cancelled(self):
        advice = self._generate(location_ids=[self.head_office.pk])

        rows, _, _ = self._rows()
        self.assertIn('ALREADY_ADVISED', rows['ADV001']['flags'])
        self.assertEqual(rows['ADV001']['advised_on']['reference_no'],
                         advice.reference_no)

        advice.status = BankAdvice.STATUS_CANCELLED
        advice.save(update_fields=['status'])

        rows, _, _ = self._rows()
        self.assertNotIn('ALREADY_ADVISED', rows['ADV001']['flags'])
        self.assertIsNone(rows['ADV001']['advised_on'])

    def test_location_rollups_sum_their_selectable_rows(self):
        _, locations, totals = self._rows()
        by_id = {bucket['id']: bucket for bucket in locations}

        head_office = by_id[self.head_office.pk]
        self.assertEqual(head_office['employee_count'], 2)   # ADV001 + zero-net ADV004
        self.assertEqual(head_office['selectable_count'], 1)
        self.assertEqual(head_office['selectable_total'], '48500.00')

        site = by_id[self.site.pk]
        self.assertEqual(site['selectable_count'], 1)        # ADV003 has no account
        self.assertEqual(site['eligible_count'], 1)          # ...which is a hard flag
        self.assertEqual(site['flagged_count'], 0)
        self.assertEqual(site['selectable_total'], '92500.00')

        self.assertEqual(totals['record_count'], 4)
        self.assertEqual(totals['eligible_count'], 2)
        self.assertEqual(totals['selectable_count'], 2)
        self.assertEqual(totals['selectable_total'], '141000.00')

    def test_the_selectable_set_is_exactly_what_generation_would_pay(self):
        """The whole point: the picker and the generator must not disagree."""
        rows, _, _ = self._rows()
        selectable = [code for code, row in rows.items() if row['selectable']]

        advice = self._generate(location_ids=None, employee_ids=selectable)
        self.assertEqual(set(advice.lines.values_list('employee_code', flat=True)),
                         set(selectable))


# =============================================================================
# The eligibility endpoint and the ERP account picker's proxy route
# =============================================================================

class EligibleEmployeesEndpointTests(_AdviceFixture):

    def _get(self, **params):
        params.setdefault('payroll_run_id', self.run.pk)
        query = '&'.join(f'{k}={v}' for k, v in params.items())
        return self.client.get(
            f'/api/service_payroll/payroll/bank-advice/eligible-employees/?{query}')

    def test_requires_a_payroll_run(self):
        response = self.client.get(
            '/api/service_payroll/payroll/bank-advice/eligible-employees/')
        self.assertEqual(response.status_code, 400)

    def test_returns_every_record_with_totals_and_locations(self):
        response = self._get()
        self.assertEqual(response.status_code, 200)
        body = response.json()

        self.assertTrue(body['payroll_run']['can_generate'])
        self.assertEqual(body['totals']['record_count'], 4)
        self.assertEqual(body['totals']['selectable_count'], 2)
        self.assertEqual({row['id'] for row in body['locations']},
                         {self.head_office.pk, self.site.pk})

        by_code = {row['employee_id']: row for row in body['employees']}
        self.assertIn('NO_ACCOUNT', by_code['ADV003']['flags'])
        self.assertFalse(by_code['ADV004']['eligible'])

    def test_draft_run_cannot_generate_and_says_why(self):
        self.run.status = 'DRAFT'
        self.run.save(update_fields=['status'])

        body = self._get().json()
        self.assertFalse(body['payroll_run']['can_generate'])
        self.assertIn('Draft', body['payroll_run']['reason'])

    def test_a_user_outside_the_company_is_refused(self):
        outsider = get_user_model().objects.create_user(
            username='OUTSIDER', password='testpass123', email='out@test.com')
        self.client.force_authenticate(user=outsider)

        response = self._get()
        self.assertEqual(response.status_code, 403)


class AdviceErpProxyTests(_AdviceFixture):
    """The advice screen's own ERP bank-account picker."""

    def test_requires_a_company(self):
        response = self.client.get(
            '/api/service_payroll/payroll/bank-advice/erp-bank-accounts/')
        self.assertEqual(response.status_code, 400)
        self.assertIn('company_id', str(response.data))

    def test_a_foreign_company_is_refused(self):
        other = Company.objects.create(
            name='Someone Else Ltd', short_name='SEL', company_type='LLC',
            email='other@test.com', status='ACTIVE')
        user = get_user_model().objects.create_user(
            username='LIMITED', password='testpass123', email='limited@test.com')
        self.client.force_authenticate(user=user)

        response = self.client.get(
            f'/api/service_payroll/payroll/bank-advice/erp-bank-accounts/'
            f'?company_id={other.pk}')
        self.assertEqual(response.status_code, 403)

    def test_the_loan_and_salary_advance_siblings_still_route(self):
        """
        Regression lock for the mixin refactor: the three hand-written copies were
        deleted so ``ERPDisbursementLookupMixin``/``PayrollERPLookupMixin`` could take
        over. Each URL must still resolve to something other than a 404.
        """
        for path in ('/api/service_payroll/loan/erp-bank-accounts/',
                    '/api/service_payroll/payroll-runs/erp-bank-accounts/'):
            response = self.client.get(path)
            self.assertNotEqual(response.status_code, 404, path)
            self.assertEqual(response.status_code, 400, path)
            self.assertIn('company_id', str(response.data))


# =============================================================================
# Resolving the ERP bank account at generation time
# =============================================================================

class ErpBankAccountResolutionTests(_AdviceFixture):

    ROW = {'id': 'acct-1', 'bank_name': 'Trust Bank Ltd',
          'branch_name': 'Gulshan Corporate Branch', 'branch_city': 'Dhaka',
          'account_number': '0021-0210-0012-3400', 'bank_short': 'TBL',
          'is_default': True}

    def _client(self, payload):
        target = ('service_payroll.utils._utils_erp_accounting'
                 '.utils_bank_account_lookup.ERPAccountingClient')
        patcher = patch(target)
        mock_cls = patcher.start()
        self.addCleanup(patcher.stop)
        mock_cls.return_value.bank_accounts.return_value = payload
        return mock_cls

    def test_a_named_account_fills_the_blank_bank_block(self):
        self._client({'default_bank_account_id': None, 'bank_accounts': [self.ROW]})
        advice = self._generate(
            bank_name='', branch_name='', branch_city='', company_account_no='',
            erp_bank_account_id='acct-1')

        self.assertEqual(advice.bank_name, 'Trust Bank Ltd')
        self.assertEqual(advice.branch_name, 'Gulshan Corporate Branch')
        self.assertEqual(advice.branch_city, 'Dhaka')
        self.assertEqual(advice.company_account_no, '0021-0210-0012-3400')
        self.assertEqual(advice.erp_bank_account_id, 'acct-1')
        # bank_short still derives from bank_name — never from ERP's short_name.
        self.assertEqual(advice.bank_short, 'TBL')

    def test_a_typed_value_is_never_overwritten(self):
        self._client({'default_bank_account_id': None, 'bank_accounts': [self.ROW]})
        advice = self._generate(
            bank_name='Hand-Typed Bank', branch_name='', branch_city='',
            company_account_no='', erp_bank_account_id='acct-1')
        self.assertEqual(advice.bank_name, 'Hand-Typed Bank')
        self.assertEqual(advice.branch_name, 'Gulshan Corporate Branch')

    def test_falls_back_to_the_disbursement_settings_default(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company, default_erp_bank_account_id='acct-1')
        self._client({'default_bank_account_id': None, 'bank_accounts': [self.ROW]})

        advice = self._generate(bank_name='', branch_name='', branch_city='',
                                company_account_no='', erp_bank_account_id='')
        self.assertEqual(advice.bank_name, 'Trust Bank Ltd')
        self.assertEqual(advice.erp_bank_account_id, 'acct-1')

    def test_falls_back_to_erps_own_default_account(self):
        self._client({'default_bank_account_id': 'acct-1', 'bank_accounts': [self.ROW]})
        advice = self._generate(bank_name='', branch_name='', branch_city='',
                                company_account_no='', erp_bank_account_id='')
        self.assertEqual(advice.bank_name, 'Trust Bank Ltd')

    def test_erp_unreachable_still_lets_a_typed_letter_through(self):
        target = ('service_payroll.utils._utils_erp_accounting'
                 '.utils_bank_account_lookup.ERPAccountingClient')
        patcher = patch(target)
        mock_cls = patcher.start()
        self.addCleanup(patcher.stop)
        mock_cls.return_value.bank_accounts.side_effect = Exception('breaker open')

        advice = self._generate(bank_name='Hand-Typed Bank')
        self.assertEqual(advice.bank_name, 'Hand-Typed Bank')

    def test_an_explicitly_named_unknown_account_is_refused(self):
        self._client({'default_bank_account_id': None, 'bank_accounts': []})
        with self.assertRaises(ValidationError) as caught:
            self._generate(bank_name='', erp_bank_account_id='not-a-real-account')
        self.assertIn('not-a-real-account', str(caught.exception))

    def test_a_stale_default_does_not_block_the_letter(self):
        PayrollDisbursementSettings.objects.create(
            company=self.company, default_erp_bank_account_id='long-closed-acct')
        self._client({'default_bank_account_id': None, 'bank_accounts': []})

        # Does not raise, unlike an *explicitly* named unknown account — a setting
        # nobody has looked at in a year must not be what stops today's letter.
        advice = self._generate(bank_name='Hand-Typed Bank', erp_bank_account_id='')
        self.assertEqual(advice.bank_name, 'Hand-Typed Bank')
        # The unresolved id is still recorded — it is what was configured, even
        # though ERP no longer recognises it.
        self.assertEqual(advice.erp_bank_account_id, 'long-closed-acct')

    def test_still_requires_a_bank_name_when_nothing_resolves(self):
        self._client({'default_bank_account_id': None, 'bank_accounts': []})
        with self.assertRaises(ValidationError):
            self._generate(bank_name='', erp_bank_account_id='')


# =============================================================================
# Warning a duplicate advice, without refusing to raise it
# =============================================================================

class DuplicateAdviceWarningTests(_AdviceFixture):

    def test_a_second_advice_for_the_same_employee_is_warned_not_blocked(self):
        first = self._generate(location_ids=[self.head_office.pk])
        second = self._generate(location_ids=[self.head_office.pk])

        duplicates = generation.duplicate_advice_warnings(second)
        self.assertEqual([line.employee_code for line, _ in duplicates], ['ADV001'])
        self.assertEqual(duplicates[0][1]['reference_no'], first.reference_no)

    def test_a_cancelled_advice_is_not_a_duplicate(self):
        first = self._generate(location_ids=[self.head_office.pk])
        first.status = BankAdvice.STATUS_CANCELLED
        first.save(update_fields=['status'])

        second = self._generate(location_ids=[self.head_office.pk])
        self.assertEqual(generation.duplicate_advice_warnings(second), [])


class BankAccountSourceTests(_AdviceFixture):
    """
    Where an employee's account number is allowed to come from.

    Two places hold one: payroll's own :class:`PaymentMethod`, and the bank tab on the
    employee profile (:class:`EmployeeBankInformation`) — which has its own CRUD
    endpoints and its own bulk import, and is where HR actually enters them. Reading
    only the first flagged a fully bankable workforce as having no account numbers,
    and unticked all of them in the advice picker.
    """

    def _bank_profile(self, employee, account_number):
        return EmployeeBankInformation.objects.create(
            employee_id=employee, bank_name='Trust Bank Ltd',
            branch_name='Gulshan', account_number=account_number)

    def test_an_account_on_the_employee_profile_counts(self):
        # ADV003 has no PaymentMethod at all — only profile bank details.
        self._bank_profile(self.no_account, '0021021000555444')

        rows = {row['employee_id']: row
                for row in generation.selection_options(self.run)[0]}
        row = rows['ADV003']

        self.assertEqual(row['account_number'], '0021021000555444')
        self.assertNotIn('NO_ACCOUNT', row['flags'])
        self.assertTrue(row['selectable'], 'was being unticked for no reason')

    def test_the_number_reaches_the_letter_not_just_the_picker(self):
        self._bank_profile(self.no_account, '0021021000555444')

        advice = self._generate()
        by_code = {line.employee_code: line for line in advice.lines.all()}
        self.assertEqual(by_code['ADV003'].account_number, '0021021000555444')
        self.assertEqual(generation.missing_account_numbers(advice), [])

    def test_payrolls_own_record_wins_where_both_exist(self):
        """The more specific statement of how *this* salary is paid."""
        self._bank_profile(self.ho_employee, '9999999999')

        rows = {row['employee_id']: row
                for row in generation.selection_options(self.run)[0]}
        self.assertEqual(rows['ADV001']['account_number'], '0021021000123456')

    def test_a_blank_profile_number_is_not_mistaken_for_one(self):
        self._bank_profile(self.no_account, '')

        rows = {row['employee_id']: row
                for row in generation.selection_options(self.run)[0]}
        self.assertIn('NO_ACCOUNT', rows['ADV003']['flags'])

    def test_a_cash_primary_still_finds_the_profile_account(self):
        """Flagged as non-bank, but the number is there if somebody ticks them."""
        PaymentMethod.objects.create(
            employee=self.no_account, method_type=PaymentMethod.MethodType.CASH,
            is_primary=True, credentials={})
        self._bank_profile(self.no_account, '0021021000555444')

        rows = {row['employee_id']: row
                for row in generation.selection_options(self.run)[0]}
        row = rows['ADV003']
        self.assertEqual(row['account_number'], '0021021000555444')
        self.assertNotIn('NO_ACCOUNT', row['flags'])
        self.assertIn('NON_BANK_METHOD', row['flags'])


class AdviceFollowsApprovalTests(_AdviceFixture):
    """
    With ``bank_advice_follows_approval`` on, an advice keeps to the approved bank/cash
    split, so a bank account added after approval cannot push it past the bank total on
    the approved statement.
    """

    def setUp(self):
        super().setUp()
        # Approved: ADV001 and ADV002 as bank, ADV003 as cash.
        for employee, kind, account in (
                (self.ho_employee, 'BANK', '0021021000123456'),
                (self.site_employee, 'BANK', '0021021000998877'),
                (self.no_account, 'CASH', '')):
            self._approved(employee, kind, account)
        # ... and only then does ADV003 hand in an account.
        EmployeeBankInformation.objects.create(
            employee_id=self.no_account, bank_name='Trust Bank Ltd',
            account_number='0021021000555444')

    def _approved(self, employee, kind, account=''):
        PayrollRecord.objects.filter(payroll_run=self.run, employee=employee).update(
            approved_payment_type=kind, approved_account_number=account,
            approved_bank_name='Trust Bank Ltd' if kind == 'BANK' else '')

    def _switch(self, on=True):
        PayrollDisbursementSettings.objects.update_or_create(
            company=self.company, defaults={'bank_advice_follows_approval': on})

    def _row(self, code):
        return {row['employee_id']: row
                for row in generation.selection_options(self.run)[0]}[code]

    def _accounts(self, advice):
        return dict(advice.lines.values_list('employee_code', 'account_number'))

    def test_off_still_covers_a_later_account(self):
        self.assertTrue(self._row('ADV003')['selectable'])
        self.assertIn('ADV003', self._accounts(self._generate()))

    def test_on_locks_out_someone_approved_as_cash(self):
        self._switch()
        row = self._row('ADV003')
        self.assertEqual(row['flags'], ['APPROVED_AS_CASH'])
        self.assertFalse(row['eligible'])

    def test_on_a_location_totals_the_approved_bank_amount(self):
        self._switch()
        _, locations, _ = generation.selection_options(self.run)
        site = next(entry for entry in locations if entry['id'] == self.site.pk)
        self.assertEqual(site['selectable_total'], '92500.00')

        advice = self._generate(location_ids=[self.site.pk])
        self.assertEqual(advice.total_amount, Decimal('92500.00'))
        self.assertEqual(set(self._accounts(advice)), {'ADV002'})

    def test_on_naming_someone_approved_as_cash_is_refused(self):
        self._switch()
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None, employee_ids=['ADV002', 'ADV003'])
        self.assertIn('approved as cash', str(caught.exception))
        self.assertIn('ADV003', str(caught.exception))
        self.assertFalse(BankAdvice.objects.exists())

    def test_on_a_selection_of_only_cash_says_why(self):
        self._switch()
        self._approved(self.site_employee, 'CASH')
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=[self.site.pk])
        self.assertIn('approved as cash', str(caught.exception))

    def test_on_a_corrected_number_reaches_the_letter(self):
        self._switch()
        method = self.ho_employee.payment_methods.get()
        method.credentials = {**method.credentials, 'account_number': '777'}
        method.save()
        self.assertEqual(self._accounts(self._generate())['ADV001'], '777')

    def test_on_the_approved_number_stands_in_for_a_missing_one(self):
        self._switch()
        self.ho_employee.payment_methods.all().delete()
        self.assertTrue(self._row('ADV001')['selectable'])
        self.assertEqual(self._accounts(self._generate())['ADV001'], '0021021000123456')

    def test_on_the_no_number_placeholder_is_not_an_account(self):
        self._switch()
        self.ho_employee.payment_methods.all().delete()
        self._approved(self.ho_employee, 'BANK', 'Not Available')
        self.assertIn('NO_ACCOUNT', self._row('ADV001')['flags'])
        self.assertNotIn('ADV001', self._accounts(self._generate()))

    def test_on_approved_as_bank_outranks_a_cash_payment_method(self):
        PaymentMethod.objects.create(
            employee=self.no_account, method_type=PaymentMethod.MethodType.CASH,
            is_primary=True, credentials={})
        self._approved(self.no_account, 'BANK', '0021021000555444')
        self.assertIn('NON_BANK_METHOD', self._row('ADV003')['flags'])
        self._switch()
        self.assertTrue(self._row('ADV003')['selectable'])

    def test_on_a_record_with_no_frozen_split_is_judged_as_before(self):
        self._switch()
        self._approved(self.no_account, '')
        self.assertTrue(self._row('ADV003')['selectable'])
        self.assertIn('ADV003', self._accounts(self._generate()))

    def test_the_setting_defaults_off_and_round_trips(self):
        base = '/api/service_payroll/payroll/disbursement-settings/'
        url = f'{base}?company_id={self.company.pk}'
        self.assertIs(self.client.get(url).data['bank_advice_follows_approval'], False)
        saved = self.client.post(
            f'{base}create/',
            {'company': self.company.pk, 'bank_advice_follows_approval': True},
            format='json')
        self.assertEqual(saved.status_code, 201, saved.data)
        self.assertIs(self.client.get(url).data['bank_advice_follows_approval'], True)


class AdviceGenerationWithAmountsTests(_AdviceFixture):
    """A letter raised for a part-payment batch advises the part, not the whole salary."""

    def _codes(self):
        return [self.ho_employee.employee_id, self.site_employee.employee_id]

    def test_named_amounts_become_the_line_amounts(self):
        advice = self._generate(location_ids=None, employee_ids=self._codes(),
                                amounts={self.ho_employee.employee_id: '20000.00'})
        lines = dict(advice.lines.values_list('employee_id', 'amount'))
        self.assertEqual(lines[self.ho_employee.employee_id], Decimal('20000.00'))
        # Not named — advised for everything still owed, as before.
        self.assertEqual(lines[self.site_employee.employee_id], Decimal('92500.00'))

    def test_total_and_words_follow_the_part_amounts(self):
        advice = self._generate(location_ids=None, employee_ids=self._codes(),
                                amounts={self.ho_employee.employee_id: '20000',
                                         self.site_employee.employee_id: '30000.50'})
        self.assertEqual(advice.total_amount, Decimal('50000.50'))
        self.assertIn('Fifty Thousand', advice.amount_in_words)

    def test_an_amount_above_what_is_owed_is_refused(self):
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None, employee_ids=self._codes(),
                           amounts={self.ho_employee.employee_id: '48500.01'})
        self.assertIn(self.ho_employee.employee_id, str(caught.exception))
        self.assertFalse(BankAdvice.objects.exists())

    def test_zero_and_three_decimal_amounts_are_refused(self):
        for bad in ('0', '-5', '100.005', 'abc'):
            with self.subTest(amount=bad), self.assertRaises(ValidationError):
                self._generate(location_ids=None, employee_ids=self._codes(),
                               amounts={self.ho_employee.employee_id: bad})

    def test_an_amount_for_somebody_off_the_schedule_is_refused(self):
        with self.assertRaises(ValidationError) as caught:
            self._generate(location_ids=None,
                           employee_ids=[self.ho_employee.employee_id],
                           amounts={self.site_employee.employee_id: '100.00'})
        self.assertIn(self.site_employee.employee_id, str(caught.exception))

    def test_the_endpoint_accepts_amounts(self):
        # ERP is unreachable in tests; the letter is still raised from the typed bank.
        response = self.client.post(
            '/api/service_payroll/payroll/bank-advice/generate/',
            {'payroll_run_id': self.run.pk, 'employee_ids': self._codes(),
             'bank_name': 'Trust Bank Ltd',
             'amounts': {self.ho_employee.employee_id: '1000.00'}},
            format='json')
        self.assertEqual(response.status_code, 201, response.data)
        line = next(row for row in response.data['lines']
                    if row['employee'] == self.ho_employee.employee_id)
        self.assertEqual(Decimal(line['amount']), Decimal('1000.00'))
        self.assertEqual(Decimal(line['remaining']), Decimal('1000.00'))
        self.assertFalse(line['settled'])

    def test_the_endpoint_refuses_amounts_that_are_not_a_mapping(self):
        response = self.client.post(
            '/api/service_payroll/payroll/bank-advice/generate/',
            {'payroll_run_id': self.run.pk, 'employee_ids': self._codes(),
             'bank_name': 'Trust Bank Ltd', 'amounts': ['1000']},
            format='json')
        self.assertEqual(response.status_code, 400)
