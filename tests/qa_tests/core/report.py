"""
Markdown results of a pytest run. Nothing else is written: no screenshots, traces or logs.

* `reports/<test file>.md`   every test of that file in the last run: link, expected, actual.
* `tests/full-test-result.md` failed tests and known bugs only, for developers. It has one
  section per test type; a run changes only its own section, and only the tests it ran.

The browser tests write the same files: tests/hrm-shared/reporting/md_reporter.js.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .config import FLOW_TESTS_ROOT, REPORTS_DIR

REPO_ROOT = FLOW_TESTS_ROOT.parents[1]
FULL_RESULT = REPORTS_DIR / "full-test-result.md"
START, END = "<!-- system:start -->", "<!-- system:end -->"
INTRO = "# Full test result\n\nFailed tests and known bugs only. A test type appears once it has been run."
HEADER = "| Test ID | Status | Folder path | Expected result | Actual result |\n|---|---|---|---|---|"
STATUS = {"failed": "Failed", "xfailed": "Known bug"}
LABEL = {**STATUS, "skipped": "Blocked"}  # per-file reports: could not be checked, with the reason
PARITY_PATH = "old vs new frontend comparison"
_CELL_BREAK = re.compile(r"(?<!\\)\|")


@dataclass
class Result:
    test_id: str
    path: str  # the test file, relative to the repository
    title: str
    outcome: str  # "passed" | "failed" | "xfailed" | "skipped"
    url: str
    expected: str
    actual: str


def cell(text: object, limit: int = 300) -> str:
    """One line that cannot break a Markdown table."""
    line = " ".join(str(text).split())
    if len(line) > limit:
        line = line[: limit - 3] + "..."
    return line.replace("|", "\\|")


def _message(report, call) -> str:
    """The assertion or error text, without the traceback."""
    if call.excinfo is not None:
        text = str(call.excinfo.value) or call.excinfo.typename
    else:
        text = str(report.longrepr or "")
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " ".join(lines[:4])


def _url(item, config, page_url: str) -> str:
    """The page the test was on, else the address it is about."""
    if page_url and page_url != "about:blank":
        return page_url
    params = getattr(getattr(item, "callspec", None), "params", {})
    op = params.get("op")
    if isinstance(op, dict):
        return f"{op['method']} {config.backend_url}{op['path']}"
    if isinstance(params.get("path"), str):
        return f"GET {config.backend_url}{params['path']}"
    if isinstance(params.get("route"), str):
        return f"{config.frontend_url}/{params['route']}"
    meta = getattr(getattr(item, "obj", None), "_flow_case_meta", None)
    if meta and meta.route:
        return f"{config.frontend_url}/{meta.route.lstrip('/')}"
    if meta and meta.api_endpoint:
        method, _, path = meta.api_endpoint.partition(" ")
        return f"{method} {config.backend_url}{path}" if path.startswith("/") else meta.api_endpoint
    return ""


def result_of(item, call, report, config, page_url: str = "") -> Result:
    meta = getattr(getattr(item, "obj", None), "_flow_case_meta", None)
    variant = getattr(getattr(item, "callspec", None), "id", "")
    name = item.originalname if hasattr(item, "originalname") else item.name
    title = meta.title if meta else (inspect.getdoc(getattr(item, "obj", None)) or name).split("\n\n")[0]
    test_id = meta.tc_id if meta else name
    if variant:
        test_id = f"{test_id} [{variant}]"

    known = getattr(report, "wasxfail", None)
    if known is not None and report.skipped:
        outcome = "xfailed"
        actual = _message(report, call) if call.excinfo is not None else ""
        if not actual or actual == known or actual.startswith("reason: "):
            actual = "Not run"
        actual = f"{actual} ({known.replace('reason: ', '').replace('[NOTRUN] ', '')})" if known else actual
    elif report.failed:
        outcome, actual = "failed", _message(report, call)
    elif report.skipped:
        longrepr = report.longrepr
        outcome, actual = "skipped", str(longrepr[2] if isinstance(longrepr, tuple) else longrepr)
    else:
        outcome, actual = "passed", "As expected"

    path = Path(str(item.fspath)).resolve()
    return Result(
        test_id=test_id,
        path=path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else path.as_posix(),
        title=title,
        outcome=outcome,
        url=_url(item, config, page_url),
        expected=(meta.expected if meta and meta.expected else title),
        actual=actual,
    )


def write_file_reports(results: Iterable[Result], folder: Path = REPORTS_DIR) -> List[Path]:
    """One `.md` per test file that ran."""
    by_file: Dict[str, List[Result]] = {}
    for r in results:
        by_file.setdefault(r.path, []).append(r)
    written = []
    for path, rows in by_file.items():
        name = path.split("qa_tests/")[-1].removesuffix(".py").replace("/", "-")
        counts = {o: sum(1 for r in rows if r.outcome == o) for o in ("passed", "failed", "xfailed", "skipped")}
        lines = [
            f"# {path}", "",
            ", ".join(f"{n} {o}" for o, n in counts.items() if n), "",
            "| Test ID | Result | Link | Expected result | Actual result |", "|---|---|---|---|---|",
        ]
        lines += [
            f"| {cell(r.test_id)} | {LABEL.get(r.outcome, r.outcome.title())} | {cell(r.url)} "
            f"| {cell(r.expected)} | {cell(r.actual)} |"
            for r in rows
        ]
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{name}.md"
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(target)
    return written


def _rows(section: str) -> Dict[Tuple[str, str], str]:
    """The table rows of a section, keyed by (path, test id)."""
    rows = {}
    for line in section.splitlines():
        cells = [c.strip() for c in _CELL_BREAK.split(line)]
        if len(cells) == 7 and cells[1] not in ("Test ID", "---"):
            rows[(cells[3], cells[1])] = line
    return rows


def update_full_result(results: Iterable[Result], parity_rows: Optional[List[Result]] = None,
                       target: Path = FULL_RESULT) -> Path:
    """Refresh the "System tests" section. `parity_rows` is None when nothing was compared."""
    text = target.read_text(encoding="utf-8") if target.exists() else INTRO + "\n"
    head, found, rest = text.partition(START)
    section, _, tail = rest.partition(END)
    rows = _rows(section) if found else {}

    if parity_rows is not None:
        rows = {k: v for k, v in rows.items() if k[0] != PARITY_PATH}
    for r in [*results, *(parity_rows or [])]:
        key = (cell(r.path), cell(r.test_id))
        if r.outcome in STATUS:
            rows[key] = f"| {key[1]} | {STATUS[r.outcome]} | {key[0]} | {cell(r.expected)} | {cell(r.actual)} |"
        elif r.outcome == "passed":
            rows.pop(key, None)
        # a skipped test was not checked: what was known about it stays
    rows = {k: v for k, v in rows.items() if k[0] == PARITY_PATH or (REPO_ROOT / k[0]).exists()}

    body = "\n".join([HEADER, *(rows[k] for k in sorted(rows))]) if rows else "No failed tests or known bugs."
    block = f"{START}\n## System tests\n\n{body}\n{END}"
    if found:
        text = head + block + tail
    else:  # system tests come first
        first = head.find("<!--")
        text = (head.rstrip() + "\n\n" + block + "\n") if first < 0 else head[:first] + block + "\n\n" + head[first:]
    target.write_text(text, encoding="utf-8")
    return target
