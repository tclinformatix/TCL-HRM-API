# Loan Management Utility Classes Documentation

## Overview
Collection of utility classes and helper functions supporting employee loan management functionality including loan calculations, amortization schedules, analytics, eligibility checking, and payroll integration. These classes provide reusable business logic for loan processing and financial calculations.

---

## Utility Classes

---

### 1. LoanCalculator

**Purpose:** Core utility class for loan-related financial calculations including installment amounts, amortization schedules, and early settlement calculations.

**Static Methods:**

#### 1.1 calculate_installment_amount

**Signature:**
```python
@staticmethod
def calculate_installment_amount(
    loan_amount: Decimal,
    interest_rate: Decimal,
    total_installments: int,
    calculation_method: str = 'simple'
) -> Decimal
```

**Parameters:**
- `loan_amount`: Principal loan amount
- `interest_rate`: Annual interest rate as percentage (e.g., 10.5 for 10.5%)
- `total_installments`: Number of monthly installments
- `calculation_method`: 'simple' or 'compound'

**Calculation Methods:**

**Simple Interest:**
```python
total_interest = loan_amount × (interest_rate / 100)
total_amount = loan_amount + total_interest
monthly_installment = total_amount / total_installments
```

**Compound Interest (EMI):**
```python
monthly_rate = interest_rate / 100 / 12
numerator = loan_amount × monthly_rate × (1 + monthly_rate)^total_installments
denominator = (1 + monthly_rate)^total_installments - 1
emi = numerator / denominator
```

**Returns:** Monthly installment amount (rounded to 2 decimal places)

**Usage:**
```python
installment = LoanCalculator.calculate_installment_amount(
    loan_amount=Decimal('100000'),
    interest_rate=Decimal('12.0'),
    total_installments=24,
    calculation_method='compound'
)
# Returns: 4707.35 (EMI for 100k loan at 12% for 24 months)
```

**Error Handling:**
- Raises `ValueError` if calculation_method not 'simple' or 'compound'
- Handles zero interest rate gracefully

**Notes:**
- Uses ROUND_HALF_UP for consistent rounding
- Returns Decimal for precision
- Simple interest spreads total interest equally
- Compound interest front-loads interest (standard EMI)

---

#### 1.2 generate_amortization_schedule

**Signature:**
```python
@staticmethod
def generate_amortization_schedule(
    loan_amount: Decimal,
    interest_rate: Decimal,
    total_installments: int,
    start_date: date,
    calculation_method: str = 'simple'
) -> List[Dict]
```

**Parameters:**
- `loan_amount`: Principal amount
- `interest_rate`: Annual interest rate (percentage)
- `total_installments`: Number of installments
- `start_date`: First installment date
- `calculation_method`: 'simple' or 'compound'

**Returns:**
```python
[
    {
        'installment_number': 1,
        'due_date': date(2025, 1, 1),
        'installment_amount': Decimal('4707.35'),
        'principal_amount': Decimal('3707.35'),
        'interest_amount': Decimal('1000.00'),
        'balance_before': Decimal('100000.00'),
        'balance_after': Decimal('96292.65')
    },
    {
        'installment_number': 2,
        'due_date': date(2025, 2, 1),
        'installment_amount': Decimal('4707.35'),
        'principal_amount': Decimal('3744.27'),
        'interest_amount': Decimal('963.08'),
        'balance_before': Decimal('96292.65'),
        'balance_after': Decimal('92548.38')
    },
    # ... remaining installments
]
```

**Calculation Logic:**

**Each Installment:**
1. Calculate interest on remaining balance
2. Calculate principal = installment - interest
3. Update remaining balance
4. Increment due date by 1 month

**Final Installment:**
- Adjusted to exactly match remaining balance
- Prevents rounding discrepancies

**Usage:**
```python
schedule = LoanCalculator.generate_amortization_schedule(
    loan_amount=Decimal('50000'),
    interest_rate=Decimal('10.0'),
    total_installments=12,
    start_date=date(2025, 1, 1),
    calculation_method='compound'
)

# Print schedule
for installment in schedule:
    print(f"Month {installment['installment_number']}: "
          f"EMI={installment['installment_amount']}, "
          f"Principal={installment['principal_amount']}, "
          f"Interest={installment['interest_amount']}")
```

**Use Cases:**
1. **Loan Disclosure:** Show borrower complete payment schedule
2. **Repayment Planning:** Help employees plan finances
3. **Loan Comparison:** Compare different loan terms
4. **Documentation:** Attach to loan agreement

**Notes:**
- Uses relativedelta for accurate monthly date calculation
- Handles month-end dates correctly (e.g., Jan 31 → Feb 28)
- Final installment precision adjustment
- All amounts rounded to 2 decimals

---

#### 1.3 calculate_early_settlement_amount

**Signature:**
```python
@staticmethod
def calculate_early_settlement_amount(
    loan: EmployeeLoan,
    settlement_date: date,
    penalty_rate: Decimal = Decimal('0')
) -> Dict
```

**Parameters:**
- `loan`: EmployeeLoan instance
- `settlement_date`: Date of early settlement
- `penalty_rate`: Early settlement penalty as percentage (default: 0)

**Returns:**
```python
{
    'remaining_principal': Decimal('45000.00'),
    'accrued_interest': Decimal('150.00'),
    'penalty_amount': Decimal('450.00'),  # 1% of 45000
    'total_settlement_amount': Decimal('45600.00'),
    'settlement_date': date(2025, 6, 15),
    'days_since_last_payment': 15
}
```

**Calculation Logic:**

**Accrued Interest:**
```python
days_since_payment = settlement_date - last_payment_date
daily_interest_rate = annual_rate / 100 / 365
accrued_interest = remaining_balance × daily_rate × days
```

**Penalty:**
```python
penalty_amount = remaining_balance × (penalty_rate / 100)
```

**Total Settlement:**
```python
total = remaining_principal + accrued_interest + penalty_amount
```

**Usage:**
```python
loan = EmployeeLoan.objects.get(id=42)
settlement = LoanCalculator.calculate_early_settlement_amount(
    loan=loan,
    settlement_date=date.today(),
    penalty_rate=Decimal('2.0')  # 2% penalty
)

print(f"Total to settle: {settlement['total_settlement_amount']}")
print(f"Breakdown: Principal={settlement['remaining_principal']}, "
      f"Interest={settlement['accrued_interest']}, "
      f"Penalty={settlement['penalty_amount']}")
```

**Use Cases:**
1. **Loan Closure:** Employee wants to pay off loan early
2. **Refinancing:** Calculate payoff for refinancing
3. **Termination:** Settlement during employment termination
4. **Financial Planning:** Understand early payoff costs

**Notes:**
- Uses last repayment date or loan_date if no repayments
- Calculates prorated daily interest
- Penalty typically 1-5% of remaining balance
- All amounts rounded to 2 decimals

---

### 2. LoanAnalytics

**Purpose:** Analytics and reporting utilities for loan portfolio analysis and performance metrics.

**Static Methods:**

#### 2.1 get_loan_portfolio_summary

**Signature:**
```python
@staticmethod
def get_loan_portfolio_summary(company_id: Optional[int] = None) -> Dict
```

**Returns:**
```python
{
    'total_loans': 150,
    'active_loans': 85,
    'completed_loans': 45,
    'pending_loans': 12,
    'approved_loans': 5,
    'rejected_loans': 3,
    'total_disbursed': Decimal('5000000.00'),
    'total_outstanding': Decimal('2500000.00'),
    'total_collected': Decimal('2500000.00'),
    'collection_rate': Decimal('50.00'),  # percentage
    'default_loans': 8,
    'default_rate': Decimal('5.33'),  # percentage
    'avg_loan_size': Decimal('33333.33'),
    'portfolio_yield': Decimal('0')  # Placeholder
}
```

**Metrics Calculated:**

**Volume Metrics:**
- Total loans (all time)
- Count by status (ACTIVE, COMPLETED, PENDING, etc.)

**Financial Metrics:**
- Total disbursed: Sum of all loan amounts
- Total outstanding: Sum of remaining balances
- Total collected: Sum of repayments made

**Performance Metrics:**
- Collection rate: (collected / disbursed) × 100
- Default rate: (default loans / total) × 100
- Average loan size: Total disbursed / count

**Usage:**
```python
# Company-wide summary
summary = LoanAnalytics.get_loan_portfolio_summary(company_id=5)

print(f"Portfolio Health:")
print(f"Total Outstanding: ${summary['total_outstanding']:,.2f}")
print(f"Collection Rate: {summary['collection_rate']}%")
print(f"Default Rate: {summary['default_rate']}%")
```

**Use Cases:**
1. **Executive Dashboard:** High-level portfolio metrics
2. **Risk Assessment:** Monitor default rates
3. **Performance Tracking:** Collection efficiency
4. **Budget Planning:** Outstanding obligations

---

#### 2.2 get_monthly_disbursement_trend

**Signature:**
```python
@staticmethod
def get_monthly_disbursement_trend(
    months: int = 12,
    company_id: Optional[int] = None
) -> List[Dict]
```

**Returns:**
```python
[
    {
        'month': '2024-12',
        'loan_count': 15,
        'total_amount': Decimal('450000.00')
    },
    {
        'month': '2024-11',
        'loan_count': 12,
        'total_amount': Decimal('380000.00')
    },
    # ... previous months
]
```

**Usage:**
```python
# Get last 6 months trend
trend = LoanAnalytics.get_monthly_disbursement_trend(
    months=6,
    company_id=5
)

# Visualize trend
for month_data in trend:
    print(f"{month_data['month']}: "
          f"{month_data['loan_count']} loans, "
          f"${month_data['total_amount']:,.2f}")
```

**Notes:**
- Uses TruncMonth for database-level grouping
- Ordered chronologically
- Useful for trend visualization
- Identifies seasonal patterns

---

#### 2.3 get_repayment_performance

**Signature:**
```python
@staticmethod
def get_repayment_performance(company_id: Optional[int] = None) -> Dict
```

**Returns:**
```python
{
    'total_repayments': 1250,
    'total_amount_collected': Decimal('2500000.00'),
    'avg_repayment_amount': Decimal('2000.00'),
    'monthly_trend': [
        {
            'month': '2024-12',
            'repayment_count': 105,
            'total_collected': Decimal('210000.00')
        },
        # ... last 12 months
    ]
}
```

**Usage:**
```python
performance = LoanAnalytics.get_repayment_performance(company_id=5)

print(f"Total Collected: ${performance['total_amount_collected']:,.2f}")
print(f"Average Repayment: ${performance['avg_repayment_amount']:,.2f}")

# Monthly breakdown
for month in performance['monthly_trend']:
    print(f"{month['month']}: ${month['total_collected']:,.2f}")
```

**Use Cases:**
1. **Cash Flow Analysis:** Monthly collection patterns
2. **Performance Monitoring:** Repayment efficiency
3. **Forecasting:** Predict future collections
4. **Capacity Planning:** Assess lending capacity

---

#### 2.4 get_loan_type_analysis

**Signature:**
```python
@staticmethod
def get_loan_type_analysis(company_id: Optional[int] = None) -> List[Dict]
```

**Returns:**
```python
[
    {
        'loan_type_name': 'Personal Loan',
        'loan_type_code': 'PL',
        'total_loans': 75,
        'active_loans': 45,
        'completed_loans': 25,
        'total_disbursed': Decimal('3000000.00'),
        'total_outstanding': Decimal('1500000.00'),
        'avg_loan_size': Decimal('40000.00'),
        'completion_rate': Decimal('33.33')  # percentage
    },
    {
        'loan_type_name': 'Emergency Loan',
        'loan_type_code': 'EL',
        'total_loans': 40,
        'active_loans': 25,
        'completed_loans': 12,
        'total_disbursed': Decimal('800000.00'),
        'total_outstanding': Decimal('500000.00'),
        'avg_loan_size': Decimal('20000.00'),
        'completion_rate': Decimal('30.00')
    }
]
```

**Usage:**
```python
analysis = LoanAnalytics.get_loan_type_analysis(company_id=5)

for loan_type in analysis:
    print(f"{loan_type['loan_type_name']}:")
    print(f"  Total Loans: {loan_type['total_loans']}")
    print(f"  Completion Rate: {loan_type['completion_rate']}%")
    print(f"  Avg Size: ${loan_type['avg_loan_size']:,.2f}")
```

**Use Cases:**
1. **Product Performance:** Compare loan products
2. **Risk Analysis:** Identify high-risk products
3. **Pricing Strategy:** Optimize interest rates
4. **Portfolio Mix:** Balance loan types

---

#### 2.5 identify_overdue_payments

**Signature:**
```python
@staticmethod
def identify_overdue_payments(days_overdue: int = 30) -> List[Dict]
```

**Returns:**
```python
[
    {
        'loan_id': 42,
        'employee_id': 'EMP001',
        'employee_name': 'John Doe',
        'loan_type': 'Personal Loan',
        'loan_amount': Decimal('50000.00'),
        'remaining_balance': Decimal('30000.00'),
        'expected_payment_date': date(2024, 10, 1),
        'days_overdue': 56,
        'installment_amount': Decimal('2500.00')
    },
    # ... sorted by days_overdue (descending)
]
```

**Logic:**
1. Get all active loans with balance > 0
2. Calculate expected next payment date:
   - If repayments exist: last_payment + 30 days
   - Otherwise: repayment_start_date
3. If expected date <= cutoff: loan is overdue
4. Calculate days overdue
5. Sort by severity (most overdue first)

**Usage:**
```python
# Find loans overdue by 30+ days
overdue = LoanAnalytics.identify_overdue_payments(days_overdue=30)

print(f"Overdue Loans: {len(overdue)}")
for loan in overdue:
    print(f"Employee {loan['employee_id']}: "
          f"{loan['days_overdue']} days overdue, "
          f"Balance: ${loan['remaining_balance']:,.2f}")
```

**Use Cases:**
1. **Collections:** Identify accounts needing follow-up
2. **Risk Management:** Monitor delinquency
3. **Reporting:** Aging analysis
4. **HR Intervention:** Employee support

**Notes:**
- Assumes 30-day payment cycle
- Sorted by severity for prioritization
- Includes employee and loan details for action

---

### 3. LoanEligibilityChecker

**Purpose:** Comprehensive loan eligibility validation for employees with multi-criteria checking.

#### 3.1 check_eligibility

**Signature:**
```python
@staticmethod
def check_eligibility(
    employee_id: str,
    loan_type_id: int,
    requested_amount: Decimal
) -> Dict
```

**Returns:**
```python
{
    'eligible': True,
    'checks': [
        {
            'check': 'Employee Status',
            'passed': True,
            'message': 'Employee is active'
        },
        {
            'check': 'Loan Amount',
            'passed': True,
            'message': 'Amount within limit'
        },
        {
            'check': 'Concurrent Loans',
            'passed': True,
            'message': 'Employee has 1 active loans'
        },
        {
            'check': 'Employment Duration',
            'passed': True,
            'message': 'Employment duration sufficient (365 days)'
        },
        {
            'check': 'Debt-to-Income Ratio',
            'passed': True,
            'message': 'Debt ratio 35.2% is acceptable'
        }
    ],
    'recommended_amount': Decimal('50000.00'),
    'estimated_installment': Decimal('2500.00'),
    'total_monthly_obligations': Decimal('4500.00'),
    'details': {
        'employee_id': 'EMP001',
        'loan_type': 'Personal Loan',
        'requested_amount': Decimal('50000.00'),
        'max_loan_amount': Decimal('100000.00'),
        'active_loans_count': 1,
        'employment_days': 365
    }
}
```

**Eligibility Checks:**

**1. Employee Status:**
- Must be 'Active'
- Prevents loans to inactive employees

**2. Loan Amount:**
- Must not exceed maximum for loan type
- Maximum may vary by employee level

**3. Concurrent Loans:**
- Maximum 3 active loans (configurable)
- Prevents over-borrowing

**4. Employment Duration:**
- Minimum 180 days (6 months)
- Ensures employment stability

**5. Debt-to-Income Ratio:**
- Total obligations ≤ 40% of salary
- Ensures repayment capacity

**Calculation:**
```python
# Existing obligations
existing = sum(active_loans.installment_amounts)

# New loan installment
new_installment = calculate_installment(...)

# Total obligations
total = existing + new_installment

# Debt ratio
ratio = (total / monthly_salary) × 100

# Check
if ratio > 40:
    fail()
```

**Usage:**
```python
eligibility = LoanEligibilityChecker.check_eligibility(
    employee_id='EMP001',
    loan_type_id=5,
    requested_amount=Decimal('75000')
)

if eligibility['eligible']:
    print("Employee is eligible!")
    print(f"Estimated installment: ${eligibility['estimated_installment']}")
else:
    print("Not eligible:")
    for check in eligibility['checks']:
        if not check['passed']:
            print(f"  - {check['message']}")
```

**Use Cases:**
1. **Pre-approval:** Check eligibility before application
2. **Loan Application:** Validate during submission
3. **Employee Portal:** Show eligibility status
4. **HR Advisory:** Help employees understand limits

**Notes:**
- All checks must pass for eligibility
- Returns detailed feedback for each check
- Calculates recommended amount if requested exceeds max
- Placeholder salary (should integrate with payroll)
- Configurable thresholds

---

### 4. Payroll Integration Functions

#### 4.1 get_loans_for_payroll_processing

**Signature:**
```python
def get_loans_for_payroll_processing(pay_period_id: int) -> List[Dict]
```

**Purpose:** Get all loans requiring deductions for a specific pay period.

**Returns:**
```python
[
    {
        'employee_id': 'EMP001',
        'loan_id': 42,
        'loan_type': 'Personal Loan',
        'deduction_amount': Decimal('2500.00'),
        'due_date': date(2025, 1, 15),
        'remaining_balance': Decimal('30000.00'),
        'installment_number': 9
    },
    # ... all loans due in this period
]
```

**Logic:**
1. Get pay period dates
2. Find active loans with:
   - Status = 'ACTIVE'
   - Remaining balance > 0
   - Repayment started (start_date ≤ period_end)
3. For each loan:
   - Calculate next due date
   - Check if due within pay period
   - Calculate deduction amount
4. Return list for payroll processing

**Usage:**
```python
# During payroll calculation
pay_period = PayPeriod.objects.get(id=15)
loan_deductions = get_loans_for_payroll_processing(pay_period.id)

for deduction in loan_deductions:
    # Add to employee's deductions
    add_deduction(
        employee_id=deduction['employee_id'],
        amount=deduction['deduction_amount'],
        description=f"Loan Repayment - {deduction['loan_type']}"
    )
```

**Integration Points:**
- Called during payroll calculation
- Creates deduction line items
- Links to loan repayment creation

---

#### 4.2 create_loan_repayment_from_payroll

**Signature:**
```python
def create_loan_repayment_from_payroll(
    loan_id: int,
    pay_period_id: int,
    amount_paid: Decimal,
    payroll_run_id: Optional[int] = None
) -> LoanRepayment
```

**Purpose:** Create loan repayment record when payroll processes loan deduction.

**Parameters:**
- `loan_id`: EmployeeLoan ID
- `pay_period_id`: PayPeriod ID
- `amount_paid`: Total repayment amount
- `payroll_run_id`: Optional PayrollRun reference

**Returns:** LoanRepayment instance

**Logic:**
1. Get loan and pay period
2. Calculate interest/principal split:
```python
   monthly_rate = annual_rate / 12
   interest = remaining_balance × monthly_rate
   principal = amount_paid - interest
```
3. Create LoanRepayment record
4. Return instance (triggers auto-updates)

**Usage:**
```python
# After payroll deduction processed
repayment = create_loan_repayment_from_payroll(
    loan_id=42,
    pay_period_id=15,
    amount_paid=Decimal('2500.00'),
    payroll_run_id=105
)

print(f"Repayment created: ID {repayment.id}")
print(f"Principal: ${repayment.principal_amount}")
print(f"Interest: ${repayment.interest_amount}")
```

**Notes:**
- Called after payroll deduction successful
- Creates audit trail
- Updates loan balances automatically (via model signals/methods)
- Links repayment to pay period

---

## Integration Examples

### Example 1: Loan Application Processing
```python
def process_loan_application(employee_id, loan_type_id, requested_amount):
    # Check eligibility
    eligibility = LoanEligibilityChecker.check_eligibility(
        employee_id=employee_id,
        loan_type_id=loan_type_id,
        requested_amount=requested_amount
    )
    
    if not eligibility['eligible']:
        return {
            'approved': False,
            'reason': 'Not eligible',
            'checks': eligibility['checks']
        }
    
    # Calculate loan details
    loan_type = LoanType.objects.get(id=loan_type_id)
    
    installment = LoanCalculator.calculate_installment_amount(
        loan_amount=requested_amount,
        interest_rate=loan_type.interest_rate,
        total_installments=loan_type.max_repayment_period_months,
        calculation_method='compound'
    )
    
    # Generate amortization schedule
    schedule = LoanCalculator.generate_amortization_schedule(
        loan_amount=requested_amount,
        interest_rate=loan_type.interest_rate,
        total_installments=loan_type.max_repayment_period_months,
        start_date=date.today() + timedelta(days=30),
        calculation_method='compound'
    )
    
    return {
        'approved': True,
        'installment_amount': installment,
        'schedule': schedule,
        'eligibility': eligibility
    }
```

### Example 2: Portfolio Dashboard
```python
def get_portfolio_dashboard(company_id):
    # Get overall summary
    summary = LoanAnalytics.get_loan_portfolio_summary(company_id)
    
    # Get trends
    disbursement_trend = LoanAnalytics.get_monthly_disbursement_trend(
        months=12,
        company_id=company_id
    )
    
    repayment_performance = LoanAnalytics.get_repayment_performance(company_id)
    
    # Get loan type breakdown
    loan_type_analysis = LoanAnalytics.get_loan_type_analysis(company_id)
    
    # Identify issues
    overdue_loans = LoanAnalytics.identify_overdue_payments(days_overdue=30)
    
    return {
        'summary': summary,
        'disbursement_trend': disbursement_trend,
        'repayment_performance': repayment_performance,
        'loan_types': loan_type_analysis,
        'overdue_count': len(overdue_loans),
        'overdue_amount': sum(loan['remaining_balance'] for loan in overdue_loans)
    }
```

### Example 3: Payroll Integration
```python
def process_payroll_loan_deductions(payroll_run):
    pay_period = payroll_run.pay_period
    
    # Get loans requiring deductions
    loan_deductions = get_loans_for_payroll_processing(pay_period.id)
    
    repayments_created = []
    
    for deduction in loan_deductions:
        # Add deduction to payroll
        payroll_record = PayrollRecord.objects.get(
            payroll_run=payroll_run,
            employee__employee_id=deduction['employee_id']
        )
        
        # Create repayment record
        repayment = create_loan_repayment_from_payroll(
            loan_id=deduction['loan_id'],
            pay_period_id=pay_period.id,
            amount_paid=deduction['deduction_amount'],
            payroll_run_id=payroll_run.id
        )
        
        repayments_created.append(repayment)
    
    return {
        'deductions_processed': len(loan_deductions),
        'repayments_created': len(repayments_created)
    }
```

### Example 4: Early Settlement Request
```python
def process_early_settlement(loan_id, settlement_date):
    loan = EmployeeLoan.objects.get(id=loan_id)
    
    # Calculate settlement amount
    settlement = LoanCalculator.calculate_early_settlement_amount(
        loan=loan,
        settlement_date=settlement_date,
        penalty_rate=Decimal('2.0')  # 2% penalty
    )
    
    # Validate
    if settlement_date < date.today():
        return {'error': 'Settlement date cannot be in the past'}
    
    # Return settlement details
    return {
        'loan_id': loan_id,
        'settlement_details': settlement,
        'instructions': 'Please pay the total settlement amount to close the loan'
    }
```

---

## Notes

- All calculations use Decimal for financial precision
- Database-agnostic implementations where possible
- Integration points with payroll system
- Configurable business rules (constants can be moved to settings)
- Comprehensive validation and eligibility checking
- Analytics support for decision-making
- Export-friendly data structures