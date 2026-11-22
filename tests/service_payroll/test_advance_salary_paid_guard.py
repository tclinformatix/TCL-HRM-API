"""
A salary advance against a period whose salary has already been disbursed.

The fixture's June 2026 run is APPROVED and ADV001 is owed 48,500. Once that salary is paid,
an advance for June has nothing left to be ahead of, so these cases pin that it can be
neither approved (HRM's answer to ERP's pre-approval check) nor disbursed (single or batch).
"""

from decimal import Decimal

from rest_framework import status

from service_payroll.models import AdvanceDisbursement, SalaryAdvance
from service_payroll.utils.utils_salary_advance.utils_salary_advance_disbursement import (
    AdvanceDisbursementUtils,
)
from service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler import (
    SalaryAdvanceSignatoryHandler,
)

from .test_emergency_advance_payout import _EmergencyFixture

PRECHECK = '/api/sync_provider/signatory-approval-precheck/'


class _AdvanceFixture(_EmergencyFixture):

    def _advance(self, status_value, period=None, employee=None):
        return SalaryAdvance.objects.create(
            employee=employee or self.ho_employee, advance_amount=Decimal('10000.00'),
            advance_date=self.period.start_date,
            recovery_start_period=period or self.period, recovery_installments=1,
            installment_amount=Decimal('10000.00'), remaining_balance=Decimal('10000.00'),
            status=status_value,
        )


class ApprovalRefusalTests(_AdvanceFixture):

    def test_a_pending_advance_is_approvable_while_the_salary_is_unpaid(self):
        advance = self._advance('PENDING')
        self.assertIsNone(SalaryAdvanceSignatoryHandler().approval_refusal(advance.pk))

    def test_a_pending_advance_is_refused_once_the_salary_is_paid(self):
        advance = self._advance('PENDING')
        self._pay(['ADV001'])
        reason = SalaryAdvanceSignatoryHandler().approval_refusal(advance.pk)
        self.assertIn('already been disbursed', reason)
        self.assertIn('June 2026', reason)

    def test_a_part_paid_salary_does_not_refuse(self):
        advance = self._advance('PENDING')
        self._pay(['ADV001'], {'ADV001': '20000'})
        self.assertIsNone(SalaryAdvanceSignatoryHandler().approval_refusal(advance.pk))

    def test_another_employees_paid_salary_does_not_refuse(self):
        advance = self._advance('PENDING', employee=self.site_employee)
        self._pay(['ADV001'])
        self.assertIsNone(SalaryAdvanceSignatoryHandler().approval_refusal(advance.pk))

    def test_an_advance_for_a_later_period_is_not_refused(self):
        advance = self._advance('PENDING', period=self.october)
        self._pay(['ADV001'])
        self.assertIsNone(SalaryAdvanceSignatoryHandler().approval_refusal(advance.pk))


class PrecheckEndpointTests(_AdvanceFixture):

    def setUp(self):
        super().setUp()
        # The endpoint is service-to-service; authentication is not what is under test.
        from signatory_bridge.views import SignatoryApprovalPrecheckView
        self._auth = (SignatoryApprovalPrecheckView.authentication_classes,
                      SignatoryApprovalPrecheckView.permission_classes)
        SignatoryApprovalPrecheckView.authentication_classes = []
        SignatoryApprovalPrecheckView.permission_classes = []
        self.addCleanup(self._restore_auth)

    def _restore_auth(self):
        from signatory_bridge.views import SignatoryApprovalPrecheckView
        (SignatoryApprovalPrecheckView.authentication_classes,
         SignatoryApprovalPrecheckView.permission_classes) = self._auth

    def _ask(self, task_type, hrm_object_id):
        return self.client.post(PRECHECK, {'task_type': task_type,
                                           'hrm_object_id': hrm_object_id}, format='json')

    def test_a_paid_salary_is_refused_with_its_reason(self):
        advance = self._advance('PENDING')
        self._pay(['ADV001'])
        response = self._ask('salary_advance', advance.pk)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertFalse(response.data['allowed'])
        self.assertIn('already been disbursed', response.data['reason'])

    def test_an_unpaid_salary_is_allowed(self):
        advance = self._advance('PENDING')
        response = self._ask('salary_advance', advance.pk)
        self.assertEqual(response.data, {'allowed': True, 'reason': ''})

    def test_a_task_type_without_a_handler_is_allowed(self):
        response = self._ask('no_such_task', '1')
        self.assertTrue(response.data['allowed'])


class DisbursementRefusalTests(_AdvanceFixture):

    def test_an_approved_advance_is_disbursable_before_its_payroll_is_approved(self):
        self.run.status = 'FINALIZED'
        self.run.save(update_fields=['status'])
        advance = self._advance('APPROVED')
        AdvanceDisbursementUtils(None).assert_disbursable(advance)

    def test_once_its_payroll_is_approved_it_must_be_converted_instead(self):
        from rest_framework.exceptions import ValidationError
        advance = self._advance('APPROVED')  # the fixture's June run is APPROVED, unpaid
        with self.assertRaisesMessage(ValidationError, 'Convert it to a salary payment'):
            AdvanceDisbursementUtils(None).assert_disbursable(advance)

    def test_disbursing_after_the_salary_is_paid_is_refused(self):
        advance = self._advance('APPROVED')
        self._pay(['ADV001'])
        response = self.client.post(
            f'/api/service_payroll/salary-advances/{advance.pk}/disburse/',
            {'company_id': self.company.pk, 'payment_method': 'BANK'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('already been disbursed', response.data['error'])
        self.assertFalse(AdvanceDisbursement.objects.filter(advance=advance).exists())
        advance.refresh_from_db()
        self.assertEqual(advance.status, 'APPROVED')

    def test_a_batch_containing_one_is_refused_whole(self):
        paid = self._advance('APPROVED')
        unpaid = self._advance('APPROVED', employee=self.site_employee)
        self._pay(['ADV001'])
        response = self.client.post(
            '/api/service_payroll/salary-advances/disburse-batch/',
            {'company_id': self.company.pk, 'payment_method': 'BANK',
             'items': [{'id': paid.pk}, {'id': unpaid.pk}]}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('already been disbursed', response.data['error'])
        self.assertFalse(AdvanceDisbursement.objects.exists())
