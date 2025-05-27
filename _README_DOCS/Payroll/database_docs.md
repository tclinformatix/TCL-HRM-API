## HRM Payroll System

This document describes the database models, workflows, and user stories for the HRM Payroll module built with Django.

---

## Table of Contents

* [Overview](#overview)
* [Models & Workflow](#models--workflow)

  * [1. PayrollSettings](#1-payrollsettings)
  * [2. PayPeriod](#2-payperiod)
  * [3. SalaryGrade & SalaryStructure](#3-salarygrade--salarystructure)
  * [4. Employee Assignment](#4-employee-assignment)
  * [5. Allowances & Deductions](#5-allowances--deductions)
  * [6. Tax, Overtime, Bonus, Loan & Advances](#6-tax-overtime-bonus-loan--advances)
  * [7. PayrollRun & PayrollRecord](#7-payrollrun--payrollrecord)
  * [8. PaymentMethod](#8-paymentmethod)
* [ER Diagram](#er-diagram)
* [User Stories](#user-stories)

---

## Overview

The HRM Payroll System provides comprehensive payroll processing capabilities:

1. Configure company-level **Payroll Settings** (frequency, currency, statutory rules).
2. Define **Pay Periods** and mark their status through processing to finalization.
3. Organize compensation via **Salary Grades** and **Salary Structures** (base salary + default allowances/deductions).
4. Assign structures and individual **Allowances/Deductions** to employees with effective dates.
5. Set up **Tax Brackets**, **Overtime Types**, **Bonus Types**, **Loan Types**, and **Salary Advances**.
6. Run payroll for a pay period (**PayrollRun**), generating **PayrollRecords** and detailed **PayrollLineItems**.
7. Manage employee **Payment Methods** for disbursement (bank, mobile, digital wallets).

---

## Models & Workflow

### 1. PayrollSettings

* **One-to-One** with `Company`.
* Stores global rules: pay frequency, currency, overtime multiplier, tax settings.
* Used during payroll calculation to determine pay period ranges and statutory deductions.

### 2. PayPeriod

* Linked to `Company`, named (e.g., “January 2025”).
* Holds `start_date`, `end_date`, `payment_date`, and status (`OPEN`, `PROCESSING`, `CLOSED`, `FINALIZED`).
* Validates date logic in `clean()`.

### 3. SalaryGrade & SalaryStructure

* **SalaryGrade**: bands with `min_salary` and `max_salary`.
* **SalaryStructure**: ties a grade to a `base_salary` plus default `allowances` & `deductions` (through through-models).

### 4. Employee Assignment

* **EmployeeSalaryStructure**: assigns a `SalaryStructure` to an employee with effective dates.
* Optionally override base salary (`custom_base_salary`).

### 5. Allowances & Deductions

* **AllowanceType** & **DeductionType**: define categories, calculation methods, default amounts.
* **SalaryStructureAllowance** and **SalaryStructureDeduction**: link defaults to a `SalaryStructure`.
* **EmployeeAllowance** and **EmployeeDeduction**: grant one-off or recurring items to employees, with effective date ranges.

### 6. Tax, Overtime, Bonus, Loan & Advances

* **TaxBracket**: progressive tax bands for auto tax calculations.
* **OvertimeType** & **OvertimeRecord**: define overtime rates; record hours per pay period.
* **BonusType** & **BonusRecord**: set up bonus schemes; record granted bonuses.
* **LoanType**, **EmployeeLoan**, **LoanRepayment**: configure loan terms; track repayments per period.
* **SalaryAdvance**: give advances, calculate installment and track recovery.

### 7. PayrollRun & PayrollRecord

* **PayrollRun**: a processing batch for one `PayPeriod`.

  * Tracks total employees, gross, deductions, net pay, status (`DRAFT` → `PAID`).
  * Records timestamps for calculation, approval, finalization.
* **PayrollRecord**: one line per employee in a run.

  * Auto-calculates `gross_salary` and `net_salary` in `save()`.
* **PayrollLineItem**: detailed breakdown of each component (allowance, deduction, overtime, loan, tax, etc.).

### 8. PaymentMethod

* **One-to-Many** from `EmployeeBasicInformation`.
* Stores `method_type` (enum) and a JSON `credentials` blob.
* Validates required keys per type in `clean()`.
* Ensures exactly one `is_primary` per employee via `save()` hook.

---

## ER Diagram

```mermaid
erDiagram
    Company ||--|| PayrollSettings : has
    Company ||--o{ PayPeriod : defines
    Company ||--o{ SalaryGrade : uses
    Company ||--o{ AllowanceType : defines
    Company ||--o{ DeductionType : defines
    Company ||--o{ SalaryStructure : templates
    Company ||--o{ TaxBracket : sets
    Company ||--o{ OvertimeType : defines
    Company ||--o{ BonusType : defines
    Company ||--o{ LoanType : defines
    Company ||--o{ PayrollRun : executes

    EmployeeBasicInformation ||--o{ EmployeeSalaryStructure : assigned
    SalaryStructure ||--o{ EmployeeSalaryStructure : used_by

    EmployeeBasicInformation ||--o{ EmployeeAllowance : has
    AllowanceType ||--o{ EmployeeAllowance : type_of

    EmployeeBasicInformation ||--o{ EmployeeDeduction : has
    DeductionType ||--o{ EmployeeDeduction : type_of

    PayPeriod ||--o{ OvertimeRecord : includes
    EmployeeBasicInformation ||--o{ OvertimeRecord : does
    OvertimeType ||--o{ OvertimeRecord : type_of

    PayPeriod ||--o{ BonusRecord : includes
    EmployeeBasicInformation ||--o{ BonusRecord : does
    BonusType ||--o{ BonusRecord : type_of

    EmployeeBasicInformation ||--o{ EmployeeLoan : takes
    LoanType ||--o{ EmployeeLoan : type_of
    EmployeeLoan ||--o{ LoanRepayment : repaid_by
    PayPeriod ||--o{ LoanRepayment : period

    EmployeeBasicInformation ||--o{ SalaryAdvance : receives
    PayPeriod ||--o{ SalaryAdvance : recovery_starts

    PayPeriod ||--o{ PayrollRun : period
    PayrollRun ||--o{ PayrollRecord : contains
    PayrollRecord ||--o{ PayrollLineItem : details_of

    EmployeeBasicInformation ||--o{ PaymentMethod : has
```

---

## User Stories

1. **As an HR administrator**, I can configure payroll rules (frequency, currency, deductions) so that the system applies correct settings for every run.
2. **As a payroll manager**, I can open a pay period, upload overtime/bonus/loan data, then process and finalize payroll with audit timestamps.
3. **As a finance user**, I can review each employee’s `PayrollRecord` and its line items to approve or correct before disbursement.
4. **As an employee**, I can update my banking or mobile-money credentials and choose my primary payment method.
5. **As an auditor**, I can query historical `PayrollRun` records to verify dates, totals, and applied tax brackets.
6. **As an HR user**, I can assign different salary structures and custom allowances/deductions per employee over time.

---

*End of README.md*
