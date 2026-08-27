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

from django.core.exceptions import ValidationError
from django.test import TestCase

from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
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


class _AdviceFixture(TestCase):
    """A two-location run with one unpayable employee in it."""

    def setUp(self):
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
        # No account number on file — must still appear, flagged.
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
        self.assertEqual(len(codes), 3)

    def test_total_and_words_match_the_schedule(self):
        advice = self._generate()
        self.assertEqual(advice.total_amount, Decimal('179900.00'))
        self.assertEqual(
            advice.amount_in_words,
            'Taka One Lakh Seventy Nine Thousand Nine Hundred Only')

    def test_location_filter_uses_salary_location(self):
        advice = self._generate(location_ids=[self.site.pk])
        codes = set(advice.lines.values_list('employee_code', flat=True))
        self.assertEqual(codes, {'ADV002', 'ADV003'})
        self.assertEqual(advice.location_names(), ['Mirpur Site Project'])

    def test_locations_recorded_from_the_schedule_not_the_request(self):
        """A location that matched nobody must not appear on the cover page."""
        empty = CompanyLocation.objects.create(
            company=self.company, name='Chattogram Depot', short_name='CTG',
            location_type='SITE', address_line1='Agrabad', city='Chattogram',
            country='BD')
        advice = self._generate(location_ids=[self.head_office.pk, empty.pk])
        self.assertEqual(advice.location_names(), ['Head Office'])

    def test_account_numbers_are_snapshotted_and_gaps_reported(self):
        advice = self._generate()
        by_code = {line.employee_code: line for line in advice.lines.all()}
        self.assertEqual(by_code['ADV001'].account_number, '0021021000123456')
        self.assertEqual(by_code['ADV003'].account_number, '')
        missing = generation.missing_account_numbers(advice)
        self.assertEqual([line.employee_code for line in missing], ['ADV003'])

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
        self.assertEqual(preview['employee_count'], 3)

    def test_body_resolves_the_figures_it_quotes(self):
        renderer, advice = self._renderer()
        body = next(block for block in renderer.resolve()
                    if block['type'] == 'body')
        self.assertIn('1,79,900.00', body['rendered'])
        self.assertIn('Seventy Nine Thousand', body['rendered'])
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
        self.assertIn('179,900.00', body['rendered'])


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
