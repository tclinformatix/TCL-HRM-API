"""
Live Backend API Contract Suite — Mess Fooding & Core HR (Documents + Notices)
Django Apps: `mess_fooding` (`/api/mess-fooding/`) and `core_hr` (`/api/core_hr/`).
"""

from __future__ import annotations

import pytest

from api.helpers import (
    api_case,
    assert_collection_response,
    assert_empty_create_rejected,
    assert_json_ok,
    assert_unauthenticated_blocked,
    company_id_of,
)

MESS_BASE = "/api/mess-fooding"
CORE_BASE = "/api/core_hr"

MESS_LIST_ENDPOINTS = [
    ("mess-fooding", f"{MESS_BASE}/mess-fooding/list/"),
    ("mess-fooding-header", f"{MESS_BASE}/mess-fooding-header/list/"),
    ("mess-fooding-credited", f"{MESS_BASE}/mess-fooding-credited/list/"),
    ("mess-fooding-debited", f"{MESS_BASE}/mess-fooding-debited/list/"),
]

MESS_CREATE_ENDPOINTS = [
    ("mess-fooding-create", f"{MESS_BASE}/mess-fooding/create/"),
    ("mess-fooding-header-create", f"{MESS_BASE}/mess-fooding-header/create/"),
    ("mess-fooding-credited-create", f"{MESS_BASE}/mess-fooding-credited/create/"),
    ("mess-fooding-debited-create", f"{MESS_BASE}/mess-fooding-debited/create/"),
]

CORE_HR_LIST_ENDPOINTS = [
    pytest.param(
        "document-category",
        f"{CORE_BASE}/document-category/fetch-all-document-category/",
        marks=pytest.mark.xfail(
            strict=False,  # the list only fails once a category exists
            reason=(
                "PRODUCT BUG (TCL-HRM-API): DocumentCategorySerializer references invalid field "
                "`document_description` on model `DocumentCategory` -> HTTP 500."
            ),
        ),
        id="document-category",
    ),
    pytest.param(
        "document-type",
        f"{CORE_BASE}/document-type/fetch-all-document-type/",
        marks=pytest.mark.xfail(
            strict=True,
            reason=(
                "PRODUCT BUG (TCL-HRM-API): DocumentTypeViewset uses invalid select_related "
                "`request_document_type` (only `document_category` exists) -> HTTP 500."
            ),
        ),
        id="document-type",
    ),
    ("document-request", f"{CORE_BASE}/document-request/fetch-all-document-request/"),
    ("document-recieved", f"{CORE_BASE}/document-recieved/fetch-all-documents-recieved/"),
    ("document-generations", f"{CORE_BASE}/document-generations/get_all_generated_documents/"),
    ("notices-all", f"{CORE_BASE}/notices/fetch-all/"),
    ("notices-my", f"{CORE_BASE}/notices/my-notices/"),
    ("notices-statistics", f"{CORE_BASE}/notices/statistics/"),
]

CORE_HR_UNAUTH_ENDPOINTS = [
    ("document-category", f"{CORE_BASE}/document-category/fetch-all-document-category/"),
    ("document-type", f"{CORE_BASE}/document-type/fetch-all-document-type/"),
    ("document-request", f"{CORE_BASE}/document-request/fetch-all-document-request/"),
    ("document-recieved", f"{CORE_BASE}/document-recieved/fetch-all-documents-recieved/"),
    ("document-generations", f"{CORE_BASE}/document-generations/get_all_generated_documents/"),
    ("notices-all", f"{CORE_BASE}/notices/fetch-all/"),
    ("notices-my", f"{CORE_BASE}/notices/my-notices/"),
    ("notices-statistics", f"{CORE_BASE}/notices/statistics/"),
]

CORE_HR_CREATE_ENDPOINTS = [
    pytest.param(
        "document-category-create",
        f"{CORE_BASE}/document-category/create-document-category/",
        marks=pytest.mark.xfail(
            strict=True,
            reason=(
                "PRODUCT BUG (TCL-HRM-API): POST /api/core_hr/document-category/create-document-category/ "
                "crashes with unhandled HTTP 500 due to broken DocumentCategorySerializer."
            ),
        ),
        id="document-category-create",
    ),
    ("document-type-create", f"{CORE_BASE}/document-type/create-document-type/"),
    ("document-request-create", f"{CORE_BASE}/document-request/create-document-request/"),
    ("notice-create", f"{CORE_BASE}/notices/create/"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-MESS-B-001",
    "Mess Fooding & Core HR endpoints reject unauthenticated requests",
    "Mess Fooding & Core HR",
    "Auth Guard",
    f"GET {MESS_BASE}/* & {CORE_BASE}/*",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize(
    "name,path",
    MESS_LIST_ENDPOINTS + CORE_HR_UNAUTH_ENDPOINTS,
    ids=[e[0] for e in MESS_LIST_ENDPOINTS + CORE_HR_UNAUTH_ENDPOINTS],
)
def test_mess_and_core_hr_unauthenticated_blocked(anon_api, name, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-MESS-B-002",
    "Mess Fooding list & summary endpoints return valid collections",
    "Mess Fooding",
    "List Contracts",
    f"GET {MESS_BASE}/*/list/",
    "HTTP 200 valid list/paginated JSON envelope.",
)
@pytest.mark.parametrize("name,path", MESS_LIST_ENDPOINTS, ids=[e[0] for e in MESS_LIST_ENDPOINTS])
def test_mess_fooding_lists(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, path, params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-MESS-B-003",
    "Mess Fooding create endpoints reject empty payloads with HTTP 400",
    "Mess Fooding",
    "Validation Guards",
    f"POST {MESS_BASE}/*/create/",
    "HTTP 400/422 validation rejection; never creates blank mess records.",
)
@pytest.mark.parametrize("name,path", MESS_CREATE_ENDPOINTS, ids=[e[0] for e in MESS_CREATE_ENDPOINTS])
def test_mess_fooding_empty_create_rejected(hr_api, name, path):
    assert_empty_create_rejected(hr_api, path)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-CHR-B-001",
    "Core HR document & notice endpoints return valid JSON without 5xx crashes",
    "Core HR",
    "Documents & Notices",
    f"GET {CORE_BASE}/*",
    "HTTP 200 valid JSON response across document categories, types, requests, generations & notices.",
)
@pytest.mark.parametrize(
    "name,path",
    CORE_HR_LIST_ENDPOINTS,
    ids=[e.id if hasattr(e, "id") else e[0] for e in CORE_HR_LIST_ENDPOINTS],
)
def test_core_hr_lists(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 400, 403))


@pytest.mark.api
@api_case(
    "API-CHR-B-002",
    "Core HR create endpoints reject empty payloads with HTTP 400",
    "Core HR",
    "Validation Guards",
    f"POST {CORE_BASE}/*/create*",
    "HTTP 400/422 validation error with zero server 5xx crashes.",
)
@pytest.mark.parametrize(
    "name,path",
    CORE_HR_CREATE_ENDPOINTS,
    ids=[e.id if hasattr(e, "id") else e[0] for e in CORE_HR_CREATE_ENDPOINTS],
)
def test_core_hr_empty_create_rejected(hr_api, name, path):
    assert_empty_create_rejected(hr_api, path)
