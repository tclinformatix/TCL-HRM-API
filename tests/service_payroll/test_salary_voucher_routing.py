from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from service_payroll.models import ERPVoucherReference
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import as_link
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils


class SalaryVoucherRoutingTests(SimpleTestCase):
    def setUp(self):
        self.utils = object.__new__(PayrollUtils)
        self.utils.request = SimpleNamespace(
            user=SimpleNamespace(username='EMP-A')
        )
        self.run = SimpleNamespace(
            pk=15, company=SimpleNamespace(pk=7)
        )
        self.records = [
            SimpleNamespace(employee=SimpleNamespace(employee_id=code))
            for code in ('A', 'B', 'C')
        ]

    def post(self, rows):
        rows = [{'net_salary': '100', **row} for row in rows]
        payload = {
            'batch_seq': 'abc123', 'payroll_run_id': '15',
            'payment_date': '2026-09-24', 'employees': rows,
        }
        with (
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction.build_instruction'),
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_payroll_accounting.build_disbursement_payload', return_value=payload),
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client.ERPAccountingClient') as client,
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_voucher_reference.record_posted') as recorded,
            mock.patch.object(self.utils, '_stamp_payment_method') as stamped,
        ):
            client.return_value.post_disbursement.side_effect = lambda p: {
                'voucher_no': p['batch_seq']
            }
            result = self.utils._post_disbursement_to_erp(
                self.run, self.records[:len(rows)], '2026-09-24'
            )
            return result, client.return_value.post_disbursement.call_args_list, recorded.call_args_list, stamped.call_args_list

    def test_mixed_methods_get_separate_vouchers_and_record_links(self):
        rows = [
            {'employee_id': 'A', 'payment_method': 'CHEQUE'},
            {'employee_id': 'B', 'payment_method': 'BANK'},
            {'employee_id': 'C', 'payment_method': 'CASH'},
        ]
        result, sent, recorded, stamped = self.post(rows)
        self.assertEqual(
            [call.args[0]['batch_seq'] for call in sent],
            ['abc123-bank', 'abc123-cash', 'abc123-cheque'],
        )
        self.assertEqual(
            [[row['employee_id'] for row in call.args[0]['employees']] for call in sent],
            [['B'], ['C'], ['A']],
        )
        self.assertEqual(
            [call.kwargs['source_id'] for call in recorded],
            ['15:abc123-bank', '15:abc123-cash', '15:abc123-cheque'],
        )
        self.assertEqual(
            [[record.employee.employee_id for record in call.args[0]] for call in stamped],
            [['B'], ['C'], ['A']],
        )
        self.assertEqual(len(result), 3)

    def test_zero_pay_does_not_create_an_empty_method_voucher(self):
        rows = [
            {'employee_id': 'A', 'payment_method': 'CASH', 'net_salary': '0'},
            {'employee_id': 'B', 'payment_method': 'BANK', 'net_salary': '100'},
        ]
        # Build the payload directly because the helper supplies a default salary.
        with (
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction.build_instruction'),
            mock.patch(
                'service_payroll.utils._utils_erp_accounting.utils_payroll_accounting.build_disbursement_payload',
                return_value={'batch_seq': 'abc123', 'employees': rows},
            ),
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client.ERPAccountingClient') as client,
            mock.patch('service_payroll.utils._utils_erp_accounting.utils_voucher_reference.record_posted'),
            mock.patch.object(self.utils, '_stamp_payment_method'),
        ):
            client.return_value.post_disbursement.return_value = {'voucher_no': 'BANK-1'}
            self.utils._post_disbursement_to_erp(
                self.run, self.records[:2], '2026-09-24'
            )
            self.assertEqual(client.return_value.post_disbursement.call_count, 1)
            self.assertEqual(
                client.return_value.post_disbursement.call_args.args[0]['employees'],
                [rows[1]],
            )
            self.assertEqual(self.records[0].payment_method, 'CASH')

    def test_single_method_keeps_the_existing_batch_key(self):
        result, sent, recorded, stamped = self.post([
            {'employee_id': 'A', 'payment_method': 'BANK'},
        ])
        self.assertEqual(sent[0].args[0]['batch_seq'], 'abc123')
        self.assertEqual(recorded[0].kwargs['source_id'], '15:abc123')
        self.assertEqual(stamped[0].args[1]['batch_seq'], 'abc123')
        self.assertEqual(result['voucher_no'], 'abc123')



class SalaryVoucherLinkTests(SimpleTestCase):
    def test_method_is_exposed_for_split_vouchers_only(self):
        base = dict(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            voucher_no='CPV-2027-000001', journal_entry_id='entry-1',
            status=ERPVoucherReference.STATUS_SUBMITTED, amount=100,
            posted_at=None, last_error='', attempts=1,
        )
        split = SimpleNamespace(**base, source_id='15:abc123-cash')
        original = SimpleNamespace(**base, source_id='15:abc123')
        self.assertEqual(as_link(split)['payment_method'], 'CASH')
        self.assertIsNone(as_link(original)['payment_method'])
