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
    EmployeeDeduction,OvertimeRecord,BonusRecord,PayrollSettings
)
from business_company.models import Holiday
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils
from attendance.models import AttendanceRecord
from ..utils.utils_tax import TaxCalculationService
from ..utils.utils_workhours import get_working_hours_per_month
import pandas as pd
from io import BytesIO
import os
from django.conf import settings
from datetime import date
from utils.services.email.automated_email_service import AutomatedEmailService
from docx import Document
from docx.shared import Inches, Pt
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.shared import OxmlElement, qn

class PayrollUtils:

    @staticmethod
    def export_payroll_calculations_to_excel(calculation_data_list, payroll_run):
        """Export payroll calculation data to Excel file"""
        try:
            # Create Excel writer
            output = BytesIO()
            
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                # Summary sheet
                summary_data = []
                for emp_data in calculation_data_list:
                    summary_data.append({
                        'Employee ID': emp_data.get('employee_id'),
                        'Employee Name': emp_data.get('employee_name'),
                        'Base Salary': int(emp_data.get('base_salary')),
                        'Monthly Salary': int(emp_data.get('monthly_salary')),
                        'Annual Salary': int(emp_data.get('annual_salary')),
                        'Total Allowances': int(emp_data.get('total_allowances')),
                        'Total Overtime': int(emp_data.get('total_overtime')),
                        'Total Bonuses': int(emp_data.get('total_bonuses')),
                        'Gross Salary': int(emp_data.get('gross_salary')),
                        'Total Deductions': int(emp_data.get('total_deductions')),
                        'Tax Deductions': int(emp_data.get('tax_deductions')),
                        f'Net Salary ({payroll_run.pay_period.period_name})': int(emp_data.get('net_salary'))
                    })
                
                pd.DataFrame(summary_data).to_excel(writer, sheet_name='Summary', index=False)
                
                # Detailed calculations for each employee
                for emp_data in calculation_data_list:
                    emp_id = emp_data.get('employee_id')
                    
                    # Working data sheet
                    working_df = pd.DataFrame([emp_data.get('working_data', {})]).T
                    working_df.columns = ['Value']
                    working_df.to_excel(writer, sheet_name=f'{emp_id}_Working_Data')
                    
                    # Allowances detail
                    if emp_data.get('allowance_details'):
                        pd.DataFrame(emp_data['allowance_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Allowances', index=False)
                    
                    # Overtime detail
                    if emp_data.get('overtime_details'):
                        pd.DataFrame(emp_data['overtime_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Overtime', index=False)
                    
                    # Bonus detail
                    if emp_data.get('bonus_details'):
                        pd.DataFrame(emp_data['bonus_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Bonuses', index=False)
                    
                    # Deductions detail
                    if emp_data.get('deduction_details'):
                        pd.DataFrame(emp_data['deduction_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Deductions', index=False)
                    
                    # Tax calculations detail
                    if emp_data.get('tax_details'):
                        pd.DataFrame(emp_data['tax_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Tax_Calc', index=False)
                    
                    # Loan details
                    if emp_data.get('loan_details'):
                        pd.DataFrame(emp_data['loan_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Loans', index=False)
                    
                    # Advance details
                    if emp_data.get('advance_details'):
                        pd.DataFrame(emp_data['advance_details']).to_excel(
                            writer, sheet_name=f'{emp_id}_Advances', index=False)
            
            # Save file
            filename = f"payroll_calculations_{payroll_run.run_name}_{payroll_run.pay_period.period_name}.xlsx"
            file_path = os.path.join(settings.MEDIA_ROOT, 'payroll_exports', filename)
            
            # Create directory if it doesn't exist
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            
            with open(file_path, 'wb') as f:
                f.write(output.getvalue())
            
            return file_path
            
        except Exception as e:
            print(f"Error exporting to Excel: {str(e)}")
            return None
        
    @staticmethod
    def _calculate_employee_payroll(payroll_settings,payroll_run, employee, include_overtime=True,
                                   include_bonuses=True, include_loans=True, include_advances=True,
                                   allowance_taxable=True,overtime_taxable=True,bonus_taxable=True,
                                   employee_calc_data=None):
        """Calculate payroll for a single employee"""
        try:
            # Get employee's active salary structure
            with transaction.atomic():
                salary_structure = EmployeeSalaryStructure.objects.filter(
                    employee=employee,
                    employee__employee_status='Active',
                    is_active=True,
                    effective_from__gt = date(2000, 1, 1)).filter(
                    Q(effective_to__isnull=True) | Q(effective_to__gt = date.today())).order_by('-effective_from').first()

                if not salary_structure:
                    print(f"skipping employee {employee.employee_id} - no active salary structure found")
                    return None

                # Get salary details
                salary_type, base_salary = salary_structure.salary_type
                
                # Calculate working days and hours
                working_data = PayrollUtils._calculate_working_data(employee, payroll_run.pay_period)
                print()
                print("working data")
                print(working_data)
                print()

                employee_calc_data['working_data'] = working_data
                
                # Calculate actual base salary based on working hours/days. Less chances to use this
                if salary_type == "HOURLY_RATE":
                    #base salary = an hour rate here
                    print()
                    print("for salary type = hourly rate, the monthly salary is based on hour_rate * total_working hours in this month")
                    monthly_salary = Decimal(base_salary * working_data['total_workhours']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                    ground_truth_salary = Decimal(salary_structure.salary_amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) #monthly
                    print(f"monthly salary: {monthly_salary}, ground truth salary (expected salary in every month for the hour rate based on standard working hours): {ground_truth_salary}")
                    print()
                else:
                    #base salary equals monthly salary here otherwise
                    if payroll_settings.allow_negative_pay:
                        print("Negastive Pay Enabled in Payroll Settings")
                        print()
                        print("for salary type = monthly salary (fixed), but calculations are based on how many hours worked. If hours worked lower than overall total working hour in the month then penalised!")
                        print()
                        ground_truth_salary = Decimal(base_salary).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) #monthly
                        working_hours_per_month = Decimal(get_working_hours_per_month(employee.employee_company)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                        monthly_salary = Decimal((ground_truth_salary/working_hours_per_month) * working_data['total_workhours']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                        if monthly_salary > ground_truth_salary:
                            monthly_salary = Decimal(base_salary)
                    else:
                        ground_truth_salary = Decimal(base_salary).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) #monthly
                        monthly_salary = base_salary
                        print()

                employee_calc_data.update({
                    'salary_type': salary_type,
                    'base_salary': base_salary,
                    'monthly_salary': monthly_salary,
                    'ground_truth_salary': ground_truth_salary
                })

                #fiscal year details
                fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(payroll_run.company,ground_truth_salary,employee,payroll_run.pay_period)
                annual_salary = fiscal_year_details['fiscal_year_amount']
                fiscal_start_year = fiscal_year_details['fiscal_year_start']
                fiscal_end_year = fiscal_year_details['fiscal_year_end']
                months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']
                monthly_gross_salary = 0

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

                employee_calc_data.update({
                'annual_salary': annual_salary,
                'fiscal_start_year': fiscal_start_year,
                'fiscal_end_year': fiscal_end_year,
                'months_in_fiscal_year': months_in_fiscal_year
                })

                # Calculate allowances
                allowance_data = PayrollUtils._calculate_allowances(employee=employee,annual_salary=annual_salary,monthly_salary=monthly_salary,
                                                            company=payroll_run.company,pay_period=payroll_run.pay_period,allowance_taxable=allowance_taxable,
                                                            fiscal_year_start=fiscal_start_year,
                                                            fiscal_year_end=fiscal_end_year,months_in_fiscal_year=months_in_fiscal_year,annual=False)

                print("allowance_data for the month")
                print(allowance_data)
                print()

                employee_calc_data['total_allowances'] = allowance_data['total_allowances']
                employee_calc_data['allowance_details'] = allowance_data['line_items']
                
                if payroll_settings.overtime_calculation_enabled:
                    # Calculate overtime
                    overtime_data = PayrollUtils._calculate_overtime(employee, payroll_run.pay_period,fiscal_start_year,fiscal_end_year,
                                                                    annual=False,overtime_taxable=overtime_taxable) if include_overtime else {
                        'total_overtime': Decimal('0.00'),
                        'overtime_hours': Decimal('0.00'),
                        'line_items': []
                    }

                    print("overtime_data")
                    print(overtime_data)
                    print()

                    monthly_gross_salary = monthly_gross_salary + overtime_data['total_overtime']
                    employee_calc_data['total_overtime'] = overtime_data['total_overtime']
                    employee_calc_data['overtime_details'] = overtime_data['line_items']
                else:

                    overtime_data = {
                        'total_overtime': Decimal('0.00'),
                        'overtime_hours': Decimal('0.00'),
                        'line_items': []
                    }
                    employee_calc_data['total_overtime'] = Decimal('0.00')
                    employee_calc_data['overtime_details'] = []

                    print("Overtime calculation is disabled from payroll settings, so no overtime data")
                    print(overtime_data)
                    print()


                
                # Calculate bonuses
                bonus_data = PayrollUtils._calculate_bonuses(employee, payroll_run.pay_period,fiscal_start_year,fiscal_end_year,
                                                            annual=False,bonus_taxable=bonus_taxable) if include_bonuses else {
                    'total_bonuses': Decimal('0.00'),
                    'line_items': []
                }

                print("bonus_data")
                print(bonus_data)
                print()

                employee_calc_data['total_bonuses'] = bonus_data['total_bonuses']
                employee_calc_data['bonus_details'] = bonus_data['line_items']

                # Calculate gross salary
                monthly_gross_salary = (base_salary+ allowance_data['total_allowances'] + bonus_data['total_bonuses'])
                
                print("monthly_gross_salary")
                print(monthly_gross_salary)
                print()

                employee_calc_data['gross_salary'] = monthly_gross_salary

                # Calculate deductions
                deduction_data = PayrollUtils._calculate_deductions(employee=employee,annual_salary=annual_salary,monthly_salary=monthly_gross_salary,
                                                            company=payroll_run.company,pay_period=payroll_run.pay_period,
                                                            fiscal_year_start=fiscal_start_year,fiscal_year_end=fiscal_end_year,
                                                            months_in_fiscal_year=months_in_fiscal_year,annual=False)

                print("deduction_data")
                print(deduction_data)
                print()
                
                employee_calc_data['deduction_details'] = deduction_data['line_items']
                
                # Calculate loan deductions
                loan_data = PayrollUtils._calculate_loan_deductions(employee=employee,pay_period=payroll_run.pay_period,
                                                                    fiscal_year_start=fiscal_start_year,fiscal_year_end=fiscal_end_year,
                                                                    months_in_fiscal_year=months_in_fiscal_year,annual=False) if include_loans else {
                    'loan_deductions': Decimal('0.00'),
                    'line_items': []
                }

                print("loan_data")
                print(loan_data)
                print()
                
                employee_calc_data['loan_details'] = loan_data['line_items']

                # Calculate advance deductions
                advance_data = PayrollUtils._calculate_advance_deductions(employee=employee,pay_period=payroll_run.pay_period,
                                                                    fiscal_year_start=fiscal_start_year,fiscal_year_end=fiscal_end_year,
                                                                    months_in_fiscal_year=months_in_fiscal_year,annual=False) if include_advances else {
                    'advance_deductions': Decimal('0.00'),
                    'line_items': []
                }

                print("advance_data")
                print(advance_data)
                print()

                employee_calc_data['advance_details'] = advance_data['line_items']

                # Calculate total deductions
                total_deductions = (deduction_data['total_deductions'] + loan_data['loan_deductions'] + advance_data['advance_deductions']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

                print("total deductions")
                print(total_deductions)
                print()

                employee_calc_data['total_deductions'] = total_deductions
                
                # Calculate net salary
                net_salary = (monthly_gross_salary - total_deductions).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

                print("net salary for the month")
                print(net_salary)
                print()

                if payroll_settings.tax_calculation_enabled:
                    # Calculate tax
                    print("annual salary before tax calcution")
                    print(annual_salary)
                    print()
                    tax_data = PayrollUtils._calculate_tax(annual_salary=annual_salary,company=payroll_run.company,employee=employee,
                                                        monthly_salary=monthly_salary,payroll_run=payroll_run,taxable=True,fiscal_start_year=fiscal_start_year,
                                                        fiscal_end_year=fiscal_end_year,months_in_fiscal_year=months_in_fiscal_year,annual=True)
                    print("tax_data")
                    print(tax_data)
                    print()
                    
                    net_salary = net_salary - tax_data['monthly_tax']
                    employee_calc_data['tax_deductions'] = tax_data['monthly_tax']
                    employee_calc_data['tax_details'] = tax_data['line_items']
                else:
                    tax_data = {'monthly_tax': Decimal('0.00'), 'line_items': []}
                    employee_calc_data['tax_deductions'] = Decimal('0.00')
                    employee_calc_data['tax_details'] = []

                    print("Tax calculation is disabled from payroll settings, so no tax data")
                    print(overtime_data)
                    print()

                print("net_salary after tax deduction for the month")
                print(net_salary)
                print()

                employee_calc_data['net_salary'] = net_salary

                # Create payroll record
                payroll_record = PayrollRecord.objects.create(
                    payroll_run=payroll_run,
                    employee=employee,
                    base_salary=max(0,base_salary),
                    total_allowances=allowance_data['total_allowances'],
                    total_overtime=overtime_data['total_overtime'],
                    total_bonuses=bonus_data['total_bonuses'],
                    gross_salary=max(0,monthly_gross_salary),
                    total_deductions=total_deductions,
                    tax_deductions=tax_data['monthly_tax'],
                    loan_deductions=loan_data['loan_deductions'],
                    advance_deductions=advance_data['advance_deductions'],
                    net_salary=max(0,net_salary),
                    total_days_in_the_month = working_data['total_days_in_the_month'],
                    total_working_days=working_data['total_working_days'],
                    days_worked=working_data['days_worked'],
                    days_absent=working_data['days_absent'],
                    days_on_leave=working_data['days_on_leave'],
                    overtime_hours=overtime_data['overtime_hours']
                )

                # Create all line items
                all_line_items = (allowance_data['line_items'] + overtime_data['line_items'] + 
                                bonus_data['line_items'] + deduction_data['line_items'] + 
                                tax_data['line_items'] + loan_data['line_items'] + 
                                advance_data['line_items'])

                PayrollLineItem.objects.bulk_create([
                    PayrollLineItem(
                        payroll_record=payroll_record,
                        **{k: v for k, v in item_data.items() if (k != 'calculation_type' and k != 'overtime_paid')}
                    )
                    for item_data in all_line_items
                ])

                return payroll_record

        except Exception as e:
            print(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")
            raise Exception(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")

    @staticmethod
    def _calculate_working_data(employee, pay_period):
        """Calculate working days, hours, and leave data"""


        on_leave_records = AttendanceRecord.objects.filter(
            employee=employee,
            date__range=[pay_period.start_date, pay_period.end_date],
            status__in=['on_leave']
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
        
        # Calculate totals
        totals = attendance_records.aggregate(
            total_workhours=Sum('workhours'),
            total_overtime=Sum('overtime_hours')
        )
        total_working_days_in_the_month = absent_days + on_leave_days + worked_days
        total_days_in_the_month = (pay_period.end_date - pay_period.start_date).days + 1

        return {
            'total_working_days': total_working_days_in_the_month,
            'total_days_in_the_month':total_days_in_the_month,
            'days_worked':worked_days,
            'days_absent': absent_days,
            'days_on_leave': on_leave_days,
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
                total_allowances += amount
                line_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': allowance.allowance_type.allowance_name,
                    'amount': amount,
                    'allowance_type': allowance.allowance_type,
                    'calculation_type':allowance.allowance_type.calculation_type
                })

            for allowance in salary_structure_allowances:
                amount = Decimal(allowance.default_amount * months_in_fiscal_year)
                total_allowances += amount
                line_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': allowance.allowance_name,
                    'amount': amount,
                    'calculation_type':allowance.calculation_type
                })
        else:
            employee_allowances = employee_allowances.filter(effective_from__lte = pay_period.end_date).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date)).filter(tax_filter)
            for allowance in employee_allowances:
                amount = PayrollCalculationUtils.calculate_allowance_amount(allowance,monthly_salary)
                if allowance.allowance_type in salary_structure_allowances:
                    salary_structure_allowances.remove(allowance.allowance_type)
                total_allowances += amount
                line_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': allowance.allowance_type.allowance_name,
                    'amount': amount,
                    'allowance_type': allowance.allowance_type,
                    'calculation_type':allowance.allowance_type.calculation_type
                })

            for allowance in salary_structure_allowances:
                amount = allowance.default_amount
                total_allowances += amount
                line_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': allowance.allowance_name,
                    'amount': amount,
                    'calculation_type':allowance.calculation_type
                })

        return {
            'total_allowances': total_allowances,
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
                total_deduction += amount
                line_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': deduction.deduction_type.deduction_name,
                    'amount': amount,
                    'deduction_type': deduction.deduction_type,
                    'calculation_type':deduction.deduction_type.calculation_type
                })

            for deduction in salary_structure_deduction:
                amount = Decimal(deduction.default_amount * months_in_fiscal_year)
                total_deduction += amount
                line_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': deduction.deduction_name,
                    'amount': amount,
                    'calculation_type':deduction.calculation_type
                })
        else:
            employee_deductions = employee_deductions.filter(effective_from__lte = pay_period.end_date).filter(Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date))
            for deduction in employee_deductions:
                amount = PayrollCalculationUtils.calculate_deduction_amount(deduction,monthly_salary)
                if deduction.deduction_type in salary_structure_deduction:
                    salary_structure_deduction.remove(deduction.deduction_type)
                total_deduction += amount
                line_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': deduction.deduction_type.deduction_name,
                    'amount': amount,
                    'deduction_type': deduction.deduction_type,
                    'calculation_type':deduction.deduction_type.calculation_type
                })

            for deduction in salary_structure_deduction:
                amount = Decimal(deduction.default_amount)
                total_deduction += amount
                line_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': deduction.deduction_name,
                    'amount': amount,
                    'calculation_type':deduction.calculation_type
                })

        return {
            'total_deductions': total_deduction,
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
        exemption_amount = TaxCalculationService.calculate_exemption_amount(company=payroll_run.company,net_salary=annual_net_salary)
        line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT',
                'description': 'exemption amount deducted',
                'amount': exemption_amount
            })
        
        print("exemption_amount data for tax")
        print(exemption_amount)
        print()

        annual_net_salary = annual_net_salary - exemption_amount
        if annual_net_salary <= 0:
            line_items.append({
                'line_item_type': 'EXEMPTION AMOUNT MORE',
                'description': 'net annual salary after exemption amount deducted is 0 or less, so no tax calculation needed',
                'amount': exemption_amount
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
        progressive_tax_calculations = TaxCalculationService.calculate_progressive_tax(annual_net_salary, payroll_run.company)
        total_tax = progressive_tax_calculations.get('total_tax', Decimal('0.00'))
        bracket_breakdowns = progressive_tax_calculations.get('bracket_breakdown',[])
        line_items.append({
                'line_item_type': 'PROGRESSIVE TAX',
                'description': f'calculated total tax\nTotal breakdown : {bracket_breakdowns}',
                'amount': total_tax
            })

        payroll_settings = PayrollSettings.objects.filter(company=payroll_run.company).first()
        #3% rebate amount
        investments = False
        employee_investments = EmployeeInvestments.objects.filter(employee=employee)
        for _ in employee_investments:
            if int(_.fiscal_year[0]) <= fiscal_start_year and _.declaration_status == 'Approved':
                investments = True
                break
        
        rebate_amount = Decimal('0.00')
        if investments:
            rebate_amount = Decimal((payroll_settings.rebate_percentage * annual_net_salary)/100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            line_items.append({
                    'line_item_type': 'REBATE AMOUNT',
                    'description': f'{payroll_settings.rebate_percentage} percentage rebate applied on annual net salary of: {annual_net_salary}',
                    'amount': rebate_amount
                })
        else:
            print(f"no investments found for the employee: {employee.employee_id}, so no rebate amount applied")
            print()
            line_items.append({
                    'line_item_type': 'NO REBATE AMOUNT',
                    'description': f'No investments found for the employee: {employee.employee_id}, so no rebate amount applied',
                    'amount': 0
                })

        minimum_tax_payable = total_tax - rebate_amount if (total_tax - rebate_amount) > 0 else 0
        if total_tax  == 0:
            print("minimum payable tax 0 as total tax is 0")
            print()
        line_items.append({
                'line_item_type': 'MINIMUM PAYABLE TAX BEFORE COMPANY TAX POLICY',
                'description': 'minimum tax to be paid before company policy',
                'amount': minimum_tax_payable
            })
        
        company_tax_percentage = payroll_settings.company_tax_percentage

        full_tax_amount = minimum_tax_payable
        company_tax_amount = (company_tax_percentage * minimum_tax_payable / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        line_items.append({
                'line_item_type': 'MINIMUM PAYABLE TAX AFTER COMPANY TAX POLICY',
                'description': f'minimum tax to be paid after company policy, percentage of {company_tax_percentage}',
                'amount': company_tax_amount
            })
        remaining_tax_amount = (full_tax_amount - company_tax_amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        line_items.append({
                'line_item_type': 'REMAINING AMOUNT AFTER COMPANY TAX POLICY',
                'description': f'remaining amount after company tax policy applied, which is {full_tax_amount} - {company_tax_amount}',
                'amount': remaining_tax_amount
            })

        monthly_remaining_tax = Decimal(remaining_tax_amount / 12).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        monthly_payable_tax = Decimal(company_tax_amount / 12).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        monthly_payable_tax = monthly_payable_tax - monthly_remaining_tax
        line_items.append({
                'line_item_type': 'MONTHLY PAYABLE TAX',
                'description': f'monthly tax to be paid, which is {company_tax_amount} / 12 - {remaining_tax_amount} / 12',
                'amount': monthly_payable_tax
            })

        return {
            'total_tax': total_tax,
            'monthly_tax':monthly_payable_tax,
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

        if annual:
                overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[fiscal_year_start, fiscal_year_end],
                status='APPROVED',
                overtime_type__is_taxable = True
            ).select_related('overtime_type')
        else:
            overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[pay_period.start_date, pay_period.end_date],
                status='APPROVED'
            ).filter(tax_filter).select_related('overtime_type')

        total_overtime = Decimal('0.00')
        overtime_hours = Decimal('0.00')
        line_items = []

        for overtime in overtime_records:
            total_overtime += overtime.total_amount
            overtime_hours += overtime.hours_worked
            line_items.append({
                'line_item_type': 'OVERTIME',
                'description': f"Overtime - {overtime.overtime_date}",
                'amount': overtime.total_amount,
                'overtime_record': overtime,
                'overtime_paid':True
            })

        return {
            'total_overtime': total_overtime,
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
        
        if annual:
                bonus_records = BonusRecord.objects.filter(
                employee=employee,
                bonus_date__range=[fiscal_start_year,fiscal_end_year],
                status='APPROVED',
                bonus_type__is_taxable = True
            ).select_related('bonus_type')
        else:
            bonus_records = BonusRecord.objects.filter(
                employee=employee,
                status='APPROVED'
            ).filter(
                Q(pay_period= pay_period) |
                Q(pay_period__isnull=True, bonus_date__range=[pay_period.start_date,pay_period.end_date])
            ).filter(tax_filter).select_related('bonus_type')


        total_bonuses = Decimal('0.00')
        line_items = []

        for bonus in bonus_records:
            total_bonuses += bonus.get_bonus_amount()
            line_items.append({
                'line_item_type': 'BONUS',
                'description': f"Bonus - {bonus.bonus_type.bonus_name}",
                'amount': bonus.get_bonus_amount(),
                'bonus_record': bonus
            })

        return {
            'total_bonuses': total_bonuses,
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
                
                if deduction_amount > 0:
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': 'LOAN',
                        'description': f"Annual Loan Repayment - {loan.loan_type.loan_name}",
                        'amount': deduction_amount,
                        'loan': loan
                    })
            else:
                # Calculate monthly loan deduction
                deduction_amount = PayrollUtils._calculate_monthly_loan_deduction(
                    loan, pay_period
                )
                
                if deduction_amount > 0:
                    loan_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': 'LOAN',
                        'description': f"Loan Repayment - {loan.loan_type.loan_name}",
                        'amount': deduction_amount,
                        'loan': loan
                    })
                    
                    # Create loan repayment record for monthly calculation
                    PayrollUtils._create_loan_repayment_record(loan, pay_period, deduction_amount)

        return {
            'loan_deductions': loan_deductions,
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
        
        return installment.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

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
        
        return annual_deduction.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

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
                
                if deduction_amount > 0:
                    advance_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': 'ADVANCE',
                        'description': f"Annual Advance Recovery - {advance.advance_date}",
                        'amount': deduction_amount,
                        'advance': advance
                    })
            else:
                # Calculate monthly advance deduction
                deduction_amount = PayrollUtils._calculate_monthly_advance_deduction(
                    advance, pay_period
                )
                
                if deduction_amount > 0:
                    advance_deductions += deduction_amount
                    line_items.append({
                        'line_item_type': 'ADVANCE',
                        'description': f"Advance Recovery - {advance.advance_date}",
                        'amount': deduction_amount,
                        'advance': advance
                    })
                    
                    # Update advance recovery for monthly calculation
                    PayrollUtils._update_advance_recovery(advance, pay_period, deduction_amount)

        return {
            'advance_deductions': advance_deductions,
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
        
        return installment.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    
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
        
        return annual_deduction.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


    @staticmethod
    def send_payroll_email(employee, payroll_record, employee_calc_data):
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
            
            employee_email = 'sahamimsak@gmail.com'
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
                'company_logo': company.logo.url if company.logo else '',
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
            
            # Generate DOC file
            doc_file = PayrollUtils._generate_payroll_doc(context)
            
            # Send email with DOC attachment
            success, message, log_id = AutomatedEmailService.send_email(
                to_emails=[employee_email],
                subject=f"Payroll Statement - {context['month_year']} - {employee.employee_id}",
                template_name='payroll_statement',
                context_data=context,
                purpose='notification',
                attachments=[{
                    'filename': f"payroll_statement_{employee.employee_id}_{context['month_year'].replace(' ', '_')}.docx",
                    'content': doc_file.getvalue()
                }] if doc_file else None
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
    
    @staticmethod
    def _generate_payroll_doc(context):
        """Generate DOC file for payroll statement"""
        try:
            doc = Document()
            
            # Set document margins
            sections = doc.sections
            for section in sections:
                section.top_margin = Inches(0.5)
                section.bottom_margin = Inches(0.5)
                section.left_margin = Inches(0.5)
                section.right_margin = Inches(0.5)
            
            # Add company header
            header_para = doc.add_paragraph()
            header_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            header_run = header_para.add_run(context['company_name'])
            header_run.font.size = Pt(16)
            header_run.bold = True
            
            # Add title
            title_para = doc.add_paragraph()
            title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
            title_run = title_para.add_run(f"Salary Calculation Sheet for {context['month_year']}")
            title_run.font.size = Pt(12)
            title_run.bold = True
            
            doc.add_paragraph()  # Empty line
            
            # Employee details table
            emp_table = doc.add_table(rows=4, cols=2)
            emp_table.style = 'Table Grid'
            
            emp_details = [
                ('ID No', context['employee_id']),
                ('Name of Employee', context['employee_name']),
                ('Designation', context['designation']),
                ('Department', context['department'])
            ]
            
            for i, (label, value) in enumerate(emp_details):
                emp_table.cell(i, 0).text = label
                emp_table.cell(i, 1).text = str(value)
                emp_table.cell(i, 0).paragraphs[0].runs[0].bold = True
            
            doc.add_paragraph()  # Empty line
            
            # Attendance section
            attendance_table = doc.add_table(rows=6, cols=2)
            attendance_table.style = 'Table Grid'
            
            attendance_data = [
                ('Present Days', context['attendance']['present_days']),
                ('Late Days', context['attendance']['late_days']),
                ('Half Days', context['attendance']['half_days']),
                ('Absent Days', context['attendance']['absent_days']),
                ('Leave Days', context['attendance']['leave_days']),
                ('Total Working Days', context['attendance']['total_working_days'])
            ]
            
            for i, (label, value) in enumerate(attendance_data):
                attendance_table.cell(i, 0).text = label
                attendance_table.cell(i, 1).text = str(value)
                attendance_table.cell(i, 0).paragraphs[0].runs[0].bold = True
            
            doc.add_paragraph()  # Empty line
            
            # Salary calculation table
            salary_table = doc.add_table(rows=1, cols=2)
            salary_table.style = 'Table Grid'
            
            # Header row
            hdr_cells = salary_table.rows[0].cells
            hdr_cells[0].text = 'Particulars'
            hdr_cells[1].text = 'Amount (BDT)'
            for cell in hdr_cells:
                cell.paragraphs[0].runs[0].bold = True
                cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            
            # Add salary components
            salary_items = [
                ('Base Salary', context['base_salary'])
            ]
            
            # Add allowances
            for allowance in context['allowances']:
                salary_items.append((allowance['description'], allowance['amount']))
            
            # Add overtime
            for overtime in context['overtime']:
                salary_items.append((overtime['description'], overtime['amount']))
            
            # Add bonuses
            for bonus in context['bonuses']:
                salary_items.append((bonus['description'], bonus['amount']))
            
            # Add gross salary
            salary_items.append(('Gross Salary', context['gross_salary']))
            
            # Add each item to table
            for item, amount in salary_items:
                row_cells = salary_table.add_row().cells
                row_cells[0].text = item
                row_cells[1].text = f"{amount:,.2f}"
                row_cells[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
            
            doc.add_paragraph()  # Empty line
            
            # Deductions table
            deduction_table = doc.add_table(rows=1, cols=2)
            deduction_table.style = 'Table Grid'
            
            # Header row
            ded_hdr_cells = deduction_table.rows[0].cells
            ded_hdr_cells[0].text = 'Deductions'
            ded_hdr_cells[1].text = 'Amount (BDT)'
            for cell in ded_hdr_cells:
                cell.paragraphs[0].runs[0].bold = True
                cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
            
            # Add deduction items
            deduction_items = []
            
            # Add regular deductions
            for deduction in context['deductions']:
                deduction_items.append((deduction['description'], deduction['amount']))
            
            # Add loan deductions
            for loan in context['loan_deductions']:
                deduction_items.append((f"Loan - {loan['description']}", loan['amount']))
            
            # Add advance deductions
            for advance in context['advance_deductions']:
                deduction_items.append((f"Advance - {advance['description']}", advance['amount']))
            
            # Add tax
            if context['tax_deductions'] > 0:
                deduction_items.append(('Income Tax', context['tax_deductions']))
            
            # Add total deductions
            deduction_items.append(('Total Deductions', context['total_deductions']))
            
            # Add each deduction to table
            for item, amount in deduction_items:
                row_cells = deduction_table.add_row().cells
                row_cells[0].text = item
                row_cells[1].text = f"{amount:,.2f}"
                row_cells[1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
            
            doc.add_paragraph()  # Empty line
            
            # Net payment
            net_table = doc.add_table(rows=1, cols=2)
            net_table.style = 'Table Grid'
            net_cells = net_table.rows[0].cells
            net_cells[0].text = 'Net Payment'
            net_cells[1].text = f"{context['net_salary']:,.2f}"
            
            for cell in net_cells:
                cell.paragraphs[0].runs[0].bold = True
                if cell == net_cells[1]:
                    cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
            
            # Save to BytesIO
            doc_file = BytesIO()
            doc.save(doc_file)
            doc_file.seek(0)
            
            return doc_file
            
        except Exception as e:
            print(f"Error generating DOC file: {str(e)}")
            return None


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

            return monthly_tax.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), tax_breakdown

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

            return prorated_salary.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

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

            return overtime_amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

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