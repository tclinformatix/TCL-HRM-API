"""
Page interactions and checks shared by the screen tests: telemetry, headings,
filters, tables, row actions and the Create form. Differences between the two
frontends in navigation and sign-in live in `adapters/`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from playwright.sync_api import Locator, Page, Response, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .api_client import BackendApiClient
from .contract_registry import ModuleContract
from .waits import wait_for_idle_ui

_DISABLED = re.compile(r"\bbg-light\b")


@dataclass
class PageTelemetry:
    """Captures live browser console errors, uncaught exceptions, and 4xx/5xx API calls."""

    console_errors: List[str] = field(default_factory=list)
    page_errors: List[str] = field(default_factory=list)
    failed_requests: List[str] = field(default_factory=list)
    captured_responses: List[Dict[str, Any]] = field(default_factory=list)

    def attach(self, page: Page) -> None:
        def _on_console(msg) -> None:
            if msg.type == "error":
                text = msg.text
                # Ignore benign favicon/hydration noise only if non-critical; keep real errors
                if "favicon.ico" not in text:
                    self.console_errors.append(text)

        def _on_pageerror(err) -> None:
            self.page_errors.append(str(err))

        def _on_response(resp: Response) -> None:
            url = resp.url
            if "/api/" in url:
                status = resp.status
                method = resp.request.method
                entry = {"method": method, "url": url, "status": status}
                self.captured_responses.append(entry)
                if len(self.captured_responses) > 60:
                    self.captured_responses = self.captured_responses[-60:]
                if status >= 400:
                    self.failed_requests.append(f"`{method} {url}` -> **HTTP {status}**")

        page.on("console", _on_console)
        page.on("pageerror", _on_pageerror)
        page.on("response", _on_response)


# ==============================================================================
# 1. Modal & Overlay Hygiene
# ==============================================================================


def close_any_open_modal(page: Page) -> None:
    """Safely dismiss any open Bootstrap/React modal so subsequent checks start clean."""
    modal = page.locator(".modal.show").first
    if modal.count() > 0 and modal.is_visible():
        close_btn = modal.locator(
            'button.btn-close, button[aria-label="Close"], button:has-text("Cancel"), button:has-text("Close")'
        ).first
        if close_btn.count() > 0 and close_btn.is_visible():
            close_btn.click()
        else:
            page.keyboard.press("Escape")
        try:
            page.locator(".modal.show").wait_for(state="hidden", timeout=4000)
        except Exception:
            page.keyboard.press("Escape")


def ensure_on_list_page(page: Page, contract: ModuleContract, frontend_url: str) -> None:
    """Guarantee browser is on the exact module list route (never stuck on a Details page or Dashboard)."""
    close_any_open_modal(page)
    current_path = page.url.split("?")[0].rstrip("/")
    expected_suffix = contract.route.rstrip("/")
    if not current_path.endswith(expected_suffix):
        page.goto(f"{frontend_url.rstrip('/')}{contract.route}", wait_until="domcontentloaded")
    wait_for_idle_ui(page)


def assert_page_heading(page: Page, contract: ModuleContract, timeout_ms: int = 12000) -> str:
    """Poll up to timeout_ms for expected page heading/title (handles Next.js dev hydration cleanly)."""
    patterns = [re.compile(re.escape(h), re.IGNORECASE) for h in contract.page_headings]

    def _matches(text: str) -> bool:
        return any(p.search(text or "") for p in patterns)

    deadline_steps = max(1, timeout_ms // 300)
    found_texts: List[str] = []
    doc_title = ""

    for _ in range(deadline_steps):
        found_texts = []
        headings = page.locator(
            ".page-title-box h4:visible, main h1:visible, main h2:visible, main h3:visible, main h4:visible, "
            "h4.page-title:visible, h1:visible, h2:visible, h3:visible, h4:visible"
        )
        for i in range(min(headings.count(), 12)):
            try:
                txt = (headings.nth(i).inner_text() or "").strip()
            except Exception:
                txt = ""
            if txt:
                found_texts.append(txt)
                if _matches(txt):
                    return txt

        doc_title = (page.title() or "").strip()
        if _matches(doc_title):
            return f"document.title={doc_title}"

        page.wait_for_timeout(300)

    raise AssertionError(
        f"[{contract.code}] Expected page heading matching {contract.page_headings}, "
        f"but found visible headings {found_texts!r} and title {doc_title!r} on `{page.url}`."
    )


# ==============================================================================
# 4. Filter Section Assertions (Default Minimized + Hidden Reset When Empty)
# ==============================================================================


def find_filter_card(page: Page) -> Locator:
    return page.locator(".card").filter(has=page.locator(".card-header", has_text=re.compile(r"Filters?", re.I))).first


def is_filter_card_collapsed(page: Page) -> bool:
    card = find_filter_card(page)
    if card.count() == 0:
        return True
    # 1. Explicit aria-expanded / aria-label attribute on FilterContainer / CrudFilterPanel chevron
    toggle_el = card.locator('[aria-expanded], [aria-label*="Expand filters" i], [aria-label*="Collapse filters" i]').first
    if toggle_el.count() > 0:
        aria_exp = toggle_el.get_attribute("aria-expanded")
        if aria_exp is not None:
            return aria_exp.strip().lower() == "false"
        aria_lbl = (toggle_el.get_attribute("aria-label") or "").lower()
        if "expand" in aria_lbl:
            return True
        if "collapse" in aria_lbl:
            return False

    # 2. CSS Grid collapse wrapper (`gridTemplateRows: 0fr` / `opacity: 0` / outer height < 8px)
    body = card.locator(".card-body").first
    if body.count() == 0 or not body.is_visible():
        return True
    is_hidden_by_grid = body.evaluate(
        """(el) => {
            let cur = el.parentElement;
            for (let i = 0; i < 3 && cur; i++) {
                const cs = getComputedStyle(cur);
                const rect = cur.getBoundingClientRect();
                if (cs.opacity === '0' || rect.height < 8 || cs.display === 'none') return true;
                cur = cur.parentElement;
            }
            return false;
        }"""
    )
    return bool(is_hidden_by_grid)


def assert_filters_expand_with_controls(page: Page, contract: ModuleContract) -> None:
    card = find_filter_card(page)
    expect(card, f"[{contract.code}] No filter section on `{contract.name}`").to_be_visible()
    if is_filter_card_collapsed(page):
        header = card.locator(".card-header").first
        # Click the "Filters" text, so an active filter chip cannot take the click.
        label = header.locator("h5, h6, span, div").filter(has_text=re.compile(r"^Filters?", re.I)).first
        (label if label.count() > 0 and label.is_visible() else header).click()
    controls = card.locator(".card-body").locator("select, input, button, div.form-control, [role='combobox']")
    expect(controls.first, f"[{contract.code}] Filter section has no controls").to_be_visible()


def get_visible_table_headers(page: Page) -> List[str]:
    table = page.locator("table:visible").first
    expect(table).to_be_visible(timeout=12000)
    texts = table.locator("thead th").all_inner_texts()  # one read, so a re-render cannot split it
    return [re.sub(r"\s+", " ", x.strip()) for x in texts if x.strip()]


def assert_table_card_title(page: Page, contract: ModuleContract) -> str:
    """Verify the list table card displays an expected table title."""
    titles = contract.table_card_titles
    if not titles:
        return ""
    candidates = page.locator(
        ".card-header h4:visible, .card-header h5:visible, .card-header h6:visible, "
        ".card-title:visible, .card-header span:visible"
    )
    found: List[str] = []
    for i in range(min(candidates.count(), 20)):
        txt = re.sub(r"\s+", " ", (candidates.nth(i).inner_text() or "").strip())
        if txt:
            found.append(txt)
            if any(t.lower() in txt.lower() for t in titles):
                return txt
    raise AssertionError(
        f"[{contract.code}] Expected table card title matching {titles}, but found {found[:10]!r}."
    )


def assert_table_columns(page: Page, contract: ModuleContract) -> List[str]:
    """Assert table renders exact expected columns (stripping `#` serial & `Actions` wrapper)."""
    raw_headers = get_visible_table_headers(page)
    core_headers = [h for h in raw_headers if h not in {"#", "Actions", "Action", ""}]

    expected_new = list(contract.expected_columns_new)
    expected_old = list(contract.expected_columns_old)

    def _norm(cols: Sequence[str]) -> List[str]:
        return [c.strip().lower() for c in cols]

    if _norm(core_headers) == _norm(expected_new) or _norm(core_headers) == _norm(expected_old):
        return raw_headers

    raise AssertionError(
        f"[{contract.code}] Table column mismatch on `{contract.name}`.\n"
        f"  Expected (New FE): {expected_new}\n"
        f"  Expected (Old FE): {expected_old}\n"
        f"  Actual Visible:    {core_headers} (Full headers: {raw_headers})"
    )


def extract_ui_record_count(page: Page) -> Optional[int]:
    """Extract total count shown in SmartTable footer/badge (e.g. 'Showing 1 to 20 of 42' or '42 records')."""
    body_text = page.locator("main").inner_text() if page.locator("main").count() > 0 else page.inner_text("body")
    patterns = [
        r"Showing\s+\d+\s*(?:to|-|–)\s*\d+\s+of\s+(\d+)",
        r"Total\s*[:\-]?\s*(\d+)\s*(?:records?|items?|entries?)?",
        r"\b(\d+)\s+(?:records?|entries|items|results)\b",
    ]
    for pat in patterns:
        m = re.search(pat, body_text, re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def get_table_search_input(page: Page) -> Locator:
    """Locate the table search box (never the topbar Quick Page Finder)."""
    return page.locator(
        "main input.table-search-input:visible, "
        "main input[type='search']:visible, "
        "main input[placeholder*='Search' i]:visible, "
        ".card input[placeholder*='Search' i]:visible"
    ).first


def assert_search_works_with_api(page: Page, contract: ModuleContract, query_text: str) -> Dict[str, Any]:
    """Type into table search box, verify `GET .../fetch-all/?...search=...` returns HTTP 200."""
    search_input = get_table_search_input(page)
    expect(search_input).to_be_visible(timeout=10000)

    placeholder = (search_input.get_attribute("placeholder") or "").strip()
    if contract.search_placeholder_keywords:
        assert any(k.lower() in placeholder.lower() for k in contract.search_placeholder_keywords), (
            f"[{contract.code}] Unexpected search placeholder {placeholder!r}; "
            f"expected keywords {contract.search_placeholder_keywords}."
        )

    with page.expect_response(
        lambda r: f"{contract.api_prefix}/fetch-all/" in r.url and "search=" in r.url and r.request.method == "GET",
        timeout=15000,
    ) as resp_info:
        search_input.fill("")
        search_input.fill(query_text)

    resp = resp_info.value
    assert resp.status == 200, (
        f"[{contract.code}] Search API `{resp.url}` returned HTTP {resp.status} instead of 200."
    )
    body = resp.json()
    wait_for_idle_ui(page)

    # Clear search cleanly for downstream tests
    search_input.fill("")
    wait_for_idle_ui(page)
    return body if isinstance(body, dict) else {"results": body, "count": len(body)}


def assert_clickable_code_or_name_column(page: Page, contract: ModuleContract, old_frontend: bool = False) -> None:
    """Verify clickable Unique ID / Short Name / Name cell in first data row (when applicable)."""
    if contract.details_optional_on_old and old_frontend:
        return  # no details page there, so the row is not clickable
    rows = page.locator("table:visible tbody tr")
    if rows.count() == 0:
        return
    first_row = rows.first
    if first_row.locator("td").count() <= 1:  # the empty-table message spans every column
        return
    if "no data" in (first_row.inner_text() or "").lower() or "no records" in (first_row.inner_text() or "").lower():
        return

    # Company Relationship rows navigate on row click without a separate hover-underline CSS class
    if contract.code == "CMPREL":
        return

    has_link_or_clickable = first_row.evaluate(
        """(row) => {
            const hasAnchor = row.querySelector('a[href]') !== null;
            const hasHoverUnderline = row.querySelector('.row-hover-underline') !== null;
            const hasCodeBadge = row.querySelector('code, .font-monospace, .code-badge') !== null;
            const rowCursor = getComputedStyle(row).cursor === 'pointer';
            const tdCursor = Array.from(row.querySelectorAll('td')).some(td => getComputedStyle(td).cursor === 'pointer');
            return { hasAnchor, hasHoverUnderline, hasCodeBadge, rowCursor, tdCursor };
        }"""
    )
    assert (
        has_link_or_clickable["hasAnchor"]
        or has_link_or_clickable["hasHoverUnderline"]
        or has_link_or_clickable["hasCodeBadge"]
        or has_link_or_clickable["rowCursor"]
        or has_link_or_clickable["tdCursor"]
    ), (
        f"[{contract.code}] First table row has no clickable Unique ID / Name link or pointer cursor: "
        f"{has_link_or_clickable}"
    )


# ==============================================================================
# 6. Row Click -> Details Page/Modal & Action Column RBAC Permissions
# ==============================================================================


def inspect_first_row_actions_and_rbac(page: Page, contract: ModuleContract, api: BackendApiClient) -> List[str]:
    """Open the first row's Actions dropdown and verify visible buttons match user's Backend permissions."""
    rows = page.locator("table:visible tbody tr")
    assert rows.count() > 0, f"[{contract.code}] Cannot verify row actions: table has 0 rows."

    toggle = rows.first.locator('td:last-child button[title="Actions"], td:last-child [data-bs-toggle="dropdown"]').first
    expect(toggle, f"[{contract.code}] The first row has no Actions button").to_be_visible()
    toggle.click()
    # Old frontend: a floating panel on <body>. New frontend: a Bootstrap dropdown.
    items = page.locator(
        "body > div[style*='position: fixed'] [role='button']:visible, "
        ".dropdown-menu.show .dropdown-item:visible, [role='menu'] [role='menuitem']:visible"
    )
    expect(items.first, f"[{contract.code}] The Actions menu is empty").to_be_visible()
    visible_actions = [re.sub(r"\s+", " ", t).strip() for t in items.all_inner_texts() if t.strip()]
    page.mouse.click(5, 300)  # outside: closes the menu
    expect(items).to_have_count(0)

    # Verify unauthorized actions are NOT shown
    for action_label, perm_action in contract.row_actions_expected.items():
        allowed = api.has_permission(contract.feature_key, perm_action)
        if perm_action == "audit-view":
            allowed = allowed or api.has_permission(contract.feature_key, "audit-view-model")
        is_present = any(action_label.lower() in v.lower() for v in visible_actions)
        if not allowed and is_present:
            raise AssertionError(
                f"[{contract.code}] RBAC Violation: Action `{action_label}` (requires `{contract.feature_key}:{perm_action}`) "
                f"is VISIBLE in row actions even though Backend reports user lacks permission! Visible actions: {visible_actions}"
            )

    return visible_actions


def assert_row_click_opens_details(
    page: Page, contract: ModuleContract, frontend_url: str, old_frontend: bool = False
) -> str:
    """
    Click a non-action, non-external-link cell in the first row and verify that EITHER:
      - Browser navigates to Details page (`/business-company/.../{id}`), OR
      - A Details modal (`.modal.show`) opens.
    Skips cleanly for modules designed without a Details view (e.g., Department Type).
    Always returns the browser to the list route afterwards so downstream tests start cleanly.
    """
    if not contract.has_details_page_or_modal:
        return f"No Details view by design on `{contract.name}` (RBAC actions verified)"

    rows = page.locator("table:visible tbody tr")
    assert rows.count() > 0, f"[{contract.code}] Cannot test row-click details: table has 0 rows."

    first_row = rows.first
    cells = first_row.locator("td")
    cell_count = cells.count()
    assert cell_count >= 2, f"[{contract.code}] Table row has fewer than 2 cells."

    # Pick a safe cell after `#` serial, avoiding last Actions cell & external `target="_blank"` links
    click_target = cells.nth(1)
    if click_target.locator('a[target="_blank"]').count() > 0 and cell_count > 3:
        click_target = cells.nth(2)

    click_target.click()

    # Either a Details modal opens, or the route changes to `{route}/{id}`.
    details = rf"{re.escape(contract.route)}/\d+"
    try:
        page.wait_for_function(
            "path => document.querySelector('.modal.show') || new RegExp(path).test(location.pathname)",
            arg=details, timeout=8000,
        )
    except PlaywrightTimeoutError:
        pass
    modal = page.locator(".modal.show").first
    if modal.count() > 0 and modal.is_visible():
        title = (modal.locator(".modal-title").first.inner_text() or "").strip()
        close_any_open_modal(page)
        return f"Details Modal (`{title}`)"
    if re.search(details, page.url):
        details_url = page.url
        wait_for_idle_ui(page)
        return f"Details Page (`{details_url}`)"

    if contract.details_optional_on_old and old_frontend:
        return f"Old FE `{contract.name}` has no Details modal by design"

    raise AssertionError(
        f"[{contract.code}] Clicking a non-action cell in `{contract.name}` table row did NOT open a "
        f"Details page (`{contract.route}/<id>`) or Details modal within 8s. URL stayed at `{page.url}`."
    )


# ==============================================================================
# 7. Create Modal Controls, Mandatory (*) vs Optional Parity & Form Helpers
# ==============================================================================


def open_create_modal(page: Page, contract: ModuleContract) -> Locator:
    """Click the primary Create toolbar button and return the visible `.modal.show` locator."""
    origin = "/".join(page.url.split("/")[:3])
    ensure_on_list_page(page, contract, origin)
    names = "|".join(re.escape(label) for label in contract.create_button_labels)
    expect(page.get_by_role("button", name=re.compile(names, re.I)).first).to_be_visible(timeout=15000)
    for label in contract.create_button_labels:
        btn = page.get_by_role("button", name=re.compile(rf"^{re.escape(label)}$", re.I)).first
        if btn.count() > 0 and btn.is_visible():
            btn.click()
            modal = page.locator(".modal.show").first
            expect(modal).to_be_visible(timeout=10000)
            wait_for_idle_ui(page)
            return modal
    # Broader fallback by partial label
    for label in contract.create_button_labels:
        btn = page.locator(f'button:has-text("{label}"):visible').first
        if btn.count() > 0 and btn.is_visible():
            btn.click()
            modal = page.locator(".modal.show").first
            expect(modal).to_be_visible(timeout=10000)
            wait_for_idle_ui(page)
            return modal
    raise AssertionError(
        f"[{contract.code}] Could not find visible Create button matching {contract.create_button_labels} on `{page.url}`."
    )


def switch_modal_tab_if_present(modal: Locator, tab_name: Optional[str]) -> None:
    if not tab_name:
        return
    tab = modal.locator(
        f'button[role="tab"]:has-text("{tab_name}"), .nav-link:has-text("{tab_name}")'
    ).first
    if tab.count() > 0 and tab.is_visible():
        # Skip clicking if tab is already active (avoids Bootstrap fade instability)
        if tab.get_attribute("aria-selected") == "true":
            return
        cls = tab.get_attribute("class") or ""
        if "active" in cls.split():
            return
        tab.click()
        expect(tab).to_have_class(re.compile(r"\bactive\b"))


def find_modal_label(modal: Locator, ui_labels: Sequence[str]) -> Optional[Locator]:
    for lbl in ui_labels:
        loc = modal.locator("label, .form-label").filter(has_text=re.compile(re.escape(lbl), re.I)).first
        if loc.count() > 0 and loc.is_visible():
            return loc
    return None


def get_input_for_label(container: Locator, label_loc: Locator) -> Optional[Locator]:
    """Resolve input/textarea/select paired with a Form.Label (supports both Old & @/core RHF wrappers)."""
    for_attr = label_loc.get_attribute("for")
    if for_attr:
        by_id = container.locator(f'[id="{for_attr}"]').first
        if by_id.count() > 0:
            return by_id
    # Walk up nearest `.mb-3` / `.form-group` / `.col-*` container
    # the label may share a small "mb-" row with a counter, so take the nearest wrapper that holds a control
    field_group = label_loc.locator("xpath=ancestor::div[contains(@class,'mb-') or contains(@class,'form-group') or contains(@class,'col')]"
                                    "[.//input[not(@type='hidden')] or .//textarea or .//select][1]")
    if field_group.count() > 0:
        ctrl = field_group.locator("input:not([type='hidden']), textarea, select").first
        if ctrl.count() > 0:
            return ctrl
    return None


def fill_text_by_label(modal: Locator, ui_labels: Sequence[str], value: str, tab_name: Optional[str] = None) -> None:
    switch_modal_tab_if_present(modal, tab_name)
    label_loc = find_modal_label(modal, ui_labels)
    assert label_loc is not None, f"Could not find label {ui_labels} in modal."
    ctrl = get_input_for_label(modal, label_loc)
    assert ctrl is not None and ctrl.count() > 0, f"Could not resolve input control for label {ui_labels}."
    ctrl.fill(str(value))


def search_and_wait(page: Page, search_box: Locator, option: Locator, text: str) -> None:
    """Type `text` into a dropdown's search box and wait for the option.

    Long lists only show their first page, so the search has to happen. The box can render after the
    popup, or be emptied when the options reload, so it is waited for and typed into again if needed.
    """
    try:
        search_box.wait_for(state="visible", timeout=2000)
    except PlaywrightTimeoutError:
        pass  # a short list without a search box
    for attempt in range(3):
        if search_box.count() > 0:
            search_box.fill("")
            search_box.fill(text)
            wait_for_idle_ui(page)  # some lists search on the server
        try:
            expect(option).to_be_visible(timeout=5000)
            return
        except AssertionError:
            if attempt == 2:
                raise


def select_dropdown_by_label(
    modal: Locator,
    ui_labels: Sequence[str],
    option_text: str,
    tab_name: Optional[str] = None,
) -> None:
    """
    Select an option from native `<select>`, react-select, Nexora `UniversalSearchableDropdown` /
    `CompanyFilter` (`div.form-control` + `[data-guide-popup="true"]` portal), or New `@/core` `RHFDropdown`.
    """
    switch_modal_tab_if_present(modal, tab_name)
    label_loc = find_modal_label(modal, ui_labels)
    assert label_loc is not None, f"Could not find dropdown label {ui_labels} in modal."
    group = label_loc.locator("xpath=ancestor::div[contains(@class,'mb-') or contains(@class,'form-group') or contains(@class,'col') or contains(@class,'position-relative')][1]")

    # Case 1: Native <select>
    native_sel = group.locator("select:visible").first
    if native_sel.count() > 0:
        try:
            native_sel.select_option(label=option_text)
        except Exception:
            opts = native_sel.locator("option")
            for i in range(opts.count()):
                txt = (opts.nth(i).inner_text() or "").strip()
                if option_text.lower() in txt.lower():
                    val = opts.nth(i).get_attribute("value")
                    if val is not None:
                        native_sel.select_option(value=val)
                        return
            raise
        return

    # Case 2: UniversalSearchableDropdown / CompanyFilter (`div.form-control`) or RHFDropdown button/combobox
    trigger = group.locator(
        'div.form-control:visible, button:visible, [role="combobox"]:visible, .dropdown-toggle:visible, input:visible'
    ).first
    assert trigger.count() > 0, f"Could not find interactive dropdown trigger for {ui_labels}."

    # If dropdown is already pre-selected to the desired option (or single-option disabled), done!
    current_text = (trigger.inner_text() or "").strip()
    if option_text.lower() in current_text.lower():
        return
    # A field is disabled while its options load. Wait for it; never skip the selection.
    expect(trigger).not_to_have_class(_DISABLED)

    trigger.click()

    # The opened portal (`[data-guide-popup="true"]`), Bootstrap menu or listbox
    popup = modal.page.locator('[data-guide-popup="true"]:visible, .dropdown-menu.show:visible, [role="listbox"]:visible').last
    expect(popup).to_be_visible(timeout=8000)
    search_box = popup.locator('input[type="text"]:visible, input[type="search"]:visible, input[placeholder*="Search" i]:visible').first
    text = popup.get_by_text(re.compile(re.escape(option_text), re.I)).first
    search_and_wait(modal.page, search_box, text, option_text)
    option = popup.locator(
        f'button:has-text("{option_text}"), .dropdown-item:has-text("{option_text}"), '
        f'[role="option"]:has-text("{option_text}"), li:has-text("{option_text}"), '
        f'div.cursor-pointer:has-text("{option_text}"), div[style*="cursor: pointer"]:has-text("{option_text}")'
    ).first
    (option if option.count() > 0 and option.is_visible() else text).click()
    expect(popup).to_be_hidden()
    wait_for_idle_ui(modal.page)  # dependent fields load their options


def select_multiselect_by_label(
    modal: Locator,
    ui_labels: Sequence[str],
    option_text: str,
    tab_name: Optional[str] = None,
) -> None:
    """Select an item in either Old `SearchableCheckboxList` or New `RHFMultiSelectDropdown`."""
    switch_modal_tab_if_present(modal, tab_name)
    label_loc = find_modal_label(modal, ui_labels)
    assert label_loc is not None, f"Could not find multi-select label {ui_labels} in modal."
    group = label_loc.locator("xpath=ancestor::div[contains(@class,'mb-') or contains(@class,'form-group') or contains(@class,'col')][1]")

    # `universal-multi-select-dropdown`: a box that opens a searchable list outside the form
    universal = label_loc.locator("xpath=ancestor::div[contains(@class,'universal-multi-select-dropdown')][1]")
    if universal.count() > 0:
        trigger = universal.locator("div.form-control").first
        expect(trigger).not_to_have_class(_DISABLED)
        trigger.click()
        search = modal.page.get_by_placeholder(re.compile("search(?! by pages)", re.I)).locator("visible=true")
        if search.count():
            search.last.fill(option_text)
            wait_for_idle_ui(modal.page)
        modal.page.get_by_text(option_text).last.click()  # shown as "name (id)"
        modal.locator(".modal-title").first.click()  # close the list
        return

    # Old FE `SearchableCheckboxList dropdown`: a custom trigger with the menu portalled outside the group.
    wrapper = label_loc.locator(
        "xpath=ancestor::div[.//div[contains(@class,'searchable-checkbox-dropdown-wrapper')]][1]"
        "//div[contains(@class,'searchable-checkbox-dropdown-wrapper')]"
    )
    if wrapper.count() > 0:
        trigger = wrapper.locator("div.form-control")
        expect(trigger).not_to_have_class(_DISABLED)  # ignores clicks while its lookups load
        trigger.click()
        menu = modal.page.locator(".dropdown-menu-box:visible")
        menu.get_by_text(option_text, exact=True).click()
        modal.locator(".modal-title").first.click()
        expect(menu).to_have_count(0)
        return

    # Case 1: Inline SearchableCheckboxList (Old FE)
    checkbox_label = group.locator(f'label:has-text("{option_text}"), .form-check:has-text("{option_text}")').first
    if checkbox_label.count() > 0 and checkbox_label.is_visible():
        checkbox_label.click()
        return

    # Case 2: RHFMultiSelectDropdown popover (New FE)
    trigger = group.locator('button:visible, [role="combobox"]:visible, .dropdown-toggle:visible').first
    if trigger.count() > 0 and trigger.is_visible():
        trigger.click()
        opt = modal.page.locator(
            f'.dropdown-menu.show label:has-text("{option_text}"), '
            f'.dropdown-menu.show .dropdown-item:has-text("{option_text}"), '
            f'.dropdown-menu.show button:has-text("{option_text}"), '
            f'[role="option"]:has-text("{option_text}")'
        ).first
        expect(opt).to_be_visible(timeout=8000)
        opt.click()
        # Close multiselect popover
        modal.locator(".modal-title").first.click()
        expect(modal.page.locator(".dropdown-menu.show:visible")).to_have_count(0)
        return

    raise AssertionError(f"Could not select multi-select option `{option_text}` under {ui_labels}.")


def click_modal_submit(modal: Locator, contract: ModuleContract) -> None:
    for label in contract.submit_button_labels:
        btn = modal.locator(".modal-footer").get_by_role("button", name=re.compile(re.escape(label), re.I)).first
        if btn.count() > 0 and btn.is_visible():
            btn.click()
            return
    btn = modal.locator('.modal-footer button[type="submit"], .modal-footer button.btn-primary').last
    expect(btn).to_be_visible(timeout=5000)
    btn.click()
