# 🏢 HRM Payroll System - Complete Documentation

## 📋 Table of Contents
- [Overview](#overview)
- [System Architecture](#system-architecture)
- [Database Models](#database-models)
- [Workflow & User Stories](#workflow--user-stories)
- [Entity Relationship Diagram](#entity-relationship-diagram)
- [Implementation Guidelines](#implementation-guidelines)
- [API Access Patterns](#api-access-patterns)

## 🌍 Overview

This payroll system is designed for **worldwide deployment** with support for multiple currencies, tax systems, payment methods, and regulatory compliance. The system handles complete payroll processing from employee salary structure setup to final payment disbursement with comprehensive audit trails.

### Key Features
- ✅ **Multi-currency support** - USD, EUR, GBP, BDT, INR, AED, etc.
- ✅ **Flexible pay frequencies** - Weekly, bi-weekly, monthly, quarterly, annually
- ✅ **Progressive tax calculations** - Supports complex tax bracket systems
- ✅ **Multi-company support** - Sister concerns and group companies
- ✅ **Comprehensive audit trails** - Every change is logged
- ✅ **Approval workflows** - Multi-level approvals for sensitive operations
- ✅ **Global payment methods** - Bank transfers, mobile money, digital wallets

---

## 🏗️ System Architecture

### Model Categories

#### 1. **Configuration Models** 🔧
Configure company-wide payroll settings and pay periods.

#### 2. **Salary Structure Models** 💰
Define salary grades, allowances, deductions, and templates.

#### 3. **Employee Assignment Models** 👥
Assign salary structures and individual components to employees.

#### 4. **Processing Models** ⚙️
Handle payroll calculations, overtime, bonuses, loans, and advances.

#### 5. **Payment Models** 💳
Manage payment methods and disbursement preferences.

---

## 📊 Database Models

### 🔧 Configuration Models

#### `PayrollSettings` (PK: id)
**Purpose**: Company-specific payroll configuration
**Stores**: 
- Payroll frequency (weekly/monthly/etc.)
- Currency settings (USD, EUR, BDT, etc.)
- Overtime calculation rules
- Tax calculation preferences
- Payment scheduling rules

**Relationships**:
- **OneToOne** → Company (FK: company_id)

#### `PayPeriod` (PK: id)
**Purpose**: Defines time periods for payroll processing
**Stores**:
- Period dates (start, end, payment date)
- Processing status (OPEN → PROCESSING → CLOSED → FINALIZED)
- Audit timestamps

**Relationships**:
- **ForeignKey** → Company (FK: company_id)

### 💰 Salary Structure Models

#### `SalaryGrade` (PK: id)
**Purpose**: Salary bands/levels for organizational hierarchy
**Stores**: Grade names, salary ranges (min/max), descriptions
**Relationships**:
- **ForeignKey** → Company (FK: company_id)

#### `AllowanceType` (PK: id)
**Purpose**: Types of allowances (housing, transport, medical, etc.)
**Stores**: 
- Allowance names and codes
- Calculation methods (FIXED, PERCENTAGE, HOURLY, VARIABLE)
- Tax implications
- Default amounts

**Relationships**:
- **ForeignKey** → Company (FK: company_id)

#### `DeductionType` (PK: id)
**Purpose**: Types of deductions (tax, insurance, loans, etc.)
**Stores**:
- Deduction names and categories
- Calculation methods (FIXED, PERCENTAGE, PROGRESSIVE)
- Maximum deduction limits

**Relationships**:
- **ForeignKey** → Company (FK: company_id)

#### `SalaryStructure` (PK: id)
**Purpose**: Template salary structures for employee assignments
**Stores**: Structure names, base salaries, descriptions
**Relationships**:
- **ForeignKey** → Company (FK: company_id)
- **ForeignKey** → SalaryGrade (FK: salary_grade_id)
- **ManyToMany** → AllowanceType (through SalaryStructureAllowance)
- **ManyToMany** → DeductionType (through SalaryStructureDeduction)

#### `SalaryStructureAllowance` (PK: id)
**Purpose**: M2M through table linking salary structures to allowances
**Stores**: Allowance amounts, percentage flags
**Relationships**:
- **ForeignKey** → SalaryStructure (FK: salary_structure_id)
- **ForeignKey** → AllowanceType (FK: allowance_type_id)

#### `SalaryStructureDeduction` (PK: id)
**Purpose**: M2M through table linking salary structures to deductions
**Stores**: Deduction amounts, percentage flags
**Relationships**:
- **ForeignKey** → SalaryStructure (FK: salary_structure_id)
- **ForeignKey** → DeductionType (FK: deduction_type_id)

### 👥 Employee Assignment Models

#### `EmployeeSalaryStructure` (PK: id)
**Purpose**: Assigns salary structures to employees with effective dates
**Stores**: Effective dates, custom base salary overrides, remarks
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → SalaryStructure (FK: salary_structure_id)

#### `EmployeeAllowance` (PK: id)
**Purpose**: Individual allowances for specific employees
**Stores**: Allowance amounts, effective dates, active status
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → AllowanceType (FK: allowance_type_id)

#### `EmployeeDeduction` (PK: id)
**Purpose**: Individual deductions for specific employees
**Stores**: Deduction amounts, effective dates, active status
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → DeductionType (FK: deduction_type_id)

### 📈 Tax & Compliance Models

#### `TaxBracket` (PK: id)
**Purpose**: Progressive tax calculation brackets
**Stores**: Tax brackets (min/max amounts), tax rates, effective dates
**Relationships**:
- **ForeignKey** → Company (FK: company_id)

### ⏰ Overtime & Bonus Models

#### `OvertimeType` (PK: id)
**Purpose**: Types of overtime work
**Stores**: Overtime names, calculation methods, rate multipliers
**Relationships**:
- **ForeignKey** → Company (FK: company_id)

#### `OvertimeRecord` (PK: id)
**Purpose**: Individual overtime work records
**Stores**: Hours worked, rates, amounts, approval status
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → OvertimeType (FK: overtime_type_id)
- **ForeignKey** → PayPeriod (FK: pay_period_id)
- **ForeignKey** → EmployeeBasicInformation (FK: approved_by_id)

#### `BonusType` (PK: id)
**Purpose**: Types of bonuses
**Stores**: Bonus names, calculation methods, default amounts
**Relationships**:
- **ForeignKey** → Company (FK: company_id)

#### `BonusRecord` (PK: id)
**Purpose**: Individual bonus records
**Stores**: Bonus amounts, dates, approval status
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → BonusType (FK: bonus_type_id)
- **ForeignKey** → PayPeriod (FK: pay_period_id)
- **ForeignKey** → EmployeeBasicInformation (FK: approved_by_id)

### 💳 Loan & Advance Models

#### `LoanType` (PK: id)
**Purpose**: Types of employee loans
**Stores**: Loan names, max amounts, interest rates, repayment terms
**Relationships**:
- **ForeignKey** → Company (FK: company_id)

#### `EmployeeLoan` (PK: id)
**Purpose**: Individual employee loans
**Stores**: Loan amounts, terms, balances, repayment schedules
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → LoanType (FK: loan_type_id)
- **ForeignKey** → EmployeeBasicInformation (FK: approved_by_id)

#### `LoanRepayment` (PK: id)
**Purpose**: Loan repayment transaction records
**Stores**: Payment amounts, principal/interest breakdown
**Relationships**:
- **ForeignKey** → EmployeeLoan (FK: loan_id)
- **ForeignKey** → PayPeriod (FK: pay_period_id)

#### `SalaryAdvance` (PK: id)
**Purpose**: Salary advance records
**Stores**: Advance amounts, recovery schedules, balances
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)
- **ForeignKey** → PayPeriod (FK: recovery_start_period_id)
- **ForeignKey** → EmployeeBasicInformation (FK: approved_by_id)

### ⚙️ Payroll Processing Models

#### `PayrollRun` (PK: id)
**Purpose**: Main payroll processing batches
**Stores**: Run names, totals, status, processing timestamps
**Relationships**:
- **ForeignKey** → Company (FK: company_id)
- **ForeignKey** → PayPeriod (FK: pay_period_id)
- **ForeignKey** → EmployeeBasicInformation (FK: approved_by_id)

#### `PayrollRecord` (PK: id)
**Purpose**: Individual employee payroll calculations
**Stores**: Salary components, totals, working days, payment status
**Relationships**:
- **ForeignKey** → PayrollRun (FK: payroll_run_id)
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)

#### `PayrollLineItem` (PK: id)
**Purpose**: Detailed breakdown of payroll components
**Stores**: Line item types, descriptions, amounts
**Relationships**:
- **ForeignKey** → PayrollRecord (FK: payroll_record_id)
- **ForeignKey** → AllowanceType (FK: allowance_type_id) [nullable]
- **ForeignKey** → DeductionType (FK: deduction_type_id) [nullable]
- **ForeignKey** → OvertimeRecord (FK: overtime_record_id) [nullable]
- **ForeignKey** → BonusRecord (FK: bonus_record_id) [nullable]
- **ForeignKey** → EmployeeLoan (FK: loan_id) [nullable]
- **ForeignKey** → SalaryAdvance (FK: advance_id) [nullable]

### 💳 Payment Models

#### `PaymentMethod` (PK: id)
**Purpose**: Employee payment preferences and bank details
**Stores**: Payment method types, credentials (bank details, mobile money, etc.)
**Relationships**:
- **ForeignKey** → EmployeeBasicInformation (FK: employee_id)

---

## 🔄 Workflow & User Stories

### 🏢 **Company Setup Phase**

#### **User Story 1: System Administrator**
*"As a system administrator, I want to configure company payroll settings so that the system operates according to our business rules."*

**Workflow:**
1. Create `PayrollSettings` for company
2. Set currency, pay frequency, overtime rules
3. Configure tax calculation preferences
4. Set payment scheduling rules

**Models Used**: `PayrollSettings`

---

#### **User Story 2: HR Manager**
*"As an HR manager, I want to define salary grades and allowance types so that I can create consistent compensation structures."*

**Workflow:**
1. Create `SalaryGrade` records (Grade A, B, C, etc.)
2. Define `AllowanceType` records (Housing, Transport, Medical)
3. Define `DeductionType` records (Tax, Insurance, Provident Fund)
4. Set up `TaxBracket` for progressive taxation

**Models Used**: `SalaryGrade`, `AllowanceType`, `DeductionType`, `TaxBracket`

---

### 🏗️ **Structure Creation Phase**

#### **User Story 3: Compensation Manager**
*"As a compensation manager, I want to create salary structure templates so that I can quickly assign standardized packages to employees."*

**Workflow:**
1. Create `SalaryStructure` (e.g., "Junior Developer Package")
2. Link to appropriate `SalaryGrade`
3. Add allowances via `SalaryStructureAllowance`
4. Add deductions via `SalaryStructureDeduction`

**Models Used**: `SalaryStructure`, `SalaryStructureAllowance`, `SalaryStructureDeduction`

---

### 👥 **Employee Assignment Phase**

#### **User Story 4: HR Officer**
*"As an HR officer, I want to assign salary structures to employees so that their compensation is properly configured."*

**Workflow:**
1. Create `EmployeeSalaryStructure` linking employee to structure
2. Set effective dates
3. Override base salary if needed
4. Add individual `EmployeeAllowance` for special cases
5. Add individual `EmployeeDeduction` for specific needs

**Models Used**: `EmployeeSalaryStructure`, `EmployeeAllowance`, `EmployeeDeduction`

---

#### **User Story 5: Employee**
*"As an employee, I want to set up my payment method so that I receive my salary through my preferred channel."*

**Workflow:**
1. Create `PaymentMethod` record
2. Choose method type (Bank/Mobile Money/E-Wallet)
3. Provide required credentials
4. Set as primary payment method

**Models Used**: `PaymentMethod`

---

### ⏰ **Ongoing Operations Phase**

#### **User Story 6: Employee**
*"As an employee, I want to record my overtime work so that I get compensated for extra hours."*

**Workflow:**
1. Create `OvertimeRecord` for worked hours
2. Select `OvertimeType` (Regular/Holiday/Emergency)
3. System calculates amount based on rate multiplier
4. Submit for manager approval

**Models Used**: `OvertimeRecord`, `OvertimeType`

---

#### **User Story 7: Manager**
*"As a manager, I want to approve overtime and bonus requests so that my team gets proper compensation."*

**Workflow:**
1. Review pending `OvertimeRecord` entries
2. Approve/reject with comments
3. Create `BonusRecord` for performance rewards
4. Set bonus amounts and approval status

**Models Used**: `OvertimeRecord`, `BonusRecord`, `BonusType`

---

#### **User Story 8: Employee**
*"As an employee, I want to apply for a loan so that I can get financial assistance from the company."*

**Workflow:**
1. Check available `LoanType` options
2. Create `EmployeeLoan` application
3. Set loan amount, terms, and repayment schedule
4. Submit for approval

**Models Used**: `LoanType`, `EmployeeLoan`

---

#### **User Story 9: Employee**
*"As an employee, I want to request a salary advance so that I can handle emergency expenses."*

**Workflow:**
1. Create `SalaryAdvance` request
2. Set advance amount and recovery schedule
3. Link to future `PayPeriod` for recovery
4. Submit for approval

**Models Used**: `SalaryAdvance`, `PayPeriod`

---

### 💰 **Payroll Processing Phase**

#### **User Story 10: Payroll Officer**
*"As a payroll officer, I want to process monthly payroll so that all employees receive their correct compensation."*

**Workflow:**
1. Create `PayPeriod` for the month
2. Set period dates and payment date
3. Change status from OPEN → PROCESSING
4. Create `PayrollRun` for the period
5. Generate `PayrollRecord` for each employee
6. Calculate salary components automatically
7. Create detailed `PayrollLineItem` entries
8. Include approved overtime, bonuses, loan deductions
9. Calculate taxes using `TaxBracket`
10. Generate final payroll reports

**Models Used**: `PayPeriod`, `PayrollRun`, `PayrollRecord`, `PayrollLineItem`, `TaxBracket`

---

#### **User Story 11: Finance Manager**
*"As a finance manager, I want to review and approve payroll before payment so that all calculations are correct."*

**Workflow:**
1. Review `PayrollRun` calculations
2. Verify `PayrollRecord` totals
3. Check `PayrollLineItem` details
4. Approve payroll run
5. Change `PayPeriod` status to FINALIZED
6. Initiate payment processing

**Models Used**: `PayrollRun`, `PayrollRecord`, `PayrollLineItem`, `PayPeriod`

---

### 📊 **Reporting & Analytics Phase**

#### **User Story 12: HR Director**
*"As an HR director, I want comprehensive payroll reports so that I can analyze compensation trends and compliance."*

**Available Reports:**
- Employee compensation analysis
- Department-wise payroll costs
- Overtime and bonus trends
- Loan and advance tracking
- Tax liability reports
- Payment method distribution

**Models Used**: All models for comprehensive reporting

---

## 🗄️ Entity Relationship Diagram

```mermaid
erDiagram
    %% Core Company & Employee Models (External)
    Company {
        id PK
        name varchar
        short_name varchar
        email varchar
        status varchar
        created_at timestamp
        updated_at timestamp
    }
    
    EmployeeBasicInformation {
        employee_id PK
        employee_first_name varchar
        employee_company_id FK
        employee_status varchar
        employee_joining_date date
        created_at timestamp
        updated_at timestamp
    }

    %% Configuration Models
    PayrollSettings {
        id PK
        company_id FK "OneToOne"
        payroll_frequency varchar
        currency varchar
        pay_period_start_day int
        overtime_calculation_enabled boolean
        standard_working_hours_per_day decimal
        tax_calculation_enabled boolean
        created_at timestamp
        updated_at timestamp
    }

    PayPeriod {
        id PK
        company_id FK
        period_name varchar
        start_date date
        end_date date
        payment_date date
        status varchar
        payroll_processed_date timestamp
        payroll_finalized_date timestamp
        created_at timestamp
        updated_at timestamp
    }

    %% Salary Structure Models
    SalaryGrade {
        id PK
        company_id FK
        grade_name varchar
        grade_code varchar
        min_salary decimal
        max_salary decimal
        is_active boolean
        created_at timestamp
        updated_at timestamp
    }

    AllowanceType {
        id PK
        company_id FK
        allowance_name varchar
        allowance_code varchar
        calculation_type varchar
        default_amount decimal
        is_taxable boolean
        is_mandatory boolean
        is_active boolean
        created_at timestamp
        updated_at timestamp
    }

    DeductionType {
        id PK
        company_id FK
        deduction_name varchar
        deduction_code varchar
        category varchar
        calculation_type varchar
        default_amount decimal
        max_deduction_amount decimal
        is_mandatory boolean
        is_active boolean
        created_at timestamp
        updated_at timestamp
    }

    SalaryStructure {
        id PK
        company_id FK
        salary_grade_id FK
        structure_name varchar
        base_salary decimal
        is_active boolean
        description text
        created_at timestamp
        updated_at timestamp
    }

    SalaryStructureAllowance {
        id PK
        salary_structure_id FK
        allowance_type_id FK
        amount decimal
        is_percentage boolean
    }

    SalaryStructureDeduction {
        id PK
        salary_structure_id FK
        deduction_type_id FK
        amount decimal
        is_percentage boolean
    }

    %% Employee Assignment Models
    EmployeeSalaryStructure {
        id PK
        employee_id FK
        salary_structure_id FK
        effective_from date
        effective_to date
        custom_base_salary decimal
        is_active boolean
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    EmployeeAllowance {
        id PK
        employee_id FK
        allowance_type_id FK
        amount decimal
        effective_from date
        effective_to date
        is_active boolean
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    EmployeeDeduction {
        id PK
        employee_id FK
        deduction_type_id FK
        amount decimal
        effective_from date
        effective_to date
        is_active boolean
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    %% Tax Models
    TaxBracket {
        id PK
        company_id FK
        bracket_name varchar
        min_amount decimal
        max_amount decimal
        tax_rate decimal
        effective_from date
        effective_to date
        is_active boolean
        created_at timestamp
        updated_at timestamp
    }

    %% Overtime & Bonus Models
    OvertimeType {
        id PK
        company_id FK
        overtime_name varchar
        overtime_code varchar
        calculation_type varchar
        rate_multiplier decimal
        is_active boolean
        description text
        created_at timestamp
        updated_at timestamp
    }

    OvertimeRecord {
        id PK
        employee_id FK
        overtime_type_id FK
        pay_period_id FK
        approved_by_id FK
        overtime_date date
        hours_worked decimal
        hourly_rate decimal
        total_amount decimal
        status varchar
        approved_at timestamp
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    BonusType {
        id PK
        company_id FK
        bonus_name varchar
        bonus_code varchar
        calculation_type varchar
        default_amount decimal
        is_taxable boolean
        is_active boolean
        description text
        created_at timestamp
        updated_at timestamp
    }

    BonusRecord {
        id PK
        employee_id FK
        bonus_type_id FK
        pay_period_id FK
        approved_by_id FK
        bonus_amount decimal
        bonus_date date
        status varchar
        approved_at timestamp
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    %% Loan & Advance Models
    LoanType {
        id PK
        company_id FK
        loan_name varchar
        loan_code varchar
        max_loan_amount decimal
        interest_rate decimal
        max_repayment_period_months int
        repayment_type varchar
        is_active boolean
        description text
        created_at timestamp
        updated_at timestamp
    }

    EmployeeLoan {
        id PK
        employee_id FK
        loan_type_id FK
        approved_by_id FK
        loan_amount decimal
        interest_rate decimal
        loan_date date
        repayment_start_date date
        total_installments int
        installment_amount decimal
        total_paid decimal
        remaining_balance decimal
        status varchar
        approved_at timestamp
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    LoanRepayment {
        id PK
        loan_id FK
        pay_period_id FK
        repayment_date date
        amount_paid decimal
        principal_amount decimal
        interest_amount decimal
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    SalaryAdvance {
        id PK
        employee_id FK
        recovery_start_period_id FK
        approved_by_id FK
        advance_amount decimal
        advance_date date
        recovery_installments int
        installment_amount decimal
        total_recovered decimal
        remaining_balance decimal
        status varchar
        approved_at timestamp
        reason text
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    %% Payroll Processing Models
    PayrollRun {
        id PK
        company_id FK
        pay_period_id FK
        approved_by_id FK
        run_name varchar
        total_employees int
        total_gross_pay decimal
        total_deductions decimal
        total_net_pay decimal
        status varchar
        calculation_started_at timestamp
        calculation_completed_at timestamp
        approved_at timestamp
        finalized_at timestamp
        notes text
        created_at timestamp
        updated_at timestamp
    }

    PayrollRecord {
        id PK
        payroll_run_id FK
        employee_id FK
        base_salary decimal
        total_allowances decimal
        total_overtime decimal
        total_bonuses decimal
        gross_salary decimal
        total_deductions decimal
        tax_deductions decimal
        loan_deductions decimal
        advance_deductions decimal
        net_salary decimal
        total_working_days int
        days_worked int
        days_absent int
        days_on_leave int
        overtime_hours decimal
        is_paid boolean
        payment_date date
        remarks text
        created_at timestamp
        updated_at timestamp
    }

    PayrollLineItem {
        id PK
        payroll_record_id FK
        allowance_type_id FK
        deduction_type_id FK
        overtime_record_id FK
        bonus_record_id FK
        loan_id FK
        advance_id FK
        line_item_type varchar
        description varchar
        amount decimal
        created_at timestamp
        updated_at timestamp
    }

    %% Payment Models
    PaymentMethod {
        id PK
        employee_id FK
        method_type varchar
        credentials json
        is_primary boolean
        is_active boolean
        created_at timestamp
        updated_at timestamp
    }

    %% Relationships
    Company ||--|| PayrollSettings : "has"
    Company ||--o{ PayPeriod : "has"
    Company ||--o{ SalaryGrade : "has"
    Company ||--o{ AllowanceType : "has"
    Company ||--o{ DeductionType : "has"
    Company ||--o{ SalaryStructure : "has"
    Company ||--o{ TaxBracket : "has"
    Company ||--o{ OvertimeType : "has"
    Company ||--o{ BonusType : "has"
    Company ||--o{ LoanType : "has"
    Company ||--o{ PayrollRun : "has"

    SalaryGrade ||--o{ SalaryStructure : "categorizes"
    
    SalaryStructure ||--o{ SalaryStructureAllowance : "includes"
    AllowanceType ||--o{ SalaryStructureAllowance : "used_in"
    
    SalaryStructure ||--o{ SalaryStructureDeduction : "includes"
    DeductionType ||--o{ SalaryStructureDeduction : "used_in"
    
    EmployeeBasicInformation ||--o{ EmployeeSalaryStructure : "assigned"
    SalaryStructure ||--o{ EmployeeSalaryStructure : "assigned_to"
    
    EmployeeBasicInformation ||--o{ EmployeeAllowance : "receives"
    AllowanceType ||--o{ EmployeeAllowance : "type_of"
    
    EmployeeBasicInformation ||--o{ EmployeeDeduction : "has"
    DeductionType ||--o{ EmployeeDeduction : "type_of"
    
    EmployeeBasicInformation ||--o{ OvertimeRecord : "works"
    OvertimeType ||--o{ OvertimeRecord : "type_of"
    PayPeriod ||--o{ OvertimeRecord : "belongs_to"
    EmployeeBasicInformation ||--o{ OvertimeRecord : "approved_by"
    
    EmployeeBasicInformation ||--o{ BonusRecord : "receives"
    BonusType ||--o{ BonusRecord : "type_of"
    PayPeriod ||--o{ BonusRecord : "belongs_to"
    EmployeeBasicInformation ||--o{ BonusRecord : "approved_by"
    
    EmployeeBasicInformation ||--o{ EmployeeLoan : "borrows"
    LoanType ||--o{ EmployeeLoan : "type_of"
    EmployeeBasicInformation ||--o{ EmployeeLoan : "approved_by"
    
    EmployeeLoan ||--o{ LoanRepayment : "repaid_via"
    PayPeriod ||--o{ LoanRepayment : "period_of"
    
    EmployeeBasicInformation ||--o{ SalaryAdvance : "receives"
    PayPeriod ||--o{ SalaryAdvance : "recovery_period"
    EmployeeBasicInformation ||--o{ SalaryAdvance : "approved_by"
    
    PayPeriod ||--o{ PayrollRun : "processed_in"
    EmployeeBasicInformation ||--o{ PayrollRun : "approved_by"
    
    PayrollRun ||--o{ PayrollRecord : "contains"
    EmployeeBasicInformation ||--o{ PayrollRecord : "belongs_to"
    
    PayrollRecord ||--o{ PayrollLineItem : "detailed_in"
    AllowanceType ||--o{ PayrollLineItem : "referenced_by"
    DeductionType ||--o{ PayrollLineItem : "referenced_by"
    OvertimeRecord ||--o{ PayrollLineItem : "referenced_by"
    BonusRecord ||--o{ PayrollLineItem : "referenced_by"
    EmployeeLoan ||--o{ PayrollLineItem : "referenced_by"
    SalaryAdvance ||--o{ PayrollLineItem : "referenced_by"
    
    EmployeeBasicInformation ||--o{ PaymentMethod : "uses"
```

## 🔐 API Access Patterns

### **Super Admin** 🔴
- Full access to all models
- Can configure company-wide settings
- Can override any restrictions

### **Finance Manager** 🟠  
- Read/Write: PayrollRun, PayrollRecord, PayrollLineItem
- Read/Write: TaxBracket, PayPeriod
- Approve: Loans, Advances, Overtime, Bonuses
- Read: All employee financial data

### **HR Manager** 🟡
- Read/Write: SalaryStructure, AllowanceType, DeductionType
- Read/Write: EmployeeSalaryStructure, EmployeeAllowance, EmployeeDeduction
- Read: PayrollRecord, PayrollLineItem
- Limited: Cannot approve financial transactions

### **Payroll Officer** 🟢
- Read/Write: PayrollRun, PayrollRecord, PayrollLineItem  
- Read: All salary and deduction data
- Process: Monthly payroll calculations
- Limited: Cannot approve final payrolls

### **Department Manager** 🔵
- Read: Team member salary structures
- Approve: Team overtime and bonus requests
- Limited: Cannot access other departments' data

### **Employee** 🟣
- Read: Own PayrollRecord, PayrollLineItem
- Create: OvertimeRecord, loan applications
- Update: Own PaymentMethod
- Limited: Cannot access other employees' data

---

## 📋 Compliance & Audit

### Audit Trail Requirements
Every financial transaction must be logged with:
- User who performed the action
- Timestamp of the action  
- Before and after values
- IP address and user agent
- Approval chain (who approved what)

### Data Retention
- Maintain 7 years of payroll history
- Archive old data while keeping accessibility
- Backup financial data with encryption
- Implement data purging policies

### Regulatory Compliance
- Support for tax reporting requirements
- Generate compliance reports
- Maintain statutory deduction records
- Support for multi-country tax regulations

---