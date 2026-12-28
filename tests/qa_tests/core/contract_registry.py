"""
Single Source of Truth: Backend vs. Frontend Contract Registry
for all 9 Business & Company entities across:
  - Backend:      `TCL-HRM-API` (`business_company/`)
  - Old Frontend: `nexora-hrm-frontend/TCL-HRM-SITE` (:3000)
  - New Frontend: `TCL-HRM-SITE-TEST` (:3001)

The tests pull routes, API prefixes, status codes, table columns,
mandatory (*) vs optional field parity, and RBAC permission keys from this registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class FieldSpec:
    api_field: str
    ui_labels: Tuple[str, ...]
    backend_required: bool
    frontend_required_star: bool
    max_length_backend: Optional[int] = None
    field_type: str = "text"  # text | textarea | dropdown | multiselect | number | switch | date
    placeholder_hints: Tuple[str, ...] = ()
    tab_name: Optional[str] = None


@dataclass(frozen=True)
class ModuleContract:
    code: str                            # e.g., "IND", "CMP", "LOC"
    name: str                            # Human-readable submodule name
    feature_key: str                     # Backend & Frontend RBAC permission key
    route: str                           # Frontend URL path
    nav_labels: Tuple[str, ...]          # Top Bar / Sidebar link label(s)
    page_headings: Tuple[str, ...]       # Accepted headings across Old & New FE
    api_prefix: str                      # Backend API prefix (no trailing slash)
    create_status_codes: Tuple[int, ...] # Expected HTTP status code(s) on POST /create/
    delete_status_codes: Tuple[int, ...] # Expected HTTP status code(s) on DELETE /{id}/delete/
    detail_api_suffix: Optional[str]     # "details" | "detail" | None
    fetch_requires_company_id: bool
    paginated_requires_flag: bool = False  # True for Designation (?paginated=true)
    has_filter_panel: bool = True
    has_details_page_or_modal: bool = True
    details_is_modal: bool = False
    details_optional_on_old: bool = False
    prefills_valid_defaults: bool = False
    table_card_titles: Tuple[str, ...] = ()
    expected_columns_old: Tuple[str, ...] = ()
    expected_columns_new: Tuple[str, ...] = ()
    clickable_columns: Tuple[str, ...] = ()
    search_placeholder_keywords: Tuple[str, ...] = ()
    create_button_labels: Tuple[str, ...] = ()
    create_modal_title: str = ""
    submit_button_labels: Tuple[str, ...] = ()
    row_actions_expected: Dict[str, str] = field(default_factory=dict)  # label -> permission action
    fields: Tuple[FieldSpec, ...] = ()


CONTRACTS: Dict[str, ModuleContract] = {
    "industry": ModuleContract(
        code="IND",
        name="Industry",
        feature_key="industry",
        route="/business-company/industry",
        nav_labels=("Industry",),
        page_headings=("Industry Management", "Industry"),
        api_prefix="/api/business_company/industry",
        create_status_codes=(200, 201),
        delete_status_codes=(200, 204),
        detail_api_suffix=None,
        fetch_requires_company_id=False,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=True,
        details_optional_on_old=True,
        table_card_titles=("Industry List", "All Records"),
        expected_columns_old=("Industry Name", "Type", "Description"),
        expected_columns_new=("Industry Name", "Industry Type", "Description"),
        clickable_columns=("Industry Name",),
        search_placeholder_keywords=("industry", "name"),
        create_button_labels=("Create Industry",),
        create_modal_title="Create Industry",
        submit_button_labels=("Create Industry",),
        row_actions_expected={
            "View Details": "view",
            "Edit": "update",
            "Record Audit History": "audit-view",
            "Delete": "delete",
        },
        fields=(
            FieldSpec("name", ("Industry Name",), backend_required=True, frontend_required_star=True, max_length_backend=100, field_type="text", placeholder_hints=("industry", "Information Technology")),
            FieldSpec("industry_type", ("Industry Type",), backend_required=False, frontend_required_star=True, max_length_backend=50, field_type="dropdown", placeholder_hints=("Select Industry Type",)),
            FieldSpec("description", ("Description",), backend_required=False, frontend_required_star=False, field_type="textarea", placeholder_hints=("description",)),
        ),
    ),
    "company": ModuleContract(
        code="CMP",
        name="Company",
        feature_key="company",
        route="/business-company/company",
        nav_labels=("Company",),
        page_headings=("Company Management", "Company"),
        api_prefix="/api/business_company/company",
        create_status_codes=(200, 201),
        delete_status_codes=(),  # DELETE disabled in backend
        detail_api_suffix="details",
        fetch_requires_company_id=False,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=False,
        prefills_valid_defaults=True,  # Old FE pre-fills From/To Company & SUBSIDIARY by design
        table_card_titles=("Company List", "Registered Companies", "All Records"),
        expected_columns_old=("Company Name", "Company Type", "Company Group", "Location", "Created At", "Status"),
        expected_columns_new=("Company Name", "Company Type", "Company Group", "Location", "Created At", "Status"),
        clickable_columns=("Company Name",),
        search_placeholder_keywords=("company", "name"),
        create_button_labels=("Create Company",),
        create_modal_title="Create Company",
        submit_button_labels=("Create Company",),
        row_actions_expected={
            "View Details": "view",
            "Record Audit History": "audit-view",
        },
        fields=(
            FieldSpec("name", ("Company Name",), backend_required=True, frontend_required_star=True, max_length_backend=255, field_type="text", placeholder_hints=("Tanvir", "company"), tab_name="General & Legal"),
            FieldSpec("legal_name", ("Legal Name",), backend_required=False, frontend_required_star=False, max_length_backend=255, field_type="text", tab_name="General & Legal"),
            FieldSpec("short_name", ("Short Name",), backend_required=False, frontend_required_star=False, max_length_backend=50, field_type="text", tab_name="General & Legal"),
            FieldSpec("employee_id_prefix", ("Employee ID Prefix",), backend_required=False, frontend_required_star=False, max_length_backend=10, field_type="text", tab_name="General & Legal"),
            FieldSpec("company_type", ("Company Type",), backend_required=False, frontend_required_star=True, max_length_backend=30, field_type="dropdown", tab_name="General & Legal"),
            FieldSpec("company_group", ("Company Group",), backend_required=False, frontend_required_star=False, field_type="dropdown", tab_name="General & Legal"),
            FieldSpec("status", ("Status",), backend_required=False, frontend_required_star=False, field_type="dropdown", tab_name="General & Legal"),
            FieldSpec("industries", ("Associated Industries",), backend_required=False, frontend_required_star=False, field_type="multiselect", tab_name="General & Legal"),
        ),
    ),
    "company_location": ModuleContract(
        code="LOC",
        name="Company Location",
        feature_key="company-location",
        route="/business-company/company-location",
        nav_labels=("Company Location",),
        page_headings=("Company Location Management", "Company Locations"),
        api_prefix="/api/business_company/company-location",
        create_status_codes=(200, 201),
        delete_status_codes=(200, 204),
        detail_api_suffix="details",
        fetch_requires_company_id=True,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=False,
        prefills_valid_defaults=True,  # Old FE pre-fills From/To Company & SUBSIDIARY by design
        table_card_titles=("Company Locations", "All Records"),
        expected_columns_old=("Location Code", "Location Name", "Short Name", "Location Type", "City & Country", "Contact", "Status"),
        expected_columns_new=("Location Code", "Location Name", "Short Name", "Location Type", "City & Country", "Contact", "Status"),
        clickable_columns=("Location Code", "Location Name"),
        search_placeholder_keywords=("location", "code"),
        create_button_labels=("Create Company Location", "Create Location"),
        create_modal_title="Create Company Location",
        submit_button_labels=("Create Location", "Create Company Location"),
        row_actions_expected={
            "View Details": "view",
            "Record Audit History": "audit-view",
        },
        fields=(
            FieldSpec("company", ("Affiliated Company", "Company"), backend_required=True, frontend_required_star=True, field_type="dropdown", tab_name="General Information"),
            FieldSpec("name", ("Location Name",), backend_required=True, frontend_required_star=True, max_length_backend=255, field_type="text", tab_name="General Information"),
            FieldSpec("short_name", ("Short Name",), backend_required=False, frontend_required_star=False, max_length_backend=10, field_type="text", tab_name="General Information"),
            FieldSpec("location_type", ("Location Type",), backend_required=False, frontend_required_star=True, max_length_backend=10, field_type="dropdown", tab_name="General Information"),
            FieldSpec("location_id_prefix", ("Location ID Prefix",), backend_required=False, frontend_required_star=True, field_type="number", tab_name="General Information"),
            FieldSpec("country", ("Country",), backend_required=True, frontend_required_star=True, field_type="dropdown", tab_name="Address & Contact"),
            FieldSpec("city", ("City",), backend_required=True, frontend_required_star=True, max_length_backend=100, field_type="dropdown", tab_name="Address & Contact"),
            FieldSpec("address_line1", ("Address Line 1",), backend_required=True, frontend_required_star=True, max_length_backend=255, field_type="text", tab_name="Address & Contact"),
            FieldSpec("email", ("Email Address",), backend_required=False, frontend_required_star=False, field_type="text", tab_name="Address & Contact"),
        ),
    ),
    "company_department_type": ModuleContract(
        code="DTYPE",
        name="Company Department Type",
        feature_key="company-department-type",
        route="/business-company/company-department-type",
        nav_labels=("Company Department Type",),
        page_headings=("Department Type Management", "Department Types"),
        api_prefix="/api/business_company/company-department-type",
        create_status_codes=(200, 201),
        delete_status_codes=(200, 204),
        detail_api_suffix=None,
        fetch_requires_company_id=True,
        has_filter_panel=True,
        has_details_page_or_modal=False,  # By design: Department Type uses inline Edit modal, no Details view
        details_is_modal=False,
        table_card_titles=("Department Types", "All Records"),
        expected_columns_old=("Department Type", "Description", "Created Date"),
        expected_columns_new=("Department Type", "Description", "Created Date"),
        clickable_columns=("Department Type",),
        search_placeholder_keywords=("department type",),
        create_button_labels=("Create Department Type",),
        create_modal_title="Create Department Type",
        submit_button_labels=("Create Department Type",),
        row_actions_expected={
            "Edit": "update",
            "Record Audit History": "audit-view",
            "Delete": "delete",
        },
        fields=(
            FieldSpec("company", ("Affiliated Company", "Company"), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("department_type", ("Department Type Name", "Department Type"), backend_required=True, frontend_required_star=True, max_length_backend=50, field_type="text"),
            FieldSpec("description", ("Description",), backend_required=False, frontend_required_star=False, field_type="textarea"),
        ),
    ),
    "company_department": ModuleContract(
        code="DEPT",
        name="Company Department",
        feature_key="company-department",
        route="/business-company/company-department",
        nav_labels=("Company Department",),
        page_headings=("Company Department Management", "Company Departments"),
        api_prefix="/api/business_company/company-department",
        create_status_codes=(200, 201),
        delete_status_codes=(200, 204),
        detail_api_suffix="details",
        fetch_requires_company_id=True,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=False,
        prefills_valid_defaults=True,  # Old FE pre-fills From/To Company & SUBSIDIARY by design
        table_card_titles=("Company Departments", "All Records"),
        expected_columns_old=("Code", "Department Name", "Prefix", "Location", "Parent Department", "Department Types", "Created At"),
        expected_columns_new=("Code", "Department Name", "Prefix", "Location", "Parent Department", "Department Types", "Created At"),
        clickable_columns=("Code", "Department Name"),
        search_placeholder_keywords=("department", "code"),
        create_button_labels=("Create Company Department", "Create Department"),
        create_modal_title="Create Company Department",
        submit_button_labels=("Create Department", "Create Company Department"),
        row_actions_expected={
            "View Details": "view",
            "Record Audit History": "audit-view",
        },
        fields=(
            FieldSpec("company", ("Affiliated Company", "Company"), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("name", ("Department Name",), backend_required=True, frontend_required_star=True, max_length_backend=100, field_type="text"),
            FieldSpec("department_id_prefix", ("Department ID Prefix",), backend_required=False, frontend_required_star=True, field_type="text"),
            FieldSpec("location", ("Location",), backend_required=False, frontend_required_star=False, field_type="dropdown"),
            FieldSpec("parent_department", ("Parent Department",), backend_required=False, frontend_required_star=False, field_type="dropdown"),
            FieldSpec("department_type", ("Department Types",), backend_required=True, frontend_required_star=True, field_type="multiselect"),
            FieldSpec("description", ("Description / Notes", "Description"), backend_required=False, frontend_required_star=False, field_type="textarea"),
        ),
    ),
    "designation": ModuleContract(
        code="DESIG",
        name="Designation",
        feature_key="designation",
        route="/business-company/designation",
        nav_labels=("Designation",),
        page_headings=("Company Designation Management", "Designations"),
        api_prefix="/api/business_company/company-designation",
        create_status_codes=(201,),
        delete_status_codes=(204, 200),
        detail_api_suffix="details",
        fetch_requires_company_id=True,
        paginated_requires_flag=True,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=False,
        prefills_valid_defaults=True,  # Old FE pre-fills From/To Company & SUBSIDIARY by design
        table_card_titles=("Company Designations", "All Records"),
        expected_columns_old=("Code", "Designation Title", "Weight", "Management", "Executive", "Employees", "Created At"),
        expected_columns_new=("Code", "Designation Title", "Weight", "Management", "Executive", "Employees", "Created At"),
        clickable_columns=("Code", "Designation Title"),
        search_placeholder_keywords=("designation", "title"),
        create_button_labels=("Create Company Designation", "Create Designation"),
        create_modal_title="Create Company Designation",
        submit_button_labels=("Create Designation", "Create Company Designation"),
        row_actions_expected={
            "View Details": "view",
            "Record Audit History": "audit-view",
        },
        fields=(
            FieldSpec("company", ("Company", "Affiliated Company"), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("title", ("Designation Title",), backend_required=True, frontend_required_star=True, max_length_backend=100, field_type="text"),
            FieldSpec("designation_weight", ("Hierarchy Weight",), backend_required=False, frontend_required_star=False, field_type="number"),
            FieldSpec("is_management", ("Management Role",), backend_required=False, frontend_required_star=False, field_type="switch"),
            FieldSpec("is_executive", ("Executive Role",), backend_required=False, frontend_required_star=False, field_type="switch"),
            FieldSpec("description", ("Description / Job Responsibilities", "Description"), backend_required=False, frontend_required_star=False, field_type="textarea"),
        ),
    ),
    "employee_id_settings": ModuleContract(
        code="EIDS",
        name="Employee ID Settings",
        feature_key="employee-id-settings",
        route="/business-company/employee-id-settings",
        nav_labels=("Employee ID Settings", "Employee Id Settings"),
        page_headings=("Employee ID Settings Management", "Employee ID Settings"),
        api_prefix="/api/business_company/company-employee-id-settings",
        create_status_codes=(201,),
        delete_status_codes=(200, 204),
        detail_api_suffix="details",
        fetch_requires_company_id=True,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=False,
        prefills_valid_defaults=True,  # Old FE pre-fills From/To Company & SUBSIDIARY by design
        table_card_titles=("Employee ID Formats & Sequence Rules", "All Records"),
        expected_columns_old=("Company", "ID Format Template", "Prefixes Enabled", "Length & Padding", "Start #", "Case Style", "Sample Preview", "Status"),
        expected_columns_new=("Company", "ID Format Template", "Prefixes Enabled", "Length & Padding", "Start #", "Case Style", "Sample Preview", "Status"),
        clickable_columns=("Company", "Sample Preview"),
        search_placeholder_keywords=("company", "format"),
        create_button_labels=("Create Employee ID Settings", "Create ID Settings"),
        create_modal_title="Create Employee ID Settings",
        submit_button_labels=("Create Settings", "Create Employee ID Settings"),
        row_actions_expected={
            "View Details": "view",
            "Analyze Sequence": "analysis",
            "Test Preview": "preview",
            "Generate Employee ID": "generate",
            "Record Audit History": "audit-view",
        },
        fields=(
            FieldSpec("company", ("Company", "Affiliated Company"), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("id_format", ("ID Format Template",), backend_required=False, frontend_required_star=True, max_length_backend=100, field_type="dropdown"),
            FieldSpec("id_length", ("Numeric Length (1 - 10)",), backend_required=False, frontend_required_star=False, field_type="number"),
            FieldSpec("starting_number", ("Starting Sequence Number", "Starting Number"), backend_required=False, frontend_required_star=False, field_type="number"),
            FieldSpec("separator", ("Separator (Optional)",), backend_required=False, frontend_required_star=False, max_length_backend=5, field_type="text"),
        ),
    ),
    "company_group": ModuleContract(
        code="CMPGRP",
        name="Company Group",
        feature_key="company-group",
        route="/business-company/company-group",
        nav_labels=("Company Group",),
        page_headings=("Company Groups", "Company Group"),
        api_prefix="/api/business_company/company-group",
        create_status_codes=(200, 201),
        delete_status_codes=(200, 204),
        detail_api_suffix="detail",  # NOTE: singular `/detail/` on backend!
        fetch_requires_company_id=False,
        has_filter_panel=False,
        has_details_page_or_modal=True,
        details_is_modal=False,
        table_card_titles=("Company Group List", "All Records"),
        expected_columns_old=("Group Name", "Headquarters", "Website", "Created At"),
        expected_columns_new=("Group Name", "Headquarters", "Website", "Created At"),
        clickable_columns=("Group Name",),
        search_placeholder_keywords=("group", "city"),
        create_button_labels=("Create Company Group",),
        create_modal_title="Create Company Group",
        submit_button_labels=("Create Company Group",),
        row_actions_expected={
            "View Details": "view",
            "Record Audit History": "audit-view",
            "Delete": "delete",
        },
        fields=(
            FieldSpec("name", ("Company Group Name",), backend_required=True, frontend_required_star=True, max_length_backend=255, field_type="text"),
            FieldSpec("website", ("Official Website", "Website"), backend_required=False, frontend_required_star=False, field_type="text"),
            FieldSpec("headquarters_country", ("Headquarters Country",), backend_required=False, frontend_required_star=False, field_type="dropdown"),
            FieldSpec("headquarters_city", ("Headquarters City",), backend_required=False, frontend_required_star=False, max_length_backend=100, field_type="dropdown"),
            FieldSpec("description", ("Group Description", "Description"), backend_required=False, frontend_required_star=False, field_type="textarea"),
        ),
    ),
    "company_relationship": ModuleContract(
        code="CMPREL",
        name="Company Relationship",
        feature_key="company-relationship",
        route="/business-company/company-relationship",
        nav_labels=("Company Relationship",),
        page_headings=("Company Relationships Management", "Company Relationships"),
        api_prefix="/api/business_company/company-relationship",
        create_status_codes=(201,),
        delete_status_codes=(200, 204),
        detail_api_suffix="details",
        fetch_requires_company_id=False,
        has_filter_panel=True,
        has_details_page_or_modal=True,
        details_is_modal=False,
        prefills_valid_defaults=True,  # Old FE pre-fills From/To Company & SUBSIDIARY by design
        table_card_titles=("Inter-Company Relationships", "All Records"),
        expected_columns_old=("From Company (Source)", "Relationship Type", "To Company (Target)", "Ownership %", "Effective Period", "Status"),
        expected_columns_new=("From Company (Source)", "Relationship Type", "To Company (Target)", "Ownership %", "Effective Period", "Status"),
        clickable_columns=("From Company (Source)",),
        search_placeholder_keywords=("company", "relationship"),
        create_button_labels=("Create Company Relationship", "Create Relationship"),
        create_modal_title="Create Company Relationship",
        submit_button_labels=("Create Relationship", "Create Company Relationship"),
        row_actions_expected={
            "View Details": "view",
            "Edit": "update",
            "Record Audit History": "audit-view",
        },
        fields=(
            FieldSpec("from_company", ("From Company (Source)",), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("to_company", ("To Company (Target)",), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("relationship_type", ("Relationship Type",), backend_required=True, frontend_required_star=True, field_type="dropdown"),
            FieldSpec("ownership_percentage", ("Ownership Percentage (%)", "Ownership Percentage (%) (Optional)"), backend_required=False, frontend_required_star=False, field_type="number"),
            FieldSpec("start_date", ("Effective Start Date (Optional)", "Start Date"), backend_required=False, frontend_required_star=False, field_type="date"),
            FieldSpec("end_date", ("Effective End Date (Optional)", "End Date"), backend_required=False, frontend_required_star=False, field_type="date"),
            FieldSpec("description", ("Description / Agreement Terms (Optional)", "Relationship Notes / Agreement Details"), backend_required=False, frontend_required_star=False, field_type="textarea"),
        ),
    ),
}
