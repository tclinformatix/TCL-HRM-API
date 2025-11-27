# Payroll Signatory Layer ViewSet Documentation

## Overview
ViewSet for managing payroll signatory layers, which define multi-level approval hierarchies for payroll runs. Each layer represents a level of authorization required before payroll can be approved and paid. Signatories at each layer must approve sequentially before moving to the next layer.

---

## Base URL: `api/service_payroll/payroll-signatory-layers/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all payroll signatory layers for user's accessible companies.

**Required Permissions:** 
- `payroll-signatory` (view)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": {
      "id": "integer",
      "name": "string",
      "short_name": "string"
    },
    "signatory_layer": "integer",
    "signatory": [
      {
        "employee_id": "string",
        "employee_full_name": "string",
        "employee_designation": "string",
        "employee_department": "string"
      }
    ],
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch signatory layers

**Notes:**
- Results ordered by signatory_layer in descending order (highest layer first)
- Filtered by user's accessible companies
- Includes related company and employee signatory information
- Returns empty array if no layers configured

---

### 2. GET /<int:pk>/fetch-signatory-layer/

**Purpose:** Fetch detailed information for a single payroll signatory layer.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Payroll Signatory Layer ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string",
    "short_name": "string",
    "logo": "string (url)"
  },
  "signatory_layer": "integer",
  "signatory": [
    {
      "employee_id": "string",
      "employee_full_name": "string",
      "employee_designation": {
        "id": "integer",
        "title": "string"
      },
      "employee_department": {
        "id": "integer",
        "name": "string"
      },
      "employee_email": "string",
      "employee_phone": "string"
    }
  ],
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Signatory layer not found
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch signatory layer

**Notes:**
- Returns complete layer details including all signatories
- Includes employee contact information for notifications

---

### 3. POST /create/

**Purpose:** Create a new payroll signatory layer for a company.

**Required Permissions:** 
- `payroll-signatory` (create)

**Body (application/json):**
```json
{
  "company_id": "integer (required)",
  "signatory_layer": "integer (required)",
  "employee_ids": ["array of strings (required, at least one)"]
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string"
  },
  "signatory_layer": "integer",
  "signatory": [
    {
      "employee_id": "string",
      "employee_full_name": "string",
      "employee_designation": "string",
      "employee_department": "string"
    }
  ],
  "created_at": "datetime"
}
```

**Validation:**
- `company_id` is required
- `signatory_layer` is required and must be a positive integer
- `employee_ids` is required and must contain at least one employee ID
- All employee IDs must exist in the system
- Company must exist

**Signatory Layer Numbering:**
- **Layer 1**: Lowest level (first approval required)
- **Layer 2**: Second level
- **Layer 3**: Third level
- **Layer N**: Highest level (final approval)

**Error Responses:**
- `400 BAD_REQUEST`: Missing required fields (company_id, signatory_layer, or employee_ids)
- `404 NOT_FOUND`: Company or employee not found
- `500 INTERNAL_SERVER_ERROR`: Failed to create signatory layer

**Notes:**
- Uses `set_signatories()` method to establish ManyToMany relationships
- Multiple employees can be assigned to the same layer (any one can approve)
- Logs creation action for audit
- Transaction is atomic

---

### 4. PUT /<int:pk>/update/

**Purpose:** Update an existing payroll signatory layer.

**Required Permissions:** 
- `payroll-signatory` (update)

**URL Parameters:**
- `pk`: Payroll Signatory Layer ID (integer)

**Body (application/json):**
```json
{
  "company_id": "integer (optional)",
  "signatory_layer": "integer (optional)",
  "employee_ids": ["array of strings (optional)"]
}
```

**Returns:**
Updated signatory layer object (same structure as create response)

**Validation:**
- All fields are optional for updates
- If `employee_ids` provided, must contain at least one employee
- If `signatory_layer` provided, must be a positive integer
- Cannot create duplicate layer numbers within the same company

**Error Responses:**
- `404 NOT_FOUND`: Signatory layer not found
- `500 INTERNAL_SERVER_ERROR`: Update failed

**Notes:**
- Partial updates supported (only provided fields are updated)
- Uses `set_signatories()` to replace existing signatories if employee_ids provided
- Logs update action for audit
- Changes take effect for future payroll runs only (existing approvals not affected)

---

### 5. DELETE /<int:pk>/delete/

**Purpose:** Delete a payroll signatory layer.

**Required Permissions:** 
- `payroll-signatory` (delete)

**URL Parameters:**
- `pk`: Payroll Signatory Layer ID (integer)

**Returns:**
```json
{
  "message": "Payroll signatory Layer deleted"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Signatory layer not found
- `500 INTERNAL_SERVER_ERROR`: Deletion failed

**Notes:**
- Logs deletion action before removing
- **Warning**: Deleting signatory layers may affect pending payroll approvals
- Removes ManyToMany relationships with employees automatically
- Consider deactivating instead of deleting if historical data preservation is needed

---

## Additional Notes

### Approval Workflow:

**Sequential Approval Process:**
1. Payroll run is finalized (status: FINALIZED)
2. System creates PayrollSignatoryApprovalLayer records for each defined layer
3. Notifications sent to employees in **Layer 1** (lowest/first layer)
4. Any employee in Layer 1 can approve
5. Once Layer 1 approved, notifications sent to **Layer 2**
6. Process continues sequentially through all layers
7. After final layer approval, payroll status changes to APPROVED

**Layer Hierarchy:**
```
Layer 1 (First Approval)    ← HR Manager, Payroll Officer
    ↓ (must approve first)
Layer 2 (Second Approval)   ← Finance Manager
    ↓ (must approve second)
Layer 3 (Final Approval)    ← CFO, CEO
    ↓ (final approval)
APPROVED Status
```

### Configuration Best Practices:

**Typical Layer Structure:**

**Small Organization:**
- Layer 1: HR Manager
- Layer 2: Finance Manager or CEO

**Medium Organization:**
- Layer 1: HR Manager, Payroll Officer
- Layer 2: Finance Manager
- Layer 3: CFO or CEO

**Large Organization:**
- Layer 1: Payroll Officers
- Layer 2: HR Manager
- Layer 3: Finance Manager
- Layer 4: CFO
- Layer 5: CEO (optional, for high-value payrolls)

### Signatory Requirements:

**Who Should Be Signatories:**
- Authorized personnel with payroll approval authority
- Employees with understanding of payroll policies
- Senior management for final approval
- Finance team members for cost verification

**Access Requirements:**
- Signatories must have appropriate permissions in the system
- Typically need `payroll-approval` permission
- Should have access to payroll details for informed decisions

### ManyToMany Relationships:

**Multiple Signatories Per Layer:**
- Each layer can have multiple employees as signatories
- **ANY ONE** signatory in a layer can approve (OR logic)
- Provides flexibility if primary approver is unavailable
- Useful for vacation coverage or absence management

**Example:**
```json
{
  "signatory_layer": 1,
  "employee_ids": ["EMP001", "EMP002", "EMP003"]
}
```
Any of EMP001, EMP002, or EMP003 can approve Layer 1.

### Integration with Payroll Approval:

**When Payroll is Finalized:**
1. System queries all PayrollSignatoryLayer records for the company
2. Creates PayrollSignatoryApprovalLayer for each layer
3. Initial status: "Pending"
4. Notifies employees in lowest layer number

**Approval Rules:**
- Must approve in sequential order (Layer 1 before Layer 2, etc.)
- Exception: Highest layer can approve even if lower layers pending
- Rejection at any layer resets entire workflow
- Comments stored with each approval/rejection

**Approval Status Tracking:**
```json
{
  "payroll_run_id": 123,
  "approval_layers": [
    {
      "layer": 1,
      "status": "Approved",
      "approved_by": "EMP001",
      "approved_at": "2025-01-15T10:30:00Z"
    },
    {
      "layer": 2,
      "status": "Pending",
      "approved_by": null,
      "approved_at": null
    }
  ]
}
```

### Validation Rules:

**Layer Numbering:**
- Must be positive integers (1, 2, 3, etc.)
- Should be sequential but gaps allowed (1, 2, 5 is valid)
- Lower numbers represent earlier approval stages

**Company Constraints:**
- Each company can have multiple layers
- Cannot have duplicate layer numbers within same company (enforced by database)
- Minimum: 1 layer (simple approval)
- Maximum: No hard limit, but 3-5 layers typical

### Change Management:

**Updating Active Layers:**
- Changes to signatory layers affect only **future** payroll runs
- Pending approvals continue with original signatory configuration
- To modify pending approvals, must update PayrollSignatoryApprovalLayer records

**Impact on Existing Approvals:**
- Deleting a layer does not retroactively affect approved payrolls
- Removing a signatory from a layer does not invalidate their past approvals
- Adding new signatories takes effect for next finalized payroll

### Notification Flow:

**When Payroll Finalized:**
```
Finalize Action
    ↓
Create Approval Layers
    ↓
Notify Layer 1 Signatories
    ↓ (wait for approval)
Layer 1 Approved
    ↓
Notify Layer 2 Signatories
    ↓ (wait for approval)
Layer 2 Approved
    ↓
Continue to Layer N
    ↓
Final Layer Approved
    ↓
Payroll Status → APPROVED
```

### Security Considerations:

**Access Control:**
- Only authorized personnel should have payroll-signatory permissions
- Signatories should have read access to payroll details
- Prevent self-approval by ensuring employee cannot approve own payroll
- Implement IP restrictions or 2FA for approval actions (if available)

**Audit Trail:**
- All layer creation/updates/deletions logged
- Approval actions tracked separately in PayrollSignatoryApprovalLayer
- Complete history maintained for compliance

### Troubleshooting:

**Common Issues:**

1. **"No signatory records found"** error during finalization
   - Solution: Create at least one signatory layer before finalizing payroll

2. **Notifications not sent to signatories**
   - Check: Employee email addresses are valid
   - Check: Notification service is running
   - Check: Employee is in the correct layer

3. **Cannot approve payroll**
   - Check: User is a signatory in the current pending layer
   - Check: Previous layer has been approved (sequential requirement)
   - Check: Payroll status is FINALIZED

4. **Signatory removed but still receiving notifications**
   - This affects only new payrolls
   - For pending approvals, update PayrollSignatoryApprovalLayer directly

### Reporting and Analytics:

**Useful Queries:**
- Average approval time per layer
- Most frequent approvers
- Rejected payroll runs by layer
- Bottlenecks in approval process

**Metrics to Track:**
- Time from finalization to approval
- Number of rejections per layer
- Signatory response times
- Payrolls approved per signatory

### Audit Logging:

All operations logged with:
- User performing action
- Action type (CREATE, READ, UPDATE, DELETE)
- Timestamp
- Signatory layer details
- Employee IDs added/removed
- Changes made to layer configuration

### Related Models:

**PayrollSignatoryLayer** (Configuration)
- Defines approval layers for a company
- Permanent configuration
- Can be modified anytime

**PayrollSignatoryApprovalLayer** (Instance)
- Created when payroll is finalized
- Specific to one payroll run
- Tracks approval status
- Cannot be modified through this ViewSet