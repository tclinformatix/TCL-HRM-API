"""
Payroll run simulation must calculate exactly what a real run would, and persist nothing.

The calculation it reuses writes as it goes and pays down existing arrears rows in place, so
"nothing persisted" is checked against every table the calculation touches — including rows
that existed before the simulation and that it modifies inside its rolled-back transaction.
"""
from decimal import Decimal
from unittest.mock import patch

from rest_framework.exceptions import ValidationError

from service_payroll.models import (
    LoanRepayment, OutstandingDeductions, OutstandingDeductionsSystemGenerated, PayrollLineItem,
    PayrollLineItemSystemGenerated, PayrollRecord, PayrollRecordSystemGenerated, PayrollRun,
    PayrollRunSimulation, PayrollRunSimulationRecord, TaxDetails,
)
from service_payroll.utils.utils_payroll.simulation import PayrollSimulationUtils
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from system_manager.utils.private_user_data import PrivateUserData

from .test_payroll_calculation import PayrollEngineTestCase

OPTIONS = {
    'include_overtime': False,
    'include_bonuses': False,
    'include_loans': True,
    'include_advances': True,
    'allowance_taxable': False,
    'overtime_taxable': False,
    'bonus_taxable': False,
}

PERSISTED_MODELS = (
    PayrollRun, PayrollRecord, PayrollRecordSystemGenerated, PayrollLineItem,
    PayrollLineItemSystemGenerated, OutstandingDeductions, OutstandingDeductionsSystemGenerated,
    LoanRepayment, TaxDetails, PayrollRunSimulation, PayrollRunSimulationRecord,
)


def _request(data=None, query_params=None):
    request = type('Request', (), {})()
    request.data = data or {}
    request.query_params = query_params or {}
    request.user = type(
        'User', (),
        {'username': 'tester', 'is_superuser': True, 'is_authenticated': True},
    )()
    return request


class PayrollRunSimulationTests(PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        # can_action reads the caller's company scope from the auth layer, which this
        # engine-level test does not stand up.
        permission = patch.object(PrivateUserData, 'can_action', return_value=True)
        permission.start()
        self.addCleanup(permission.stop)

        # Something for the waterfall to do: a loan instalment, and arrears an earlier
        # run carried forward, which the calculation pays down in place.
        self.loan = self._loan(self.employee_a)
        earlier_run = self._payroll_run(self.period_dec, [self.location_a], [self.employee_a], 'December')
        earlier_record = PayrollRecord.objects.create(payroll_run=earlier_run, employee=self.employee_a)
        self.arrears = OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=earlier_run, payroll_record=earlier_record,
            total_outstanding=Decimal('4000.00'),
            outstanding={'Outstanding Mess Fooding': 4000.0},
        )

    def _payload(self, **extra):
        return {
            'company': self.company.pk,
            'pay_period': self.period_jan.pk,
            'location': [self.location_a.pk, self.location_b.pk],
            'employees': [self.employee_a.pk, self.employee_b.pk],
            **OPTIONS,
            **extra,
        }

    def _simulate(self, **extra):
        return PayrollSimulationUtils(_request(self._payload(**extra))).simulate()

    def _counts(self):
        return {model.__name__: model.objects.count() for model in PERSISTED_MODELS}

    def test_simulating_persists_nothing(self):
        before = self._counts()

        result = self._simulate()

        self.assertEqual(result['summary']['total_employees'], 2)
        self.assertEqual(self._counts(), before)
        # Rows that existed before and that the calculation modified are restored too.
        self.arrears.refresh_from_db()
        self.assertEqual(self.arrears.total_outstanding, Decimal('4000.00'))
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.remaining_balance, Decimal('12000.00'))

    def test_simulated_pay_matches_a_real_calculation(self):
        simulated = {
            record['employee_id_display']: record for record in self._simulate()['records']
        }

        run = self._payroll_run(
            self.period_jan, [self.location_a, self.location_b],
            [self.employee_a, self.employee_b], 'Real',
        )
        PayrollUtils(_request(OPTIONS)).calculate_payroll_run(run.pk)

        for record in PayrollRecord.objects.filter(payroll_run=run):
            row = simulated[record.employee_id]
            self.assertEqual(Decimal(row['gross_salary']), record.gross_salary)
            self.assertEqual(Decimal(row['total_deductions']), record.total_deductions)
            self.assertEqual(Decimal(row['net_salary']), record.net_salary)
        # The loan and the arrears were actually applied, so the comparison means something.
        employee_a = simulated[self.employee_a.pk]
        self.assertEqual(Decimal(employee_a['net_salary']), Decimal('25000.00'))

    def test_saving_writes_only_the_simulation(self):
        before = self._counts()

        simulation, totals_changed = PayrollSimulationUtils(
            _request(self._payload(name='Jan what-if', notes='before increments')),
        ).save()

        after = self._counts()
        self.assertEqual(after.pop('PayrollRunSimulation'), before.pop('PayrollRunSimulation') + 1)
        self.assertEqual(after.pop('PayrollRunSimulationRecord'),
                         before.pop('PayrollRunSimulationRecord') + 2)
        self.assertEqual(after, before)
        self.assertFalse(totals_changed)
        self.assertEqual(simulation.total_employees, 2)
        self.assertEqual(
            simulation.total_net_pay,
            sum(record.net_salary for record in simulation.records.all()),
        )

        detail = PayrollSimulationUtils(_request()).detail(simulation.pk)
        self.assertEqual(len(detail['records']), 2)
        self.assertEqual(detail['name'], 'Jan what-if')

    def test_the_history_list_endpoint_returns_json(self):
        """The History tab. Pagination returns a dict, which the view must wrap."""
        from rest_framework.test import APIRequestFactory, force_authenticate
        from django.contrib.auth import get_user_model
        from service_payroll.views.payroll.payroll_run_simulation import PayrollRunSimulationViewSet

        PayrollSimulationUtils(_request(self._payload(name='Listed'))).save()
        user = get_user_model().objects.create_superuser(username='sim-admin', password='x')
        request = APIRequestFactory().get(
            '/simulations/', {'company_id': self.company.pk, 'page': 1, 'page_size': 10})
        force_authenticate(request, user=user)

        response = PayrollRunSimulationViewSet.as_view({'get': 'list_simulations'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['name'] for row in response.data['results']], ['Listed'])
        self.assertEqual(response.data['count'], 1)

    def test_a_name_is_unique_per_pay_period(self):
        PayrollSimulationUtils(_request(self._payload(name='Plan A'))).save()

        with self.assertRaises(ValidationError):
            PayrollSimulationUtils(_request(self._payload(name='Plan A'))).save()

    def test_changed_figures_are_reported_on_save(self):
        _, totals_changed = PayrollSimulationUtils(
            _request(self._payload(name='Stale', expected_total_net_pay='1.00')),
        ).save()

        self.assertTrue(totals_changed)

    def test_an_employee_already_paid_this_period_is_refused(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Paid')
        PayrollRecord.objects.create(payroll_run=run, employee=self.employee_a)

        with self.assertRaises(ValidationError):
            self._simulate()
