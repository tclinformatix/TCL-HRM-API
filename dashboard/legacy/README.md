# Superseded dashboard implementations

Kept as `.py.bak` files so Python cannot import them and Django cannot autoload
them. This directory is **not** a second dashboard: it is a copy of what was
replaced, held until the replacement has been signed off, because this project
is not under version control and a delete would be final.

| File | Replaced by | Remove when |
|---|---|---|
| `hr_dashboard.py.bak` | `dashboard/providers/workforce.py`, `dashboard/core/periods.py`, `dashboard/core/attendance_math.py` | once the workspace has run for a release |
| `employee_dashboard.py.bak` | `dashboard/providers/self_service.py`, `dashboard/providers/calendar_events.py`, `HierarchyGraphBuilder` | once the workspace has run for a release |

Both were imported only by `dashboard/views/hr_dashboard_views.py` and
`dashboard/views/employee_dashboard_views.py`, whose action bodies are now 410s.
Nothing else imported either module.

## What was salvaged before they moved

Nothing here is lost work; the parts worth keeping were ported with their
reasoning intact and are cited at the top of their new homes:

- `_get_date_range`, `_get_period_description`, `_expand_recurring_holiday` →
  `dashboard/core/periods.py`
- `_gather_employee_calendar_events` → `dashboard/providers/calendar_events.py`

## What was deliberately not salvaged

- `_calculate_working_days_in_month` returned a hardcoded 22 when a company had
  no `AttendanceSettings`, and `days * 0.7` from a bare `except`. Both are
  inventions that silently changed every percentage on the page.
  `dashboard/core/attendance_math.py` counts days that were genuinely owed.
- The six hierarchy helpers supporting `employee-hierarchy-tree/` — an
  unbounded, cycle-unsafe recursion issuing one query per node per level.
  `HierarchyGraphBuilder` does it in one edge query with a traversal cap.
