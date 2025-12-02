# Bonus Management Utility Classes Documentation

## Overview
Collection of utility classes and helper functions supporting bonus management functionality including filtering, pagination, reporting, bulk operations, validation, export utilities, and calculation engines. These classes provide reusable business logic for bonus type and bonus record management.

---

## Utility Classes

---

### 1. StandardResultsSetPagination

**Purpose:** Standard pagination class for bonus management API endpoints.

**Configuration:**
- `page_size`: 20 (default items per page)
- `page_size_query_param`: 'page_size' (allows client to specify page size)
- `max_page_size`: 100 (maximum items per page)

**Response Format:**
```json
{
  "links": {
    "next": "string (URL to next page or null)",
    "previous": "string (URL to previous page or null)"
  },
  "count": "integer (total items)",
  "total_pages": "integer",
  "current_page": "integer",
  "page_size": "integer",
  "results": []
}
```

**Usage in ViewSet:**
```python
class BonusRecordViewSet(viewsets.ViewSet):
    pagination_class = StandardResultsSetPagination
```

**Query Parameters:**
```
GET /bonus-records/?page=2&page_size=50
```

**Notes:**
- Extends Django REST Framework's PageNumberPagination
- Provides enhanced response with pagination metadata
- Client can control page size within limits

---

### 2. BonusTypeFilter

**Purpose:** Django-filter FilterSet for BonusType model with comprehensive filtering capabilities.

**Available Filters:**

**Basic Filters:**
- `company`: Filter by company ID (exact match)
- `company_name`: Filter by company name (case-insensitive contains)
- `bonus_name`: Filter by bonus name (case-insensitive contains)
- `bonus_code`: Filter by bonus code (case-insensitive contains)
- `calculation_type`: Filter by calculation type (exact match from choices)
- `is_active`: Filter by active status (boolean)
- `is_taxable`: Filter by taxable status (boolean)

**Range Filters:**
- `default_amount_min`: Minimum default amount (>=)
- `default_amount_max`: Maximum default amount (<=)

**Date Filters:**
- `created_after`: Created on or after date (>=)
- `created_before`: Created on or before date (<=)

**Search Filter:**
- `search`: Multi-field search across bonus_name, bonus_code, description, company name

**Usage Examples:**

**Filter by Company:**
```
GET /bonus-types/?company=5
```

**Filter Active Bonuses:**
```
GET /bonus-types/?is_active=true
```

**Amount Range:**
```
GET /bonus-types/?default_amount_min=1000&default_amount_max=5000
```

**Multi-field Search:**
```
GET /bonus-types/?search=performance
```

**Combined Filters:**
```
GET /bonus-types/?company=5&is_active=true&calculation_type=PERCENTAGE
```

**Usage in ViewSet:**
```python
class BonusTypeViewSet(viewsets.ViewSet):
    filterset_class = BonusTypeFilter
    
    def list(self, request):
        queryset = BonusType.objects.all()
        filterset = BonusTypeFilter(request.GET, queryset=queryset)
        return Response(filterset.qs)
```

**Notes:**
- Uses django-filters library
- Supports case-insensitive searches
- Multi-field search implementation in filter_search method

---

### 3. BonusRecordFilter

**Purpose:** Django-filter FilterSet for BonusRecord model with extensive filtering options.

**Available Filters:**

**Employee Filters:**
- `employee`: Filter by employee ID (exact match)
- `employee_id`: Filter by employee_id field (exact match)
- `employee_name`: Filter by employee name (custom method, searches first/middle/last names)

**Bonus Type Filters:**
- `bonus_type`: Filter by bonus type ID (exact match)
- `bonus_type_name`: Filter by bonus type name (case-insensitive contains)

**Company Filters:**
- `company`: Filter by company ID (through bonus_type)
- `company_name`: Filter by company name (case-insensitive contains)

**Department Filters:**
- `department`: Filter by department ID
- `department_name`: Filter by department name (case-insensitive contains)

**Other Filters:**
- `pay_period`: Filter by pay period ID
- `status`: Filter by status (exact match from choices)
- `status_in`: Filter by multiple statuses (comma-separated)
- `approved_by`: Filter by approver ID
- `approved_by_id`: Filter by approver employee_id

**Amount Range Filters:**
- `bonus_amount_min`: Minimum bonus amount (>=)
- `bonus_amount_max`: Maximum bonus amount (<=)

**Date Filters:**
- `bonus_date_after`: Bonus date on or after (>=)
- `bonus_date_before`: Bonus date on or before (<=)
- `created_after`: Created on or after (>=)
- `created_before`: Created on or before (<=)
- `approved_after`: Approved on or after (>=)
- `approved_before`: Approved on or before (<=)

**Search Filter:**
- `search`: Multi-field search across employee ID, names, bonus type, remarks

**Custom Filter Methods:**

**filter_employee_name:**
```python
def filter_employee_name(self, queryset, name, value):
    return queryset.filter(
        Q(employee__employee_first_name__icontains=value) |
        Q(employee__employee_middle_name__icontains=value) |
        Q(employee__employee_last_name__icontains=value)
    )
```

**filter_status_in:**
```python
# Usage: ?status_in=PENDING,APPROVED
def filter_status_in(self, queryset, name, value):
    statuses = [status.strip() for status in value.split(',')]
    return queryset.filter(status__in=statuses)
```

**Usage Examples:**

**Filter by Employee:**
```
GET /bonus-records/?employee_id=EMP001
```

**Filter by Date Range:**
```
GET /bonus-records/?bonus_date_after=2024-01-01&bonus_date_before=2024-12-31
```

**Filter by Multiple Statuses:**
```
GET /bonus-records/?status_in=PENDING,APPROVED
```

**Department and Status:**
```
GET /bonus-records/?department=5&status=PAID
```

**Search:**
```
GET /bonus-records/?search=annual
```

**Notes:**
- Supports complex filtering across related models
- Custom methods for specialized filtering
- Comma-separated multiple value support

---

### 4. BonusReportGenerator

**Purpose:** Utility class for generating various bonus reports and analytics.

**Static Methods:**

#### 4.1 get_bonus_summary_by_company

**Signature:**
```python
@staticmethod
def get_bonus_summary_by_company(company_id=None, start_date=None, end_date=None)
```

**Returns:**
```python
{
    'total_bonuses': int,
    'total_amount': Decimal,
    'average_bonus': Decimal,
    'pending_count': int,
    'approved_count': int,
    'paid_count': int,
    'rejected_count': int,
    'pending_amount': Decimal,
    'approved_amount': Decimal,
    'paid_amount': Decimal
}
```

**Usage:**
```python
summary = BonusReportGenerator.get_bonus_summary_by_company(
    company_id=5,
    start_date=date(2024, 1, 1),
    end_date=date(2024, 12, 31)
)
```

**Notes:**
- Aggregates bonus data by status
- Handles None values (converts to 0)
- Optional date range filtering

---

#### 4.2 get_bonus_summary_by_department

**Signature:**
```python
@staticmethod
def get_bonus_summary_by_department(company_id=None, start_date=None, end_date=None)
```

**Returns:**
```python
[
    {
        'department_name': str,
        'total_bonuses': int,
        'total_amount': Decimal,
        'average_bonus': Decimal,
        'pending_count': int,
        'approved_count': int,
        'paid_count': int
    }
]
```

**Usage:**
```python
dept_summary = BonusReportGenerator.get_bonus_summary_by_department(
    company_id=5,
    start_date=date(2024, 1, 1)
)
```

**Notes:**
- Groups by department
- Ordered by total_amount (descending)
- Uses select_related for optimization

---

#### 4.3 get_bonus_summary_by_employee

**Signature:**
```python
@staticmethod
def get_bonus_summary_by_employee(company_id=None, start_date=None, end_date=None)
```

**Returns:**
```python
[
    {
        'employee__employee_id': str,
        'employee__employee_first_name': str,
        'employee__employee_last_name': str,
        'total_bonuses': int,
        'total_amount': Decimal,
        'average_bonus': Decimal,
        'pending_count': int,
        'approved_count': int,
        'paid_count': int
    }
]
```

**Usage:**
```python
emp_summary = BonusReportGenerator.get_bonus_summary_by_employee(
    company_id=5,
    end_date=date.today()
)
```

**Notes:**
- Ordered by total_amount (descending)
- Useful for identifying top bonus recipients

---

#### 4.4 get_bonus_trends

**Signature:**
```python
@staticmethod
def get_bonus_trends(company_id=None, period='month')
```

**Parameters:**
- `period`: 'month', 'quarter', or 'year'

**Returns:**
```python
[
    {
        'period': datetime,
        'total_bonuses': int,
        'total_amount': Decimal,
        'average_bonus': Decimal
    }
]
```

**Usage:**
```python
# Monthly trends
monthly_trends = BonusReportGenerator.get_bonus_trends(
    company_id=5,
    period='month'
)

# Quarterly trends
quarterly_trends = BonusReportGenerator.get_bonus_trends(
    company_id=5,
    period='quarter'
)
```

**Notes:**
- Uses Django's TruncMonth, TruncQuarter, TruncYear
- Ordered by period chronologically
- Useful for trend analysis and visualization

---

#### 4.5 get_bonus_analytics

**Signature:**
```python
@staticmethod
def get_bonus_analytics(company_id=None, year=None)
```

**Returns:**
```python
{
    'overall_stats': {
        'total_bonuses': int,
        'total_amount': Decimal,
        'average_bonus': Decimal,
        'min_bonus': Decimal,
        'max_bonus': Decimal
    },
    'status_distribution': [
        {'status': str, 'count': int, 'total_amount': Decimal}
    ],
    'top_bonus_types': [
        {'bonus_type__bonus_name': str, 'count': int, 'total_amount': Decimal}
    ],
    'top_departments': [
        {'employee__employee_department__name': str, 'count': int, 'total_amount': Decimal}
    ]
}
```

**Usage:**
```python
analytics = BonusReportGenerator.get_bonus_analytics(
    company_id=5,
    year=2024
)
```

**Notes:**
- Comprehensive analytics in single method
- Top 10 bonus types and departments
- Useful for dashboard and reporting

---

### 5. BonusBulkOperations

**Purpose:** Utility class for performing bulk operations on bonus records.

**Static Methods:**

#### 5.1 bulk_approve

**Signature:**
```python
@staticmethod
def bulk_approve(bonus_record_ids, approved_by, remarks=None)
```

**Parameters:**
- `bonus_record_ids`: List of bonus record IDs
- `approved_by`: EmployeeBasicInformation object (approver)
- `remarks`: Optional approval remarks

**Returns:** `int` (count of updated records)

**Behavior:**
- Only updates records with status='PENDING'
- Sets status='APPROVED'
- Records approved_by and approved_at
- Updates remarks if provided

**Usage:**
```python
updated_count = BonusBulkOperations.bulk_approve(
    bonus_record_ids=[1, 2, 3, 5],
    approved_by=approver_employee,
    remarks="Approved for Q4 2024"
)
```

---

#### 5.2 bulk_reject

**Signature:**
```python
@staticmethod
def bulk_reject(bonus_record_ids, approved_by, remarks=None)
```

**Similar to bulk_approve** but sets status='REJECTED'

---

#### 5.3 bulk_mark_as_paid

**Signature:**
```python
@staticmethod
def bulk_mark_as_paid(bonus_record_ids)
```

**Behavior:**
- Only updates records with status='APPROVED'
- Sets status='PAID'

**Usage:**
```python
paid_count = BonusBulkOperations.bulk_mark_as_paid([1, 2, 3])
```

---

#### 5.4 bulk_update_bonus_amount

**Signature:**
```python
@staticmethod
def bulk_update_bonus_amount(bonus_record_ids, new_amount)
```

**Behavior:**
- Only updates PENDING records
- Updates bonus_amount to new_amount

**Usage:**
```python
updated = BonusBulkOperations.bulk_update_bonus_amount(
    bonus_record_ids=[1, 2, 3],
    new_amount=Decimal('5000.00')
)
```

---

#### 5.5 bulk_update_bonus_date

**Signature:**
```python
@staticmethod
def bulk_update_bonus_date(bonus_record_ids, new_date)
```

**Behavior:**
- Only updates PENDING records
- Updates bonus_date

---

#### 5.6 bulk_delete_pending

**Signature:**
```python
@staticmethod
def bulk_delete_pending(bonus_record_ids)
```

**Behavior:**
- Only deletes PENDING records
- Permanent deletion

**Returns:** `int` (count of deleted records)

**Notes:**
- All bulk operations are database-efficient (single query)
- Status restrictions prevent unintended modifications
- Return counts for confirmation

---

### 6. BonusValidationUtils

**Purpose:** Utility class for bonus eligibility and amount validation.

**Static Methods:**

#### 6.1 validate_bonus_eligibility

**Signature:**
```python
@staticmethod
def validate_bonus_eligibility(employee, bonus_type, bonus_date)
```

**Returns:** `list` of error messages (empty if valid)

**Validation Rules:**
1. Employee and bonus type must belong to same company
2. Bonus type must be active
3. Employee must be active
4. Bonus date cannot be in future
5. Employee must have minimum 90 days tenure

**Usage:**
```python
errors = BonusValidationUtils.validate_bonus_eligibility(
    employee=emp_obj,
    bonus_type=bonus_type_obj,
    bonus_date=date.today()
)

if errors:
    return Response({'errors': errors}, status=400)
```

---

#### 6.2 calculate_bonus_amount

**Signature:**
```python
@staticmethod
def calculate_bonus_amount(employee, bonus_type, base_amount=None)
```

**Calculation Logic:**

**FIXED:**
```python
return base_amount or bonus_type.default_amount
```

**PERCENTAGE:**
```python
employee_salary = employee.current_salary  # Needs implementation
percentage = base_amount or bonus_type.default_amount
return (employee_salary * percentage) / 100
```

**PERFORMANCE:**
```python
performance_rating = employee.performance_rating  # Needs implementation
base = base_amount or bonus_type.default_amount
return base * performance_rating
```

**VARIABLE:**
```python
return base_amount or bonus_type.default_amount
```

**Usage:**
```python
bonus_amount = BonusValidationUtils.calculate_bonus_amount(
    employee=emp_obj,
    bonus_type=bonus_type_obj,
    base_amount=Decimal('10000')
)
```

**Notes:**
- Requires integration with salary and performance systems
- Falls back to default_amount if calculation fails

---

#### 6.3 validate_bonus_amount

**Signature:**
```python
@staticmethod
def validate_bonus_amount(amount, bonus_type, employee=None)
```

**Returns:** `list` of error messages

**Validation Rules:**
1. Amount must be > 0
2. Amount cannot exceed 100,000 (configurable)
3. For PERCENTAGE type: cannot exceed 100%
4. For employee: amount must be reasonable for designation

**Usage:**
```python
errors = BonusValidationUtils.validate_bonus_amount(
    amount=Decimal('50000'),
    bonus_type=bonus_type_obj,
    employee=emp_obj
)
```

---

#### 6.4 check_duplicate_bonus

**Signature:**
```python
@staticmethod
def check_duplicate_bonus(employee, bonus_type, bonus_date, exclude_id=None)
```

**Returns:** `boolean` (True if duplicate exists)

**Logic:**
- Checks for same bonus_type within ±6 months of bonus_date
- Only considers PENDING, APPROVED, or PAID statuses
- Can exclude specific record ID (for updates)

**Usage:**
```python
is_duplicate = BonusValidationUtils.check_duplicate_bonus(
    employee=emp_obj,
    bonus_type=bonus_type_obj,
    bonus_date=date.today()
)

if is_duplicate:
    return Response({'error': 'Duplicate bonus detected'}, status=400)
```

---

### 7. BonusExportUtils

**Purpose:** Utility class for exporting bonus data in various formats.

**Static Methods:**

#### 7.1 export_bonus_records_csv

**Signature:**
```python
@staticmethod
def export_bonus_records_csv(queryset, filename=None)
```

**Returns:** `HttpResponse` with CSV file

**CSV Columns:**
- Employee ID
- Employee Name
- Department
- Bonus Type
- Bonus Amount
- Bonus Date
- Status
- Approved By
- Approved Date
- Remarks
- Created Date

**Usage:**
```python
queryset = BonusRecord.objects.filter(status='PAID')
response = BonusExportUtils.export_bonus_records_csv(
    queryset=queryset,
    filename='paid_bonuses_2024.csv'
)
return response
```

**Notes:**
- Uses select_related for optimization
- Formats dates consistently
- Handles None values gracefully

---

#### 7.2 export_bonus_summary_excel

**Signature:**
```python
@staticmethod
def export_bonus_summary_excel(summary_data, filename=None)
```

**Parameters:**
- `summary_data`: Dictionary of summary statistics

**Returns:** `HttpResponse` with Excel file

**Usage:**
```python
summary = BonusReportGenerator.get_bonus_summary_by_company(company_id=5)
response = BonusExportUtils.export_bonus_summary_excel(
    summary_data=summary,
    filename='bonus_summary_2024.xlsx'
)
return response
```

**Requirements:**
- Requires openpyxl library
- Raises ImportError if not installed

---

### 8. BonusCalculationEngine

**Purpose:** Advanced bonus calculation engine with specialized calculation methods.

**Static Methods:**

#### 8.1 calculate_performance_bonus

**Signature:**
```python
@staticmethod
def calculate_performance_bonus(employee, performance_score, base_amount)
```

**Performance Multipliers:**
```python
{
    0: 0.0,    # No bonus
    1: 0.5,    # 50% of base
    2: 0.7,    # 70% of base
    3: 1.0,    # 100% of base (meets expectations)
    4: 1.3,    # 130% of base (exceeds expectations)
    5: 1.5     # 150% of base (outstanding)
}
```

**Usage:**
```python
bonus = BonusCalculationEngine.calculate_performance_bonus(
    employee=emp_obj,
    performance_score=4,  # Exceeds expectations
    base_amount=Decimal('10000')
)
# Returns: 13000.00
```

---

#### 8.2 calculate_tenure_bonus

**Signature:**
```python
@staticmethod
def calculate_tenure_bonus(employee, base_amount)
```

**Tenure Multipliers:**
```python
< 1 year:   0.8x
1-3 years:  1.0x
3-5 years:  1.2x
5-10 years: 1.5x
10+ years:  2.0x
```

**Usage:**
```python
bonus = BonusCalculationEngine.calculate_tenure_bonus(
    employee=emp_obj,  # 7 years tenure
    base_amount=Decimal('10000')
)
# Returns: 15000.00
```

---

#### 8.3 calculate_department_bonus

**Signature:**
```python
@staticmethod
def calculate_department_bonus(employee, base_amount, department_performance=1.0)
```

**Parameters:**
- `department_performance`: 0.5 to 2.0 (default: 1.0)

**Usage:**
```python
bonus = BonusCalculationEngine.calculate_department_bonus(
    employee=emp_obj,
    base_amount=Decimal('10000'),
    department_performance=1.3  # Department performed well
)
# Returns: 13000.00
```

---

#### 8.4 calculate_prorated_bonus

**Signature:**
```python
@staticmethod
def calculate_prorated_bonus(base_amount, start_date, end_date, employee_join_date)
```

**Logic:**
- Calculates bonus based on working days during bonus period
- If employee joined after bonus period: returns 0
- Prorates based on actual working days

**Example:**
```python
# Bonus period: Jan 1 - Dec 31 (365 days)
# Employee joined: Jul 1
# Working days: 184 days
# Proration: 184/365 = 0.504

bonus = BonusCalculationEngine.calculate_prorated_bonus(
    base_amount=Decimal('10000'),
    start_date=date(2024, 1, 1),
    end_date=date(2024, 12, 31),
    employee_join_date=date(2024, 7, 1)
)
# Returns: 5040.00
```

**Usage:**
```python
prorated = BonusCalculationEngine.calculate_prorated_bonus(
    base_amount=Decimal('20000'),
    start_date=date(2024, 1, 1),
    end_date=date(2024, 12, 31),
    employee_join_date=employee.employee_joining_date
)
```

---

## Integration Examples

### Example 1: ViewSet with Filtering and Pagination
```python
class BonusRecordViewSet(viewsets.ViewSet):
    pagination_class = StandardResultsSetPagination
    filterset_class = BonusRecordFilter
    
    def list(self, request):
        queryset = BonusRecord.objects.all()
        
        # Apply filters
        filterset = BonusRecordFilter(request.GET, queryset=queryset)
        filtered_qs = filterset.qs
        
        # Paginate
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(filtered_qs, request)
        
        serializer = BonusRecordSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)
```

### Example 2: Bonus Approval with Validation
```python
def approve_bonus(request, bonus_id):
    bonus = get_object_or_404(BonusRecord, id=bonus_id)
    
    # Validate eligibility
    errors = BonusValidationUtils.validate_bonus_eligibility(
        employee=bonus.employee,
        bonus_type=bonus.bonus_type,
        bonus_date=bonus.bonus_date
    )
    
    if errors:
        return Response({'errors': errors}, status=400)
    
    # Validate amount
    amount_errors = BonusValidationUtils.validate_bonus_amount(
        amount=bonus.bonus_amount,
        bonus_type=bonus.bonus_type,
        employee=bonus.employee
    )
    
    if amount_errors:
        return Response({'errors': amount_errors}, status=400)
    
    # Approve
    bonus.status = 'APPROVED'
    bonus.approved_by = request.user.employee
    bonus.approved_at = timezone.now()
    bonus.save()
    
    return Response({'message': 'Bonus approved successfully'})
```

### Example 3: Generate and Export Report
```python
def export_department_report(request, company_id):
    # Generate report
    dept_summary = BonusReportGenerator.get_bonus_summary_by_department(
        company_id=company_id,
        start_date=date(2024, 1, 1),
        end_date=date(2024, 12, 31)
    )
    
    # Export to Excel
    summary_dict = {
        'Department Reports': dept_summary
    }
    
    response = BonusExportUtils.export_bonus_summary_excel(
        summary_data=summary_dict,
        filename=f'department_bonus_report_{company_id}_2024.xlsx'
    )
    
    return response
```

### Example 4: Bulk Operations
```python
def bulk_approve_bonuses(request):
    bonus_ids = request.data.get('bonus_ids', [])
    approver = request.user.employee
    remarks = request.data.get('remarks', '')
    
    # Bulk approve
    updated_count = BonusBulkOperations.bulk_approve(
        bonus_record_ids=bonus_ids,
        approved_by=approver,
        remarks=remarks
    )
    
    return Response({
        'message': f'Approved {updated_count} bonus records',
        'updated_count': updated_count
    })
```

### Example 5: Calculate Bonus with Multiple Factors
```python
def calculate_employee_bonus(employee, base_amount):
    # Calculate performance bonus
    performance_bonus = BonusCalculationEngine.calculate_performance_bonus(
        employee=employee,
        performance_score=employee.performance_score,
        base_amount=base_amount
    )
    
    # Apply tenure multiplier
    final_bonus = BonusCalculationEngine.calculate_tenure_bonus(
        employee=employee,
        base_amount=performance_bonus
    )
    
    # Prorate if joined mid-year
    prorated_bonus = BonusCalculationEngine.calculate_prorated_bonus(
        base_amount=final_bonus,
        start_date=date(2024, 1, 1),
        end_date=date(2024, 12, 31),
        employee_join_date=employee.employee_joining_date
    )
    
    return prorated_bonus
```

---

## Notes

- All utility classes use static methods (no instance required)
- Database operations are optimized with select_related/prefetch_related
- Error handling and validation built into helper methods
- Export utilities support common formats (CSV, Excel)
- Calculation engine provides flexible bonus computation
- Filters support complex query combinations
- Bulk operations are database-efficient (single queries)