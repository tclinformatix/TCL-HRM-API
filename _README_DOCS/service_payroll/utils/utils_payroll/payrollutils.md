# PayrollUtils Class Documentation

## Overview
Core utility class for payroll processing, calculations, tax computations, and financial operations. Handles the complete payroll lifecycle from calculation to payment processing.

**Location:** `service_payroll/utils/utils_payroll.py`

**Dependencies:**
- Django models (PayrollRun, PayrollRecord, Employee, etc.)
- Tax calculation services
- Attendance tracking
- Email services
- PDF/Excel generation libraries

---

## Table of Contents
- [Payment Processing Methods](#payment-processing-methods)
- [Calculation Methods](#calculation-methods)
- [Tax Calculation](#tax-calculation)
- [Deduction Calculations](#deduction-calculations)
- [Loan & Advance Processing](#loan--advance-processing)
- [Export & Email Methods](#export--email-methods)
- [Helper Methods](#helper-methods)

---

## Payment Processing Methods

### mark_as_paid()

**Purpose:** Mark payroll records as paid, update related records (loans, advances, overtime, bonuses), and send payslips

**Signature:**
```python
def mark_as_paid(self, request, payroll_run, employee_ids, payment_date, send_emails)
```

**Parameters:**
- `request`: HTTP request object
- `payroll_run`: PayrollRun instance
- `employee_ids`: List of employee IDs to mark as paid (None = all employees)
- `payment_date`: Date of payment
- `send_emails`: Boolean flag to send payslip emails

**Processing Flow:**

1. **Get Employees to Process:**
```python
payroll_employees = EmployeeBasicInformation.objects.filter(
    employee_id__in=PayrollRecord.objects.filter(
        payroll_run=payroll_run
    ).values_list('employee_id', flat=True)
)

if employee_ids:
    requested_employees = EmployeeBasicInformation.objects.filter(
        employee_id__in=employee_ids
    )
else:
    requested_employees = payroll_employees
```

2. **For Each Employee:**

**a) Update Overtime Records:**
```python
overtime_line_items = PayrollLineItem.objects.filter(
    payroll_record=payroll_record,
    line_item_type=f'MONTHLY-OVERTIME-{month}-{year}',
    overtime_record__isnull=False
).select_related('overtime_record')

for item in overtime_line_items:
    if item.overtime_record and item.overtime_record.status != 'PAID':
        item.overtime_record.status = 'PAID'
        overtime_records.append(item.overtime_record)

if overtime_records:
    OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
```

**b) Update Bonus Records:**
```python
bonus_line_items = PayrollLineItem.objects.filter(
    payroll_record=payroll_record,
    line_item_type=f'MONTHLY-BONUS-{month}-{year}',
    bonus_record__isnull=False
).select_related('bonus_record')

for item in bonus_line_items:
    if item.bonus_record and item.bonus_record.status != 'PAID':
        item.bonus_record.status = 'PAID'
        bonus_records.append(item.bonus_record)

if bonus_records:
    BonusRecord.objects.bulk_update(bonus_records, ['status'])
```

**c) Mark Payroll Records as Paid:**
```python
payroll_record.is_paid = True
payroll_record_system_generated.is_paid = True
payroll_record.payment_date = payment_date
payroll_record_system_generated.payment_date = payment_date
payroll_record.save()
payroll_record_system_generated.save()
```

**d) Send Payslip Email (if enabled):**
```python
if send_emails:
    employee_calc_data = {
        'working_data': {
            'total_working_days': payroll_record.total_working_days,
            'days_worked': payroll_record.days_worked,
            'days_absent': payroll_record.days_absent,
            'days_on_leave': payroll_record.days_on_leave,
            'total_workhours': payroll_record.overtime_hours
        }
    }
    
    success, message = PayrollUtils.send_payroll_email(
        request, payroll_record.employee, payroll_record, employee_calc_data
    )
```

**e) Create/Update Payment Method:**
```python
if not PaymentMethod.objects.filter(employee=employee).exists():
    if EmployeeBankInformation.objects.filter(employee_id=employee).exists():
        bank_info = EmployeeBankInformation.objects.get(employee_id=employee)
        payment_method, created = PaymentMethod.objects.update_or_create(
            employee=employee,
            method_type=PaymentMethod.MethodType.BANK,
            is_primary=True
        )
        payment_method.credentials = {
            'bank_name': bank_info.bank_name,
            'branch_name': bank_info.branch_name,
            'bank_address': bank_info.bank_address,
            'account_holder_name': bank_info.account_holder_name,
            'account_number': bank_info.account_number,
            'account_type': bank_info.account_type
        }
        payment_method.save()
    else:
        payment_method, created = PaymentMethod.objects.update_or_create(
            employee=employee,
            method_type=PaymentMethod.MethodType.CASH,
            is_primary=False
        )
```

**f) Log Audit Trail:**
```python
audit_logs.log_action(
    request=request,
    action='UPDATE',
    model_name='PayrollRun',
    record_id=str(payroll_record.pk),
    changes={
        'action': 'MARK_AS_PAID',
        'payment_date': str(payment_date),
        'employee_id': payroll_record.employee.employee_id,
        'employee_full_name': payroll_record.employee.employee_full_name(),
        'overtime_records_updated': len(overtime_records),
        'bonus_records_updated': len(bonus_records),
        'emails_sent': email_results['sent'],
        'emails_failed': email_results['failed'],
        'payment_method_created': payment_method_results['created'],
        'payment_method_failed': payment_method_results['failed']
    }
)
```

3. **Update PayrollRun Status:**
```python
payroll_records_paid = PayrollRecord.objects.filter(
    payroll_run=payroll_run,
    is_paid=True
)
payroll_employee_counts = payroll_employees.count()
payroll_records_paid_counts = payroll_records_paid.count()

if payroll_employee_counts == payroll_records_paid_counts:
    payroll_run.status = 'PAID'
    payroll_run.save()
```

**Returns:**
- List of employee names who received emails

**Usage Example:**
```python
payroll_utils = PayrollUtils()

# Mark all employees as paid with emails
employee_emails_sent = payroll_utils.mark_as_paid(
    request=request,
    payroll_run=payroll_run,
    employee_ids=None,  # All employees
    payment_date=datetime.now().date(),
    send_emails=True
)

# Mark specific employees as paid without emails
employee_emails_sent = payroll_utils.mark_as_paid(
    request=request,
    payroll_run=payroll_run,
    employee_ids=['EMP001', 'EMP002'],
    payment_date=datetime.now().date(),
    send_emails=False
)
```

**Error Handling:**
```python
try:
    # ... processing
except Exception as e:
    raise Exception(f"Error marking payroll as paid: {str(e)}")
```

---

## Calculation Methods

### _calculate_employee_payroll() (Static)

**Purpose:** Calculate complete payroll for a single employee including all earnings, deductions, and tax

**Signature:**
```python
@staticmethod
def _calculate_employee_payroll(
    payroll_settings, 
    payroll_run, 
    employee,
    include_overtime=True,
    include_bonuses=True, 
    include_loans=True, 
    include_advances=True,
    allowance_taxable=True, 
    overtime_taxable=True, 
    bonus_taxable=True,
    override_rebate=False,
    skip_loan=False
)
```

**Parameters:**
- `payroll_settings`: PayrollSettings instance
- `payroll_run`: PayrollRun instance
- `employee`: EmployeeBasicInformation instance
- `include_overtime`: Include overtime calculations
- `include_bonuses`: Include bonus calculations
- `include_loans`: Include loan deductions
- `include_advances`: Include advance deductions
- `allowance_taxable`: Include allowances in tax calculation
- `overtime_taxable`: Include overtime in tax calculation
- `bonus_taxable`: Include bonuses in tax calculation
- `override_rebate`: Force apply tax rebate
- `skip_loan`: Skip loan deductions for this employee

**Calculation Flow:**

**1. Get Employee Salary Structure:**
```python
salary_structure = EmployeeSalaryStructure.objects.filter(
    employee=employee,
    is_active=True,
    effective_from__gt=date(1991, 1, 1)
).filter(
    Q(effective_to__isnull=True) | Q(effective_to__gt=date.today())
).order_by('-effective_from').first()

if not salary_structure:
    return None

salary_type, base_salary = salary_structure.salary_type
```

**2. Calculate Working Data:**
```python
working_data = PayrollUtils._calculate_working_data(
    employee, 
    payroll_run.pay_period
)
```

**3. Calculate Base Salary Based on Salary Type:**

**For HOURLY_RATE:**
```python
if salary_type == "HOURLY_RATE":
    monthly_salary = Decimal(
        base_salary * working_data['total_workhours']
    ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    
    ground_truth_salary = Decimal(
        salary_structure.salary_amount
    ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
    
    total_salary_deduction_due_to_late_and_absent = max(
        0, 
        ground_truth_salary - monthly_salary
    )
```

**For Fixed Salary:**
```python
else:
    ground_truth_salary = Decimal(base_salary).quantize(
        Decimal('1'), 
        rounding=ROUND_HALF_UP
    )
    
    monthly_salary_data = get_employee_salary_for_the_month(
        employee, 
        working_data, 
        payroll_settings.allow_late_penalty, 
        payroll_run
    )
    
    monthly_salary_line_items = monthly_salary_data['line_items']['line_items']
    total_salary_deduction_due_to_late_and_absent = \
        monthly_salary_data['line_items']['total_salary_deduction_due_to_late_and_absent']
```

**4. Get Fiscal Year Details:**
```python
fiscal_year_details = TaxCalculationService.calculate_fiscal_year_amount(
    payroll_run.company, 
    ground_truth_salary, 
    employee, 
    payroll_run.pay_period
)

annual_salary = fiscal_year_details['fiscal_year_amount']
fiscal_start_year = fiscal_year_details['fiscal_year_start']
fiscal_end_year = fiscal_year_details['fiscal_year_end']
months_in_fiscal_year = fiscal_year_details['months_in_fiscal_year']
```

**5. Calculate Allowances:**
```python
allowance_data = PayrollUtils._calculate_allowances(
    employee=employee,
    annual_salary=annual_salary,
    monthly_salary=monthly_salary,
    company=payroll_run.company,
    pay_period=payroll_run.pay_period,
    allowance_taxable=allowance_taxable,
    fiscal_year_start=fiscal_start_year,
    fiscal_year_end=fiscal_end_year,
    months_in_fiscal_year=months_in_fiscal_year,
    annual=False
)
```

**6. Calculate Overtime (if enabled):**
```python
overtime_data = PayrollUtils._calculate_overtime(
    employee, 
    payroll_run.pay_period,
    fiscal_start_year,
    fiscal_end_year,
    annual=False,
    overtime_taxable=overtime_taxable
) if include_overtime else {
    'total_overtime': Decimal('0.00'),
    'overtime_hours': Decimal('0.00'),
    'line_items': []
}
```

**7. Calculate Bonuses (if enabled):**
```python
bonus_data = PayrollUtils._calculate_bonuses(
    employee,
    payroll_run.pay_period,
    fiscal_start_year,
    fiscal_end_year,
    annual=False,
    bonus_taxable=bonus_taxable
) if include_bonuses else {
    'total_bonuses': Decimal('0.00'),
    'line_items': []
}
```

**8. Calculate Gross Salary:**
```python
monthly_gross_salary = (
    monthly_salary + 
    allowance_data['total_allowances'] + 
    bonus_data['total_bonuses'] + 
    overtime_data['total_overtime']
)
```

**9. Calculate Deductions:**
```python
deduction_data = PayrollUtils._calculate_deductions(
    employee=employee,
    annual_salary=annual_salary,
    monthly_salary=monthly_salary,
    company=payroll_run.company,
    pay_period=payroll_run.pay_period,
    fiscal_year_start=fiscal_start_year,
    fiscal_year_end=fiscal_end_year,
    months_in_fiscal_year=months_in_fiscal_year,
    annual=False
)
```

**10. Calculate Loan Deductions (if enabled):**
```python
loan_data = PayrollUtils._calculate_loan_deductions(
    employee=employee,
    pay_period=payroll_run.pay_period,
    fiscal_year_start=fiscal_start_year,
    fiscal_year_end=fiscal_end_year,
    months_in_fiscal_year=months_in_fiscal_year,
    annual=False
) if include_loans and not skip_loan else {
    'loan_deductions': Decimal('0.00'),
    'line_items': []
}
```

**11. Calculate Advance Deductions (if enabled):**
```python
advance_data = PayrollUtils._calculate_advance_deductions(
    employee=employee,
    pay_period=payroll_run.pay_period,
    fiscal_year_start=fiscal_start_year,
    fiscal_year_end=fiscal_end_year,
    months_in_fiscal_year=months_in_fiscal_year,
    annual=False
) if include_advances else {
    'advance_deductions': Decimal('0.00'),
    'line_items': []
}
```

**12. Calculate Tax (if enabled):**
```python
if payroll_settings.tax_calculation_enabled:
    tax_data = PayrollUtils._calculate_tax(
        annual_salary=annual_salary,
        company=payroll_run.company,
        employee=employee,
        monthly_salary=monthly_salary,
        payroll_run=payroll_run,
        taxable=True,
        fiscal_start_year=fiscal_start_year,
        fiscal_end_year=fiscal_end_year,
        months_in_fiscal_year=months_in_fiscal_year,
        annual=True,
        override_rebate=override_rebate
    )
    
    # Create tax details record
    TaxDetails.objects.create(
        payroll_run=payroll_run,
        employee=employee,
        tax_details=temp_line_items
    )
else:
    tax_data = {
        'monthly_tax': Decimal('0.00'),
        'monthly_remaining_tax': Decimal('0.00'),
        'line_items': []
    }
```

**13. Apply Net Salary Limitations (Deduction Waterfall):**

The system applies deductions in priority order, stopping when net salary reaches zero:

```python
# Start with gross minus tax
net_salary = max(0, monthly_gross_salary - tax_data['monthly_tax'])
total_deductions = tax_data['monthly_tax']
carry_forward = False

# Priority 1: Attendance Deductions
for item in attendance_line_items:
    if not carry_forward and net_salary > Decimal('0.00'):
        if net_salary - item['amount'] < Decimal('0.00'):
            # Partial payment - carry forward remaining
            actual_amount = item['amount']
            amount_paid = net_salary
            item['amount'] = amount_paid
            carry_forward = True
            total_deductions += amount_paid
            net_salary -= amount_paid
            
            outstanding_dict[f"Outstanding {item['description']}"] = \
                float(actual_amount - amount_paid)
            total_outstanding += Decimal(actual_amount - amount_paid)
        else:
            # Full payment
            net_salary -= item['amount']
            total_deductions += item['amount']
    else:
        # No money left - mark as outstanding
        outstanding_dict[f"Outstanding {item['description']}"] = \
            float(item['amount'])
        total_outstanding += item['amount']

# Priority 2: Advance Deductions
# (Same logic as attendance)

# Priority 3: Loan Deductions
# (Same logic as attendance)

# Priority 4: Regular Deductions
# (Same logic as attendance)
```

**14. Process Previously Outstanding Deductions:**
```python
previously_outstanding_deductions = OutstandingDeductions.objects.filter(
    employee=employee,
    total_outstanding__gt=0
)

if previously_outstanding_deductions and net_salary > Decimal('0.00'):
    for outstanding_record in previously_outstanding_deductions:
        outstanding_d = outstanding_record.outstanding
        for key, value in outstanding_d.items():
            if value > 0:
                if net_salary - Decimal(value) < 0:
                    # Partial payment
                    amount_paid = net_salary
                    outstanding_d[key] = float(value - float(amount_paid))
                    net_salary = 0
                    total_deductions += amount_paid
                    outstanding_record.total_outstanding -= amount_paid
                else:
                    # Full payment
                    amount_paid = Decimal(value)
                    outstanding_d[key] = 0
                    net_salary -= amount_paid
                    total_deductions += amount_paid
                    outstanding_record.total_outstanding -= amount_paid
                
                outstanding_record.payment_history.append({
                    'payroll_run_id': payroll_run.pk,
                    f'{key}': f'old amount: {float(value)}, new amount: {outstanding_d[key]}',
                    'amount_paid': float(amount_paid),
                    'remaining_amount': outstanding_d[key]
                })
        
        outstanding_record.save()
```

**15. Create PayrollRecord:**
```python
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
    
    # Paid amounts
    regular_deductions=regular_deduction_dict,
    tax_deductions=tax_dict,
    loan_deductions=loan_dict,
    advance_deductions=advance_dict,
    outstanding_deductions=outstanding_deduction_dict,
    outstanding_deductions_for_current_month=outstanding_dict,
    attendance_deductions=attendance_dict,
    
    total_deductions=Decimal(total_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
    net_salary=max(0, Decimal(net_salary).quantize(Decimal('1'), rounding=ROUND_HALF_UP)),
    
    # Working data
    total_days_in_the_month=working_data['total_days_in_the_month'],
    total_working_days=working_data['total_working_days'],
    weekly_holidays=working_data['weekly_holidays'],
    special_holidays=working_data['special_holidays'],
    days_worked=working_data['days_worked'],
    days_absent=working_data['days_absent'],
    days_on_leave=working_data['days_on_leave'],
    days_present=working_data['days_present'],
    days_late=working_data['days_late'],
    days_half_day=working_data['days_half_day'],
    overtime_hours=overtime_data['overtime_hours']
)

# Store original deduction amounts (before net salary limitations)
payroll_record.original_regular_deductions = original_regular_deduction_dict
payroll_record.original_loan_deductions = original_loan_dict
payroll_record.original_advance_deductions = original_advance_dict
payroll_record.original_attendance_deductions = original_attendance_dict
payroll_record.original_tax_deductions = tax_dict
payroll_record.original_outstanding_deductions_for_current_month = outstanding_dict

payroll_record.save(skip_recalculate=True)
```

**16. Create Outstanding Deductions Record:**
```python
if total_outstanding > Decimal('0.00'):
    OutstandingDeductions.objects.create(
        employee=employee,
        payroll_run=payroll_run,
        payroll_record=payroll_record,
        total_outstanding=total_outstanding,
        outstanding=outstanding_dict
    )
```

**17. Create Line Items:**
```python
all_line_items = (
    attendance_line_items + 
    allowance_data['line_items'] + 
    deduction_line_items + 
    line_items
)

if payroll_settings.tax_calculation_enabled:
    all_line_items = all_line_items + tax_data['line_items']
if include_advances:
    all_line_items = all_line_items + advance_line_items
if include_bonuses:
    all_line_items = all_line_items + bonus_data['line_items']
if include_loans:
    all_line_items = all_line_items + loan_line_items
if include_overtime:
    all_line_items = all_line_items + overtime_data['line_items']

PayrollLineItem.objects.bulk_create([
    PayrollLineItem(
        payroll_record=payroll_record,
        **{k: v for k, v in item_data.items() 
           if k not in ['calculation_type', 'overtime_paid']}
    )
    for item_data in all_line_items
])
```

**Returns:**
- PayrollRecord instance or None if no salary structure

**Usage Example:**
```python
# Calculate payroll for an employee
payroll_record = PayrollUtils._calculate_employee_payroll(
    payroll_settings=company.payroll_settings,
    payroll_run=payroll_run,
    employee=employee,
    include_overtime=True,
    include_bonuses=True,
    include_loans=True,
    include_advances=True,
    allowance_taxable=True,
    overtime_taxable=True,
    bonus_taxable=True,
    override_rebate=False,
    skip_loan=False
)
```

**Critical Business Rules:**

1. **Deduction Priority (Waterfall):**
   - Tax (always deducted first)
   - Attendance deductions
   - Advance recoveries
   - Loan repayments
   - Regular deductions
   - Previously outstanding deductions

2. **Net Salary Protection:**
   - Net salary cannot go below zero
   - When insufficient funds, remaining deductions become "outstanding"
   - Outstanding deductions are tracked and recovered in future payrolls

3. **Original vs Paid Tracking:**
   - `original_*` fields store what should be deducted
   - Regular fields store what was actually deducted
   - Difference = outstanding amount

---

## Tax Calculation

### _calculate_tax() (Static)

**Purpose:** Calculate comprehensive tax with progressive brackets, exemptions, rebates, and company policy

**Signature:**
```python
@staticmethod
def _calculate_tax(
    annual_salary,
    company,
    employee,
    monthly_salary,
    payroll_run,
    taxable,
    fiscal_start_year,
    fiscal_end_year,
    months_in_fiscal_year,
    annual,
    override_rebate
)
```

**Tax Calculation Flow:**

**1. Calculate Taxable Income (Allowances + Overtime + Bonuses):**
```python
allowance_data = PayrollUtils._calculate_allowances(
    employee=employee,
    annual_salary=annual_salary,
    monthly_salary=monthly_salary,
    company=company,
    pay_period=payroll_run.pay_period,
    allowance_taxable=taxable,
    fiscal_year_start=fiscal_start_year,
    fiscal_year_end=fiscal_end_year,
    months_in_fiscal_year=months_in_fiscal_year,
    annual=annual
)

overtime_data = PayrollUtils._calculate_overtime(
    employee,
    payroll_run.pay_period,
    fiscal_start_year,
    fiscal_end_year,
    annual=annual,
    overtime_taxable=taxable
)

bonus_data = PayrollUtils._calculate_bonuses(
    employee,
    payroll_run.pay_period,
    fiscal_start_year,
    fiscal_end_year,
    annual=annual,
    bonus_taxable=taxable
)

annual_gross_salary = (
    annual_salary + 
    allowance_data['total_allowances'] + 
    overtime_data['total_overtime'] + 
    bonus_data['total_bonuses']
)
```

**2. Calculate Exemption Amount:**
```python
exemption_amount = TaxCalculationService.calculate_exemption_amount(
    company=payroll_run.company,
    net_salary=annual_net_salary
)

# Exemption is minimum of (1/3 of salary, configured exemption limit)
exemption_amount = min(
    Decimal(annual_net_salary/3).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
    exemption_amount
)

annual_net_salary = annual_net_salary - exemption_amount

line_items.append({
    'line_item_type': 'EXEMPTION AMOUNT',
    'description': 'Exemption amount deducted from annual net salary',
    'amount': exemption_amount,
    'explanation': "For Tax Calculation",
    'created_at': timezone.now()
})
```

**3. Apply Progressive Tax Brackets:**
```python
progressive_tax_calculations = TaxCalculationService.calculate_progressive_tax(
    employee,
    annual_net_salary,
    payroll_run.company
)

total_tax = progressive_tax_calculations.get('total_tax', Decimal('0.00'))
bracket_breakdowns = progressive_tax_calculations.get('bracket_breakdown', [])

line_items.append({
    'line_item_type': 'PROGRESSIVE TAX',
    'description': f'Calculated Total Tax\nTotal breakdown : {bracket_breakdowns}',
    'amount': total_tax,
    'explanation': "For Tax Calculation",
    'created_at': timezone.now()
})
```

**4. Apply Investment Rebate:**
```python
payroll_settings = PayrollSettings.objects.filter(company=payroll_run.company).first()

if override_rebate:
    # Force apply rebate
    rebate_amount = Decimal(
        (payroll_settings.rebate_percentage * annual_net_salary) / 100
    ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
else:
    # Check if employee has approved investments
    investments = False
    employee_investments = EmployeeInvestments.objects.filter(employee=employee)
    
    for inv in employee_investments:
        if (int(inv.fiscal_year) <= int(fiscal_start_year) and 
            inv.declaration_status == 'Approved'):
            investments = True
            break
    
    if investments:
        rebate_amount = Decimal(
            (payroll_settings.rebate_percentage * annual_net_salary) / 100
        ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        line_items.append({
            'line_item_type': 'INVESTMENT REBATE',
            'description': 'Investment Rebate Applied',
            'amount': rebate_amount,
            'explanation': f'Tax Rebate of {payroll_settings.rebate_percentage}% applied',
            'formula': f'({payroll_settings.rebate_percentage}% × {annual_net_salary:,.2f}) ÷ 100',
            'created_at': timezone.now()
        })
    else:
        rebate_amount = Decimal('0.00')
        line_items.append({
            'line_item_type': 'NO INVESTMENT REBATE',
            'description': 'No Investment Rebate Available',
            'amount': Decimal('0.00'),
            'explanation': 'No qualifying approved investments',
            'created_at': timezone.now()
        })
```

**5. Calculate Minimum Tax Payable:**
```python
minimum_tax_payable = max(0, total_tax - rebate_amount)

line_items.append({
    'line_item_type': 'MINIMUM TAX PAYABLE',
    'description': 'Minimum Tax Payable (Before Company Policy)',
    'amount': minimum_tax_payable,
    'explanation': 'Net tax liability after rebate',
    'formula': f'max({total_tax:,.2f} - {rebate_amount:,.2f}, 0.00)',
    'created_at': timezone.now()
})
```

**6. Apply Company Tax Policy:**
```python
company_tax_percentage = payroll_settings.company_tax_percentage

full_tax_amount = minimum_tax_payable
company_tax_amount = Decimal(
    company_tax_percentage * minimum_tax_payable / 100
).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

line_items.append({
    'line_item_type': 'COMPANY TAX CONTRIBUTION',
    'description': 'Company Tax Contribution (Annual)',
    'amount': company_tax_amount,
    'explanation': f'{company_tax_percentage}% of tax as per company policy',
    'formula': f'({company_tax_percentage} × {minimum_tax_payable:,.2f}) ÷ 100',
    'created_at': timezone.now()
})

remaining_tax_amount = (full_tax_amount - company_tax_amount).quantize(
    Decimal('1'), 
    rounding=ROUND_HALF_UP
)
```

**7. Calculate Monthly Tax:**
```python
monthly_remaining_tax = Decimal(remaining_tax_amount / 12).quantize(
    Decimal('1'), 
    rounding=ROUND_HALF_UP
)

monthly_payable_tax = Decimal(company_tax_amount / 12).quantize(
    Decimal('1'), 
    rounding=ROUND_HALF_UP
)

# Apply rounding
monthly_remaining_tax = PayrollUtils.round_with_threshold(monthly_remaining_tax)
monthly_payable_tax = PayrollUtils.round_with_threshold(monthly_payable_tax)

line_items.append({
    'line_item_type': f'MONTHLY-TAX-{month}-{year}',
    'description': 'Monthly Tax Deduction From Salary',
    'amount': monthly_payable_tax,
    'explanation': 'Net monthly tax to be paid',
    'formula': f'({company_tax_amount:,.2f} ÷ 12)',
    'created_at': timezone.now()
})

line_items.append({
    'line_item_type': f'MONTHLY-REMAINING-TAX-ADDITION-{month}-{year}',
    'description': 'Monthly Remaining Tax Addition to Net Salary',
    'amount': monthly_remaining_tax,
    'explanation': 'Net monthly remaining tax added to salary',
    'formula': f'({remaining_tax_amount:,.2f} ÷ 12)',
    'created_at': timezone.now()
})
```

**Returns:**
```python
{
    'total_tax': total_tax,
    'monthly_tax': monthly_payable_tax,
    'monthly_remaining_tax': monthly_remaining_tax,
    'line_items': line_items
}
```

**Tax Calculation Formula:**

```
Annual Gross Income = Base Salary × 12 + Annual Allowances + Annual Overtime + Annual Bonuses
Annual Net Income = Annual Gross Income
Exemption = min(Annual Net Income / 3, Configured Exemption Limit)
Taxable Income = Annual Net Income - Exemption

Progressive Tax = Apply tax brackets to Taxable Income
Investment Rebate = Taxable Income × Rebate % (if approved investments exist)
Minimum Tax Payable = max(0, Progressive Tax - Investment Rebate)

Company Contribution = Minimum Tax Payable × Company %
Employee Tax = Minimum Tax Payable - Company Contribution

Monthly Company Tax = Company Contribution / 12
Monthly Employee Tax = Employee Tax / 12 (added back to salary)
```

**Usage Example:**
```python
tax_data = PayrollUtils._calculate_tax(
    annual_salary=Decimal('600000.00'),
    company=company,
    employee=employee,
    monthly_salary=Decimal('50000.00'),
    payroll_run=payroll_run,
    taxable=True,
    fiscal_start_year=date(2024, 7, 1),
    fiscal_end_year=date(2025, 6, 30),
    months_in_fiscal_year=12,
    annual=True,
    override_rebate=False
)

print(f"Monthly Tax Deduction: {tax_data['monthly_tax']}")
print(f"Monthly Tax Addition: {tax_data['monthly_remaining_tax']}")
print(f"Total Annual Tax: {tax_data['total_tax']}")
```

---

## Deduction Calculations

### _calculate_deductions() (Static)

**Purpose:** Calculate regular monthly/annual deductions (non-tax, non-loan, non-advance)

**Signature:**
```python
@staticmethod
def _calculate_deductions(
    employee,
    annual_salary,
    monthly_salary,
    company,
    pay_period,
    fiscal_year_start,
    fiscal_year_end,
    months_in_fiscal_year,
    annual=False
)
```

**Calculation Logic:**

**1. Get Employee Deductions:**
```python
employee_deductions = EmployeeDeduction.objects.filter(
    employee=employee,
    deduction_type__company=company,
    is_active=True,
)

# Get salary structure deductions
salary_structure_deduction = list(
    EmployeeSalaryStructure.objects.get(
        employee=employee
    ).salary_structure.deductions.all()
)
```

**2. For Annual Calculation:**
```python
if annual:
    employee_deductions = employee_deductions.filter(
        effective_from__lte=fiscal_year_end
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=fiscal_year_start)
    )
    
    for deduction in employee_deductions:
        amount = PayrollCalculationUtils.calculate_annual_deduction_amount(
            deduction,
            monthly_salary,
            months_in_fiscal_year
        )
        
        # Remove from salary structure list if found
        if deduction.deduction_type in salary_structure_deduction:
            salary_structure_deduction.remove(deduction.deduction_type)
        
        if amount > Decimal('0.00'):
            total_deduction += amount
            line_items.append({
                'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                'description': deduction.deduction_type.deduction_name,
                'amount': amount,
                'deduction_type': deduction.deduction_type,
                'calculation_type': deduction.deduction_type.calculation_type,
                'created_at': timezone.now()
            })
    
    # Add salary structure deductions not found in employee deductions
    for deduction in salary_structure_deduction:
        amount = Decimal(deduction.default_amount * months_in_fiscal_year)
        
        if amount > Decimal('0.00'):
            total_deduction += amount
            line_items.append({
                'line_item_type': f'YEARLY-DEDUCTION-{fiscal_year_start.year}-{fiscal_year_end.year}',
                'description': deduction.deduction_name,
                'amount': amount,
                'calculation_type': deduction.calculation_type,
                'created_at': timezone.now()
            })
```

**3. For Monthly Calculation:**
```python
else:
    employee_deductions = employee_deductions.filter(
        effective_from__lte=pay_period.end_date
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=pay_period.start_date)
    )
    
    for deduction in employee_deductions:
        amount = PayrollCalculationUtils.calculate_deduction_amount(
            deduction,
            monthly_salary
        )
        
        if deduction.deduction_type in salary_structure_deduction:
            salary_structure_deduction.remove(deduction.deduction_type)
        
        if amount > Decimal('0.00'):
            total_deduction += amount
            line_items.append({
                'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                'description': deduction.deduction_type.deduction_name,
                'amount': amount,
                'deduction_type': deduction.deduction_type,
                'calculation_type': deduction.deduction_type.calculation_type,
                'created_at': timezone.now()
            })
    
    for deduction in salary_structure_deduction:
        amount = Decimal(deduction.default_amount)
        
        if amount > Decimal('0.00'):
            total_deduction += amount
            line_items.append({
                'line_item_type': f'MONTHLY-DEDUCTION-{pay_period.start_date.strftime("%B")}-{pay_period.end_date.year}',
                'description': deduction.deduction_name,
                'amount': amount,
                'calculation_type': deduction.calculation_type,
                'created_at': timezone.now()
            })
```

**Returns:**
```python
{
    'total_deductions': Decimal(total_deduction).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
    'line_items': line_items
}
```

**Deduction Types:**
- Provident Fund
- Health Insurance
- Life Insurance
- Professional Tax
- Union Dues
- Meal Deductions
- Custom company-specific deductions

---

## Loan & Advance Processing

### _calculate_loan_deductions() (Static)

**Purpose:** Calculate loan repayment installments for the pay period

**Signature:**
```python
@staticmethod
def _calculate_loan_deductions(
    employee,
    pay_period,
    fiscal_year_start=None,
    fiscal_year_end=None,
    months_in_fiscal_year=None,
    annual=False
)
```

**Logic:**

**1. Get Active Loans:**
```python
active_loans = EmployeeLoan.objects.filter(
    employee=employee,
    status__in=['APPROVED', 'ACTIVE'],
    remaining_balance__gt=0,
    repayment_start_date__lte=end_date
).select_related('loan_type')
```

**2. For Each Loan:**

**Monthly Calculation:**
```python
def _calculate_monthly_loan_deduction(loan, pay_period):
    # Check if loan is fully paid
    if loan.remaining_balance <= 0:
        return Decimal('0.00')
    
    # Get payroll frequency
    payroll_frequency = loan.employee.employee_company.payroll_settings.payroll_frequency
    
    # Calculate installment based on repayment type
    if loan.loan_type.repayment_type == 'MONTHLY':
        if payroll_frequency == 'MONTHLY':
            installment = min(loan.installment_amount, loan.remaining_balance)
        elif payroll_frequency == 'BI_WEEKLY':
            installment = min(loan.installment_amount / 2, loan.remaining_balance)
        elif payroll_frequency == 'WEEKLY':
            installment = min(loan.installment_amount / 4, loan.remaining_balance)
        else:
            installment = min(loan.installment_amount, loan.remaining_balance)
    
    elif loan.loan_type.repayment_type == 'QUARTERLY':
        # Only deduct in quarter-end months
        if pay_period.end_date.month % 3 == 0:
            installment = min(loan.installment_amount, loan.remaining_balance)
        else:
            installment = Decimal('0.00')
    
    elif loan.loan_type.repayment_type == 'DEDUCTION':
        installment = min(loan.installment_amount, loan.remaining_balance)
    
    elif loan.loan_type.repayment_type == 'LUMP_SUM':
        installment = Decimal('0.00')
    
    return installment.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
```

**Annual Calculation:**
```python
def _calculate_annual_loan_deduction(loan, fiscal_year_start, fiscal_year_end, months):
    # Check if loan starts after fiscal year
    if loan.repayment_start_date > fiscal_year_end:
        return Decimal('0.00')
    
    effective_start = max(loan.repayment_start_date, fiscal_year_start)
    
    if loan.loan_type.repayment_type == 'MONTHLY':
        # Calculate months from effective start to fiscal year end
        months_diff = relativedelta(fiscal_year_end, effective_start)
        payment_periods = months_diff.months + (months_diff.years * 12) + 1
    
    elif loan.loan_type.repayment_type == 'QUARTERLY':
        total_months = months_in_fiscal_year
        payment_periods = (total_months // 3) + (1 if total_months % 3 > 0 else 0)
    
    else:
        payment_periods = months_in_fiscal_year
    
    total_installments = loan.installment_amount * payment_periods
    annual_deduction = min(total_installments, loan.remaining_balance)
    
    return annual_deduction.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
```

**Returns:**
```python
{
    'loan_deductions': Decimal(loan_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
    'line_items': line_items
}
```

**Line Item Format:**
```python
{
    'line_item_type': f'MONTHLY-LOAN-{month}-{year}',
    'description': f"{loan.loan_type.loan_name}",
    'amount': deduction_amount,
    'loan': loan,
    'created_at': timezone.now()
}
```

### _calculate_advance_deductions() (Static)

**Purpose:** Calculate salary advance recovery installments

**Signature:**
```python
@staticmethod
def _calculate_advance_deductions(
    employee,
    pay_period,
    fiscal_year_start=None,
    fiscal_year_end=None,
    months_in_fiscal_year=None,
    annual=False
)
```

**Logic:**

**1. Get Active Advances:**
```python
active_advances = SalaryAdvance.objects.filter(
    employee=employee,
    status__in=['APPROVED', 'PAID'],
    remaining_balance__gt=0,
    recovery_start_period__start_date__lte=end_date
).select_related('recovery_start_period')
```

**2. Monthly Recovery:**
```python
def _calculate_monthly_advance_deduction(advance, pay_period):
    # Check if recovery should start
    if advance.recovery_start_period.start_date > pay_period.end_date:
        return Decimal('0.00')
    
    # Check if already recovered
    if advance.remaining_balance <= 0:
        return Decimal('0.00')
    
    # Check status
    if advance.status not in ['PAID', 'APPROVED']:
        return Decimal('0.00')
    
    # Get payroll frequency
    payroll_frequency = advance.employee.employee_company.payroll_settings.payroll_frequency
    
    if payroll_frequency == 'MONTHLY':
        installment = min(advance.installment_amount, advance.remaining_balance)
    
    elif payroll_frequency == 'BI_WEEKLY':
        # Recover in first two pay periods of month
        period_number = _get_pay_period_number_in_month(pay_period)
        if period_number <= 2:
            installment = min(advance.installment_amount / 2, advance.remaining_balance)
        else:
            installment = Decimal('0.00')
    
    elif payroll_frequency == 'WEEKLY':
        # Recover in first week of month
        period_number = _get_pay_period_number_in_month(pay_period)
        if period_number == 1:
            installment = min(advance.installment_amount, advance.remaining_balance)
        else:
            installment = Decimal('0.00')
    
    elif payroll_frequency == 'SEMI_MONTHLY':
        # Recover in first pay period of month
        period_number = _get_pay_period_number_in_month(pay_period)
        if period_number == 1:
            installment = min(advance.installment_amount, advance.remaining_balance)
        else:
            installment = Decimal('0.00')
    
    else:
        installment = min(advance.installment_amount, advance.remaining_balance)
    
    return installment.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
```

**Returns:**
```python
{
    'advance_deductions': Decimal(advance_deductions).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
    'line_items': line_items
}
```

---

## Export & Email Methods

### send_payroll_email() (Static)

**Purpose:** Send payslip email to employee with detailed salary breakdown

**Signature:**
```python
@staticmethod
def send_payroll_email(request, employee, payroll_record, employee_calc_data)
```

**Email Context Preparation:**
```python
# Get employee email
try:
    employee_email = employee.employeecontactinformation.employee_personal_email
    if not employee_email:
        employee_email = employee.employeecontactinformation.employee_office_email
except:
    return False, "No email address found"

# Get bank details
try:
    bank_info = employee.employeebankinformation
    bank_name = bank_info.bank_name or "Not Available"
    account_number = bank_info.account_number or "Not Available"
except:
    bank_name = "Not Available"
    account_number = "Not Available"

# Extract JSON items helper
def extract_json_items(json_field):
    if not json_field:
        return []
    return [
        {'description': key, 'amount': value} 
        for key, value in json_field.items()
    ]

# Prepare attendance data
attendance_data = {
    'present_days': payroll_record.days_present or 0,
    'late_days': payroll_record.days_late or 0,
    'half_days': payroll_record.days_half_day or 0,
    'absent_days': payroll_record.days_absent or 0,
    'leave_days': payroll_record.days_on_leave or 0,
}

# Build email context
context = {
    'company_name': company.name,
    'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
    'month_year': payroll_record.payroll_run.pay_period.period_name,
    'employee_id': employee.employee_id,
    'employee_name': employee.employee_full_name(),
    'designation': employee.employee_designation.title if employee.employee_designation else '',
    'department': employee.employee_department.name if employee.employee_department else '',
    'bank_name': bank_name,
    'account_number': account_number,
    
    # Attendance
    'attendance': attendance_data,
    
    # Salary components
    'base_salary': payroll_record.base_salary,
    'allowances': extract_json_items(payroll_record.allowances),
    'overtime': extract_json_items(payroll_record.overtime),
    'bonuses': extract_json_items(payroll_record.bonuses),
    'gross_salary': payroll_record.gross_salary,
    
    # Deductions
    'deductions': extract_json_items(payroll_record.regular_deductions),
    'loan_deductions': extract_json_items(payroll_record.loan_deductions),
    'advance_deductions': extract_json_items(payroll_record.advance_deductions),
    'tax_deductions': sum(payroll_record.tax_deductions.values()) if payroll_record.tax_deductions else 0,
    'attendance_deductions': extract_json_items(payroll_record.attendance_deductions),
    'total_deductions': payroll_record.total_deductions,
    
    # Net payment
    'net_salary': payroll_record.net_salary,
    
    # Working data
    'total_working_days': payroll_record.total_working_days,
    'days_worked': payroll_record.days_worked,
    'days_absent': payroll_record.days_absent,
    'days_on_leave': payroll_record.days_on_leave,
}
```

**Send Email:**
```python
success, message, log_id = AutomatedEmailService.send_email(
    to_emails=[employee_email],
    subject=f"Payroll Slip for {context['month_year']}",
    template_name='payroll_statement',
    context_data=context,
    purpose='auth'
)

return success, message
```

**Usage Example:**
```python
success, message = PayrollUtils.send_payroll_email(
    request=request,
    employee=employee,
    payroll_record=payroll_record,
    employee_calc_data=calc_data
)

if success:
    print("Payslip sent successfully")
else:
    print(f"Failed to send payslip: {message}")
```

---

## Helper Methods

### _calculate_working_data() (Static)

**Purpose:** Calculate working days, attendance metrics, and hours for the pay period

**Signature:**
```python
@staticmethod
def _calculate_working_data(employee, pay_period)
```

**Calculation Logic:**

```python
# Get attendance settings
settings = employee.employee_company.attendance_settings
total_days_in_the_month = (pay_period.end_date - pay_period.start_date).days + 1

# Determine end date (don't count future days)
todays_date = timezone.now().date()
if todays_date > pay_period.end_date:
    end_date = pay_period.end_date
    number_of_days_to_be_marked_absent = 0
else:
    end_date = todays_date
    
    # Count remaining working days as absent
    next_day = todays_date + timedelta(days=1)
    working_days_lower = [day.lower() for day in settings.working_days]
    number_of_days_to_be_marked_absent = 0
    
    while next_day <= pay_period.end_date:
        day_name = next_day.strftime('%A').lower()
        if day_name in working_days_lower:
            number_of_days_to_be_marked_absent += 1
        next_day += timedelta(days=1)

# Adjust for employee joining/termination
attendance_start_date = pay_period.start_date

days_before_joining = 0
if employee.employee_joining_date and employee.employee_joining_date > attendance_start_date:
    days_before_joining = (employee.employee_joining_date - attendance_start_date).days
    attendance_start_date = employee.employee_joining_date

days_after_termination = 0
if employee.employee_termination_date and employee.employee_termination_date < end_date:
    days_after_termination = (end_date - employee.employee_termination_date).days
    end_date = employee.employee_termination_date

# Get attendance records
on_leave_records = AttendanceRecord.objects.filter(
    employee=employee,
    date__range=[attendance_start_date, end_date],
    status__in=['on leave']
)

absent_records = AttendanceRecord.objects.filter(
    employee=employee,
    date__range=[attendance_start_date, end_date],
    status__in=['absent']
)

attendance_records = AttendanceRecord.objects.filter(
    employee=employee,
    date__range=[attendance_start_date, end_date],
    status__in=['present', 'late', 'half day']
)

# Calculate metrics
absent_days = (
    len(absent_records) + 
    number_of_days_to_be_marked_absent + 
    days_before_joining + 
    days_after_termination
)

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

# Get holidays
weekly_holidays = get_pay_period_holidays_count(
    employee,
    settings,
    pay_period.start_date,
    pay_period.end_date
)

special_holidays = get_other_holidays_count(
    employee,
    employee.employee_company,
    pay_period.start_date,
    pay_period.end_date
)

return {
    'total_working_days': len(attendance_records),
    'total_days_in_the_month': total_days_in_the_month,
    'weekly_holidays': weekly_holidays,
    'special_holidays': special_holidays,
    'days_late': days_late,
    'days_worked': worked_days,
    'days_absent': absent_days,
    'days_on_leave': on_leave_days,
    'days_present': days_present,
    'days_half_day': days_half_day,
    'days_late': days_late,
    'total_workhours': totals['total_workhours'] or Decimal('0.00'),
    'total_overtime_hours': totals['total_overtime'] or Decimal('0.00'),
}
```

### round_with_threshold() (Static)

**Purpose:** Round monetary amounts based on magnitude thresholds

**Signature:**
```python
@staticmethod
def round_with_threshold(amount)
```

**Rounding Rules:**
```python
if amount == 0:
    return Decimal('0')

amount_decimal = Decimal(str(amount))

# Less than 100: Round to nearest 50
if amount_decimal < 100:
    rounded = (amount_decimal / 50).quantize(
        Decimal('1'), 
        rounding=ROUND_HALF_UP
    ) * 50
    return rounded

# 100 to 999: Round to nearest 100
elif amount_decimal < 1000:
    rounded = (amount_decimal / 100).quantize(
        Decimal('1'), 
        rounding=ROUND_HALF_UP
    ) * 100
    return rounded

# 1000+: Round to nearest 500
else:
    rounded = (amount_decimal / 500).quantize(
        Decimal('1'), 
        rounding=ROUND_HALF_UP
    ) * 500
    return rounded
```

**Examples:**
```python
round_with_threshold(45)     # → 50
round_with_threshold(72)     # → 50
round_with_threshold(76)     # → 100
round_with_threshold(149)    # → 150
round_with_threshold(151)    # → 200
round_with_threshold(1200)   # → 1000
round_with_threshold(1300)   # → 1500
```

---

## Complete Workflow Example

```python
from service_payroll.utils.utils_payroll import PayrollUtils

# Initialize utility
payroll_utils = PayrollUtils()

# Step 1: Calculate payroll for all employees
payroll_run = PayrollRun.objects.get(id=1)
payroll_settings = payroll_run.company.payroll_settings
employees = EmployeeBasicInformation.objects.filter(
    employee_company=payroll_run.company,
    employee_status='Active'
)

for employee in employees:
    # Check if loan should be skipped
    skip_loan = (
        payroll_run.skip_loan_for_employee and 
        employee in payroll_run.skip_loan_for_employees.all()
    )
    
    # Check if rebate should be forced
    override_rebate = payroll_run.apply_rebate_for_employees.filter(
        employee_id=employee
    ).exists()
    
    # Calculate payroll
    payroll_record = PayrollUtils._calculate_employee_payroll(
        payroll_settings=payroll_settings,
        payroll_run=payroll_run,
        employee=employee,
        include_overtime=payroll_run.include_overtime,
        include_bonuses=payroll_run.include_bonuses,
        include_loans=payroll_run.include_loans,
        include_advances=payroll_run.include_advances,
        allowance_taxable=True,
        overtime_taxable=True,
        bonus_taxable=True,
        override_rebate=override_rebate,
        skip_loan=skip_loan
    )
    
    if payroll_record:
        print(f"Calculated payroll for {employee.employee_id}: Net = {payroll_record.net_salary}")

# Step 2: Recalculate totals
payroll_utils._recalculate_payroll_run_totals(payroll_run)

# Step 3: Mark as paid
employee_emails_sent = payroll_utils.mark_as_paid(
    request=request,
    payroll_run=payroll_run,
    employee_ids=None,  # All employees
    payment_date=datetime.now().date(),
    send_emails=True
)

print(f"Emails sent to: {', '.join(employee_emails_sent)}")
```

---

## Best Practices

1. **Always Use Transactions:**
```python
from django.db import transaction

with transaction.atomic():
    payroll_record = PayrollUtils._calculate_employee_payroll(...)
```

2. **Handle Decimal Precision:**
```python
# Always use Decimal for monetary values
amount = Decimal('1000.00')
result = amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
```

3. **Validate Before Processing:**
```python
if not employee.salary_structure:
    raise ValueError("Employee has no active salary structure")

if payroll_run.status not in ['DRAFT', 'CALCULATED']:
    raise ValueError("Cannot modify finalized payroll")
```

4. **Log All Financial Operations:**
```python
audit_logs.log_action(
    request=request,
    action='CALCULATE',
    model_name='PayrollRun',
    record_id=str(payroll_run.pk),
    changes={'employees_calculated': employee_count}
)
```

5. **Use Bulk Operations:**
```python
# Good
PayrollLineItem.objects.bulk_create(line_items)

# Bad
for item in line_items:
    PayrollLineItem.objects.create(**item)
```

---

## Common Issues & Solutions

**Issue 1: Negative Net Salary**
```python
# Solution: Use max() to prevent negative values
net_salary = max(0, gross_salary - total_deductions)
```

**Issue 2: Outstanding Deductions Not Recovered**
```python
# Check: Are there outstanding records?
outstanding = OutstandingDeductions.objects.filter(
    employee=employee,
    total_outstanding__gt=0
)

# Ensure net salary is available for recovery
if net_salary > 0:
    # Process outstanding deductions
```

**Issue 3: Tax Calculation Errors**
```python
# Verify: Fiscal year is set correctly
# Check: Employee has approved investments (for rebate)
# Ensure: Company tax policy is configured
```

---

## Performance Optimization

1. **Use select_related/prefetch_related:**
```python
PayrollLineItem.objects.filter(
    payroll_record=payroll_record
).select_related('loan', 'advance', 'overtime_record', 'bonus_record')
```

2. **Bulk Update Records:**
```python
OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
```

3. **Cache Settings:**
```python
# Cache payroll settings
payroll_settings = cache.get(f'payroll_settings_{company.id}')
if not payroll_settings:
    payroll_settings = PayrollSettings.objects.get(company=company)
    cache.set(f'payroll_settings_{company.id}', payroll_settings, 3600)
```

---

## Database Models Referenced

- **PayrollRun**: Payroll execution instance
- **PayrollRecord**: Individual employee payroll record
- **PayrollLineItem**: Detailed line items (allowances, deductions, etc.)
- **PayrollSettings**: Company payroll configuration
- **EmployeeLoan**: Employee loan records
- **SalaryAdvance**: Salary advance records
- **OvertimeRecord**: Overtime work records
- **BonusRecord**: Bonus payment records
- **OutstandingDeductions**: Unpaid deductions carried forward
- **TaxDetails**: Detailed tax calculation breakdown
- **PaymentMethod**: Employee payment method details

---

## Related Documentation

- Tax Calculation Service Documentation
- Loan Utilities Documentation
- Bonus Utilities Documentation
- Attendance System Documentation
- Email Service Documentation

---

*Last Updated: 2025-01-27*