# HRM unit tests

Fast tests of the backend's money, time and access rules. No database, no network, no browser:
about two seconds, 589 cases. They read `TCL-HRM-API` and never change it.

## Test plan

**Goal.** Catch a wrong pay, tax, loan, leave or permission result before it reaches staging.

**What is tested** (highest risk first):

| Id | Area | File |
|---|---|---|
| ENC | Leave encashment | `leave/leave_encashment_test.py` |
| ADV | Salary advance limit, loan adjustments, skipped arrears | `payroll/salary_advance_test.py` |
| ELIG | Who may take a loan | `payroll/loan_eligibility_test.py` |
| RULE | Which attendance rule applies, family of an old arrear | `payroll/rule_choice_and_arrears_test.py` |
| BON | Bonus amount and which salary counts | `payroll/bonus_and_salary_amount_test.py` |
| BANK | Bank advice amounts and words, mess split | `payroll/bank_advice_and_mess_test.py` |
| REP | Arrears, repayment schedule, affordability | `payroll/recovery_reports_test.py` |
| EDGE | Exact fits, caps, arrears order, punch pairing | `payroll/deduction_edges_test.py`, `attendance/pairing_and_edges_test.py` |
| APR | Appraisal salary and when it applies | `appraisal/salary_change_test.py` |
| OFF | Resignation and termination form limits | `offboarding/notice_and_amounts_test.py` |
| PAY | Salary earned from a month's attendance | `payroll/earned_pay_test.py` |
| DED | Absence, half day, late and unpaid leave deductions | `payroll/attendance_deductions_test.py` |
| WF | Who is paid first when the salary is not enough | `payroll/deduction_order_test.py` |
| TAX | Slab tax and bracket structure | `payroll/income_tax_test.py` |
| YEAR | Taxable months and the daily wage | `payroll/tax_year_and_daily_wage_test.py` |
| LOAN | Instalments, schedule, early settlement | `payroll/loan_calculator_test.py` |
| SET | Payroll settings request | `payroll/payroll_settings_api_test.py` |
| ATT | Punches to attendance day | `attendance/day_calculation_test.py` |
| SHIFT | Shift window, night and 24-hour shifts | `attendance/shift_window_test.py` |
| LEV | Leave policy and carry forward | `leave/leave_policy_test.py` |
| SEC | No self-granted permissions | `security/permission_escalation_test.py` |
| CODE | Generated company codes | `company/company_codes_test.py` |

**Design.** Boundary values, equivalence classes, decision tables, and invariants (money is never
created or lost; a schedule repays exactly the loan). The database is replaced by small stand-ins
only where a rule reads one.

**Source of expected results.** There is no written specification. Expected values come from the
rules written in the backend's own docstrings (which describe the fixes made to the old system)
and from plain arithmetic. A developer or product owner should confirm the ones that are a policy.

**Not covered here.** Database queries, serializers and endpoints (the developers' Django tests),
screens and full processes (both in the frontend repository), PDF and Excel layout, notifications.

**How strong are they?** `tools/mutation_check.py` plants one mistake at a time in a copy of the backend and
counts how many a test notices. On 28 December 2026: about 82% of 918 (attendance 87%, deduction order 94%,
resignation, termination and appraisal schedule 100%). Weakest: deduction families 57%, appraisal form 56%.

```powershell
.venv-unit\Scripts\python tools\mutation_check.py            # everything, about 50 minutes
.venv-unit\Scripts\python tools\mutation_check.py waterfall  # one rule
```

**Entry and exit.** Run it before a change is merged (no pipeline is set up yet). The run fails on any failed test, or on a known
bug that starts passing (remove its `xfail` mark then).

## Known bugs (marked `xfail`, so the build stays green but they are listed every run)

| Id | Severity | Expected | Actual |
|---|---|---|---|
| BUG-01 | High | A company with no payroll settings gets an empty or "not found" answer | HTTP 500 |
| BUG-02 | High | Any company can save a location | The code is longer than 20 characters for an 8-digit company id |
| BUG-03 | Low | An interest-free loan has 0 interest | -0.01 or +0.03 (reducing balance) |
| BUG-04 | High | Tax ignores brackets that are switched off | Payroll tax uses them |
| BUG-05 | Medium (confirm the policy) | Only completed months count towards earned leave | 11 months and 1 day counts as 12 |

## Run

See `../docs/TEST_ENV_SETUP.md`. Set `HRM_API_DIR` only if these tests are moved away from the backend.
