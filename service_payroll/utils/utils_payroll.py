from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Tuple
from django.db.models import Sum, Q, Count
from django.db import transaction
from django.utils import timezone
from employee.models import EmployeeBasicInformation,EmployeeInvestments
from service_payroll.models import (
    PayrollRun, PayrollRecord, PayrollLineItem, PaymentMethod,
    PayPeriod, EmployeeLoan, SalaryAdvance, TaxBracket,EmployeeSalaryStructure,EmployeeAllowance,
    EmployeeDeduction,OvertimeRecord,BonusRecord,PayrollSettings,OvertimeType,BonusType,
    AllowanceType, DeductionType, LoanType, OutstandingDeductions,
    PayrollRecordSystemGenerated,PayrollLineItemSystemGenerated,OutstandingDeductionsSystemGenerated
)
from business_company.models import Holiday
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils
from attendance.models import AttendanceRecord
from ..utils.utils_tax import TaxCalculationService
from ..utils.utils_workhours import get_employee_salary_for_the_month,get_pay_period_holidays_count,get_other_holidays_count
import pandas as pd
from io import BytesIO
import os
from django.conf import settings
from datetime import date
from utils.services.email.automated_email_service import AutomatedEmailService

class PayrollUtils:
 
    @staticmethod
    def _calculate_employee_payroll(payroll_settings, payroll_run, employee, include_overtime=True,
                                include_bonuses=True, include_loans=True, include_advances=True,
                                allowance_taxable=True, overtime_taxable=True, bonus_taxable=True):
        """Calculate payroll for a single employee with original deduction tracking"""
        try:
            # Get employee's active salary structure
            with transaction.atomic():
                salary_structure = EmployeeSalaryStructure.objects.filter(
                    employee=employee,
                    employee__employee_status='Active',
                    is_active=True,
                    effective_from__gt=date(2000, 1, 1)).filter(
                    Q(effective_to__isnull=True) | Q(effective_to__gt=date.today())).order_by('-effective_from').first()

                if not salary_structure:
                    print(f"skipping employee {employee.employee_id} - no active salary structure found")
                    return None
                
                print(f"EMPLOYEE --- {employee.employee_id}")

                # Get salary details
                salary_type, base_salary = salary_structure.salary_type
                
                # Calculate working days and hours
                working_data = PayrollUtils._calculate_working_data(employee, payroll_run.pay_period)
                print()
                print("working data")
                print(working_data)
                print()

                monthly_salary_line_items = None
                total_salary_deduction_due_to_late_and_absent = Decimal('0.00')
                
                # Calculate actual base salary based on working hours/days
                if salary_type == "HOURLY_RATE":
                    monthly_salary = Decimal(base_salary * working_data['total_workhours']).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    ground_truth_salary = Decimal(salary_structure.salary_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    total_salary_deduction_due_to_late_and_absent = max(0, ground_truth_salary - monthly_salary)
                    monthly_salary_line_items = {}
                    _line_items = []
                    if total_salary_deduction_due_to_late_and_absent > 0:
                        _line_items.append({
                            'line_item_type': f'MONTHLY-ATTENDANCE-DEDUCTION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                            'description': f'Attendance Deduction',
                            'amount': total_salary_deduction_due_to_late_and_absent,
                            'calculation_type': 'ATTENDANCE PENALTY',
                            'explanation': f'Actual monthly salary - monthly salary calculated based on working hours',
                            'formula': f'{ground_truth_salary:.2f} - {monthly_salary:.2f} = {total_salary_deduction_due_to_late_and_absent:.2f}'
                        })
                    monthly_salary_line_items['line_items']['line_items'] = _line_items
                else:
                    ground_truth_salary = Decimal(base_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    monthly_salary_data = get_employee_salary_for_the_month(employee, working_data, payroll_settings.allow_late_penalty, payroll_run)
                    monthly_salary_line_items = monthly_salary_data['line_items']['line_items']
                    total_salary_deduction_due_to_late_and_absent = monthly_salary_data['line_items']['total_salary_deduction_due_to_late_and_absent']

                # Fiscal year details
                fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(payroll_run.company, ground_truth_salary, employee, payroll_run.pay_period)
                annual_salary = fiscal_year_details['fiscal_year_amount']
                fiscal_start_year = fiscal_year_details['fiscal_year_start']
                fiscal_end_year = fiscal_year_details['fiscal_year_end']
                months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']

                monthly_salary = ground_truth_salary

                print("NOTES")
                print(f"fiscal year: {fiscal_start_year}-{fiscal_end_year}")
                print(f"fiscal months: {months_in_fiscal_year}")
                print()
                print("monthly_salary")
                print(monthly_salary)
                print()
                print(f"annual_salary for the year {payroll_run.pay_period.start_date.year}")
                print(annual_salary)
                print()

                # Calculate allowances, overtime, bonuses (these don't change)
                allowance_data = PayrollUtils._calculate_allowances(
                    employee=employee, annual_salary=annual_salary, monthly_salary=monthly_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period, allowance_taxable=allowance_taxable,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year, 
                    months_in_fiscal_year=months_in_fiscal_year, annual=False)

                print("allowance_data for the month")
                print(allowance_data)
                print()

                overtime_data = PayrollUtils._calculate_overtime(employee, payroll_run.pay_period, fiscal_start_year, fiscal_end_year,
                                                                annual=False, overtime_taxable=overtime_taxable) if include_overtime else {
                    'total_overtime': Decimal('0.00'),
                    'overtime_hours': Decimal('0.00'),
                    'line_items': []
                }

                print("overtime_data")
                print(overtime_data)
                print()

                bonus_data = PayrollUtils._calculate_bonuses(employee, payroll_run.pay_period, fiscal_start_year, fiscal_end_year,
                                                            annual=False, bonus_taxable=bonus_taxable) if include_bonuses else {
                    'total_bonuses': Decimal('0.00'),
                    'line_items': []
                }

                print("bonus_data")
                print(bonus_data)
                print()

                # Calculate gross salary
                monthly_gross_salary = (monthly_salary + allowance_data['total_allowances'] + bonus_data['total_bonuses'] + overtime_data['total_overtime'])
                
                print("monthly_gross_salary")
                print(monthly_gross_salary)
                print()

                # ============================================================================
                # STEP 1: CALCULATE ALL ORIGINAL DEDUCTION AMOUNTS (BEFORE NET SALARY LIMITS)
                # ============================================================================

                # Calculate original deductions
                deduction_data = PayrollUtils._calculate_deductions(
                    employee=employee, annual_salary=annual_salary, monthly_salary=monthly_salary,
                    company=payroll_run.company, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False)

                # Calculate original loan deductions
                loan_data = PayrollUtils._calculate_loan_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if include_loans else {
                    'loan_deductions': Decimal('0.00'),
                    'line_items': []
                }

                # Calculate original advance deductions
                advance_data = PayrollUtils._calculate_advance_deductions(
                    employee=employee, pay_period=payroll_run.pay_period,
                    fiscal_year_start=fiscal_start_year, fiscal_year_end=fiscal_end_year,
                    months_in_fiscal_year=months_in_fiscal_year, annual=False) if include_advances else {
                    'advance_deductions': Decimal('0.00'),
                    'line_items': []
                }

                print("deduction_data")
                print(deduction_data)
                print("loan_data")
                print(loan_data)
                print("advance_data")
                print(advance_data)
                print()

                # CAPTURE ORIGINAL DEDUCTION AMOUNTS BEFORE ANY MODIFICATIONS
                
                # Original regular deductions
                original_regular_deduction_dict = {}
                for item in deduction_data['line_items']:
                    if item['description'] not in original_regular_deduction_dict:
                        original_regular_deduction_dict[item['description']] = float(0)
                    original_regular_deduction_dict[item['description']] += float(item['amount'])

                # Original loan deductions
                original_loan_dict = {}
                if include_loans:
                    original_loan_dict = {}
                    for item in loan_data['line_items']:
                        if item['description'] not in original_loan_dict:
                            original_loan_dict[item['description']] = float(0)
                        original_loan_dict[item['description']] += float(item['amount'])

                # Original advance deductions
                original_advance_dict = {}
                if include_advances:
                    original_advance_dict = {}
                    for item in advance_data['line_items']:
                        if 'Advance Recovery' not in original_advance_dict:
                            original_advance_dict['Advance Recovery'] = float(0)
                        original_advance_dict['Advance Recovery'] += float(item['amount'])

                # Original attendance deductions
                original_attendance_dict = {}
                if monthly_salary_line_items:
                    for item in monthly_salary_line_items:
                        if item['description'] == 'Attendance Deduction':
                            if 'Attendance Deduction' not in original_attendance_dict:
                                original_attendance_dict['Attendance Deduction'] = float(0)
                            original_attendance_dict['Attendance Deduction'] += float(item['amount'])

                print("ORIGINAL DEDUCTION AMOUNTS CALCULATED:")
                print(f"Original Regular Deductions: {original_regular_deduction_dict}")
                print(f"Original Loan Deductions: {original_loan_dict}")
                print(f"Original Advance Deductions: {original_advance_dict}")
                print(f"Original Attendance Deductions: {original_attendance_dict}")
                print()

                # ============================================================================
                # STEP 2: CALCULATE TAX AND PROCEED 
                # ============================================================================

                if payroll_settings.tax_calculation_enabled:
                    print("annual salary before tax calculation")
                    print(annual_salary)
                    print()
                    tax_data = PayrollUtils._calculate_tax(
                        annual_salary=annual_salary, company=payroll_run.company, employee=employee,
                        monthly_salary=monthly_salary, payroll_run=payroll_run, taxable=True, 
                        fiscal_start_year=fiscal_start_year, fiscal_end_year=fiscal_end_year, 
                        months_in_fiscal_year=months_in_fiscal_year, annual=True)
                    print("tax_data")
                    print(tax_data)
                    print()
                else:
                    tax_data = {'monthly_tax': Decimal('0.00'), 'monthly_remaining_tax': Decimal('0.00'), 'line_items': []}
                    print("Tax calculation is disabled from payroll settings, so no tax data")
                    print()

                # Initialize variables
                monthly_gross_salary = Decimal('0.00')
                net_salary = Decimal('0.00')
                total_deductions = Decimal('0.00')
                total_allowances = Decimal('0.00')

                allowance = Decimal('0.00')
                overtime = Decimal('0.00')
                bonuses = Decimal('0.00')
                remaining_tax = Decimal('0.00')

                regular_deduction = Decimal('0.00')
                loan_deduction = Decimal('0.00')
                advance_deduction = Decimal('0.00')
                attendance_deduction = Decimal('0.00')
                outstanding_deduction = Decimal('0.00')
                outstanding_deduction_system_generated = Decimal('0.00')

                # Build allowance, overtime, bonus dictionaries
                allowance_dict = {}
                for item in allowance_data['line_items']:
                    if item['description'] not in allowance_dict:
                        allowance_dict[item['description']] = float(0)
                    allowance_dict[item['description']] += float(item['amount'])
                    allowance += item['amount']
                    total_allowances += item['amount']

                overtime_dict = {}
                if include_overtime:
                    overtime_dict = {}
                    for item in overtime_data['line_items']:
                        if item['description'] not in overtime_dict:
                            overtime_dict[item['description']] = float(0)
                        overtime_dict[item['description']] += float(item['amount'])
                        overtime += item['amount']
                        total_allowances += item['amount']

                bonus_dict = {}
                if include_bonuses:
                    bonus_dict = {}
                    for item in bonus_data['line_items']:
                        if item['description'] not in bonus_dict:
                            bonus_dict[item['description']] = float(0)
                        bonus_dict[item['description']] += float(item['amount'])
                        bonuses += item['amount']
                        total_allowances += item['amount']

                # Calculate gross salary
                monthly_gross_salary = (monthly_salary + allowance_data['total_allowances'] + bonus_data['total_bonuses'] + overtime_data['total_overtime'])

                tax_dict = {}
                remaining_tax_amount_dict = {}
                if payroll_settings.tax_calculation_enabled:
                    tax_dict = {}
                    tax_dict['Monthly Tax'] = float(tax_data['monthly_tax'])

                    # Calculate total deductions and net salary
                    monthly_gross_salary = monthly_gross_salary + tax_data['monthly_remaining_tax']
                    total_deductions += tax_data['monthly_tax']

                    # remaining_tax_amount_dict = {}
                    # remaining_tax_amount_dict['Remaining Tax After Company Policy'] = float(tax_data['monthly_remaining_tax'])
                    total_allowances += tax_data['monthly_remaining_tax']
                    remaining_tax += tax_data['monthly_remaining_tax']

                    # Subtract tax first
                    net_salary = max(0, monthly_gross_salary - tax_data['monthly_tax'])

                total_outstanding = Decimal('0.00')
                outstanding_dict = {}

                # ============================================================================
                # STEP 3: PROCESS DEDUCTIONS WITH NET SALARY LIMITATIONS (EXISTING LOGIC)
                # ============================================================================

                carry_forward = False

                # Process regular deductions (existing logic)
                deduction_line_items = deduction_data['line_items']
                items_to_remove = []
                for item in deduction_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if net_salary - item['amount'] < Decimal('0.00'):
                            actual_amount = item['amount']
                            item['amount'] = net_salary
                            amount_paid = net_salary
                            item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                            item['formula'] = None
                            carry_forward = True
                            total_deductions += amount_paid
                            net_salary -= amount_paid
                            
                            outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                            total_outstanding += Decimal(actual_amount - amount_paid)
                        else:
                            net_salary = net_salary - item['amount']
                            total_deductions = total_deductions + item['amount']
                    else:
                        outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                        total_outstanding += item['amount']
                        items_to_remove.append(item)
                
                deduction_line_items = [i for i in deduction_line_items if i not in items_to_remove]

                # Process loan deductions (existing logic)
                if include_loans:
                    loan_line_items = loan_data['line_items']
                    items_to_remove = []
                    for item in loan_line_items:
                        if not carry_forward and net_salary > Decimal('0.00'):
                            if net_salary - item['amount'] < Decimal('0.00'):
                                actual_amount = item['amount']
                                item['amount'] = net_salary
                                amount_paid = net_salary
                                item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                                item['formula'] = None
                                carry_forward = True
                                total_deductions += amount_paid
                                net_salary -= amount_paid
                                
                                outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                                total_outstanding += Decimal(actual_amount - amount_paid)
                            else:
                                net_salary = net_salary - item['amount']
                                total_deductions = total_deductions + item['amount']
                        else:
                            outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                            total_outstanding += item['amount']
                            items_to_remove.append(item)

                    loan_line_items = [i for i in loan_line_items if i not in items_to_remove]
                
                # Process advance deductions (existing logic)
                if include_advances:
                    advance_line_items = advance_data['line_items']
                    items_to_remove = []
                    for item in advance_line_items:
                        if not carry_forward and net_salary > Decimal('0.00'):
                            if net_salary - item['amount'] < Decimal('0.00'):
                                actual_amount = item['amount']
                                item['amount'] = net_salary
                                amount_paid = net_salary
                                item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                                item['formula'] = None
                                carry_forward = True
                                total_deductions += amount_paid
                                net_salary -= amount_paid
                                
                                outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                                total_outstanding += Decimal(actual_amount - amount_paid)
                            else:
                                net_salary = net_salary - item['amount']
                                total_deductions = total_deductions + item['amount']
                        else:
                            outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                            total_outstanding += item['amount']
                            items_to_remove.append(item)

                    advance_line_items = [i for i in advance_line_items if i not in items_to_remove]

                # Process attendance deductions (existing logic)
                attendance_line_items = monthly_salary_line_items
                items_to_remove = []
                for item in attendance_line_items:
                    if not carry_forward and net_salary > Decimal('0.00'):
                        if item['description'] == 'Attendance Deduction':
                            if net_salary - item['amount'] < Decimal('0.00'):
                                actual_amount = item['amount']
                                item['amount'] = net_salary
                                amount_paid = net_salary
                                item['explanation'] = f"Actual deduction amount - {actual_amount}. Deduction - {item['description']} is more than net monthly salary remaining this month. Amount to be paid this month for this deduction - {amount_paid}/-. Remaining amount of, {actual_amount - amount_paid} for this deduction is carried forward for next month"
                                item['formula'] = None
                                carry_forward = True
                                total_deductions += amount_paid
                                net_salary -= amount_paid
                                
                                outstanding_dict[f"Outstanding {item['description']}"] = float(actual_amount - amount_paid)
                                total_outstanding += Decimal(actual_amount - amount_paid)
                            else:
                                net_salary = net_salary - item['amount']
                                total_deductions = total_deductions + item['amount']
                        else:
                            continue
                    else:
                        if item['description'] == 'Attendance Deduction':
                            outstanding_dict[f"Outstanding {item['description']}"] = float(item['amount'])
                            total_outstanding += item['amount']
                            items_to_remove.append(item)

                attendance_line_items = [i for i in attendance_line_items if i not in items_to_remove]

                # Build PAID deduction dictionaries (what was actually deducted)
                regular_deduction_dict = {}
                for item in deduction_line_items:
                    if item['description'] not in regular_deduction_dict:
                        regular_deduction_dict[item['description']] = float(0)
                    regular_deduction_dict[item['description']] += float(item['amount'])
                    regular_deduction += item['amount']

                loan_dict = {}
                if include_loans:
                    loan_dict = {}
                    for item in loan_line_items:
                        if item['description'] not in loan_dict:
                            loan_dict[item['description']] = float(0)
                        loan_dict[item['description']] += float(item['amount'])
                        loan_deduction += item['amount']

                advance_dict = {}
                if include_advances:
                    advance_dict = {}
                    for item in advance_line_items: 
                        if 'Advance Recovery' not in advance_dict:
                            advance_dict['Advance Recovery'] = float(0)
                        advance_dict['Advance Recovery'] += float(item['amount'])
                        advance_deduction += item['amount']

                attendance_dict = {}
                for item in attendance_line_items:
                    if item['description'] == 'Attendance Deduction':
                        if 'Attendance Deduction' not in attendance_dict:
                            attendance_dict['Attendance Deduction'] = float(0)
                        attendance_dict['Attendance Deduction'] += float(item['amount'])
                        attendance_deduction += item['amount']
                    else:
                        continue
                
                net_salary_copy = net_salary
                total_deductions_copy = total_deductions
                # Process previously outstanding deductions (existing logic)
                line_items = []
                previously_outstanding_deductions = OutstandingDeductions.objects.filter(employee=employee, total_outstanding__gt=0)
                if previously_outstanding_deductions and net_salary > Decimal('0.00'):
                    flag = False
                    for outstanding_record in previously_outstanding_deductions:
                        outstanding_d = outstanding_record.outstanding
                        if not flag:
                            for key, value in outstanding_d.items():
                                if not flag and value > float(0):
                                    if net_salary - Decimal(value) < 0:
                                        flag = True
                                        amount_paid = net_salary
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary = max(0, net_salary - amount_paid)
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(value - float(amount_paid))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                                    else:
                                        amount_paid = Decimal(value)
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary -= amount_paid
                                        total_deductions += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(float(value - float(amount_paid)))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                        outstanding_record.save()

                line_items_system_generated = []
                previously_outstanding_deductions_system_generated = OutstandingDeductionsSystemGenerated.objects.filter(employee=employee, total_outstanding__gt=0)
                if previously_outstanding_deductions_system_generated and net_salary_copy > Decimal('0.00'):
                    flag = False
                    for outstanding_record in previously_outstanding_deductions_system_generated:
                        outstanding_d = outstanding_record.outstanding
                        if not flag:
                            for key, value in outstanding_d.items():
                                if not flag and value > float(0):
                                    if net_salary_copy - Decimal(value) < 0:
                                        flag = True
                                        amount_paid = net_salary_copy
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary_copy = max(0, net_salary_copy - amount_paid)
                                        total_deductions_copy += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items_system_generated.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(value - float(amount_paid))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                                    else:
                                        amount_paid = Decimal(value)
                                        outstanding_d[key] = float(value - float(amount_paid))
                                        net_salary_copy -= amount_paid
                                        total_deductions_copy += amount_paid
                                        outstanding_record.total_outstanding -= amount_paid
                                        line_items_system_generated.append({
                                            'line_item_type': f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                                            'description': key,
                                            'amount': amount_paid,
                                            'explanation': f'Paid: {amount_paid} for the outstanding deduction: {key}. Remaining: {Decimal(float(value - float(amount_paid)))}',
                                            'created_at':timezone.now()
                                        })
                                        outstanding_record.payment_history.append({
                                            'payroll_run_id': payroll_run.pk,
                                            f'{key}': f'old amount: {float(value)}, new amount: {float(value - float(amount_paid))}',
                                            'amount_paid': float(amount_paid),
                                            'remaining_amount': float(value - float(amount_paid))
                                        })
                        outstanding_record.save()

                outstanding_deduction_system_generated_dict = {}
                for item in line_items_system_generated:
                    if item['description'] not in outstanding_deduction_system_generated_dict:
                        outstanding_deduction_system_generated_dict[f"Paid {item['description']}"] = float(0)
                    outstanding_deduction_system_generated_dict[f"Paid {item['description']}"] += float(item['amount'])
                    outstanding_deduction_system_generated += item['amount']

                outstanding_deduction_dict = {}
                for item in line_items:
                    if item['description'] not in outstanding_deduction_dict:
                        outstanding_deduction_dict[f"Paid {item['description']}"] = float(0)
                    outstanding_deduction_dict[f"Paid {item['description']}"] += float(item['amount'])
                    outstanding_deduction += item['amount']

                print("total deductions")
                print(total_deductions)
                print()
                print("net salary for the month")
                print(net_salary)
                print()

                # ============================================================================
                # STEP 4: CREATE PAYROLL RECORD WITH BOTH ORIGINAL AND PAID AMOUNTS
                # ============================================================================

                # Create payroll record with both original and paid deduction tracking
                payroll_record = PayrollRecord(
                    payroll_run=payroll_run,
                    employee=employee,
                    base_salary=Decimal(max(0, monthly_salary)).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    allowances=allowance_dict,
                    overtime=overtime_dict,
                    bonuses=bonus_dict,
                    remaining_amount_after_company_tax_policy=remaining_tax_amount_dict,
                    total_allowances=Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    gross_salary=max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    
                    # EXISTING FIELDS (what was actually paid/deducted)
                    regular_deductions=regular_deduction_dict,
                    tax_deductions=tax_dict,
                    loan_deductions=loan_dict,
                    advance_deductions=advance_dict,
                    outstanding_deductions=outstanding_deduction_dict,
                    attendance_deductions=attendance_dict,
                    
                    total_deductions=Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    net_salary=max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    total_days_in_the_month=working_data['total_days_in_the_month'],
                    total_working_days=working_data['total_working_days'],
                    weekly_holidays=working_data['weekly_holidays'],
                    special_holidays = working_data['special_holidays'],
                    days_worked=working_data['days_worked'],
                    days_absent=working_data['days_absent'],
                    days_on_leave=working_data['days_on_leave'],
                    days_present=working_data['days_present'],
                    days_late=working_data['days_late'],
                    days_half_day=working_data['days_half_day'],
                    overtime_hours=overtime_data['overtime_hours']
                )

                
                payroll_record.original_regular_deductions = original_regular_deduction_dict
                payroll_record.original_loan_deductions = original_loan_dict
                payroll_record.original_advance_deductions = original_advance_dict
                payroll_record.original_attendance_deductions = original_attendance_dict

                payroll_record.save(skip_recalculate=True)


                payroll_record_system_generated = PayrollRecordSystemGenerated(
                    payroll_run=payroll_run,
                    employee=employee,
                    base_salary=Decimal(max(0, monthly_salary)).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    allowances=allowance_dict,
                    overtime=overtime_dict,
                    bonuses=bonus_dict,
                    remaining_amount_after_company_tax_policy=remaining_tax_amount_dict,
                    total_allowances=Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    gross_salary=max(0, Decimal(monthly_gross_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    
                    # EXISTING FIELDS (what was actually paid/deducted)
                    regular_deductions=regular_deduction_dict,
                    tax_deductions=tax_dict,
                    loan_deductions=loan_dict,
                    advance_deductions=advance_dict,
                    outstanding_deductions=outstanding_deduction_system_generated_dict,
                    attendance_deductions=attendance_dict,
                    
                    total_deductions=Decimal(total_deductions_copy).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    net_salary=max(0, Decimal(net_salary_copy).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
                    total_days_in_the_month=working_data['total_days_in_the_month'],
                    total_working_days=working_data['total_working_days'],
                    weekly_holidays=working_data['weekly_holidays'],
                    special_holidays = working_data['special_holidays'],
                    days_worked=working_data['days_worked'],
                    days_absent=working_data['days_absent'],
                    days_on_leave=working_data['days_on_leave'],
                    days_present=working_data['days_present'],
                    days_late=working_data['days_late'],
                    days_half_day=working_data['days_half_day'],
                    overtime_hours=overtime_data['overtime_hours']
                )

                
                payroll_record_system_generated.original_regular_deductions = original_regular_deduction_dict
                payroll_record_system_generated.original_loan_deductions = original_loan_dict
                payroll_record_system_generated.original_advance_deductions = original_advance_dict
                payroll_record_system_generated.original_attendance_deductions = original_attendance_dict

                payroll_record_system_generated.save(skip_recalculate=True)

                if total_outstanding > Decimal('0.00'):
                    OutstandingDeductions.objects.create(
                        employee=employee,
                        payroll_run=payroll_run,
                        payroll_record=payroll_record,
                        total_outstanding=total_outstanding,
                        outstanding=outstanding_dict
                    )

                    OutstandingDeductionsSystemGenerated.objects.create(
                        employee=employee,
                        payroll_run=payroll_run,
                        payroll_record=payroll_record_system_generated,
                        total_outstanding=total_outstanding,
                        outstanding=outstanding_dict
                    )

                # Create all line items
                all_line_items = (attendance_line_items + allowance_data['line_items']  + deduction_line_items +  line_items)
                
                if payroll_settings.tax_calculation_enabled:
                    all_line_items = all_line_items + tax_data['line_items']
                if include_advances:
                    all_line_items = all_line_items + advance_line_items
                if include_bonuses:
                    all_line_items = all_line_items + bonus_data['line_items']
                if include_loans:
                    all_line_items = all_line_items + loan_line_items
                if include_overtime:
                    all_line_items = all_line_items +  overtime_data['line_items']

                copy_line_items = (attendance_line_items + allowance_data['line_items']  + deduction_line_items +  line_items_system_generated)
                if payroll_settings.tax_calculation_enabled:
                    copy_line_items = copy_line_items + tax_data['line_items']
                if include_advances:
                    copy_line_items = copy_line_items + advance_line_items
                if include_bonuses:
                    copy_line_items = copy_line_items + bonus_data['line_items']
                if include_loans:
                    copy_line_items = copy_line_items + loan_line_items
                if include_overtime:
                    copy_line_items = copy_line_items +  overtime_data['line_items']

                PayrollLineItem.objects.bulk_create([
                    PayrollLineItem(
                        payroll_record=payroll_record,
                        **{k: v for k, v in item_data.items() if k not in ['calculation_type', 'overtime_paid']}
                    )
                    for item_data in all_line_items
                ])

                PayrollLineItemSystemGenerated.objects.bulk_create([
                    PayrollLineItemSystemGenerated(
                        payroll_record=payroll_record_system_generated,
                        **{k: v for k, v in item_data.items() if k not in ['calculation_type', 'overtime_paid']}
                    )
                    for item_data in copy_line_items
                ])

                print("PAYROLL RECORD CREATED WITH ORIGINAL DEDUCTION TRACKING")
                print(f"Total Original Regular Deductions: {sum(original_regular_deduction_dict.values())}")
                print(f"Total Paid Regular Deductions: {sum(regular_deduction_dict.values())}")
                print(f"Total Outstanding This Period: {total_outstanding}")
                print()

                return payroll_record

        except Exception as e:
            print(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")
            raise Exception(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")

    @staticmethod
    def _calculate_working_data(employee, pay_period):
        """Calculate working days, hours, and leave data"""

        # actual_working_days = 0
        total_days_in_month = 0
        weekly_holidays = 0
        special_holidays = 0
        # start_date = pay_period.start_date
        # end_date = pay_period.end_date
        # current_date = start_date

        settings = employee.employee_company.attendance_settings
        # company_working_days = set(settings.working_days)

        # while current_date <= end_date:
        #     total_days_in_month += 1
        #     day_name = current_date.strftime('%A').lower()
            
        #     # Check if it's a working day and not a holiday
        #     if (day_name in company_working_days and not Holiday.is_date_off(employee.employee_company, current_date)):
        #         actual_working_days += 1
            
        #     current_date += timedelta(days=1)


        on_leave_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[pay_period.start_date, pay_period.end_date],
            status__in=['on leave']
        )

        absent_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[pay_period.start_date, pay_period.end_date],
            status__in=['absent']
        )

        # Get attendance records
        attendance_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[pay_period.start_date, pay_period.end_date],
            status__in=['present', 'late', 'half day']
        )

        absent_days = len(absent_records)
        on_leave_days = len(on_leave_records)
        worked_days = len(attendance_records)

        days_present = len(attendance_records.filter(status__in=['present']))
        days_half_day = len(attendance_records.filter(status__in=['half day']))
        days_late = len(attendance_records.filter(status__in=['late']))
        
        # Calculate totals
        totals = attendance_records.aggregate(
            total_workhours=Sum('workhours'),
            total_overtime=Sum('overtime_hours')
        )

        weekly_holidays = get_pay_period_holidays_count(settings,pay_period.start_date,pay_period.end_date)
        special_holidays = get_other_holidays_count(employee.employee_company,pay_period.start_date,pay_period.end_date)

        return {
            'total_working_days': (pay_period.end_date - pay_period.start_date).days + 1,
            'total_days_in_the_month':total_days_in_month,
            'weekly_holidays':weekly_holidays,
            'special_holidays':special_holidays,
            'days_late': AttendanceRecord.objects.filter(employee=employee,date__range=[pay_period.start_date, pay_period.end_date],status='late').count(),
            'days_worked':worked_days,
            'days_absent': absent_days,
            'days_on_leave': on_leave_days,
            'days_present': days_present,
            'days_half_day':days_half_day,
            'days_late':days_late,
            'total_workhours': totals['total_workhours'] or Decimal('0.00'),
            'total_overtime_hours': totals['total_overtime'] or Decimal('0.00'),
            'note':'total overtime hours here is retrieved from AttendanceRecord. Requests for this overtimes are made, in OverTimeRecord but those which are approved and finally marked as paid, those overtimes are taxable. So this total overtime may be more than that found in overtime record.'
        }

    @staticmethod
    def _calculate_allowances(employee,annual_salary,monthly_salary,company,pay_period,
                              allowance_taxable,fiscal_year_start,fiscal_year_end,
                              months_in_fiscal_year,annual=False):
        
        """Calculate employee allowances"""

        total_allowances = Decimal('0.00')
        line_items = []

        if allowance_taxable:
            tax_filter = Q(allowance_type_is__taxable=True) | Q(allowance_type_is__taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter = Q(allowance_type_is__taxable=False)

        if allowance_taxable:
            tax_filter_2 = Q(allowance_type_is_taxable=True) | Q(allowance_type_is_taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter_2 = Q(allowance_type_is_taxable=False)
            
        employee_allowances = EmployeeAllowance.objects.filter(
            employee=employee,
            allowance_type__company=company,
            is_active=True
        )
        try:
            if annual:
                salary_structure_allowances = list(EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.allowances.filter(is_taxable=True).all())
            else:
                salary_structure_allowances = list(EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.allowances.filter(tax_filter_2))
        except:
            return {
            'total_allowances': Decimal('0.00'),
            'line_items': line_items
        }

        if annual:
            employee_allowances = employee_allowances.filter(effective_from__lte = fiscal_year_end,allowance_type__is_taxable=True).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=fiscal_year_start))
            for allowance in employee_allowances:
                amount = PayrollCalculationUtils.calculate_annual_allowance_amount(allowance,monthly_salary,months_in_fiscal_year)
                if allowance.allowance_type in salary_structure_allowances:
                    salary_structure_allowances.remove(allowance.allowance_type)
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-ALLOWANCE-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': allowance.allowance_type.allowance_name,
                        'amount': amount,
                        'allowance_type': allowance.allowance_type,
                        'calculation_type':allowance.allowance_type.calculation_type,
                        'explanation':f"Annual Allowance of Categpry - {allowance.allowance_type.allowance_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })

            for allowance in salary_structure_allowances:
                amount = Decimal(allowance.default_amount * months_in_fiscal_year)
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-ALLOWANCE-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': allowance.allowance_name,
                        'amount': amount,
                        'calculation_type':allowance.calculation_type,
                        'explanation':f"Annual Allowance of Categpry - {allowance.allowance_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })
        else:
            employee_allowances = employee_allowances.filter(effective_from__lte = pay_period.end_date).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date)).filter(tax_filter)
            for allowance in employee_allowances:
                amount = PayrollCalculationUtils.calculate_allowance_amount(allowance,monthly_salary)
                if allowance.allowance_type in salary_structure_allowances:
                    salary_structure_allowances.remove(allowance.allowance_type)
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-ALLOWANCE-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': allowance.allowance_type.allowance_name,
                        'amount': amount,
                        'allowance_type': allowance.allowance_type,
                        'calculation_type':allowance.allowance_type.calculation_type,
                        'created_at':timezone.now()
                    })

            for allowance in salary_structure_allowances:
                amount = allowance.default_amount
                if amount > Decimal('0.00'):
                    total_allowances += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-ALLOWANCE-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': allowance.allowance_name,
                        'amount': amount,
                        'calculation_type':allowance.calculation_type,
                        'created_at':timezone.now()
                    })

        return {
            'total_allowances': Decimal(total_allowances).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }

    @staticmethod
    def _calculate_deductions(employee,annual_salary,monthly_salary,company,pay_period,
                              fiscal_year_start,fiscal_year_end,
                              months_in_fiscal_year,annual=False):

        total_deduction = Decimal('0.00')
        line_items = []

        employee_deductions = EmployeeDeduction.objects.filter(
            employee=employee,
            deduction_type__company=company,
            is_active=True,
        )
        try:
            salary_structure_deduction = list(EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.deductions.all())
        except:
            return {
                'total_deductions': Decimal('0.00'),
                'line_items': line_items
            }
        

        if annual:
            employee_deductions = employee_deductions.filter(effective_from__lte = fiscal_year_end).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=fiscal_year_start))
            for deduction in employee_deductions:
                amount = PayrollCalculationUtils.calculate_annual_deduction_amount(deduction,monthly_salary,months_in_fiscal_year)
                if deduction.deduction_type in salary_structure_deduction:
                    salary_structure_deduction.remove(deduction.deduction_type)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': deduction.deduction_type.deduction_name,
                        'amount': amount,
                        'deduction_type': deduction.deduction_type,
                        'calculation_type':deduction.deduction_type.calculation_type,
                        'created_at':timezone.now()
                    })

            for deduction in salary_structure_deduction:
                amount = Decimal(deduction.default_amount * months_in_fiscal_year)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': deduction.deduction_name,
                        'amount': amount,
                        'calculation_type':deduction.calculation_type,
                        'created_at':timezone.now()
                    })
        else:
            employee_deductions = employee_deductions.filter(effective_from__lte = pay_period.end_date).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date))
            for deduction in employee_deductions:
                amount = PayrollCalculationUtils.calculate_deduction_amount(deduction,monthly_salary)
                if deduction.deduction_type in salary_structure_deduction:
                    salary_structure_deduction.remove(deduction.deduction_type)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': deduction.deduction_type.deduction_name,
                        'amount': amount,
                        'deduction_type': deduction.deduction_type,
                        'calculation_type':deduction.deduction_type.calculation_type,
                        'created_at':timezone.now()
                    })

            for deduction in salary_structure_deduction:
                amount = Decimal(deduction.default_amount)
                if amount > Decimal('0.00'):
                    total_deduction += amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': deduction.deduction_name,
                        'amount': amount,
                        'calculation_type':deduction.calculation_type,
                        'created_at':timezone.now()
                    })

        return {
            'total_deductions': Decimal(total_deduction).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }

    @staticmethod
    def _calculate_tax(annual_salary,company,employee,monthly_salary,
                       payroll_run,taxable,fiscal_start_year,fiscal_end_year,
                       months_in_fiscal_year,annual):
        """Calculate tax deductions"""

        print("tax calcution begins")
        print()

        allowance_data = PayrollUtils._calculate_allowances(employee=employee,annual_salary=annual_salary,monthly_salary=monthly_salary,
                                                        company=company,pay_period=payroll_run.pay_period,
                                                        allowance_taxable=taxable,fiscal_year_start=fiscal_start_year,
                                                        fiscal_year_end=fiscal_end_year,months_in_fiscal_year=months_in_fiscal_year,annual=annual)
        
        print("allowance data for tax")
        print(allowance_data)
        print()
    
        overtime_data = PayrollUtils._calculate_overtime(employee, payroll_run.pay_period,fiscal_start_year,fiscal_end_year,
                                                             annual=annual,overtime_taxable=taxable)
        
        print("overtime data for tax")
        print(overtime_data)
        print()
        
        bonus_data = PayrollUtils._calculate_bonuses(employee, payroll_run.pay_period,fiscal_start_year,fiscal_end_year,
                                                         annual=annual,bonus_taxable=taxable)
        
        print("bonus_data data for tax")
        print(bonus_data)
        print()
        
        # deduction_data = PayrollUtils._calculate_deductions(employee=employee,annual_salary=annual_salary,monthly_salary=monthly_salary,
        #                                                 company=company,pay_period=payroll_run.pay_period,fiscal_year_start=fiscal_start_year,fiscal_year_end=fiscal_end_year,
        #                                                 months_in_fiscal_year=months_in_fiscal_year,annual=annual)
        
        # print("deduction_data data for tax")
        # print(deduction_data)
        # print()
        
        # loan_data = PayrollUtils._calculate_loan_deductions(employee=employee,pay_period=payroll_run.pay_period,
        #                                                         fiscal_year_start=fiscal_start_year,fiscal_year_end=fiscal_end_year,
        #                                                         months_in_fiscal_year=months_in_fiscal_year,annual=annual)
        
        # print("loan_data data for tax")
        # print(loan_data)
        # print()
        
        # advance_data = PayrollUtils._calculate_advance_deductions(employee=employee,pay_period=payroll_run.pay_period,
        #                                                         fiscal_year_start=fiscal_start_year,fiscal_year_end=fiscal_end_year,
        #                                                         months_in_fiscal_year=months_in_fiscal_year,annual=annual)
        
        # print("advance_data data for tax")
        # print(advance_data)
        # print()
        
        annual_gross_salary = (annual_salary + allowance_data['total_allowances'] + overtime_data['total_overtime'] + bonus_data['total_bonuses'])

        print("annual_gross_salary data for tax")
        print(annual_gross_salary)
        print()
        
        # annual_total_deductions = (deduction_data['total_deductions'] + loan_data['loan_deductions'] + advance_data['advance_deductions'])

        # print("annual_total_deductions data for tax")
        # print(annual_total_deductions)
        # print()

        annual_net_salary = annual_gross_salary #- annual_total_deductions

        print("annual_net_salary data for tax")
        print(annual_net_salary)
        print()

        line_items = []
        line_items = line_items + allowance_data['line_items'] + overtime_data['line_items'] + bonus_data['line_items']
        exemption_amount = TaxCalculationService.calculate_exemption_amount(company=payroll_run.company,net_salary=annual_net_salary)

        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': f"Exemption amount: Min({Decimal(annual_net_salary/3).quantize(Decimal('1'), rounding=ROUND_HALF_UP)}, {exemption_amount}) i.e Min ((annual_net_salary/3) ,{exemption_amount})",
                'amount': Decimal('0.00'),
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        exemption_amount = min(Decimal(annual_net_salary/3).quantize(Decimal('1'), rounding=ROUND_HALF_UP),exemption_amount)
        print("minimum amount among exemption amount and annual net salary is choosen as exemtion amount")
        print(exemption_amount)

        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'Exemption amount calculated',
                'amount': exemption_amount,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        
        annual_net_salary = annual_net_salary - exemption_amount

        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'Exemption amount deducted from annual net salary',
                'amount': exemption_amount,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        
        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'Annual net salary after exemption amount deducted',
                'amount': annual_net_salary,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })
        
        if annual_net_salary <= 0:
            line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT MORE',
                'description': 'Net annual salary after exemption amount deducted is 0 or less. No tax calculation required',
                'amount': exemption_amount,
                'created_at':timezone.now()
            })
            print("net annual salary after exemption amount deducted is 0 or less, so no tax calculation needed")
            return {
                'total_tax':0,
                'monthly_tax':0,
                'line_items': line_items
            }
        
        print("annual net salary after exemption amount deducted")
        print(annual_net_salary)
        print()
        
        print("progressive tax calcution begins")
        progressive_tax_calculations = TaxCalculationService.calculate_progressive_tax(employee,annual_net_salary, payroll_run.company)
        total_tax = progressive_tax_calculations.get('total_tax', Decimal('0.00'))
        bracket_breakdowns = progressive_tax_calculations.get('bracket_breakdown',[])
        line_items.append({
                'line_item_type': 'PROGRESSIVE TAX',
                'description': f'calculated total tax\nTotal breakdown : {bracket_breakdowns}',
                'amount': total_tax,
                'explanation':"For Tax Calculation",
                'created_at':timezone.now()
            })

        payroll_settings = PayrollSettings.objects.filter(company=payroll_run.company).first()
        #3% rebate amount
        investments = False
        employee_investments = EmployeeInvestments.objects.filter(employee=employee)
        for _ in employee_investments:
            if int(_.fiscal_year) <= int(fiscal_start_year) and _.declaration_status == 'Approved':
                investments = True
                break
        
        rebate_amount = Decimal('0.00')
        if investments:
            rebate_amount = Decimal((payroll_settings.rebate_percentage * annual_net_salary)/100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            line_items.append({
                'line_item_type': 'INVESTMENT REBATE',
                'description': 'Investment Rebate Applied',
                'amount': rebate_amount,
                'explanation': f'Tax rebate of {payroll_settings.rebate_percentage}% applied on annual net salary due to qualifying investment activities',
                'formula': f'({payroll_settings.rebate_percentage}% × {annual_net_salary:,.2f}) ÷ 100 = {rebate_amount:,.2f}',
                'created_at':timezone.now()
            })
        else:
            print(f"No investments found for employee: {employee.employee_id}, so no rebate amount applied")
            line_items.append({
                'line_item_type': 'NO INVESTMENT REBATE',
                'description': 'No Investment Rebate Available',
                'amount': Decimal('0.00'),
                'explanation': f'Employee {employee.employee_id} does not have any qualifying approved investments for this fiscal year',
                'formula': 'No calculation applicable - Rebate amount: 0.00',
                'created_at':timezone.now()
            })

        minimum_tax_payable = total_tax - rebate_amount if (total_tax - rebate_amount) > 0 else 0
        if total_tax  == 0:
            print("minimum payable tax 0 as total tax is 0")
            print()
        line_items.append({
            'line_item_type': 'MINIMUM TAX PAYABLE',
            'description': 'Minimum Tax Payable (Before Company Policy)',
            'amount': minimum_tax_payable,
            'explanation': 'Net tax liability after applying investment rebate, ensuring minimum value cannot be negative',
            'formula': f'max({total_tax:,.2f} - {rebate_amount:,.2f}, 0.00) = {minimum_tax_payable:,.2f}',
            'created_at':timezone.now()
        })
        
        company_tax_percentage = payroll_settings.company_tax_percentage

        full_tax_amount = minimum_tax_payable
        company_tax_amount = Decimal(company_tax_percentage * minimum_tax_payable / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        line_items.append({
            'line_item_type': 'COMPANY TAX CONTRIBUTION',
            'description': 'Company Tax Contribution (Annual)',
            'amount': company_tax_amount,
            'explanation': f'{company_tax_percentage}% of the employee\'s tax liability as per company policy',
            'formula': f'({company_tax_percentage} × {minimum_tax_payable:,.2f}) ÷ 100 = {company_tax_amount:,.2f}',
            'created_at':timezone.now()
        })
        remaining_tax_amount = (full_tax_amount - company_tax_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        line_items.append({
            'line_item_type': 'EMPLOYEE REMAINING TAX',
            'description': 'Employee Remaining Tax (Annual)',
            'amount': remaining_tax_amount,
            'explanation': f'Remaining tax amount that employee gets with net salary',
            'formula': f'{full_tax_amount:,.2f} - {company_tax_amount:,.2f} = {remaining_tax_amount:,.2f}',
            'created_at':timezone.now()
        })

        monthly_remaining_tax = Decimal(remaining_tax_amount / 12).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        monthly_payable_tax = Decimal(company_tax_amount / 12).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        line_items.append({
            'line_item_type': f'MONTHLY-TAX-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            'description': 'Monthly Tax Deduction From Salary',
            'amount': monthly_payable_tax,
            'explanation': 'Net monthly tax to be paid',
            'formula': f'({company_tax_amount:,.2f} ÷ 12)  = {monthly_payable_tax:,.2f}',
            'created_at':timezone.now()
        })

        line_items.append({
            'line_item_type': f'MONTHLY-REMAINING-TAX-ADDITION-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            'description': 'Monthly Remaining Tax Addition to Net Salary',
            'amount': monthly_remaining_tax,
            'explanation': 'Net monthly remaining tax to be added to employee\'s salary',
            'formula': f'({remaining_tax_amount:,.2f} ÷ 12)  = {monthly_remaining_tax:,.2f}',
            'created_at':timezone.now()
        })

        return {
            'total_tax': total_tax,
            'monthly_tax':monthly_payable_tax,
            'monthly_remaining_tax': monthly_remaining_tax,
            'line_items':line_items
        }

    @staticmethod
    def _calculate_overtime(employee, pay_period,fiscal_year_start,fiscal_year_end,annual,overtime_taxable):
        """Calculate overtime payments"""

        if overtime_taxable:
            tax_filter = Q(overtime_type__is_taxable=True) | Q(overtime_type__is_taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter = Q(overtime_type__is_taxable=False)

        total_overtime = Decimal('0.00')
        overtime_hours = Decimal('0.00')
        line_items = []

        if annual:
            overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[fiscal_year_start, fiscal_year_end],
                status='APPROVED',
                overtime_type__is_taxable = True
            ).select_related('overtime_type')
            
            for overtime in overtime_records:
                if overtime.total_amount > Decimal('0.00'):
                    total_overtime += overtime.total_amount
                    overtime_hours += overtime.hours_worked
                    line_items.append({
                        'line_item_type': f'YEARLY-OVERTIME-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"{overtime.overtime_type.overtime_name}",
                        'amount': overtime.total_amount,
                        'overtime_record': overtime,
                        'overtime_paid':True,
                        'explanation':f"Annual Overtime of Category - {overtime.overtime_type.overtime_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })
        else:
            overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[pay_period.start_date, pay_period.end_date],
                status='APPROVED'
            ).filter(tax_filter).select_related('overtime_type')

            for overtime in overtime_records:
                if overtime.total_amount > Decimal('0.00'):
                    total_overtime += overtime.total_amount
                    overtime_hours += overtime.hours_worked
                    line_items.append({
                        'line_item_type': f'MONTHLY-OVERTIME-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{overtime.overtime_type.overtime_name}",
                        'amount': overtime.total_amount,
                        'overtime_record': overtime,
                        'overtime_paid':True,
                        'created_at':timezone.now()
                    })

        return {
            'total_overtime': Decimal(total_overtime).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'overtime_hours': overtime_hours,
            'line_items': line_items
        }

    @staticmethod
    def _calculate_bonuses(employee, pay_period,fiscal_start_year,fiscal_end_year,
                           annual,bonus_taxable):
        """Calculate bonus payments"""

        if bonus_taxable:
            tax_filter = Q(bonus_type__is_taxable=True) | Q(bonus_type__is_taxable=False)
        else:
            # Include only non-taxable allowances
            tax_filter = Q(bonus_type__is_taxable=False)

        total_bonuses = Decimal('0.00')
        line_items = []
        
        if annual:
            regular_bonus_records = BonusRecord.objects.filter(
                employee=employee,
                bonus_date__range=[fiscal_start_year,fiscal_end_year],
                status='APPROVED',
                bonus_type__is_taxable = True
            ).exclude(bonus_type__bonus_name__icontains='eid').select_related('bonus_type')
                
            for bonus in regular_bonus_records:
                if bonus.get_bonus_amount() > Decimal('0.00'):
                    total_bonuses += bonus.get_bonus_amount()
                    line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': f"{bonus.bonus_type.bonus_name}",
                        'amount': bonus.get_bonus_amount(),
                        'bonus_record': bonus,
                        'explanation':f"Annual Bonus of Category - {bonus.bonus_type.bonus_name}, Calculated For Tax",
                        'created_at':timezone.now()
                    })

            employee_salary = EmployeeSalaryStructure.objects.filter(employee=employee).first().salary_amount
            #two annual bonuses getting added to the tax calculation bonus
            line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': "Eid-Ul-Fitr",
                        'amount': employee_salary//2,
                        'explanation':f"Annual Bonus of Category - Eid-Ul-Fitr, Calculated For Tax",
                        'created_at':timezone.now()
                    })
            line_items.append({
                        'line_item_type': f'YEARLY-BONUS-{fiscal_start_year.year}-{fiscal_end_year.year}',
                        'description': "Eid-Ul-Adha",
                        'amount': employee_salary//2,
                        'explanation':f"Annual Bonus of Category - Eid-Ul-Adha, Calculated For Tax",
                        'created_at':timezone.now()
                    })
            
            total_bonuses += employee_salary
        else:
            # bonus_records = BonusRecord.objects.filter(
            #     employee=employee,
            #     status='APPROVED'
            # ).filter(
            #     Q(pay_period= pay_period) |
            #     Q(pay_period__isnull=True, bonus_date__range=[pay_period.start_date,pay_period.end_date])
            # ).filter(tax_filter).select_related('bonus_type')
            bonus_records = BonusRecord.objects.filter(
                employee=employee,
                status='APPROVED',
                bonus_date__range=[pay_period.start_date,pay_period.end_date]
            ).filter(tax_filter).select_related('bonus_type')

            for bonus in bonus_records:
                if bonus.get_bonus_amount() > Decimal('0.00'):
                    total_bonuses += bonus.get_bonus_amount()
                    line_items.append({
                        'line_item_type': f'MONTHLY-BONUS-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{bonus.bonus_type.bonus_name}",
                        'amount': bonus.get_bonus_amount(),
                        'bonus_record': bonus,
                        'created_at':timezone.now()
                    })
        

        return {
            'total_bonuses': Decimal(total_bonuses).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }

    @staticmethod
    def _calculate_loan_deductions(employee, pay_period, fiscal_year_start=None, 
                               fiscal_year_end=None, months_in_fiscal_year=None, 
                               annual=False):
        """Calculate loan repayment deductions"""
        
        # Set up date range based on calculation type
        if annual and fiscal_year_start and fiscal_year_end:
            start_date = fiscal_year_start
            end_date = fiscal_year_end
        else:
            start_date = pay_period.start_date
            end_date = pay_period.end_date
        
        # Get active loans for the employee
        active_loans = EmployeeLoan.objects.filter(
            employee=employee,
            status='APPROVED',  
            remaining_balance__gt=0,
            repayment_start_date__lte=end_date
        ).select_related('loan_type')

        loan_deductions = Decimal('0.00')
        line_items = []

        for loan in active_loans:
            if annual:
                # Calculate annual loan deductions
                deduction_amount = PayrollUtils._calculate_annual_loan_deduction(
                    loan, fiscal_year_start, fiscal_year_end, months_in_fiscal_year
                )

                if deduction_amount > Decimal('0.00'):
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'YEARLY-LOAN-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"{loan.loan_type.loan_name}",
                        'amount': deduction_amount,
                        'loan': loan,
                        'created_at':timezone.now()
                    })
            else:
                # Calculate monthly loan deduction
                deduction_amount = PayrollUtils._calculate_monthly_loan_deduction(
                    loan, pay_period
                )
                
                if deduction_amount > Decimal('0.00'):
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-LOAN-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"{loan.loan_type.loan_name}",
                        'amount': deduction_amount,
                        'loan': loan,
                        'created_at':timezone.now()
                    })
                    
                    # Create loan repayment record for monthly calculation
                    PayrollUtils._create_loan_repayment_record(loan, pay_period, deduction_amount)

        return {
            'loan_deductions': Decimal(loan_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }
    
    @staticmethod
    def _create_loan_repayment_record(loan, pay_period, deduction_amount):
        """Create a loan repayment record for tracking the payment"""
        from service_payroll.models import LoanRepayment
        
        try:
            # Create loan repayment record
            loan_repayment = LoanRepayment.objects.create(
                loan=loan,
                pay_period=pay_period,
                repayment_date=pay_period.payment_date,
                amount_paid=deduction_amount,
                principal_amount=deduction_amount,
                interest_amount=Decimal('0.00'),   
                remarks=f"Payroll deduction for {pay_period.period_name}"
            )
            
            return loan_repayment
            
        except Exception as e:
            print(f"Error creating loan repayment record: {str(e)}")
            return None

    @staticmethod
    def _calculate_monthly_loan_deduction(loan, pay_period):
        """Calculate loan deduction for a single month/pay period"""
        
        # Check if repayment should happen during this pay period
        if loan.repayment_start_date > pay_period.end_date:
            return Decimal('0.00')
        
        # Check if loan is already fully paid
        if loan.remaining_balance <= 0:
            return Decimal('0.00')
        
        # Determine repayment frequency based on loan type and company payroll settings
        payroll_frequency = loan.employee.employee_company.payroll_settings.payroll_frequency
        
        # Calculate installment based on repayment type and frequency
        if loan.loan_type.repayment_type == 'MONTHLY':
            # Monthly repayment - check if this pay period aligns with monthly schedule
            if payroll_frequency == 'MONTHLY':
                installment = min(loan.installment_amount, loan.remaining_balance)
            elif payroll_frequency == 'BI_WEEKLY':
                # For bi-weekly payroll, divide monthly installment by 2
                installment = min(loan.installment_amount / 2, loan.remaining_balance)
            elif payroll_frequency == 'WEEKLY':
                # For weekly payroll, divide monthly installment by 4
                installment = min(loan.installment_amount / 4, loan.remaining_balance)
            else:
                installment = min(loan.installment_amount, loan.remaining_balance)
                
        elif loan.loan_type.repayment_type == 'QUARTERLY':
            # Quarterly repayment - check if this is a quarter-end month
            if pay_period.end_date.month % 3 == 0:  # March, June, September, December
                installment = min(loan.installment_amount, loan.remaining_balance)
            else:
                installment = Decimal('0.00')
                
        elif loan.loan_type.repayment_type == 'DEDUCTION':
            # Regular salary deduction
            installment = min(loan.installment_amount, loan.remaining_balance)
            
        elif loan.loan_type.repayment_type == 'LUMP_SUM':
            # Lump sum payment - typically not processed through regular payroll
            installment = Decimal('0.00')
        else:
            # Default to regular installment
            installment = min(loan.installment_amount, loan.remaining_balance)
        
        return installment.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    @staticmethod
    def _calculate_annual_loan_deduction(loan, fiscal_year_start, fiscal_year_end, months_in_fiscal_year):
        """Calculate total loan deductions for the entire fiscal year"""
        
        # Check if loan is active during the fiscal year
        if loan.repayment_start_date > fiscal_year_end:
            return Decimal('0.00')
        
        # Calculate effective start date for deductions within fiscal year
        effective_start = max(loan.repayment_start_date, fiscal_year_start)
        
        # Calculate number of payment periods within the fiscal year
        if loan.loan_type.repayment_type == 'MONTHLY':
            # Calculate months from effective start to fiscal year end
            months_diff = relativedelta(fiscal_year_end, effective_start)
            payment_periods = months_diff.months + (months_diff.years * 12) + 1
            
        elif loan.loan_type.repayment_type == 'QUARTERLY':
            # Calculate quarters within fiscal year
            total_months = months_in_fiscal_year
            payment_periods = (total_months // 3) + (1 if total_months % 3 > 0 else 0)
            
        elif loan.loan_type.repayment_type == 'DEDUCTION':
            # Regular salary deduction - same as monthly
            payment_periods = months_in_fiscal_year
            
        else:
            # Default to monthly
            payment_periods = months_in_fiscal_year
        
        # Calculate total deduction amount
        total_installments = loan.installment_amount * payment_periods
        annual_deduction = min(total_installments, loan.remaining_balance)
        
        return annual_deduction.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    @staticmethod
    def _calculate_advance_deductions(employee, pay_period, fiscal_year_start=None, 
                                    fiscal_year_end=None, months_in_fiscal_year=None, 
                                    annual=False):
        """Calculate salary advance recovery deductions"""
        
        # Set up date range based on calculation type
        if annual and fiscal_year_start and fiscal_year_end:
            start_date = fiscal_year_start
            end_date = fiscal_year_end
        else:
            start_date = pay_period.start_date
            end_date = pay_period.end_date
        
        # Get active salary advances for the employee
        active_advances = SalaryAdvance.objects.filter(
            employee=employee,
            status__in=['PAID'],
            remaining_balance__gt=0,
            recovery_start_period__start_date__lte=end_date
        ).select_related('recovery_start_period')

        advance_deductions = Decimal('0.00')
        line_items = []

        for advance in active_advances:
            if annual:
                # Calculate annual advance deductions
                deduction_amount = PayrollUtils._calculate_annual_advance_deduction(
                    advance, fiscal_year_start, fiscal_year_end, months_in_fiscal_year
                )

                if deduction_amount > Decimal('0.00'):
                    advance_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'YEARLY-ADVANCE-{fiscal_year_start.year}-{fiscal_year_end.year}',
                        'description': f"Advance Recovery",
                        'amount': deduction_amount,
                        'advance': advance,
                        'created_at':timezone.now()
                    })
            else:
                # Calculate monthly advance deduction
                deduction_amount = PayrollUtils._calculate_monthly_advance_deduction(
                    advance, pay_period
                )

                if deduction_amount > Decimal('0.00'):
                    advance_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': f'MONTHLY-ADVANCE-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                        'description': f"Advance Recovery",
                        'amount': deduction_amount,
                        'advance': advance,
                        'created_at':timezone.now()
                    })
                    
                    # Update advance recovery for monthly calculation
                    PayrollUtils._update_advance_recovery(advance, pay_period, deduction_amount)

        return {
            'advance_deductions': Decimal(advance_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'line_items': line_items
        }
    
    @staticmethod
    def _update_advance_recovery(advance, pay_period, deduction_amount):
        try:
            # Update advance totals
            advance.total_recovered += deduction_amount
            advance.remaining_balance -= deduction_amount
            
            # Check if advance is fully recovered
            if advance.remaining_balance <= 0:
                advance.status = 'RECOVERED'
                advance.remaining_balance = Decimal('0.00')
            
            advance.save()
            
            return True
            
        except Exception as e:
            print(f"Error updating advance recovery: {str(e)}")
            return False

    @staticmethod
    def _calculate_monthly_advance_deduction(advance, pay_period):
        """Calculate advance recovery deduction for a single month/pay period"""
        
        # Check if recovery should start during this pay period
        if advance.recovery_start_period.start_date > pay_period.end_date:
            return Decimal('0.00')
        
        # Check if advance is already fully recovered
        if advance.remaining_balance <= 0:
            return Decimal('0.00')
        
        # Check if advance status allows recovery
        if advance.status not in ['PAID', 'APPROVED']:
            return Decimal('0.00')
        
        # Get company payroll frequency
        payroll_frequency = advance.employee.employee_company.payroll_settings.payroll_frequency
        
        # Calculate installment based on payroll frequency
        # Since advance recovery is typically aligned with salary payments
        if payroll_frequency == 'MONTHLY':
            installment = min(advance.installment_amount, advance.remaining_balance)
        elif payroll_frequency == 'BI_WEEKLY':
            # For bi-weekly payroll, check if this period is designated for advance recovery
            # Typically recover on first or second pay period of month
            period_number = PayrollUtils._get_pay_period_number_in_month(pay_period)
            if period_number <= 2:  # Recover in first two pay periods of month
                installment = min(advance.installment_amount / 2, advance.remaining_balance)
            else:
                installment = Decimal('0.00')
        elif payroll_frequency == 'WEEKLY':
            # For weekly payroll, recover in first week of month
            period_number = PayrollUtils._get_pay_period_number_in_month(pay_period)
            if period_number == 1:  # Recover in first week of month
                installment = min(advance.installment_amount, advance.remaining_balance)
            else:
                installment = Decimal('0.00')
        elif payroll_frequency == 'SEMI_MONTHLY':
            # Semi-monthly: recover in first pay period of month
            period_number = PayrollUtils._get_pay_period_number_in_month(pay_period)
            if period_number == 1:
                installment = min(advance.installment_amount, advance.remaining_balance)
            else:
                installment = Decimal('0.00')
        else:
            # Default to regular installment for other frequencies
            installment = min(advance.installment_amount, advance.remaining_balance)
        
        return installment.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    
    @staticmethod
    def _get_pay_period_number_in_month(pay_period):
        """Get the sequence number of pay period within the month"""
        try:
            # Get the start of the month for the pay period
            month_start = pay_period.start_date.replace(day=1)
            
            # Count how many pay periods have started before this one in the same month
            from service_payroll.models import PayPeriod
            
            earlier_periods = PayPeriod.objects.filter(
                company=pay_period.company,
                start_date__gte=month_start,
                start_date__lt=pay_period.start_date,
                start_date__month=pay_period.start_date.month,
                start_date__year=pay_period.start_date.year
            ).count()
            
            # Return 1-based index
            return earlier_periods + 1
            
        except Exception as e:
            print(f"Error getting pay period number: {str(e)}")
            return 1

    @staticmethod
    def _calculate_annual_advance_deduction(advance, fiscal_year_start, fiscal_year_end, months_in_fiscal_year):
        """Calculate total advance recovery deductions for the entire fiscal year"""
        
        # Check if advance recovery starts within the fiscal year
        if advance.recovery_start_period.start_date > fiscal_year_end:
            return Decimal('0.00')
        
        # Calculate effective start date for recovery within fiscal year
        effective_start = max(advance.recovery_start_period.start_date, fiscal_year_start)
        
        # Calculate number of recovery periods within the fiscal year
        months_diff = relativedelta(fiscal_year_end, effective_start)
        recovery_months = months_diff.months + (months_diff.years * 12) + 1
        
        # Ensure we don't exceed the planned recovery installments
        remaining_installments = advance.recovery_installments - (advance.total_recovered / advance.installment_amount)
        recovery_periods = min(recovery_months, int(remaining_installments))
        
        if recovery_periods <= 0:
            return Decimal('0.00')
        
        # Calculate total recovery amount for the fiscal year
        total_recovery = advance.installment_amount * recovery_periods
        annual_deduction = min(total_recovery, advance.remaining_balance)
        
        return annual_deduction.quantize(Decimal('1'), rounding=ROUND_HALF_UP)


    @staticmethod
    def send_payroll_email(request,employee, payroll_record, employee_calc_data):
        """Send payroll statement email to employee"""
        try:
            # Get employee email
            try:
                employee_email = employee.employeecontactinformation.employee_personal_email
                if not employee_email:
                    employee_email = employee.employeecontactinformation.employee_office_email
            except:
                print(f"No email found for employee {employee.employee_id}")
                return False, "No email address found"
 
            # Get attendance data
            attendance_data = PayrollUtils._get_attendance_breakdown(
                employee, payroll_record.payroll_run.pay_period
            )
            
            # Get company info
            company = employee.employee_company
            # Get bank details
            try:
                bank_info = employee.employeebankinformation
                bank_name = bank_info.bank_name or "Not Available"
                account_number = bank_info.account_number or "Not Available"
            except:
                bank_name = "Not Available"
                account_number = "Not Available"
            
            # Get line items breakdown
            line_items_breakdown = PayrollUtils._get_line_items_breakdown(payroll_record)
            
            # Prepare email context
            context = {
                'company_name': company.name,
                'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                'month_year': payroll_record.payroll_run.pay_period.period_name,
                'employee_id': employee.employee_id,
                'employee_name': f"{employee.employee_full_name()}",
                'designation': employee.employee_designation.title if employee.employee_designation else '',
                'department': employee.employee_department.name if employee.employee_department else '',
                'bank_name': bank_name,
                'account_number': account_number,
                
                # Attendance data
                'attendance': attendance_data,
                
                # Salary components
                'base_salary': employee.salary_assignments.first().salary_amount,
                'allowances': line_items_breakdown['allowances'],
                'total_allowances': payroll_record.total_allowances,
                'overtime': line_items_breakdown['overtime'],
                'total_overtime': payroll_record.total_overtime,
                'bonuses': line_items_breakdown['bonuses'],
                'total_bonuses': payroll_record.total_bonuses,
                'gross_salary': payroll_record.gross_salary,
                
                # Deductions
                'deductions': line_items_breakdown['deductions'],
                'loan_deductions': line_items_breakdown['loan_deductions'],
                'advance_deductions': line_items_breakdown['advance_deductions'],
                'tax_deductions': payroll_record.tax_deductions,
                'total_deductions': payroll_record.total_deductions,
                
                # Net payment
                'net_salary': payroll_record.net_salary,
                
                # Working data
                'working_data': employee_calc_data.get('working_data', {}),
                'total_working_days': payroll_record.total_working_days,
                'days_worked': payroll_record.days_worked,
                'days_absent': payroll_record.days_absent,
                'days_on_leave': payroll_record.days_on_leave,
            }
            
            
            # Send email with DOC attachment
            success, message, log_id = AutomatedEmailService.send_email(
                to_emails=[employee_email],
                subject=f"Payroll Slip for {context['month_year']}",
                template_name='payroll_statement',
                context_data=context,
                purpose='auth'
            )
            
            return success, message
            
        except Exception as e:
            print(f"Error sending payroll email: {str(e)}")
            return False, str(e)


            return False, str(e)
    @staticmethod
    def _get_attendance_breakdown(employee, pay_period):
        """Get detailed attendance breakdown"""
        
        # Get attendance records for the period
        attendance_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[pay_period.start_date, pay_period.end_date]
        )
        
        # Count by status
        present_days = attendance_records.filter(Q(status='present') | Q(status='exchanged leave')).count()
        late_days = attendance_records.filter(status='late').count()
        half_days = attendance_records.filter(status='half day').count()
        absent_days = attendance_records.filter(status='absent').count()
        leave_days = attendance_records.filter(status='on leave').count()
        
        # Calculate totals
        total_days_in_month = (pay_period.end_date - pay_period.start_date).days + 1
        total_working_days = present_days + late_days + half_days
        
        return {
            'present_days': present_days,
            'late_days': late_days,
            'half_days': half_days,
            'absent_days': absent_days,
            'leave_days': leave_days,
            'total_working_days': total_working_days,
            'total_days_in_month': total_days_in_month
        }
    
    @staticmethod
    def _get_line_items_breakdown(payroll_record):
        """Get detailed breakdown of line items"""
        
        line_items = payroll_record.line_items.all()
        
        breakdown = {
            'allowances': [],
            'deductions': [],
            'overtime': [],
            'bonuses': [],
            'loan_deductions': [],
            'advance_deductions': [],
            'tax_deductions': []
        }
        
        for item in line_items:
            item_data = {
                'description': item.description,
                'amount': item.amount
            }
            
            if item.line_item_type == 'ALLOWANCE':
                breakdown['allowances'].append(item_data)
            elif item.line_item_type == 'DEDUCTION':
                breakdown['deductions'].append(item_data)
            elif item.line_item_type == 'OVERTIME':
                breakdown['overtime'].append(item_data)
            elif item.line_item_type == 'BONUS':
                breakdown['bonuses'].append(item_data)
            elif item.line_item_type == 'LOAN':
                breakdown['loan_deductions'].append(item_data)
            elif item.line_item_type == 'ADVANCE':
                breakdown['advance_deductions'].append(item_data)
            elif item.line_item_type == 'TAX':
                breakdown['tax_deductions'].append(item_data)
        
        return breakdown
    


class AdvancedPayrollCalculationUtils:
    """Advanced utility class for complex payroll calculations"""

    @staticmethod
    def calculate_tax_deduction(gross_salary: Decimal,
                                company_id: int) -> Tuple[Decimal, List[Dict]]:
        """
        Calculate tax deductions based on tax brackets and employee details.

        Args:
            gross_salary: Employee's gross salary for the period
            employee: Employee instance
            company_id: Company ID for tax bracket lookup

        Returns:
            Tuple of (total_tax_amount, tax_breakdown_list)
        """
        try:
            # Get applicable tax brackets for the company
            tax_brackets = TaxBracket.objects.filter(
                company=company_id,
                is_active=True,
                effective_from__lte=timezone.now().date()
            ).order_by('min_amount')

            if not tax_brackets.exists():
                return Decimal('0.00'), []

            # Calculate annual salary for tax bracket application
            annual_salary = gross_salary * 12  # Assuming monthly payroll

            total_tax = Decimal('0.00')
            tax_breakdown = []
            remaining_income = annual_salary

            for bracket in tax_brackets:
                if remaining_income <= 0:
                    break

                # Calculate taxable amount for this bracket
                if bracket.max_amount:
                    bracket_range = min(remaining_income, bracket.max_amount - bracket.min_amount)
                else:
                    bracket_range = remaining_income

                if bracket_range > 0:
                    bracket_tax = (bracket_range * bracket.tax_rate) / 100
                    total_tax += bracket_tax

                    tax_breakdown.append({
                        'bracket_name': bracket.bracket_name,
                        'min_income': bracket.min_amount,
                        'max_income': bracket.max_amount,
                        'tax_rate': bracket.tax_rate,
                        'taxable_amount': bracket_range,
                        'tax_amount': bracket_tax
                    })

                    remaining_income -= bracket_range

            # Convert annual tax to monthly
            monthly_tax = total_tax / 12

            return monthly_tax.quantize(Decimal('1'), rounding=ROUND_HALF_UP), tax_breakdown

        except Exception as e:
            print(f"Error calculating tax deduction: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def calculate_prorated_salary(base_salary: Decimal, start_date: datetime.date,
                                  end_date: datetime.date, joining_date: datetime.date = None,
                                  leaving_date: datetime.date = None) -> Decimal:
        """
        Calculate prorated salary for employees who joined or left during the pay period.

        Args:
            base_salary: Employee's base salary
            start_date: Pay period start date
            end_date: Pay period end date
            joining_date: Employee's joining date (if applicable)
            leaving_date: Employee's leaving date (if applicable)

        Returns:
            Prorated salary amount
        """
        try:
            # Calculate total days in pay period
            total_days = (end_date - start_date).days + 1

            # Calculate actual working days
            actual_start = max(start_date, joining_date) if joining_date else start_date
            actual_end = min(end_date, leaving_date) if leaving_date else end_date

            if actual_start > actual_end:
                return Decimal('0.00')

            working_days = (actual_end - actual_start).days + 1

            # Calculate prorated salary
            prorated_salary = (base_salary * working_days) / total_days

            return prorated_salary.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        except Exception as e:
            print(f"Error calculating prorated salary: {str(e)}")
            return base_salary

    @staticmethod
    def calculate_overtime_amount(employee: 'EmployeeBasicInformation', overtime_hours: Decimal,
                                  base_salary: Decimal, overtime_rate: Decimal = None) -> Decimal:
        """
        Calculate overtime amount based on various overtime calculation methods.

        Args:
            employee: Employee instance
            overtime_hours: Number of overtime hours
            base_salary: Employee's base salary
            overtime_rate: Override overtime rate (optional)

        Returns:
            Calculated overtime amount
        """
        try:
            if overtime_hours <= 0:
                return Decimal('0.00')

            # Get company's payroll settings for overtime calculation
            company = employee.employee_company

            # Default overtime rate is 1.5x (150%)
            if overtime_rate is None:
                overtime_rate = Decimal('1.5')

            # Calculate hourly rate from monthly salary
            # Assuming 8 hours per day, 22 working days per month
            standard_hours_per_month = Decimal('176')  # 8 * 22
            hourly_rate = base_salary / standard_hours_per_month

            # Calculate overtime amount
            overtime_amount = overtime_hours * hourly_rate * overtime_rate

            return overtime_amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        except Exception as e:
            print(f"Error calculating overtime amount: {str(e)}")
            return Decimal('0.00')

    @staticmethod
    def calculate_loan_installment_deduction(employee: 'EmployeeBasicInformation',
                                             pay_period: 'PayPeriod') -> Tuple[Decimal, List[Dict]]:
        """
        Calculate loan installment deductions for the pay period.

        Args:
            employee: Employee instance
            pay_period: Pay period instance

        Returns:
            Tuple of (total_loan_deductions, loan_details_list)
        """
        try:
            # Get active loans for the employee
            active_loans = EmployeeLoan.objects.filter(
                employee=employee,
                status='ACTIVE',
                remaining_balance__gt=0
            )

            total_deductions = Decimal('0.00')
            loan_details = []

            for loan in active_loans:
                # Check if installment is due in this pay period
                if loan.repayment_start_date <= pay_period.end_date:
                    installment_amount = min(loan.installment_amount, loan.remaining_balance)

                    if installment_amount > 0:
                        total_deductions += installment_amount

                        loan_details.append({
                            'loan_id': loan.id,
                            'loan_type': loan.loan_type.loan_name,
                            'installment_amount': installment_amount,
                            'remaining_balance': loan.remaining_balance,
                            'due_date': loan.repayment_start_date
                        })

            return total_deductions, loan_details

        except Exception as e:
            print(f"Error calculating loan deductions: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def calculate_advance_recovery(employee: 'EmployeeBasicInformation',
                                   pay_period: 'PayPeriod') -> Tuple[Decimal, List[Dict]]:
        """
        Calculate salary advance recovery for the pay period.

        Args:
            employee: Employee instance
            pay_period: Pay period instance

        Returns:
            Tuple of (total_advance_recovery, advance_details_list)
        """
        try:
            # Get approved advances with remaining balance
            active_advances = SalaryAdvance.objects.filter(
                employee=employee,
                status='APPROVED',
                remaining_balance__gt=0
            )

            total_recovery = Decimal('0.00')
            advance_details = []

            for advance in active_advances:
                recovery_amount = min(advance.installment_amount, advance.remaining_balance)

                if recovery_amount > 0:
                    total_recovery += recovery_amount

                    advance_details.append({
                        'advance_id': advance.id,
                        'advance_date': advance.advance_date,
                        'recovery_amount': recovery_amount,
                        'remaining_balance': advance.remaining_balance,
                        'installment_amount': advance.installment_amount
                    })

            return total_recovery, advance_details

        except Exception as e:
            print(f"Error calculating advance recovery: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def validate_payroll_calculation(payroll_record: 'PayrollRecord') -> Dict:
        """
        Validate payroll calculation for accuracy and completeness.

        Args:
            payroll_record: PayrollRecord instance to validate

        Returns:
            Dictionary with validation results
        """
        validation_results = {
            'is_valid': True,
            'warnings': [],
            'errors': []
        }

        try:
            # Validate gross salary calculation
            calculated_gross = (
                    payroll_record.base_salary +
                    payroll_record.total_allowances +
                    payroll_record.total_overtime +
                    payroll_record.total_bonuses
            )

            if abs(calculated_gross - payroll_record.gross_salary) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Gross salary mismatch: calculated {calculated_gross}, recorded {payroll_record.gross_salary}"
                )
                validation_results['is_valid'] = False

            # Validate net salary calculation
            calculated_net = payroll_record.gross_salary - payroll_record.total_deductions

            if abs(calculated_net - payroll_record.net_salary) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Net salary mismatch: calculated {calculated_net}, recorded {payroll_record.net_salary}"
                )
                validation_results['is_valid'] = False

            # Validate total deductions
            calculated_deductions = (
                    payroll_record.tax_deductions +
                    payroll_record.loan_deductions +
                    payroll_record.advance_deductions
            )

            # Add other deductions from line items
            other_deductions = payroll_record.line_items.filter(
                line_item_type__in=['DEDUCTION', 'OTHER']
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

            calculated_deductions += other_deductions

            if abs(calculated_deductions - payroll_record.total_deductions) > Decimal('0.01'):
                validation_results['warnings'].append(
                    f"Deductions total mismatch: calculated {calculated_deductions}, recorded {payroll_record.total_deductions}"
                )

            # Check for negative net salary
            if payroll_record.net_salary < 0:
                validation_results['warnings'].append(
                    f"Negative net salary: {payroll_record.net_salary}"
                )

            # Check working days logic
            if payroll_record.days_worked + payroll_record.days_absent + payroll_record.days_on_leave > payroll_record.total_working_days:
                validation_results['errors'].append(
                    "Working days calculation error: sum of worked, absent, and leave days exceeds total working days"
                )
                validation_results['is_valid'] = False

        except Exception as e:
            validation_results['errors'].append(f"Validation error: {str(e)}")
            validation_results['is_valid'] = False

        return validation_results

    @staticmethod
    def generate_payroll_report_data(payroll_run: 'PayrollRun') -> Dict:
        """
        Generate comprehensive payroll report data.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with comprehensive payroll report data
        """
        try:
            records = payroll_run.payroll_records.all()

            # Basic summary
            summary = {
                'payroll_run_id': payroll_run.id,
                'payroll_run_name': payroll_run.run_name,
                'company': payroll_run.company.name,
                'pay_period': payroll_run.pay_period.period_name,
                'status': payroll_run.status,
                'total_employees': records.count(),
                'calculation_date': payroll_run.calculation_completed_at,
                'approval_date': payroll_run.approved_at,
                'finalization_date': payroll_run.finalized_at,
            }

            # Financial summary
            financial_summary = {
                'total_base_salary': records.aggregate(Sum('base_salary'))['base_salary__sum'] or 0,
                'total_allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
                'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
                'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                'total_tax_deductions': records.aggregate(Sum('tax_deductions'))['tax_deductions__sum'] or 0,
                'total_loan_deductions': records.aggregate(Sum('loan_deductions'))['loan_deductions__sum'] or 0,
                'total_advance_deductions': records.aggregate(Sum('advance_deductions'))[
                                                'advance_deductions__sum'] or 0,
                'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
            }

            # Department-wise breakdown
            department_breakdown = []
            departments = records.values('employee__employee_department__name').distinct()

            for dept in departments:
                dept_name = dept['employee__employee_department__name'] or 'No Department'
                dept_records = records.filter(employee__employee_department__name=dept_name)

                department_breakdown.append({
                    'department': dept_name,
                    'employee_count': dept_records.count(),
                    'total_gross': dept_records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                    'total_net': dept_records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                })

            # Line item breakdown
            line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run
            ).values('line_item_type').annotate(
                total_amount=Sum('amount'),
                count=Count('id')
            )

            line_item_breakdown = list(line_items)

            # Payment method summary
            payment_methods = PaymentMethod.objects.filter(
                employee__in=[record.employee for record in records],
                is_primary=True
            ).values('method_type').annotate(
                employee_count=Count('employee'),
                total_amount=Sum('employee__payroll_records__net_salary',
                                 filter=Q(employee__payroll_records__payroll_run=payroll_run))
            )

            payment_method_summary = list(payment_methods)

            return {
                'summary': summary,
                'financial_summary': financial_summary,
                'department_breakdown': department_breakdown,
                'line_item_breakdown': line_item_breakdown,
                'payment_method_summary': payment_method_summary,
                'generated_at': timezone.now()
            }

        except Exception as e:
            print(f"Error generating payroll report: {str(e)}")
            return {}


class PayrollIntegrationUtils:
    """Utility class for integrating payroll with other systems"""

    @staticmethod
    def prepare_bank_transfer_file(payroll_run: 'PayrollRun', file_format: str = 'csv') -> Dict:
        """
        Prepare bank transfer file data for salary payments.

        Args:
            payroll_run: PayrollRun instance
            file_format: Format for the file ('csv', 'excel', 'txt')

        Returns:
            Dictionary with file data and metadata
        """
        try:
            records = payroll_run.payroll_records.filter(
                is_paid=False,
                net_salary__gt=0
            ).select_related('employee').prefetch_related(
                'employee__payment_methods'
            )

            transfer_data = []

            for record in records:
                # Get primary payment method
                payment_method = record.employee.payment_methods.filter(
                    is_primary=True,
                    is_active=True,
                    method_type='BANK'
                ).first()

                if payment_method:
                    credentials = payment_method.credentials

                    transfer_data.append({
                        'employee_id': record.employee.employee_id,
                        'employee_name': f"{record.employee.employee_first_name} {record.employee.employee_last_name}",
                        'account_number': credentials.get('account_number'),
                        'bank_name': credentials.get('bank_name'),
                        'branch_name': credentials.get('branch_name'),
                        'routing_number': credentials.get('routing_number'),
                        'swift_code': credentials.get('swift_code'),
                        'amount': str(record.net_salary),
                        'currency': 'USD',  # Can be made configurable
                        'reference': f"Salary-{payroll_run.pay_period.period_name}-{record.employee.employee_id}"
                    })

            return {
                'transfer_data': transfer_data,
                'total_amount': sum(Decimal(item['amount']) for item in transfer_data),
                'total_records': len(transfer_data),
                'payroll_run_id': payroll_run.id,
                'company': payroll_run.company.name,
                'pay_period': payroll_run.pay_period.period_name,
                'generated_at': timezone.now()
            }

        except Exception as e:
            print(f"Error preparing bank transfer file: {str(e)}")
            return {}

    @staticmethod
    def update_loan_balances_after_payroll(payroll_run: 'PayrollRun') -> Dict:
        """
        Update loan balances after payroll finalization.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with update results
        """
        try:
            updated_loans = []

            # Get all loan line items from this payroll run
            loan_line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='LOAN',
                loan__isnull=False
            ).select_related('loan')

            for line_item in loan_line_items:
                loan = line_item.loan
                old_balance = loan.remaining_balance

                # Update loan balance
                loan.remaining_balance -= line_item.amount
                loan.total_paid += line_item.amount

                # Check if loan is fully paid
                if loan.remaining_balance <= 0:
                    loan.status = 'COMPLETED'
                    loan.remaining_balance = Decimal('0.00')

                loan.save()

                updated_loans.append({
                    'loan_id': loan.id,
                    'employee_id': loan.employee.employee_id,
                    'payment_amount': line_item.amount,
                    'old_balance': old_balance,
                    'new_balance': loan.remaining_balance,
                    'status': loan.status
                })

            return {
                'updated_loans': updated_loans,
                'total_updated': len(updated_loans),
                'total_amount_paid': sum(item['payment_amount'] for item in updated_loans)
            }

        except Exception as e:
            print(f"Error updating loan balances: {str(e)}")
            return {}

    @staticmethod
    def update_advance_balances_after_payroll(payroll_run: 'PayrollRun') -> Dict:
        """
        Update salary advance balances after payroll finalization.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with update results
        """
        try:
            updated_advances = []

            # Get all advance line items from this payroll run
            advance_line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='ADVANCE',
                advance__isnull=False
            ).select_related('advance')

            for line_item in advance_line_items:
                advance = line_item.advance
                old_balance = advance.remaining_balance

                # Update advance balance
                advance.remaining_balance -= line_item.amount
                advance.total_recovered += line_item.amount

                # Check if advance is fully recovered
                if advance.remaining_balance <= 0:
                    advance.status = 'COMPLETED'
                    advance.remaining_balance = Decimal('0.00')

                advance.save()

                updated_advances.append({
                    'advance_id': advance.id,
                    'employee_id': advance.employee.employee_id,
                    'recovery_amount': line_item.amount,
                    'old_balance': old_balance,
                    'new_balance': advance.remaining_balance,
                    'status': advance.status
                })

            return {
                'updated_advances': updated_advances,
                'total_updated': len(updated_advances),
                'total_amount_recovered': sum(item['recovery_amount'] for item in updated_advances)
            }

        except Exception as e:
            print(f"Error updating advance balances: {str(e)}")
            return {}