"""
Column placement in the re-uploadable payroll sheet export.

``_export_hierarchical_excel`` routes every column into a section by *name* — exact matches,
prefixes, and substring keyword tests — and then calls ``df.reindex(columns=ordered_columns)``.
That combination has two failure modes, both silent and both shipped:

* a column nobody placed is **dropped** from the sheet entirely, and
* a column two sections both claim is **duplicated**, which is how a carried-forward
  ``Outstanding Personal Loan`` came to be listed inside the deduction block as though it had
  been deducted, and then again in its own section.

There was no test of any kind over this function. These pin the order, which is also the
contract the re-upload path reads back.
"""

from decimal import Decimal
from types import SimpleNamespace

import io

import pandas as pd
from django.test import TestCase

from service_payroll.utils.utils_payroll.calculation.outstanding import ARREARS_OWED_PREFIX
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils


def _columns_of(response):
    """The sheet's columns, in the order a reader sees them."""
    raw = response.content if hasattr(response, 'content') else b''.join(response)
    return list(pd.read_excel(io.BytesIO(raw)).columns)


class SheetExportColumnOrderTests(TestCase):
    """Driven directly: the ordering is pure and needs no run, records or request."""

    def setUp(self):
        # `_export_hierarchical_excel` touches nothing on self beyond what the ordering
        # needs, so a bare instance is enough and keeps the test about column placement.
        self.util = PayrollUtils.__new__(PayrollUtils)
        self.util.request = SimpleNamespace(user=None, query_params={})

    def _row(self, **overrides):
        row = {
            'S/N': 1,
            'Employee ID': 'EMP-A',
            'Name': 'Tester',
            'Gross Salary': 150000,
            'Total Days': 31,
            'Work Days': 26,
            'Total Benefits': 0,
            'Gross Pay': 150000,
            'Unrecorded Deduction': 130000,
            'Total Income': 20000,
            f'{ARREARS_OWED_PREFIX}Outstanding Advance Recovery': 670555,
            f'{ARREARS_OWED_PREFIX}Outstanding Personal Loan': 248500,
            'Personal Loan': 11500,
            'Monthly Tax': 8500,
            'Adjust': 0,
            'Total Deductions': 20000,
            'Net Wages': 0,
            'Outstanding Personal Loan': 737000,
            'Total Outstanding': 737000,
            'Remarks': '',
        }
        row.update(overrides)
        return row

    def _export(self, rows=None):
        return self.util._export_hierarchical_excel(rows or [self._row()], 'test-sheet')

    def test_the_owed_columns_sit_between_total_income_and_the_deductions(self):
        """"You owed this coming in, here is what we could take" — in that reading order."""
        columns = _columns_of(self._export())

        owed = [c for c in columns if c.startswith(ARREARS_OWED_PREFIX)]
        self.assertEqual(len(owed), 2, columns)
        self.assertGreater(columns.index(owed[0]), columns.index('Total Income'))
        self.assertLess(columns.index(owed[-1]), columns.index('Personal Loan'))

    def test_the_owed_columns_are_outside_the_span_that_makes_up_the_total(self):
        """The sibling Excel builder sums this span as a spreadsheet *range*, so anything
        physically inside it is added up whether it is a deduction or not."""
        columns = _columns_of(self._export())

        first_deduction = min(columns.index('Personal Loan'), columns.index('Monthly Tax'))
        span = columns[first_deduction:columns.index('Adjust') + 1]

        self.assertFalse([c for c in span if c.startswith(ARREARS_OWED_PREFIX)], span)

    def test_a_carried_forward_column_appears_exactly_once(self):
        """'Outstanding Personal Loan' contains "loan", so the deduction section's keyword
        test claimed it as well as its own section — and its "already placed" guard could not
        help, because the carried-forward section is ordered afterwards."""
        columns = _columns_of(self._export())

        self.assertEqual(columns.count('Outstanding Personal Loan'), 1, columns)
        self.assertFalse([c for c in columns if str(c).endswith('.1')], columns)
        self.assertGreater(
            columns.index('Outstanding Personal Loan'), columns.index('Net Wages'),
        )

    def test_a_carried_forward_column_is_not_listed_as_a_deduction(self):
        columns = _columns_of(self._export())

        first_deduction = min(columns.index('Personal Loan'), columns.index('Monthly Tax'))
        span = columns[first_deduction:columns.index('Adjust') + 1]

        self.assertNotIn('Outstanding Personal Loan', span)

    def test_every_column_survives_the_reindex(self):
        """A column no section places is dropped without a word, so absence is the bug."""
        row = self._row()
        columns = _columns_of(self._export([row]))

        self.assertFalse(set(row) - set(columns), 'columns silently dropped')

    def test_the_owed_columns_are_never_taken_back_from_the_sheet(self):
        """They are a balance carried in from an earlier period. A sheet edited and
        re-uploaded must not be able to write one."""
        response = self._export()
        raw = response.content if hasattr(response, 'content') else b''.join(response)

        from openpyxl import load_workbook
        sheet = load_workbook(io.BytesIO(raw))['Payroll Data']
        locked = {
            sheet.cell(row=1, column=idx).value
            for idx in range(1, sheet.max_column + 1)
            if sheet.cell(row=2, column=idx).protection.locked
        }

        self.assertTrue(
            {c for c in locked if c and str(c).startswith(ARREARS_OWED_PREFIX)},
            f'owed columns must be locked; locked columns were {locked}',
        )
