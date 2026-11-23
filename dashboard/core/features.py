"""
Feature slugs used by the analytics workspace.

These are `manage_permissions.Feature.name` values. They live in one module
because the same slug is read in three places that must never drift: the
`@require_permission` decorator on a view, the `requires` tuple on a provider,
and the widget catalogue that decides whether a tab is offered at all.

Only ANALYTICS and APPROVAL_CENTER are new. Everything else already exists and
is reused, so a user who can reach a module can reach its dashboard tab without
anyone granting a second permission.
"""

# The employee workspace. Every employee holds this today -- it is what the old
# `/dashboards/analytics` page was gated on.
ANALYTICS = 'analytics'

# HR analytics. Existing slug, gated the old HR dashboard.
HR_DASHBOARD = 'hr-dashboard'

# New: the cross-module approval queue. Created by `sync_permissions` from the
# decorator registry on first run.
APPROVAL_CENTER = 'approval-center'

# The four workforce report hubs. `leave-reports` already existed -- it gated
# three older leave summary endpoints on action `generate` -- and is reused
# rather than duplicated; the other three were created from the menu tree by
# `sync_menu_features`, which is the only thing that can create an HRM Feature.
ATTENDANCE_REPORTS = 'attendance-reports'
LEAVE_REPORTS = 'leave-reports'
EMPLOYEE_REPORTS = 'employee-reports'
APPROVAL_REPORTS = 'approval-reports'

# Reused module slugs, for tabs whose data belongs to an existing module.
EMPLOYEE_HIERARCHY = 'employee-hierarchy'
PAYROLL_REPORTS = 'payroll-reports'
# The operator's grant, not the analyst's. The Payroll tab accepts either,
# because somebody who can open every run in a period can obviously see that
# period's total -- gating on the report feature alone would blank the tab for
# the person who actually runs payroll.
PAYROLL_RUN_MANAGEMENT = 'payroll-run-management'
PAY_PERIOD = 'pay-period'
LOAN_REPORTS = 'loan-reports'
SALARY_ADVANCE_REPORTS = 'salary-advance-reports'

# ERP-owned slugs. HRM does not serve their data, but it does own the permission
# registry, so the manifest needs the names to decide which ERP tabs to offer.
PF_DASHBOARD = 'pf-dashboard'
ACCOUNTING_REPORTS = 'accounting-reports'
# Treasury, gated separately from the report hub on purpose: somebody who may
# run a trial balance is not automatically somebody who may see which bank
# account the money is sitting in, or how much of it is restricted.
CASH_MANAGEMENT = 'cash-management'
BANK_RECONCILIATION = 'bank-reconciliation'
PROCUREMENT_REPORTS = 'procurement-reports'
# The procurement module's own page features, read by the procurement tab's
# work queue: it offers a count only to somebody who can act on it, and these are
# the grants the create and submit endpoints behind each count already check.
PURCHASE_ORDER = 'purchase-order'
COMPARATIVE_STATEMENT = 'comparative-statement'
GOODS_RECEIPT = 'manage-meterials-received'  # sic -- the real slug is misspelt
VENDOR_BILL = 'vendor-bill'
PAYMENT_MANAGEMENT = 'payment-management'
INVENTORY_REPORTS = 'inventory-reports'
# The sales report hub's feature, which also gates the sales tab: anyone who can
# run the report a widget summarises can see the widget.
SALES_REPORTS = 'sales-reports'
# The production report hub's feature, which gates the production tab the same way.
PRODUCTION_REPORTS = 'production-reports'
STOCK_ANALYTICS = 'stock-analytics'
WAREHOUSE_MANAGEMENT = 'warehouse-management'
# The inventory module's own page features, read by the inventory tab's work
# queue for the same reason as the procurement ones above: a count is offered
# only to somebody who holds the grant its create/submit endpoint checks.
MATERIAL_ISSUE = 'material-issue'
STOCK_TRANSFER = 'stock-transfer'
STOCK_ADJUSTMENT = 'stock-adjustment'
PHYSICAL_COUNT = 'physical-count'
QC_INSPECTION = 'qc-inspection'
OPENING_STOCK = 'opening-stock'
# `requisition-list`, the menu key, not `requisition`. ERP's requisition endpoints -- the
# analytics bundle this tab reads included -- used to name a second feature, `requisition`,
# that the menu never declared, so HRM created it under the ERP service root and the page
# and its own endpoints ended up on different features. They are consolidated on the menu
# key, and this tab is gated by the same grant that opens the page it drills into.
REQUISITION = 'requisition-list'
# The requisition ANALYTICS are gated on `requisition-list`; its reports carry their
# own `requisition-reports` x export, which is a separate grant -- so a reader
# of the tab is not automatically a downloader of the register.
REQUISITION_REPORTS = 'requisition-reports'
PROJECT_REPORTS = 'project-reports'

# Actions. `manage_permissions.constants.ACTION_LABELS` is the full vocabulary;
# these are the ones the workspace uses.
VIEW = 'view'
CREATE = 'create'
SUBMIT = 'submit'
EXPORT = 'export'
ANALYSIS = 'analysis'
REFRESH = 'refresh'
APPROVE = 'approve'
# The grant `PayrollRunViewSet.mark_as_paid` is gated on, and therefore what "may
# disburse payroll" means in this system. The payroll disbursement widget requires
# it rather than `view`, so the people who see who has and has not been paid are
# exactly the people who can do something about it -- reading it is one click from
# acting on it, and offering the insight to somebody who cannot act only teaches
# them the button is missing.
MARK_AS_PAY = 'mark-as-pay'
