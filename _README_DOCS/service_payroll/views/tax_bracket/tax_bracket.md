# Tax Bracket ViewSet Documentation

## Overview
ViewSet for managing tax brackets used in progressive tax calculations. Handles company-specific tax bracket configurations including creation, updates, status management, and bulk operations. Tax brackets define income ranges and corresponding tax rates for accurate payroll tax computation with comprehensive audit logging.

---

## Base URL: `api/service_payroll/tax-brackets/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all tax brackets with optional filtering by company, active status, and effective date.

**Required Permissions:** 
- `tax-brackets` (view)

**Query Parameters:**
- `company`: Company ID (optional)
- `is_active`: Active status filter - "true" or "false" (optional)
- `effective_date`: Effective date filter (optional, YYYY-MM-DD format)

**Returns:**
```json
{
  "count": "integer",
  "results": [
    {
      "id": "integer",
      "company": {
        "id": "integer",
        "name": "string"
      },
      "bracket_name": "string",
      "min_amount": "decimal",
      "max_amount": "decimal or null",
      "tax_rate": "decimal",
      "gender": "string (MALE/FEMALE/OTHER/ALL)",
      "effective_from": "date",
      "effective_to": "date or null",
      "is_active": "boolean",
      "description": "string",
      "created_at": "datetime",
      "updated_at": "datetime"
    }
  ]
}
```

**Filtering Logic:**

**By Company:**
```python
if company_id:
    queryset = queryset.filter(company_id=company_id)
```

**By Active Status:**
```python
if is_active == 'true':
    queryset = queryset.filter(is_active=True)
elif is_active == 'false':
    queryset = queryset.filter(is_active=False)
```

**By Effective Date:**
```python
# Returns brackets effective on the given date
queryset = queryset.filter(
    effective_from__lte=effective_date,
    effective_to__gte=effective_date
) | queryset.filter(
    effective_from__lte=effective_date,
    effective_to__isnull=True
)
```

**Ordering:**
- Primary: min_amount (ascending)
- Secondary: gender (ascending)
- Ensures proper bracket sequence for tax calculation

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch tax brackets

**Example Usage:**

**All tax brackets:**
```
GET /fetch-all/
```

**Active brackets for company:**
```
GET /fetch-all/?company=5&is_active=true
```

**Brackets effective on specific date:**
```
GET /fetch-all/?company=5&effective_date=2025-01-15
```

**Notes:**
- Results filtered by user's accessible companies
- Uses TaxBracketListSerializer
- Includes result count in response
- Logs filters and count for audit
- Ordered for sequential tax calculation

---

### 2. GET /<int:pk>/fetch-tax-bracket/

**Purpose:** Fetch detailed information for a single tax bracket.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Tax Bracket ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string",
    "code": "string"
  },
  "bracket_name": "string",
  "min_amount": "decimal",
  "max_amount": "decimal or null",
  "tax_rate": "decimal",
  "gender": "string",
  "effective_from": "date",
  "effective_to": "date or null",
  "is_active": "boolean",
  "description": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Tax bracket not found

**Notes:**
- Uses TaxBracketDetailSerializer
- Includes complete tax bracket information
- Logs read action for audit

---

### 3. GET /company-tax-brackets/

**Purpose:** Fetch all tax brackets for a specific company with optional active-only filtering.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Company ID (required)
- `active_only`: Filter only active brackets (optional, default: "true")

**Returns:**
```json
{
  "company": {
    "id": "integer",
    "name": "string"
  },
  "count": "integer",
  "tax_brackets": [
    {
      "id": "integer",
      "company": "integer",
      "bracket_name": "string",
      "min_amount": "decimal",
      "max_amount": "decimal or null",
      "tax_rate": "decimal",
      "gender": "string",
      "effective_from": "date",
      "effective_to": "date or null",
      "is_active": "boolean",
      "description": "string"
    }
  ]
}
```

**Filtering:**
- Default: Returns only active brackets (is_active=True)
- `active_only=false`: Returns all brackets regardless of status

**Validation:**
- company_id is required
- Company must exist

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `404 NOT_FOUND`: Company not found
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch tax brackets

**Ordering:**
- Ordered by min_amount then gender
- Ensures proper sequential order for tax calculation

**Example Usage:**

**Active brackets only (default):**
```
GET /company-tax-brackets/?company_id=5
```

**All brackets including inactive:**
```
GET /company-tax-brackets/?company_id=5&active_only=false
```

**Notes:**
- Uses TaxBracketSerializer
- Includes company information in response
- Logs company_id, active_only flag, and count
- Useful for payroll tax calculation setup

---

### 4. POST /create/

**Purpose:** Create a new tax bracket.

**Required Permissions:** 
- `tax-brackets` (create)

**Body (application/json):**
```json
{
  "company": "integer (required)",
  "bracket_name": "string (required)",
  "min_amount": "decimal (required, >= 0)",
  "max_amount": "decimal (optional, null for top bracket, must be > min_amount)",
  "tax_rate": "decimal (required, 0-100)",
  "gender": "string (MALE/FEMALE/OTHER/ALL, default: ALL)",
  "effective_from": "date (YYYY-MM-DD, required)",
  "effective_to": "date (YYYY-MM-DD, optional)",
  "is_active": "boolean (optional, default: true)",
  "description": "string (optional)"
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
  "bracket_name": "string",
  "min_amount": "decimal",
  "max_amount": "decimal or null",
  "tax_rate": "decimal",
  "gender": "string",
  "effective_from": "date",
  "effective_to": "date or null",
  "is_active": "boolean",
  "description": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Status Code:** `201 CREATED`

**Validation:**
- Company must exist
- bracket_name is required
- min_amount >= 0
- max_amount > min_amount (if provided)
- tax_rate between 0 and 100
- effective_from is required
- effective_to must be after effective_from (if provided)
- gender must be valid choice (MALE/FEMALE/OTHER/ALL)

**Business Rules:**
- Top tax bracket should have max_amount = null (unlimited)
- Brackets should not overlap for same company and gender
- tax_rate is percentage (e.g., 15.0 means 15%)

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `500 INTERNAL_SERVER_ERROR`: Creation failed

**Example - Standard Tax Bracket:**
```json
{
  "company": 5,
  "bracket_name": "Middle Income Tax Bracket",
  "min_amount": 50000,
  "max_amount": 100000,
  "tax_rate": 15.0,
  "gender": "ALL",
  "effective_from": "2025-01-01",
  "is_active": true,
  "description": "15% tax rate for middle income earners"
}
```

**Example - Top Bracket (No Max):**
```json
{
  "company": 5,
  "bracket_name": "High Income Tax Bracket",
  "min_amount": 100000,
  "max_amount": null,
  "tax_rate": 25.0,
  "gender": "ALL",
  "effective_from": "2025-01-01",
  "is_active": true
}
```

**Notes:**
- Transaction is atomic
- Uses TaxBracketCreateUpdateSerializer
- Returns detailed data with TaxBracketDetailSerializer
- Logs creation action for audit

---

### 5. PUT /<int:pk>/update/

**Purpose:** Update an existing tax bracket.

**Required Permissions:** 
- `tax-brackets` (update)

**URL Parameters:**
- `pk`: Tax Bracket ID (integer)

**Body (application/json):**
All fields from create endpoint (all required for PUT)

**Returns:**
Updated tax bracket object (same structure as create response)

**Validation:**
Same validation rules as create endpoint

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Tax bracket not found
- `500 INTERNAL_SERVER_ERROR`: Update failed

**Notes:**
- Transaction is atomic
- Tracks changes for audit log (old vs new values)
- Updates updated_at timestamp automatically
- Full update - all fields must be provided
- Returns detailed data with TaxBracketDetailSerializer

---

### 6. DELETE /<int:pk>/delete/

**Purpose:** Delete a tax bracket.

**Required Permissions:** 
- `tax-brackets` (delete)

**URL Parameters:**
- `pk`: Tax Bracket ID (integer)

**Returns:**
```json
{
  "message": "Tax bracket deleted successfully"
}
```

**Status Code:** `204 NO_CONTENT`

**Business Considerations:**
- Should check if tax bracket is being used in active payroll calculations
- May want to prevent deletion of historical tax brackets
- Consider deactivating instead of deleting for audit trail

**Error Responses:**
- `404 NOT_FOUND`: Tax bracket not found
- `500 INTERNAL_SERVER_ERROR`: Deletion failed

**Notes:**
- Transaction is atomic
- Logs deletion with bracket data before removing
- **Warning:** Permanent deletion - consider using toggle_active_status instead
- Code includes placeholder for usage check logic

---

### 7. PATCH /<int:pk>/toggle-status/

**Purpose:** Toggle the active/inactive status of a tax bracket.

**Required Permissions:** 
- `tax-brackets` (update)

**URL Parameters:**
- `pk`: Tax Bracket ID (integer)

**Body:** None required

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string"
  },
  "bracket_name": "string",
  "min_amount": "decimal",
  "max_amount": "decimal or null",
  "tax_rate": "decimal",
  "gender": "string",
  "effective_from": "date",
  "effective_to": "date or null",
  "is_active": "boolean (toggled value)",
  "description": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Behavior:**
- If is_active = True, changes to False
- If is_active = False, changes to True
- Updates updated_at timestamp

**Error Responses:**
- `404 NOT_FOUND`: Tax bracket not found
- `500 INTERNAL_SERVER_ERROR`: Toggle failed

**Use Cases:**
1. **Temporary Deactivation:** Disable bracket without deletion
2. **Seasonal Tax Rates:** Activate/deactivate based on fiscal periods
3. **Testing:** Temporarily disable while testing new brackets
4. **Compliance:** Deactivate outdated tax brackets

**Notes:**
- Transaction is atomic
- Tracks status change for audit log
- Soft deletion alternative
- Preserves historical data
- Returns detailed updated data

---

### 8. POST /bulk-create/

**Purpose:** Create multiple tax brackets in a single operation.

**Required Permissions:** 
- `tax-brackets` (create)

**Body (application/json):**
```json
{
  "tax_brackets": [
    {
      "company": "integer",
      "bracket_name": "string",
      "min_amount": "decimal",
      "max_amount": "decimal or null",
      "tax_rate": "decimal",
      "gender": "string",
      "effective_from": "date",
      "effective_to": "date or null",
      "is_active": "boolean",
      "description": "string"
    }
  ]
}
```

**Returns:**
```json
{
  "message": "Successfully created [count] tax brackets",
  "created_count": "integer",
  "tax_brackets": [
    {
      "id": "integer",
      "company": "integer",
      "bracket_name": "string",
      "min_amount": "decimal",
      "max_amount": "decimal or null",
      "tax_rate": "decimal",
      "gender": "string",
      "effective_from": "date",
      "effective_to": "date or null",
      "is_active": "boolean",
      "description": "string"
    }
  ]
}
```

**Status Code:** `201 CREATED`

**Behavior:**
- All-or-nothing transaction (atomic)
- If any bracket fails validation, entire operation rolls back
- Each bracket validated individually
- All brackets logged separately for audit

**Validation:**
- tax_brackets array is required
- Each bracket must pass individual validation
- All validation rules from create endpoint apply

**Error Response on Failure:**
```json
{
  "error": "Bulk creation failed",
  "details": [
    {
      "index": "integer (position in array)",
      "errors": {
        "field": ["error message"]
      },
      "data": {
        "...submitted data..."
      }
    }
  ]
}
```

**Error Responses:**
- `400 BAD_REQUEST`: 
  - tax_brackets list required
  - Validation errors with details per bracket
- `500 INTERNAL_SERVER_ERROR`: Bulk creation failed

**Example - Progressive Tax Structure:**
```json
{
  "tax_brackets": [
    {
      "company": 5,
      "bracket_name": "Tax Exempt",
      "min_amount": 0,
      "max_amount": 25000,
      "tax_rate": 0.0,
      "gender": "ALL",
      "effective_from": "2025-01-01",
      "is_active": true,
      "description": "No tax for low income"
    },
    {
      "company": 5,
      "bracket_name": "Low Income",
      "min_amount": 25000,
      "max_amount": 50000,
      "tax_rate": 10.0,
      "gender": "ALL",
      "effective_from": "2025-01-01",
      "is_active": true
    },
    {
      "company": 5,
      "bracket_name": "Middle Income",
      "min_amount": 50000,
      "max_amount": 100000,
      "tax_rate": 15.0,
      "gender": "ALL",
      "effective_from": "2025-01-01",
      "is_active": true
    },
    {
      "company": 5,
      "bracket_name": "High Income",
      "min_amount": 100000,
      "max_amount": null,
      "tax_rate": 25.0,
      "gender": "ALL",
      "effective_from": "2025-01-01",
      "is_active": true,
      "description": "Top tax bracket"
    }
  ]
}
```

**Use Cases:**
1. **Initial Setup:** Create complete tax structure for new company
2. **Fiscal Year Update:** Replace entire tax structure
3. **Multi-tier Systems:** Set up complex progressive tax systems
4. **Gender-specific Brackets:** Create parallel structures for different genders

**Notes:**
- Transaction is atomic (all or nothing)
- Each bracket logged individually with index
- Additional bulk operation logged with summary
- Returns all created brackets with IDs
- Failed validation shows which bracket(s) had errors

---

## Additional Notes

### Tax Bracket Model Structure:
```python
class TaxBracket(models.Model):
    company = ForeignKey(Company, on_delete=CASCADE)
    bracket_name = CharField(max_length=100)
    min_amount = DecimalField(max_digits=15, decimal_places=2)
    max_amount = DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    tax_rate = DecimalField(max_digits=5, decimal_places=2)  # Percentage
    
    gender = CharField(
        max_length=10,
        choices=[
            ('MALE', 'Male'),
            ('FEMALE', 'Female'),
            ('OTHER', 'Other'),
            ('ALL', 'All Genders')
        ],
        default='ALL'
    )
    
    effective_from = DateField()
    effective_to = DateField(null=True, blank=True)
    is_active = BooleanField(default=True)
    description = TextField(blank=True, null=True)
    
    created_at = DateTimeField(auto_now_add=True)
    updated_at = DateTimeField(auto_now=True)
```

### Progressive Tax Calculation:

**Tax Bracket Structure:**
```
Bracket 1: $0 - $25,000 @ 0%
Bracket 2: $25,001 - $50,000 @ 10%
Bracket 3: $50,001 - $100,000 @ 15%
Bracket 4: $100,001+ @ 25%
```

**Example Calculation for $80,000 Income:**
```python
# Bracket 1: $25,000 @ 0% = $0
# Bracket 2: $25,000 @ 10% = $2,500
# Bracket 3: $30,000 @ 15% = $4,500
# Total Tax: $7,000
# Effective Rate: 8.75%
```

**Calculation Logic:**
```python
def calculate_tax(income, tax_brackets):
    total_tax = 0
    remaining_income = income
    
    for bracket in tax_brackets.order_by('min_amount'):
        # Determine taxable amount in this bracket
        bracket_min = bracket.min_amount
        bracket_max = bracket.max_amount or float('inf')
        
        if remaining_income <= 0:
            break
            
        if income <= bracket_min:
            continue
            
        taxable_in_bracket = min(
            remaining_income,
            bracket_max - bracket_min
        )
        
        tax_in_bracket = taxable_in_bracket * (bracket.tax_rate / 100)
        total_tax += tax_in_bracket
        remaining_income -= taxable_in_bracket
    
    return total_tax
```

### Gender-Specific Tax Brackets:

**Use Case:**
Some jurisdictions provide different tax treatment based on gender.

**Example Setup:**
```python
# Female tax brackets (lower rates)
{
  "bracket_name": "Female - Low Income",
  "min_amount": 0,
  "max_amount": 50000,
  "tax_rate": 5.0,
  "gender": "FEMALE"
}

# Male tax brackets (standard rates)
{
  "bracket_name": "Male - Low Income",
  "min_amount": 0,
  "max_amount": 50000,
  "tax_rate": 10.0,
  "gender": "MALE"
}
```

**Application:**
```python
# Filter brackets by employee gender
employee_gender = employee.gender
applicable_brackets = TaxBracket.objects.filter(
    company=company,
    is_active=True,
    gender__in=[employee_gender, 'ALL']
).order_by('min_amount')
```

### Effective Date Management:

**Date Range Filtering:**
```python
# Get brackets effective on specific date
target_date = date(2025, 6, 15)

brackets = TaxBracket.objects.filter(
    effective_from__lte=target_date,
    effective_to__gte=target_date
) | TaxBracket.objects.filter(
    effective_from__lte=target_date,
    effective_to__isnull=True
)
```

**Use Cases:**
1. **Fiscal Year Changes:** New brackets effective from fiscal year start
2. **Mid-year Updates:** Government policy changes
3. **Historical Calculations:** Recalculate with historical brackets
4. **Future Planning:** Set up future tax structures in advance

### Top Bracket (Unlimited Max):

**Configuration:**
```json
{
  "bracket_name": "Highest Income",
  "min_amount": 500000,
  "max_amount": null,  // No upper limit
  "tax_rate": 35.0
}
```

**Why Null Max:**
- Represents unlimited income range
- Catches all income above threshold
- Simplifies progressive calculation
- Industry standard practice

### Bracket Ordering:

**Critical for Calculation:**
```python
# Always order by min_amount for sequential processing
queryset = queryset.order_by('min_amount', 'gender')
```

**Why Important:**
- Progressive tax requires sequential application
- Lower brackets must be filled first
- Ensures correct tax calculation
- Prevents calculation errors

### Validation Best Practices:

**Non-Overlapping Brackets:**
```python
# Validation logic (should be in serializer)
def validate_brackets(company, min_amount, max_amount, gender, exclude_id=None):
    overlapping = TaxBracket.objects.filter(
        company=company,
        gender__in=[gender, 'ALL'],
        is_active=True
    )
    
    if exclude_id:
        overlapping = overlapping.exclude(id=exclude_id)
    
    for bracket in overlapping:
        if (min_amount < (bracket.max_amount or float('inf')) and
            (max_amount or float('inf')) > bracket.min_amount):
            raise ValidationError("Tax brackets cannot overlap")
```

**Continuous Coverage:**
```python
# Check for gaps in tax bracket coverage
def check_bracket_gaps(company, gender='ALL'):
    brackets = TaxBracket.objects.filter(
        company=company,
        gender__in=[gender, 'ALL'],
        is_active=True
    ).order_by('min_amount')
    
    for i in range(len(brackets) - 1):
        current_max = brackets[i].max_amount
        next_min = brackets[i + 1].min_amount
        
        if current_max and current_max < next_min:
            # Gap detected
            return False
    
    return True
```

### Bulk Creation Patterns:

**Standard Progressive Structure:**
```python
standard_brackets = [
    {"min": 0, "max": 25000, "rate": 0},
    {"min": 25000, "max": 50000, "rate": 10},
    {"min": 50000, "max": 100000, "rate": 15},
    {"min": 100000, "max": 250000, "rate": 20},
    {"min": 250000, "max": None, "rate": 30}
]
```

**Flat Tax Structure:**
```python
flat_tax_brackets = [
    {"min": 0, "max": None, "rate": 15}  # Single flat rate
]
```

**Graduated Structure with Exemption:**
```python
graduated_brackets = [
    {"min": 0, "max": 50000, "rate": 0},      # Tax exempt
    {"min": 50000, "max": 100000, "rate": 5},  # Starter rate
    {"min": 100000, "max": 200000, "rate": 10},
    {"min": 200000, "max": None, "rate": 20}
]
```

### Integration with Payroll:

**Payroll Tax Calculation:**
```python
def calculate_employee_tax(employee, gross_salary, pay_period):
    # Get applicable tax brackets
    tax_brackets = TaxBracket.objects.filter(
        company=employee.company,
        is_active=True,
        gender__in=[employee.gender, 'ALL'],
        effective_from__lte=pay_period.end_date
    ).filter(
        Q(effective_to__gte=pay_period.start_date) |
        Q(effective_to__isnull=True)
    ).order_by('min_amount')
    
    # Calculate tax
    total_tax = calculate_tax(gross_salary, tax_brackets)
    
    return total_tax
```

### Audit Trail:

**Logged Information:**
- All CRUD operations
- Status toggles
- Bulk creations (individual + summary)
- Filter parameters in queries
- Change tracking (old vs new values)

**Example Audit Log:**
```json
{
  "timestamp": "2025-11-26T14:30:00Z",
  "user": "hr.admin@company.com",
  "action": "CREATE",
  "model": "TaxBracket",
  "record_id": "42",
  "changes": {
    "company": 5,
    "bracket_name": "Middle Income",
    "min_amount": 50000,
    "max_amount": 100000,
    "tax_rate": 15.0,
    "gender": "ALL",
    "effective_from": "2025-01-01",
    "is_active": true
  }
}
```

### Performance Optimization:

**Query Optimization:**
```python
# Efficient bracket fetching
brackets = TaxBracket.objects.select_related('company').filter(
    company_id=company_id,
    is_active=True,
    gender__in=[employee_gender, 'ALL']
).order_by('min_amount')
```

**Caching Strategy:**
```python
# Cache tax brackets per company
cache_key = f'tax_brackets_company_{company_id}_gender_{gender}'
brackets = cache.get(cache_key)

if not brackets:
    brackets = list(TaxBracket.objects.filter(...))
    cache.set(cache_key, brackets, timeout=3600)  # 1 hour
```

### Error Handling:

**Common Errors:**

1. **Overlapping Brackets:**
```json
{
  "error": "Tax bracket range overlaps with existing bracket"
}
```

2. **Invalid Tax Rate:**
```json
{
  "error": "Tax rate must be between 0 and 100"
}
```

3. **Max Less Than Min:**
```json
{
  "error": "max_amount must be greater than min_amount"
}
```

4. **Invalid Effective Dates:**
```json
{
  "error": "effective_to must be after effective_from"
}
```

### Best Practices:

**Tax Bracket Design:**
1. Start with 0 tax exempt bracket
2. Ensure continuous coverage (no gaps)
3. Use null for top bracket max_amount
4. Order by min_amount consistently
5. Use clear, descriptive names

**Effective Date Management:**
1. Set effective_from to fiscal year start
2. Use effective_to for temporary brackets
3. Leave effective_to null for ongoing brackets
4. Plan transitions in advance
5. Test with historical dates

**Maintenance:**
1. Review brackets annually
2. Deactivate outdated brackets (don't delete)
3. Document rate changes
4. Maintain audit trail
5. Test calculations after updates

**Security:**
1. Restrict creation/updates to authorized users
2. Log all changes
3. Validate all inputs
4. Prevent deletion of active brackets
5. Check for payroll dependencies before deletion