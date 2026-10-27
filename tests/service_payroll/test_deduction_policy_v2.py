"""
Deduction policy v2 — the client's serial — and everything that reads it.

    attendance → TDS → Mess Fooding → other regular → loan → advance

with each family's arrears from earlier payrolls collected immediately before its current
amount. Pinned here:

* the pure staged waterfall (order, latch, carried-before-current, v1 unchanged);
* the engine end to end: arrears raised in one month are filed under their family and
  collected in that family's slot the next month, and a recalculation gives them back;
* the accounting: a carried advance credits the advance receivable exactly once (it used to
  be counted twice and the whole accrual was refused), carried TDS credits tax payable,
  carried mess fooding goes back to the mess;
* the sheet layout every export prints from.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from service_payroll.models import (
    AdvanceRecovery, AttendancePayrollRule, OutstandingDeductions, PayrollRecord, SalaryAdvance,
)
from service_payroll.utils._utils_erp_accounting import utils_payroll_accounting as accounting
from service_payroll.utils.utils_payroll import sheet_layout
from service_payroll.utils.utils_payroll.calculation import families, waterfall
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

from .test_payroll_calculation import PayrollEngineTestCase

D = Decimal


def item(description, amount, line_item_type='MONTHLY-DEDUCTION-January-2025'):
    return {'description': description, 'amount': D(amount), 'line_item_type': line_item_type}


def tax(amount):
    return item('Monthly Tax Deduction From Salary', amount, 'MONTHLY-TAX-January-2025')


class FakeLedger:
    """An ArrearsLedger stand-in: ``{family: amount}`` owed, collected oldest-first."""

    def __init__(self, owed):
        self.owed = dict(owed)
        self.calls = []

    def consume(self, state, line_item_type, families=None, latch=False):
        self.calls.append(tuple(sorted(families)) if families else None)
        collected = []
        for family, amount in list(self.owed.items()):
            if families is not None and family not in families:
                continue
            if state.net_salary <= 0 or amount <= 0:
                continue
            paid = min(amount, state.net_salary)
            if paid < amount and latch:
                state.carry_forward = True
            state.net_salary -= paid
            state.total_deductions += paid
            self.owed[family] = amount - paid
            collected.append(item(f'Outstanding {family}', paid, line_item_type))
        return collected


def run(gross, *, version=2, attendance=(), regular=(), taxes=(), loans=(), advances=(),
        ledger=None):
    return waterfall.run_deduction_waterfall(
        gross=D(gross), attendance_items=list(attendance), regular_items=list(regular),
        tax_items=list(taxes), loan_items=list(loans), advance_items=list(advances),
        ledger=ledger, version=version, outstanding_line_item_type='MONTHLY-OUTSTANDING-X',
    )


class StagedWaterfallTests(SimpleTestCase):

    def test_v2_spends_the_salary_tds_first_then_mess_then_loan_then_advance(self):
        result = run(
            10000,
            regular=[item('Provident Fund', 1000), item('Mess Fooding', 2000)],
            taxes=[tax(3000)],
            loans=[item('Personal Loan', 2000, 'MONTHLY-LOAN-January-2025')],
            advances=[item('Advance Recovery', 1000, 'MONTHLY-ADVANCE-January-2025')],
        )
        self.assertEqual(
            [i['description'] for i in result.ordered],
            ['Monthly Tax Deduction From Salary', 'Mess Fooding', 'Provident Fund',
             'Personal Loan', 'Advance Recovery'],
        )
        self.assertEqual(result.state.net_salary, D('1000'))

    def test_a_salary_exhausted_mid_tds_carries_every_later_family_with_its_family(self):
        result = run(
            2000,
            regular=[item('Mess Fooding', 2000)],
            taxes=[tax(3000)],
            loans=[item('Personal Loan', 500, 'MONTHLY-LOAN-January-2025')],
            advances=[item('Advance Recovery', 400, 'MONTHLY-ADVANCE-January-2025')],
        )
        self.assertEqual(result.tax_paid, D('2000'))
        self.assertEqual(result.state.outstanding, {
            'Outstanding Monthly Tax Deduction From Salary': 1000.0,
            'Outstanding Mess Fooding': 2000.0,
            'Outstanding Personal Loan': 500.0,
            'Outstanding Advance Recovery': 400.0,
        })
        self.assertEqual(result.state.outstanding_families, {
            'Outstanding Monthly Tax Deduction From Salary': 'TAX',
            'Outstanding Mess Fooding': 'MESS',
            'Outstanding Personal Loan': 'LOAN',
            'Outstanding Advance Recovery': 'ADVANCE',
        })

    def test_v2_collects_a_carried_advance_before_the_current_one(self):
        ledger = FakeLedger({'ADVANCE': D('3000')})
        result = run(5000, advances=[item('Advance Recovery', 4000, 'MONTHLY-ADVANCE-January-2025')],
                     ledger=ledger)
        self.assertEqual([i['amount'] for i in result.arrears], [D('3000')])
        self.assertEqual(result.advance[0]['amount'], D('2000'))
        self.assertEqual(result.state.outstanding, {'Outstanding Advance Recovery': 2000.0})
        self.assertEqual(result.state.net_salary, D('0'))

    def test_v1_still_collects_every_arrear_after_the_current_deductions(self):
        ledger = FakeLedger({'ADVANCE': D('3000')})
        result = run(5000, version=1,
                     advances=[item('Advance Recovery', 4000, 'MONTHLY-ADVANCE-January-2025')],
                     ledger=ledger)
        self.assertEqual(result.advance[0]['amount'], D('4000'))
        self.assertEqual([i['amount'] for i in result.arrears], [D('1000')])
        self.assertEqual(ledger.calls, [None])

    def test_v1_keeps_regular_before_tax(self):
        result = run(1000, version=1, regular=[item('Mess Fooding', 800)], taxes=[tax(500)])
        self.assertEqual(result.regular[0]['amount'], D('800'))
        self.assertEqual(result.tax_paid, D('200'))

    def test_a_part_paid_arrear_latches_so_the_current_amount_is_carried_whole(self):
        ledger = FakeLedger({'TAX': D('1500')})
        result = run(1000, taxes=[tax(500)], regular=[item('Mess Fooding', 100)], ledger=ledger)
        self.assertEqual([i['amount'] for i in result.arrears], [D('1000')])
        self.assertEqual(result.tax_paid, D('0'))
        self.assertEqual(result.state.outstanding['Outstanding Monthly Tax Deduction From Salary'], 500.0)
        self.assertEqual(result.state.outstanding['Outstanding Mess Fooding'], 100.0)
        # Nothing else was asked of the ledger once the salary had gone short.
        self.assertEqual(ledger.calls, [('ATTENDANCE',), ('TAX',)])

    def test_a_deduction_that_exactly_exhausts_the_salary_collects_no_later_arrear(self):
        ledger = FakeLedger({'MESS': D('500')})
        result = run(3000, taxes=[tax(3000)], ledger=ledger)
        self.assertEqual(result.arrears, [])
        self.assertEqual(ledger.owed['MESS'], D('500'))

    def test_attendance_is_always_first_and_its_arrears_right_after_it(self):
        ledger = FakeLedger({'ATTENDANCE': D('200'), 'TAX': D('100')})
        result = run(1000, attendance=[item('Late Deduction', 300, 'MONTHLY-ATTENDANCE-LATE-DEDUCTION-January-2025')],
                     taxes=[tax(100)], ledger=ledger)
        self.assertEqual([i['description'] for i in result.ordered],
                         ['Late Deduction', 'Outstanding ATTENDANCE', 'Outstanding TAX',
                          'Monthly Tax Deduction From Salary'])


class ClassifierTests(SimpleTestCase):

    def classifier(self):
        return families.Classifier(loan_names={'Personal Loan'}, deduction_names={'Provident Fund'})

    def test_legacy_keys_are_classified_from_their_description(self):
        c = self.classifier()
        self.assertEqual(c.for_arrears_key('Outstanding Monthly Tax Deduction From Salary'), 'TAX')
        self.assertEqual(c.for_arrears_key('Outstanding Mess Fooding'), 'MESS')
        self.assertEqual(c.for_arrears_key('Outstanding Advance Recovery'), 'ADVANCE')
        self.assertEqual(c.for_arrears_key('Outstanding Personal Loan'), 'LOAN')
        self.assertEqual(
            c.for_arrears_key('Outstanding Personal Loan (adjusted for salary advance #4)'), 'LOAN')
        self.assertEqual(c.for_arrears_key('Outstanding Provident Fund'), 'OTHER_REGULAR')
        self.assertEqual(c.for_arrears_key('Outstanding Late Deduction'), 'ATTENDANCE')
        self.assertEqual(c.for_arrears_key('Outstanding Mystery'), 'UNCLASSIFIED')

    def test_the_recorded_family_and_the_attribution_win_over_the_description(self):
        c = self.classifier()
        self.assertEqual(c.for_arrears_key('Outstanding Mystery', {'Outstanding Mystery': 'LOAN'}), 'LOAN')
        self.assertEqual(c.for_arrears_key(
            'Outstanding Mystery', None,
            {'Outstanding Mystery': [{'source_type': 'ADVANCE', 'source_id': 1, 'amount': 5}]}),
            'ADVANCE')


class EngineV2Tests(PayrollEngineTestCase):
    """The engine, end to end, under deduction policy v2."""

    def _approve(self, run):
        from service_payroll.utils.utils_payroll.utils_payroll_approval import PayrollApprovalUtil
        PayrollApprovalUtil()._process_financial_updates(run)

    def _short_advance_january(self):
        """January: a 29,500 loan installment leaves 500 of a 1,000 advance installment."""
        self._loan(self.employee_a, amount='29500.00', installment='29500.00')
        advance = self._advance(self.employee_a)
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        record = self._calculate(january, self.employee_a)
        self.assertEqual(record.advance_deductions, {'Advance Recovery': 500.0})
        self._approve(january)
        return advance, january

    def test_a_carried_advance_is_filed_under_advance_and_collected_in_its_slot(self):
        advance, january = self._short_advance_january()
        row = OutstandingDeductions.objects.get(employee=self.employee_a, payroll_run=january)
        self.assertEqual(row.outstanding_families, {'Outstanding Advance Recovery': 'ADVANCE'})

        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        record = self._calculate(february, self.employee_a)

        self.assertEqual(record.outstanding_deductions, {'Paid Outstanding Advance Recovery': 500.0})
        carried = families.carried_by_family(record)
        self.assertEqual(carried, {'ADVANCE': {'Paid Outstanding Advance Recovery': 500.0}})
        arrear = record.line_items.get(description='Outstanding Advance Recovery')
        self.assertEqual(arrear.advance_id, advance.pk)

        # The carried advance comes off before February's own installment.
        types = list(record.line_items.order_by('id').values_list('line_item_type', flat=True))
        arrear_index = types.index(arrear.line_item_type)
        advance_index = next(i for i, t in enumerate(types) if t.startswith('MONTHLY-ADVANCE-'))
        self.assertLess(arrear_index, advance_index)

    def test_the_accrual_credits_a_carried_advance_once_and_balances(self):
        advance, _january = self._short_advance_january()
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        record = self._calculate(february, self.employee_a)
        self._approve(february)

        recovered = sum(r.amount_recovered for r in AdvanceRecovery.objects.filter(payroll_record=record))
        payload = accounting.build_accrual_payload(february)  # used to raise "do not add up"
        row = payload['employees'][0]
        self.assertEqual(D(row['advance_recovery']), recovered)
        self.assertEqual(D(row['advance_recovery_carried']), D('500.00'))
        self.assertFalse([d for d in row['deductions'] if 'Advance' in d['label']])

        credits = (D(row['net_salary']) + D(row['tax']) + D(row['loan_principal'])
                   + D(row['loan_interest']) + D(row['advance_recovery'])
                   + sum((D(d['amount']) for d in row['deductions']), D('0')))
        self.assertEqual(credits, D(row['base_salary']) + D(row['overtime']) + D(row['bonus'])
                         + sum((D(a['amount']) for a in row['allowances']), D('0')))

        advance.refresh_from_db()
        # 500 in January; in February the 500 carried, then the installment less what was
        # already owed as arrears (500) - one installment's worth, never two.
        self.assertEqual(advance.total_recovered, D('1500.00'))

    def test_carried_tds_credits_tax_payable(self):
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        record = self._calculate(january, self.employee_a)
        OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=january, payroll_record=record,
            total_outstanding=D('700'),
            outstanding={'Outstanding Monthly Tax Deduction From Salary': 700.0},
        )
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        feb_record = self._calculate(february, self.employee_a)
        self.assertEqual(families.carried_totals(feb_record), {'TAX': D('700')})

        row = accounting.build_accrual_payload(february)['employees'][0]
        self.assertEqual(D(row['tax']), D('700.00'))
        self.assertEqual(D(row['tax_carried']), D('700.00'))
        self.assertEqual(row['deductions'], [])

    def test_carried_mess_fooding_keeps_the_mess_sentinel(self):
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        record = self._calculate(january, self.employee_a)
        OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=january, payroll_record=record,
            total_outstanding=D('900'), outstanding={'Outstanding Mess Fooding': 900.0},
        )
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        self._calculate(february, self.employee_a)

        row = accounting.build_accrual_payload(february)['employees'][0]
        mess = [d for d in row['deductions'] if d['component_ref_id'] == accounting.MESS_FOODING_REF_ID]
        self.assertEqual(sum((D(d['amount']) for d in mess), D('0')), D('900.00'))
        self.assertTrue(all(d.get('carried') for d in mess))

    def test_recalculating_gives_the_arrears_back_and_takes_them_again(self):
        self._short_advance_january()
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        first = self._calculate(february, self.employee_a)
        first_net = first.net_salary

        PayrollUtils._reset_calculation_state(february, employees=[self.employee_a])
        row = OutstandingDeductions.objects.get(employee=self.employee_a, payroll_run__run_name='Jan')
        self.assertEqual(row.outstanding['Outstanding Advance Recovery'], 500.0)

        second = self._calculate(february, self.employee_a)
        self.assertEqual(second.net_salary, first_net)
        self.assertEqual(second.outstanding_deductions, first.outstanding_deductions)

    def test_a_sheet_save_gives_the_same_record_as_the_calculation(self):
        self._short_advance_january()
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        # The save path reads the run's own flags; the helper passes them explicitly.
        february.status = 'CALCULATED'
        february.include_loans = True
        february.include_advances = True
        february.save(update_fields=['status', 'include_loans', 'include_advances'])
        record = self._calculate(february, self.employee_a)
        before = (record.net_salary, dict(record.outstanding_deductions),
                  dict(record.advance_deductions), dict(record.loan_deductions))

        from service_payroll.serializers import PayrollRecordSerializer
        data = dict(PayrollRecordSerializer(record).data)
        saved = PayrollUtils.update_payroll_record_calculation(data)
        after = (saved.net_salary, dict(saved.outstanding_deductions),
                 dict(saved.advance_deductions), dict(saved.loan_deductions))
        self.assertEqual(after, before)

    def test_a_policy_v1_run_keeps_the_old_order_when_edited(self):
        self._short_advance_january()
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        february.deduction_policy_version = 1
        february.status = 'CALCULATED'
        february.save(update_fields=['deduction_policy_version', 'status'])
        record = self._calculate(february, self.employee_a)
        types = list(record.line_items.order_by('id').values_list('line_item_type', flat=True))
        # v1: the arrear is the last deduction.
        self.assertTrue(types[-1].startswith('MONTHLY-OUTSTANDING-'))


class UnrecordedDeductionTests(PayrollEngineTestCase):
    """A company that prices unrecorded days below 100% sees them in the Unrecorded
    deduction column. The fixture records no attendance, so every working day is unrecorded."""

    def test_unrecorded_days_priced_below_full_pay_show_in_the_unrecorded_column(self):
        AttendancePayrollRule.objects.filter(company=self.company, status='unrecorded').update(
            pay_percentage=Decimal('0'))
        if not AttendancePayrollRule.objects.filter(company=self.company, status='unrecorded').exists():
            from service_payroll.utils.utils_payroll import attendance_rules
            attendance_rules.ensure_default_rules(self.company, self.settings)
            AttendancePayrollRule.objects.filter(company=self.company, status='unrecorded').update(
                pay_percentage=Decimal('0'))

        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        record = self._calculate(run, self.employee_a)
        self.assertGreater(record.days_unrecorded, 0)

        values = sheet_layout.sheet_values(record)
        self.assertGreater(values['att_unrecorded'], 0)
        # The sheet identity holds whatever the basis.
        self.assertEqual(
            values['monthly_salary'] + values['total_benefits']
            - values['att_absent'] - values['att_late'] - values['att_unrecorded'] - values['att_other'],
            values['gross_salary'],
        )


class SheetLayoutTests(PayrollEngineTestCase):

    def _rows(self):
        self._loan(self.employee_a, amount='29500.00', installment='29500.00')
        self._advance(self.employee_a)
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        self._calculate(january, self.employee_a)
        from service_payroll.utils.utils_payroll.utils_payroll_approval import PayrollApprovalUtil
        PayrollApprovalUtil()._process_financial_updates(january)
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        record = self._calculate(february, self.employee_a)
        return record, [{'S/N': 1, 'EMP.ID': 'EMP-A', '_sheet': sheet_layout.sheet_values(record)}]

    def test_the_columns_run_in_the_clients_order(self):
        _record, rows = self._rows()
        columns = sheet_layout.sheet_columns(rows)
        labels = [(c.group, c.label, c.sub) for c in columns]
        index = {(c.group, c.label, c.sub): i for i, c in enumerate(columns)}
        order = [
            ('Benefits', 'Total Benefits', None),
            (None, 'Monthly Salary', None),
            ('Attendance', 'Work Days', None),
            ('Attendance', 'Unrecorded', None),
            ('Attendance', 'Absent', None),
            ('Absent/Late Deduction', 'Absent', None),
            ('Absent/Late Deduction', 'Late', None),
            ('Absent/Late Deduction', 'Unrecorded', None),
            (None, 'Gross Salary', None),
            ('Other Deductions', 'TDS', 'Carried'),
            ('Other Deductions', 'TDS', 'Current'),
            ('Other Deductions', 'Mess Fooding', 'Carried'),
            ('Other Deductions', 'Mess Fooding', 'Current'),
            ('Other Deductions', 'Loan', 'Carried'),
            ('Other Deductions', 'Loan', 'Current'),
            ('Other Deductions', 'Advance', 'Carried'),
            ('Other Deductions', 'Advance', 'Current'),
            ('Other Deductions', 'Total', None),
            (None, 'Net Payable', None),
            (None, 'Remarks', None),
        ]
        positions = [index[key] for key in order]
        self.assertEqual(positions, sorted(positions), labels)
        self.assertNotIn('Gross Pay', [c.label for c in columns])

    def test_carried_and_current_advance_are_separate_and_the_total_adds_up(self):
        record, rows = self._rows()
        values = rows[0]['_sheet']
        self.assertEqual(values['deductions']['ADVANCE:carried'], D('500'))
        self.assertEqual(values['deductions']['ADVANCE:current'],
                         D(str(sum(record.advance_deductions.values()))))
        attendance = sum((D(str(v)) for v in record.attendance_deductions.values()), D('0'))
        self.assertEqual(values['deduction_total'], D(str(record.total_deductions)) - attendance)
        self.assertEqual(values['gross_salary'] - values['deduction_total'], values['net_payable'])

    def test_the_three_header_rows_put_carried_and_current_under_their_family(self):
        _record, rows = self._rows()
        columns = sheet_layout.sheet_columns(rows)
        header, spans = sheet_layout.header_layout(columns)
        i = next(k for k, c in enumerate(columns) if c.key == 'ded:ADVANCE:carried')
        self.assertEqual(header[1][i], 'Advance')
        self.assertEqual((header[2][i], header[2][i + 1]), ('Carried', 'Current'))
        self.assertIn((i, 1, i + 1, 1), spans)
        monthly = next(k for k, c in enumerate(columns) if c.key == 'monthly_salary')
        self.assertIn((monthly, 0, monthly, 2), spans)

    def test_the_export_shows_one_figure_per_family_and_advance_takes_the_carried(self):
        _record, rows = self._rows()
        columns = sheet_layout.sheet_columns(rows, compact=True)
        labels = [c.label for c in columns]
        self.assertIn('Emp.ID', labels)
        self.assertNotIn('EMP.ID', labels)
        self.assertEqual(next(c.label for c in columns if c.key == 'total_benefits'), 'Total')
        self.assertFalse([c for c in columns if c.sub])
        deduction_labels = [c.label for c in columns if c.group == 'Other Deductions']
        self.assertEqual(deduction_labels, ['TDS', 'Mess Fooding', 'Loan', 'Advance', 'Total Adjustment'])

        values = rows[0]['_sheet']['deductions']
        advance = next(c for c in columns if c.group == 'Other Deductions' and c.label == 'Advance')
        carried = sum((v for k, v in values.items() if k.endswith(':carried')), D('0'))
        self.assertEqual(advance.value(rows[0]), values['ADVANCE:current'] + carried)
        self.assertGreaterEqual(carried, D('500'))
        shown = sum((c.value(rows[0]) for c in columns
                     if c.group == 'Other Deductions' and c.key != 'deduction_total'), D('0'))
        self.assertEqual(shown, rows[0]['_sheet']['deduction_total'])


    def test_only_the_pdf_abbreviates_leave_types(self):
        rows = [{'_sheet': {'leave': {'Casual Leave': 2}}}]
        def leave_labels(**kwargs):
            return [c.label for c in sheet_layout.sheet_columns(rows, compact=True, **kwargs)
                    if c.group == 'Leave']
        self.assertEqual(leave_labels(), ['Casual Leave'])
        self.assertEqual(leave_labels(short_leave=True), ['C.L'])

    def test_leave_types_are_abbreviated(self):
        self.assertEqual(
            sheet_layout.leave_abbreviations(['Casual Leave', 'Special Leave', 'Unspecified Leave']),
            {'Casual Leave': 'C.L', 'Special Leave': 'S.L', 'Unspecified Leave': 'U.L'})
        self.assertEqual(
            sheet_layout.leave_abbreviations(['Sick Leave', 'Special Leave']),
            {'Sick Leave': 'Si.L', 'Special Leave': 'Sp.L'})

    def test_the_summary_lists_tds_first_and_advance_once(self):
        _record, rows = self._rows()
        summary = sheet_layout.SummaryAccumulator()
        summary.add('Site A', rows[0]['_sheet'])
        lines, formulas = summary.rows(['Site A'])
        labels = [label for label, _values, _total in lines]
        self.assertLess(labels.index('Less: TDS'), labels.index('Less: Mess Fooding'))
        self.assertLess(labels.index('Less: Loan'), labels.index('Less: Advance'))
        self.assertNotIn('Less: Carried Advance', labels)
        self.assertIn('Less: Unrecorded Deduction', labels)
        values = {label: v['Site A'] for label, v, _t in lines}
        # Each "Less:" row is the compact table's column for the same family.
        sheet = rows[0]['_sheet']
        deduction_cols = sheet_layout.deduction_columns([sheet['deductions']])
        for _key, label, value in sheet_layout.compact_deduction_columns(deduction_cols):
            self.assertEqual(values[f'Less: {label}'], value(sheet['deductions']))
        gross = (values['Monthly Salary'] + values['Add: Total Benefits']
                 - sum(values[l] for l in formulas['Total Gross Salary'][1]))
        self.assertEqual(gross, values['Total Gross Salary'])
        payable = values['Total Gross Salary'] - sum(values[l] for l in formulas['Total Salary Payable'][1])
        self.assertEqual(payable, values['Total Salary Payable'])
