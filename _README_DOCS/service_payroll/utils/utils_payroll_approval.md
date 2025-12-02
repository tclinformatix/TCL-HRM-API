# Payroll Approval Utility Documentation

## Overview
Utility class for handling payroll approval workflows including financial updates for loans, advances, overtime, bonus records, and notification management. Processes deductions and updates statuses after payroll approval with bulk operations for efficiency.

---

## Class: PayrollApprovalUtil

**Purpose:** Manages post-approval financial processing and notification workflows for payroll runs.

**Location:** `service_payroll/utils/` (inferred)

---

### Methods

#### 1. _process_financial_updates

**Signature:**
```python
def _process_financial_updates(self, payroll_run) -> None
```

**Purpose:** Handle all financial updates after payroll approval including loan repayments, advance recoveries, and overtime/bonus status updates.

**Parameters:**
- `payroll_run`: PayrollRun instance (final approved payroll)

**Processing Flow:**

**1. Initialize Collections:**
```python
loan_updates = []          # Loans to bulk update
advance_updates = []       # Advances to bulk update
repayment_records = []     # LoanRepayment records to create
advance_recovery_records = []  # AdvanceRecovery records to create
```

**2. Process Each Payroll Record:**

**Loan Deductions:**
```python
# Find loan line items
loan_line_items = record.line_items.filter(
    line_item_type=f'MONTHLY-LOAN-{month}-{year}'
)

# For each loan deduction:
loan.remaining_balance -= item.amount
loan.total_paid += item.amount

# Check if loan completed
if loan.remaining_balance <= 0:
    loan.status = 'COMPLETED'

# Create repayment record
LoanRepayment(
    loan=loan,
    pay_period=payroll_run.pay_period,
    repayment_date=payment_date,
    amount_paid=item.amount,
    principal_amount=item.amount,
    interest_amount=Decimal('0.00'),
    payroll_record=record
)
```

**Advance Recoveries:**
```python
# Find advance line items
advance_line_items = record.line_items.filter(
    line_item_type=f'MONTHLY-ADVANCE-{month}-{year}'
)

# For each advance recovery:
advance.remaining_balance -= item.amount
advance.total_recovered += item.amount

# Check if advance recovered
if advance.remaining_balance <= 0:
    advance.status = 'RECOVERED'

# Create recovery record
AdvanceRecovery(
    advance=advance,
    pay_period=payroll_run.pay_period,
    payroll_record=record,
    recovery_date=payment_date,
    amount_recovered=item.amount
)
```

**3. Bulk Database Operations:**
```python
# Update loans (efficient - single query per model)
if loan_updates:
    EmployeeLoan.objects.bulk_update(
        loan_updates,
        ['remaining_balance', 'total_paid', 'status']
    )

# Update advances
if advance_updates:
    SalaryAdvance.objects.bulk_update(
        advance_updates,
        ['remaining_balance', 'total_recovered', 'status']
    )

# Create recovery records
if advance_recovery_records:
    AdvanceRecovery.objects.bulk_create(advance_recovery_records)

# Create repayment records
if repayment_records:
    LoanRepayment.objects.bulk_create(repayment_records)
```

**4. Update Overtime/Bonus:**
```python
self._update_overtime_bonus_status(payroll_run)
```

**Line Item Type Format:**
```
MONTHLY-LOAN-{Month}-{Year}
Example: MONTHLY-LOAN-January-2025

MONTHLY-ADVANCE-{Month}-{Year}
Example: MONTHLY-ADVANCE-February-2025
```

**Usage:**
```python
util = PayrollApprovalUtil()

# After final payroll approval
util._process_financial_updates(payroll_run)

# This will:
# - Deduct loan payments from remaining balances
# - Mark completed loans as COMPLETED
# - Create loan repayment records
# - Deduct advance recoveries
# - Mark recovered advances as RECOVERED
# - Create advance recovery records
# - Update overtime/bonus to PAID
```

**Performance Optimizations:**
- Collects updates in memory
- Single bulk_update per model
- Single bulk_create per record type
- Reduces database queries significantly

**Notes:**
- Called after final approval layer
- Assumes all validations passed
- Creates audit trail records
- Updates linked to pay period
- Interest calculated as 0 in this implementation (principal only)

---

#### 2. _update_overtime_bonus_status

**Signature:**
```python
def _update_overtime_bonus_status(self, payroll_run) -> None
```

**Purpose:** Update overtime and bonus records to PAID status after payroll approval.

**Parameters:**
- `payroll_run`: PayrollRun instance

**Processing Logic:**

**Overtime Records:**
```python
# Find overtime line items
overtime_line_items = PayrollLineItem.objects.filter(
    payroll_record__payroll_run=payroll_run,
    line_item_type=f'MONTHLY-OVERTIME-{Month}-{Year}',
    overtime_record__isnull=False
).select_related('overtime_record')

# Extract overtime records
overtime_records = [
    item.overtime_record 
    for item in overtime_line_items 
    if item.overtime_record
]

# Update status
for record in overtime_records:
    record.status = 'PAID'

# Bulk update
if overtime_records:
    OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
```

**Bonus Records:**
```python
# Find bonus line items
bonus_line_items = PayrollLineItem.objects.filter(
    payroll_record__payroll_run=payroll_run,
    line_item_type=f'MONTHLY-BONUS-{Month}-{Year}',
    bonus_record__isnull=False
).select_related('bonus_record')

# Extract bonus records
bonus_records = [
    item.bonus_record 
    for item in bonus_line_items 
    if item.bonus_record
]

# Update status
for record in bonus_records:
    record.status = 'PAID'

# Bulk update
if bonus_records:
    BonusRecord.objects.bulk_update(bonus_records, ['status'])
```

**Status Workflow:**
```
OvertimeRecord: APPROVED → PAID
BonusRecord: APPROVED → PAID
```

**Usage:**
```python
# Called internally by _process_financial_updates
util._update_overtime_bonus_status(payroll_run)
```

**Notes:**
- Uses select_related for query optimization
- Filters null records to prevent errors
- Bulk update for performance
- Only updates records linked to line items

---

#### 3. _notify_next_approval_layer (Static)

**Signature:**
```python
@staticmethod
def _notify_next_approval_layer(payroll_run) -> None
```

**Purpose:** Send notifications to signatories in the next approval layer.

**Parameters:**
- `payroll_run`: PayrollRun instance

**Processing Logic:**

**1. Get Current Approval Layer:**
```python
# Get list of employees who need to approve
current_approval_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer_people(
    payroll_run
)

# Get approval layer object
current_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer(
    payroll_run
)
```

**2. Generate Notification Link:**
```python
link = notification_service.generate_link(
    f'payroll/payroll-approval?id={current_layer.pk}'
)
```

**3. Send Notifications:**
```python
for person in current_approval_layer:
    # Create notification
    title = f"Payroll Approval Required - Month: {month_name}"
    
    notification = notification_service.create_notification(
        title=title,
        link=link,
        description=f"Payroll run for {period_name} requires your approval.",
        company=payroll_run.company
    )
    
    # Send to user
    notification_service.send_to_user(
        notification,
        person.employee_id
    )
```

**Notification Details:**
- **Title:** "Payroll Approval Required - Month: {Month}"
- **Description:** "Payroll run for {period_name} requires your approval."
- **Link:** Deep link to approval page with layer ID
- **Recipients:** All signatories in current approval layer

**Usage:**
```python
# After one layer approves, notify next layer
PayrollApprovalUtil._notify_next_approval_layer(payroll_run)
```

**Example Flow:**
```
Layer 1 Approves → Notify Layer 2
Layer 2 Approves → Notify Layer 3
Layer 3 (Final) Approves → Process financial updates
```

**Notes:**
- Static method (no instance required)
- Uses notification service for delivery
- Sends to multiple recipients
- Includes deep link to approval interface
- Company-scoped notifications

---

## Integration Points

### 1. Payroll Approval Workflow

**Typical Flow:**
```python
def approve_payroll_layer(request, layer_id):
    layer = PayrollSignatoryApprovalLayer.objects.get(id=layer_id)
    payroll_run = layer.payroll_run
    
    # Mark layer as approved
    layer.status = 'APPROVED'
    layer.approved_by = request.user.employee
    layer.approved_at = timezone.now()
    layer.save()
    
    # Check if this was final layer
    if layer.is_final_layer():
        # Final approval - process financials
        util = PayrollApprovalUtil()
        util._process_financial_updates(payroll_run)
        
        # Update payroll run status
        payroll_run.status = 'APPROVED'
        payroll_run.save()
    else:
        # Not final - notify next layer
        PayrollApprovalUtil._notify_next_approval_layer(payroll_run)
```

### 2. PayrollRun Model Integration

**Example PayrollRun Methods:**
```python
class PayrollRun(models.Model):
    # ... fields ...
    
    def approve(self, approver):
        """Approve current layer and advance workflow"""
        current_layer = self.get_current_approval_layer()
        
        # Approve layer
        current_layer.approve(approver)
        
        # Check if final
        if current_layer.is_final():
            # Process financials
            util = PayrollApprovalUtil()
            util._process_financial_updates(self)
            
            self.status = 'APPROVED'
            self.save()
        else:
            # Notify next
            PayrollApprovalUtil._notify_next_approval_layer(self)
```

### 3. Notification Service Integration

**Expected Notification Service Interface:**
```python
class NotificationService:
    def generate_link(self, path: str) -> str:
        """Generate full URL for notification link"""
        return f"https://app.company.com/{path}"
    
    def create_notification(
        self,
        title: str,
        link: str,
        description: str,
        company: Company
    ) -> Notification:
        """Create notification instance"""
        pass
    
    def send_to_user(
        self,
        notification: Notification,
        employee_id: str
    ) -> bool:
        """Send notification to user"""
        pass
```

---

## Data Models

### PayrollLineItem

**Relevant Fields:**
```python
class PayrollLineItem(models.Model):
    payroll_record = ForeignKey(PayrollRecord)
    line_item_type = CharField(max_length=100)
    amount = DecimalField(max_digits=15, decimal_places=2)
    
    # Optional foreign keys
    loan = ForeignKey(EmployeeLoan, null=True)
    advance = ForeignKey(SalaryAdvance, null=True)
    overtime_record = ForeignKey(OvertimeRecord, null=True)
    bonus_record = ForeignKey(BonusRecord, null=True)
```

### LoanRepayment

**Created Records:**
```python
class LoanRepayment(models.Model):
    loan = ForeignKey(EmployeeLoan)
    pay_period = ForeignKey(PayPeriod)
    payroll_record = ForeignKey(PayrollRecord)
    repayment_date = DateField()
    amount_paid = DecimalField()
    principal_amount = DecimalField()
    interest_amount = DecimalField()
```

### AdvanceRecovery

**Created Records:**
```python
class AdvanceRecovery(models.Model):
    advance = ForeignKey(SalaryAdvance)
    pay_period = ForeignKey(PayPeriod)
    payroll_record = ForeignKey(PayrollRecord)
    recovery_date = DateField()
    amount_recovered = DecimalField()
```

---

## Performance Considerations

### Bulk Operations

**Before (Inefficient):**
```python
# Multiple individual saves - N queries
for loan in loans:
    loan.remaining_balance -= amount
    loan.save()  # Individual query
```

**After (Efficient):**
```python
# Single bulk update - 1 query
loans = []
for loan in loans_to_update:
    loan.remaining_balance -= amount
    loans.append(loan)

EmployeeLoan.objects.bulk_update(loans, ['remaining_balance'])
```

**Query Reduction:**
- 100 loans: 100 queries → 1 query
- 50 advances: 50 queries → 1 query
- 200 records total: Reduced from 200+ to ~4 queries

### Select Related
```python
# Optimized query
overtime_line_items = PayrollLineItem.objects.filter(
    ...
).select_related('overtime_record')

# Fetches related records in single query
# Prevents N+1 query problem
```

---

## Error Handling

**Recommended Additions:**
```python
def _process_financial_updates(self, payroll_run):
    """Handle loan, advance, overtime and bonus updates after final approval"""
    try:
        # ... existing code ...
        
        # Wrap in transaction
        from django.db import transaction
        
        with transaction.atomic():
            # Bulk updates
            if loan_updates:
                EmployeeLoan.objects.bulk_update(...)
            
            # ... rest of operations
            
    except Exception as e:
        # Log error
        logger.error(f"Financial update failed for payroll {payroll_run.id}: {e}")
        
        # Notify admins
        notify_admins(f"Payroll approval processing error: {e}")
        
        # Re-raise to prevent partial updates
        raise
```

---

## Business Logic Notes

### Loan/Advance Status Transitions

**EmployeeLoan:**
```
ACTIVE → COMPLETED (when remaining_balance <= 0)
```

**SalaryAdvance:**
```
PAID → RECOVERED (when remaining_balance <= 0)
```

### Line Item Type Naming Convention

**Format:**
```
{TYPE}-{PERIOD_TYPE}-{MONTH}-{YEAR}
```

**Examples:**
```
MONTHLY-LOAN-January-2025
MONTHLY-ADVANCE-February-2025
MONTHLY-OVERTIME-March-2025
MONTHLY-BONUS-April-2025
```

**Why This Format:**
- Easy filtering by type and period
- Human-readable
- Supports audit trails
- Unique per pay period

### Financial Update Timing

**Critical:** Financial updates only occur after **final** approval layer

**Rationale:**
- Prevents premature status changes
- Allows approval reversal before final
- Maintains data integrity
- Supports multi-level approval workflow

---

## Usage Examples

### Example 1: Complete Approval Flow
```python
from service_payroll.utils.approval import PayrollApprovalUtil

def process_payroll_approval(layer_id, approver):
    layer = PayrollSignatoryApprovalLayer.objects.get(id=layer_id)
    
    # Approve current layer
    layer.status = 'APPROVED'
    layer.approved_by = approver
    layer.approved_at = timezone.now()
    layer.save()
    
    payroll_run = layer.payroll_run
    
    # Check if final layer
    if layer.layer_number == payroll_run.total_approval_layers:
        # Final approval - process everything
        util = PayrollApprovalUtil()
        util._process_financial_updates(payroll_run)
        
        payroll_run.status = 'APPROVED'
        payroll_run.save()
        
        # Optionally notify HR/Payroll
        notify_payroll_team(payroll_run)
    else:
        # Not final - notify next layer
        PayrollApprovalUtil._notify_next_approval_layer(payroll_run)
```

### Example 2: Manual Financial Update (Testing)
```python
# For testing or manual processing
util = PayrollApprovalUtil()

payroll_run = PayrollRun.objects.get(id=105)

# Ensure payroll is in correct status
if payroll_run.status == 'APPROVED':
    util._process_financial_updates(payroll_run)
    print("Financial updates processed successfully")
```

### Example 3: Custom Notification
```python
# Custom notification for special cases
def notify_urgent_approval(payroll_run):
    current_layer_people = PayrollSignatoryApprovalLayer.get_current_approval_layer_people(
        payroll_run
    )
    
    for person in current_layer_people:
        # Send urgent notification
        notification = notification_service.create_notification(
            title=f"URGENT: Payroll Approval Required",
            link=notification_service.generate_link(
                f'payroll/urgent-approval?id={payroll_run.id}'
            ),
            description="Critical payroll requires immediate approval",
            company=payroll_run.company
        )
        
        notification_service.send_to_user(
            notification,
            person.employee_id
        )
        
        # Also send email
        send_urgent_email(person.email)
```

---

## Best Practices

### 1. Transaction Safety
```python
from django.db import transaction

def _process_financial_updates(self, payroll_run):
    with transaction.atomic():
        # All updates within transaction
        # Rollback on any error
        ...
```

### 2. Logging
```python
import logging
logger = logging.getLogger(__name__)

def _process_financial_updates(self, payroll_run):
    logger.info(f"Processing financial updates for payroll {payroll_run.id}")
    
    # ... processing ...
    
    logger.info(f"Updated {len(loan_updates)} loans")
    logger.info(f"Updated {len(advance_updates)} advances")
```

### 3. Validation
```python
def _process_financial_updates(self, payroll_run):
    # Validate payroll status
    if payroll_run.status != 'FINALIZED':
        raise ValueError("Payroll must be finalized before financial updates")
    
    # Validate approval completion
    if not payroll_run.all_layers_approved():
        raise ValueError("All approval layers must be approved")
    
    # ... processing ...
```

### 4. Audit Trail
```python
def _process_financial_updates(self, payroll_run):
    # ... processing ...
    
    # Create audit log
    AuditLog.objects.create(
        action='PAYROLL_FINANCIAL_UPDATE',
        payroll_run=payroll_run,
        details={
            'loans_updated': len(loan_updates),
            'advances_updated': len(advance_updates),
            'overtime_updated': len(overtime_records),
            'bonus_updated': len(bonus_records)
        },
        timestamp=timezone.now()
    )
```

---

## Security Considerations

- Validate approver permissions before processing
- Ensure atomic transactions to prevent partial updates
- Log all financial updates for audit compliance
- Verify payroll run status before financial updates
- Validate approval layer sequence
- Prevent duplicate approvals
- Secure notification links with authentication tokens