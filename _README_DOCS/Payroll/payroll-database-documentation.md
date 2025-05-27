# Payroll Management System

## Overview

This comprehensive Payroll Management System is designed for enterprise-level Human Resource Management (HRM) applications. It provides a complete solution for managing employee compensation, benefits, deductions, and payroll processing across multiple companies and organizational structures.

## Key Features

- 🏢 **Multi-company Support**: Manage payroll for multiple companies and organizational hierarchies
- 💰 **Flexible Compensation**: Support for various salary structures, allowances, and deductions
- ⏰ **Overtime Management**: Track and calculate overtime payments with customizable rates
- 🎁 **Bonus Systems**: Manage performance-based and fixed bonuses
- 🏦 **Loan Management**: Handle employee loans and salary advances with automated repayment
- 📊 **Tax Calculations**: Progressive tax brackets and statutory deductions
- 🔄 **Automated Payroll**: Streamlined payroll processing with approval workflows
- 💳 **Multiple Payment Methods**: Support for bank transfers, mobile money, and other payment options
- 📈 **Audit Trail**: Complete CRUD operation logging for compliance and tracking

## System Architecture

### Core Model Categories

#### 1. Configuration Models
- **PayrollSettings**: Company-specific payroll configurations
- **PayPeriod**: Defines payroll processing periods
- **SalaryGrade**: Salary bands for compensation levels
- **TaxBracket**: Progressive tax calculation structures

#### 2. Compensation Structure Models
- **AllowanceType**: Defines types of allowances (housing, transport, etc.)
- **DeductionType**: Defines types of deductions (tax, insurance, etc.)
- **SalaryStructure**: Template-based salary structures
- **SalaryStructureAllowance/Deduction**: Links allowances/deductions to structures

#### 3. Employee Assignment Models
- **EmployeeSalaryStructure**: Assigns salary structures to employees
- **EmployeeAllowance**: Individual employee allowances
- **EmployeeDeduction**: Individual employee deductions

#### 4. Variable Compensation Models
- **OvertimeType/OvertimeRecord**: Overtime work tracking and calculation
- **BonusType/BonusRecord**: Bonus management and distribution
- **LoanType/EmployeeLoan/LoanRepayment**: Employee loan management
- **SalaryAdvance**: Salary advance tracking and recovery

#### 5. Payroll Processing Models
- **PayrollRun**: Batch payroll processing for pay periods
- **PayrollRecord**: Individual employee payroll calculations
- **PayrollLineItem**: Detailed breakdown of payroll components
- **PaymentMethod**: Employee payment preferences and bank details

## Detailed Model Explanations

### PayrollSettings
**Purpose**: Stores company-specific payroll configurations and processing rules.

**Key Attributes**:
- `payroll_frequency`: How often payroll is processed (weekly, monthly, etc.)
- `currency`: Base currency for payroll calculations
- `overtime_calculation_enabled`: Whether to calculate overtime automatically
- `standard_working_hours_per_day`: Default working hours for overtime calculations
- `overtime_multiplier`: Rate multiplier for overtime pay (e.g., 1.5x)

### PayPeriod
**Purpose**: Defines specific payroll periods with start/end dates and payment schedules.

**Key Attributes**:
- `start_date/end_date`: Pay period boundaries
- `payment_date`: When salaries will be paid
- `status`: Current processing status (OPEN, PROCESSING, CLOSED, FINALIZED)

### SalaryGrade
**Purpose**: Creates salary bands/grades for organizing compensation levels across the organization.

**Key Attributes**:
- `grade_name`: Human-readable grade name
- `min_salary/max_salary`: Salary range boundaries
- `grade_code`: Short identifier for the grade

### AllowanceType & DeductionType
**Purpose**: Define types of additional compensation and deductions that can be applied.

**Calculation Types**:
- `FIXED`: Fixed amount
- `PERCENTAGE`: Percentage of base/gross salary
- `HOURLY`: Hourly rate-based
- `VARIABLE`: Manually set amounts

### SalaryStructure
**Purpose**: Template-based approach to defining standard compensation packages.

**Benefits**:
- Consistency across similar roles
- Easy bulk updates to compensation
- Simplified onboarding for new employees

### EmployeeSalaryStructure
**Purpose**: Links employees to their assigned salary structures with effective dates.

**Key Features**:
- `effective_from/effective_to`: Date-based salary changes
- `custom_base_salary`: Override structure's base salary if needed
- Supports salary history tracking

### OvertimeType & OvertimeRecord
**Purpose**: Comprehensive overtime management with approval workflows.

**Features**:
- Multiple overtime types (regular, holiday, emergency)
- Configurable rate multipliers
- Approval workflow integration
- Automatic calculation based on hours and rates

### BonusType & BonusRecord
**Purpose**: Flexible bonus management system supporting various bonus types.

**Calculation Methods**:
- Fixed amounts
- Percentage of salary
- Performance-based calculations
- Variable amounts with manual approval

### LoanType, EmployeeLoan & LoanRepayment
**Purpose**: Complete employee loan management with automated repayment tracking.

**Features**:
- Multiple loan types with different terms
- Interest rate calculations
- Flexible repayment schedules
- Integration with payroll deductions
- Automatic balance tracking

### SalaryAdvance
**Purpose**: Manages salary advances with automated recovery through payroll deductions.

**Key Features**:
- Configurable recovery installments
- Automatic balance calculations
- Integration with payroll processing
- Approval workflow support

### PayrollRun & PayrollRecord
**Purpose**: Core payroll processing engine that calculates and records all compensation.

**Processing Flow**:
1. Create PayrollRun for a specific pay period
2. Generate PayrollRecord for each employee
3. Calculate all components (base, allowances, deductions, overtime, bonuses)
4. Apply loan/advance deductions
5. Calculate taxes and net pay
6. Generate detailed line items

### PayrollLineItem
**Purpose**: Provides detailed breakdown of every component in an employee's payroll.

**Benefits**:
- Complete transparency in payroll calculations
- Audit trail for each pay component
- Easy troubleshooting and verification
- Compliance reporting support

### PaymentMethod
**Purpose**: Manages how employees receive their compensation.

**Supported Methods**:
- Bank transfers (with routing details)
- Mobile money
- Digital wallets
- Cheque payments
- Cash payments

## User Stories and Access Patterns

### HR Administrator Stories

**Story 1: Setup Company Payroll**
```
As an HR Administrator,
I want to configure payroll settings for my company,
So that payroll processing follows company policies and local regulations.
```

**Access Pattern**: 
- Create/Update PayrollSettings
- Define PayPeriods for the year
- Setup SalaryGrades based on company structure
- Configure AllowanceTypes and DeductionTypes

**Story 2: Create Salary Structures**
```
As an HR Administrator,
I want to create standardized salary structures,
So that I can easily assign consistent compensation packages to employees.
```

**Access Pattern**:
- Create SalaryStructure templates
- Link appropriate AllowanceTypes and DeductionTypes
- Define default amounts and percentages

### HR Manager Stories

**Story 3: Assign Employee Compensation**
```
As an HR Manager,
I want to assign salary structures to employees,
So that their compensation is properly configured.
```

**Access Pattern**:
- Create EmployeeSalaryStructure assignments
- Add custom EmployeeAllowance records if needed
- Configure individual EmployeeDeduction records
- Setup PaymentMethod preferences

**Story 4: Process Payroll**
```
As an HR Manager,
I want to process monthly payroll,
So that all employees are paid accurately and on time.
```

**Access Pattern**:
- Create PayrollRun for the pay period
- System generates PayrollRecord for each employee
- Review and approve overtime, bonuses, and advances
- Finalize payroll and generate payment files

### Employee Stories

**Story 5: Request Overtime Approval**
```
As an Employee,
I want to submit overtime hours for approval,
So that I can be compensated for additional work.
```

**Access Pattern**:
- Create OvertimeRecord with pending status
- Manager reviews and approves/rejects
- Approved overtime flows into next payroll calculation

**Story 6: Apply for Salary Advance**
```
As an Employee,
I want to request a salary advance,
So that I can handle financial emergencies.
```

**Access Pattern**:
- Create SalaryAdvance request
- Manager approves/rejects request
- Approved advances create automatic deduction schedule
- Recovery happens through subsequent payroll runs

### Payroll Officer Stories

**Story 7: Calculate Tax Deductions**
```
As a Payroll Officer,
I want to calculate tax deductions based on progressive brackets,
So that employees pay the correct amount of tax.
```

**Access Pattern**:
- Configure TaxBracket structures
- System automatically calculates tax during payroll processing
- Tax amounts recorded in PayrollLineItem records

**Story 8: Manage Employee Loans**
```
As a Payroll Officer,
I want to track employee loan repayments,
So that loan balances are accurately maintained.
```

**Access Pattern**:
- Setup LoanType configurations
- Create EmployeeLoan records when approved
- System generates LoanRepayment records during payroll
- Automatic integration with PayrollRecord deductions

## Entity Relationship Diagram

```mermaid
erDiagram
    Company ||--|| PayrollSettings : has
    Company ||--o{ PayPeriod : contains
    Company ||--o{ SalaryGrade : defines
    Company ||--o{ AllowanceType : defines
    Company ||--o{ DeductionType : defines
    Company ||--o{ SalaryStructure : contains
    Company ||--o{ TaxBracket : defines
    Company ||--o{ OvertimeType : defines
    Company ||--o{ BonusType : defines
    Company ||--o{ LoanType : defines
    Company ||--o{ PayrollRun : processes

    SalaryStructure ||--o{ SalaryStructureAllowance : includes
    SalaryStructure ||--o{ SalaryStructureDeduction : includes
    SalaryStructure ||--o{ EmployeeSalaryStructure : assigned_to
    
    AllowanceType ||--o{ SalaryStructureAllowance : used_in
    AllowanceType ||--o{ EmployeeAllowance : applied_to
    
    DeductionType ||--o{ SalaryStructureDeduction : used_in
    DeductionType ||--o{ EmployeeDeduction : applied_to
    
    EmployeeBasicInformation ||--o{ EmployeeSalaryStructure : receives
    EmployeeBasicInformation ||--o{ EmployeeAllowance : receives
    EmployeeBasicInformation ||--o{ EmployeeDeduction : subject_to
    EmployeeBasicInformation ||--o{ OvertimeRecord : works
    EmployeeBasicInformation ||--o{ BonusRecord : receives
    EmployeeBasicInformation ||--o{ EmployeeLoan : takes
    EmployeeBasicInformation ||--o{ SalaryAdvance : requests
    EmployeeBasicInformation ||--o{ PayrollRecord : has
    EmployeeBasicInformation ||--o{ PaymentMethod : uses
    
    OvertimeType ||--o{ OvertimeRecord : categorizes
    BonusType ||--o{ BonusRecord : categorizes
    LoanType ||--o{ EmployeeLoan : categorizes
    
    EmployeeLoan ||--o{ LoanRepayment : generates
    
    PayPeriod ||--o{ OvertimeRecord : contains
    PayPeriod ||--o{ BonusRecord : contains
    PayPeriod ||--o{ PayrollRun : processes
    
    PayrollRun ||--o{ PayrollRecord : generates
    PayrollRecord ||--o{ PayrollLineItem : breaks_down
    
    PayrollSettings {
        int id PK
        int company_id FK
        string payroll_frequency
        string currency
        int pay_period_start_day
        int pay_period_end_day
        int default_payment_date
        boolean overtime_calculation_enabled
        decimal standard_working_hours_per_day
        decimal overtime_multiplier
        boolean tax_calculation_enabled
        boolean auto_calculate_statutory_deductions
        boolean allow_negative_pay
        boolean round_to_nearest_cent
        datetime created_at
        datetime updated_at
    }
    
    PayPeriod {
        int id PK
        int company_id FK
        string period_name
        date start_date
        date end_date
        date payment_date
        string status
        datetime payroll_processed_date
        datetime payroll_finalized_date
        datetime created_at
        datetime updated_at
    }
    
    SalaryGrade {
        int id PK
        int company_id FK
        string grade_name
        string grade_code
        decimal min_salary
        decimal max_salary
        text description
        boolean is_active
        datetime created_at
        datetime updated_at
    }
    
    AllowanceType {
        int id PK
        int company_id FK
        string allowance_name
        string allowance_code
        string calculation_type
        decimal default_amount
        boolean is_taxable
        boolean is_mandatory
        boolean is_active
        text description
        datetime created_at
        datetime updated_at
    }
    
    DeductionType {
        int id PK
        int company_id FK
        string deduction_name
        string deduction_code
        string category
        string calculation_type
        decimal default_amount
        decimal max_deduction_amount
        boolean is_mandatory
        boolean is_active
        text description
        datetime created_at
        datetime updated_at
    }
    
    SalaryStructure {
        int id PK
        int company_id FK
        string structure_name
        int salary_grade_id FK
        decimal base_salary
        boolean is_active
        text description
        datetime created_at
        datetime updated_at
    }
    
    SalaryStructureAllowance {
        int id PK
        int salary_structure_id FK
        int allowance_type_id FK
        decimal amount
        boolean is_percentage
    }
    
    SalaryStructureDeduction {
        int id PK
        int salary_structure_id FK
        int deduction_type_id FK
        decimal amount
        boolean is_percentage
    }
    
    EmployeeSalaryStructure {
        int id PK
        string employee_id FK
        int salary_structure_id FK
        date effective_from
        date effective_to
        decimal custom_base_salary
        boolean is_active
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    EmployeeAllowance {
        int id PK
        string employee_id FK
        int allowance_type_id FK
        decimal amount
        date effective_from
        date effective_to
        boolean is_active
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    EmployeeDeduction {
        int id PK
        string employee_id FK
        int deduction_type_id FK
        decimal amount
        date effective_from
        date effective_to
        boolean is_active
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    TaxBracket {
        int id PK
        int company_id FK
        string bracket_name
        decimal min_amount
        decimal max_amount
        decimal tax_rate
        date effective_from
        date effective_to
        boolean is_active
        datetime created_at
        datetime updated_at
    }
    
    OvertimeType {
        int id PK
        int company_id FK
        string overtime_name
        string overtime_code
        string calculation_type
        decimal rate_multiplier
        boolean is_active
        text description
        datetime created_at
        datetime updated_at
    }
    
    OvertimeRecord {
        int id PK
        string employee_id FK
        int overtime_type_id FK
        int pay_period_id FK
        date overtime_date
        decimal hours_worked
        decimal hourly_rate
        decimal total_amount
        string status
        string approved_by_id FK
        datetime approved_at
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    BonusType {
        int id PK
        int company_id FK
        string bonus_name
        string bonus_code
        string calculation_type
        decimal default_amount
        boolean is_taxable
        boolean is_active
        text description
        datetime created_at
        datetime updated_at
    }
    
    BonusRecord {
        int id PK
        string employee_id FK
        int bonus_type_id FK
        int pay_period_id FK
        decimal bonus_amount
        date bonus_date
        string status
        string approved_by_id FK
        datetime approved_at
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    LoanType {
        int id PK
        int company_id FK
        string loan_name
        string loan_code
        decimal max_loan_amount
        decimal interest_rate
        int max_repayment_period_months
        string repayment_type
        boolean is_active
        text description
        datetime created_at
        datetime updated_at
    }
    
    EmployeeLoan {
        int id PK
        string employee_id FK
        int loan_type_id FK
        decimal loan_amount
        decimal interest_rate
        date loan_date
        date repayment_start_date
        int total_installments
        decimal installment_amount
        decimal total_paid
        decimal remaining_balance
        string status
        string approved_by_id FK
        datetime approved_at
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    LoanRepayment {
        int id PK
        int loan_id FK
        int pay_period_id FK
        date repayment_date
        decimal amount_paid
        decimal principal_amount
        decimal interest_amount
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    SalaryAdvance {
        int id PK
        string employee_id FK
        decimal advance_amount
        date advance_date
        int recovery_start_period_id FK
        int recovery_installments
        decimal installment_amount
        decimal total_recovered
        decimal remaining_balance
        string status
        string approved_by_id FK
        datetime approved_at
        text reason
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    PayrollRun {
        int id PK
        int company_id FK
        int pay_period_id FK
        string run_name
        int total_employees
        decimal total_gross_pay
        decimal total_deductions
        decimal total_net_pay
        string status
        datetime calculation_started_at
        datetime calculation_completed_at
        datetime approved_at
        datetime finalized_at
        string approved_by_id FK
        text notes
        datetime created_at
        datetime updated_at
    }
    
    PayrollRecord {
        int id PK
        int payroll_run_id FK
        string employee_id FK
        decimal base_salary
        decimal total_allowances
        decimal total_overtime
        decimal total_bonuses
        decimal gross_salary
        decimal total_deductions
        decimal tax_deductions
        decimal loan_deductions
        decimal advance_deductions
        decimal net_salary
        int total_working_days
        int days_worked
        int days_absent
        int days_on_leave
        decimal overtime_hours
        boolean is_paid
        date payment_date
        text remarks
        datetime created_at
        datetime updated_at
    }
    
    PayrollLineItem {
        int id PK
        int payroll_record_id FK
        string line_item_type
        string description
        decimal amount
        int allowance_type_id FK
        int deduction_type_id FK
        int overtime_record_id FK
        int bonus_record_id FK
        int loan_id FK
        int advance_id FK
        datetime created_at
        datetime updated_at
    }
    
    PaymentMethod {
        int id PK
        string employee_id FK
        string method_type
        json credentials
        boolean is_primary
        boolean is_active
        datetime created_at
        datetime updated_at
    }
```

## Workflow Diagrams

### Payroll Processing Workflow

```mermaid
flowchart TD
    A[Create Pay Period] --> B[Setup Employee Compensation]
    B --> C[Record Variable Pay]
    C --> D[Process Overtime]
    C --> E[Process Bonuses]
    C --> F[Process Loan Repayments]
    C --> G[Process Advance Recovery]
    D --> H[Create Payroll Run]
    E --> H
    F --> H
    G --> H
    H --> I[Calculate Gross Pay]
    I --> J[Calculate Deductions]
    J --> K[Calculate Net Pay]
    K --> L[Generate Payroll Records]
    L --> M[Review & Approve]
    M --> N[Finalize Payroll]
    N --> O[Generate Payment Files]
    O --> P[Process Payments]
    P --> Q[Update Payment Status]
```

### Employee Onboarding Compensation Setup

```mermaid
flowchart TD
    A[New Employee] --> B[Assign Salary Structure]
    B --> C[Set Effective Date]
    C --> D[Add Custom Allowances?]
    D -->|Yes| E[Create Employee Allowances]
    D -->|No| F[Add Custom Deductions?]
    E --> F
    F -->|Yes| G[Create Employee Deductions]
    F -->|No| H[Setup Payment Method]
    G --> H
    H --> I[Employee Ready for Payroll]
```

## Technical Implementation Notes

### Database Considerations

1. **Indexing Strategy**:
   - Index on employee_id for all employee-related tables
   - Index on company_id for multi-company queries
   - Index on effective dates for temporal queries
   - Index on pay_period_id for payroll processing

2. **Data Integrity**:
   - Foreign key constraints ensure referential integrity
   - Check constraints on amount fields (positive values)
   - Unique constraints on company+code combinations
   - Date validation in model clean() methods

3. **Performance Optimization**:
   - Use select_related() for foreign key relationships
   - Use prefetch_related() for reverse foreign keys
   - Consider database partitioning for large payroll_record tables
   - Implement caching for frequently accessed configuration data

### Security Considerations

1. **Sensitive Data Protection**:
   - Encrypt payment method credentials
   - Implement field-level permissions for salary data
   - Audit all access to financial information
   - Use secure connections for all payroll-related operations

2. **Access Control**:
   - Role-based permissions for different user types
   - Department-based data access restrictions
   - Approval workflows for sensitive operations
   - Multi-factor authentication for payroll processing

### Integration Points

1. **Attendance System**:
   - Import working days/hours for payroll calculation
   - Integrate overtime hours from time tracking
   - Factor in leave days for salary calculations

2. **HR Management**:
   - Sync employee basic information
   - Integrate with performance management for bonuses
   - Connect with organizational structure for approvals

3. **Accounting System**:
   - Export payroll journals for accounting
   - Track tax liabilities and payments
   - Generate cost center reports

4. **Banking Integration**:
   - Generate payment files in bank-specific formats
   - Track payment confirmations
   - Handle payment failures and retries

## API Design Considerations

### RESTful Endpoints Structure

```
/api/payroll/
├── settings/                 # PayrollSettings CRUD
├── pay-periods/             # PayPeriod management
├── salary-grades/           # SalaryGrade management
├── allowance-types/         # AllowanceType configuration
├── deduction-types/         # DeductionType configuration
├── salary-structures/       # SalaryStructure templates
├── employee-assignments/    # EmployeeSalaryStructure
├── employee-allowances/     # EmployeeAllowance management
├── employee-deductions/     # EmployeeDeduction management
├── overtime/               # Overtime management
├── bonuses/                # Bonus management
├── loans/                  # Loan management
├── advances/               # Salary advance management
├── payroll-runs/           # Payroll processing
├── payroll-records/        # Individual payroll records
└── payment-methods/        # Payment method management
```

### Batch Operations

- Bulk employee assignment to salary structures
- Batch payroll processing for multiple employees
- Bulk approval/rejection of overtime/bonuses
- Mass updates to compensation structures

## Compliance and Reporting

### Audit Requirements

The system maintains complete audit trails through the integrated CRUD logging system, tracking:
- All salary structure changes
- Payroll calculations and modifications
- Approval workflows and decisions
- Payment processing and confirmations

### Regulatory Compliance

- **Tax Reporting**: Generate tax reports for various jurisdictions
- **Statutory Deductions**: Handle country-specific statutory requirements
- **Labor Law Compliance**: Support for minimum wage, overtime regulations
- **Data Privacy**: GDPR/local privacy law compliance for employee data

### Standard Reports

1. **Payroll Summary Reports**: Company-wide payroll summaries by period
2. **Employee Pay Statements**: Detailed individual pay breakdowns
3. **Tax Reports**: Tax liability and payment reports
4. **Audit Reports**: Complete change history and approval trails
5. **Cost Analysis**: Department/project-wise payroll costs
6. **Compliance Reports**: Regulatory compliance verification

## Deployment and Scaling

### Multi-tenancy Support

The system supports multiple companies through:
- Company-based data segregation
- Shared configuration templates
- Centralized user management with company-specific permissions
- Isolated payroll processing per company

### Scalability Considerations

- **Horizontal Scaling**: Database sharding by company or date ranges
- **Caching Strategy**: Redis caching for frequently accessed configuration
- **Background Processing**: Celery tasks for heavy payroll calculations
- **Database Optimization**: Regular maintenance and optimization procedures

### Backup and Recovery

- **Regular Backups**: Automated daily backups of all payroll data
- **Point-in-time Recovery**: Ability to restore to specific payroll run states
- **Data Archival**: Long-term storage of historical payroll records
- **Disaster Recovery**: Multi-region backup strategies for business continuity

## Getting Started

### Prerequisites

- Python 3.8+
- Django 4.2+
- PostgreSQL 12+ (recommended for production)
- Redis (for caching and background tasks)
- Celery (for background processing)

### Installation

1. Clone the repository
2. Install dependencies: `pip install -r requirements.txt`
3. Run migrations: `python manage.py migrate`
4. Create initial data: `python manage.py loaddata initial_payroll_data`
5. Start the development server: `python manage.py runserver`

### Initial Setup

1. Create PayrollSettings for your company
2. Define SalaryGrades based on your organizational structure
3. Setup AllowanceTypes and DeductionTypes
4. Create SalaryStructure templates
5. Configure TaxBrackets for your jurisdiction
6. Define PayPeriods for the year

## Contributing

Please follow the established patterns for:
- Model design with proper relationships
- Comprehensive validation in clean() methods
- Integration with the audit logging system
- Proper error handling and user feedback
- Complete test coverage for all functionality

## License

This payroll management system is part of the comprehensive HRM solution and follows the same licensing terms as the parent project.
