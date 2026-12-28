"""
How good are the unit tests? Plant one mistake at a time in a COPY of the backend's rules and see
whether a unit test fails. A mistake nobody notices ("survived") is a missing test.

    .venv-unit\\Scripts\\python tools\\mutation_check.py              # every rule below, about 5 minutes
    .venv-unit\\Scripts\\python tools\\mutation_check.py loan tax     # only targets with these words

The developers' folder is only read; the mistakes go into temporary copies that are deleted at the end.
"""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

ROOT = Path(__file__).resolve().parents[1]
API = Path(os.getenv("HRM_API_DIR") or ROOT.parents[1]).resolve()
UNIT = ROOT / "unit"
PAYROLL = "service_payroll/utils/utils_payroll"
ADVANCE = "service_payroll/utils/utils_salary_advance"
# backend file -> (its unit tests, the functions they are meant to protect)
TARGETS = {
    "attendance/attendance_calculator.py": ("attendance", {
        "late_minutes_for", "determine_status", "resolve_missing_checkout", "dedupe", "split_in_out", "pair_sessions",
        "compute_hours", "compute_day"}),
    f"{PAYROLL}/attendance_rules.py": ("payroll", {
        "unearned_amount", "counts_for_rules", "deduction_for", "build_attendance_line_items", "earned_pay",
        "daily_rate", "pay_percentage_for", "resolve_rules", "_specificity", "default_rule_specs"}),
    f"{PAYROLL}/calculation/waterfall.py": ("payroll", {
        "apply_stage", "carry", "apply_tax_stage", "run_deduction_waterfall"}),
    "service_payroll/utils/utils_loan.py": ("payroll", {
        "_validate_inputs", "total_interest_for", "calculate_installment_amount", "generate_amortization_schedule",
        "calculate_early_settlement_amount", "check_eligibility"}),
    "service_payroll/utils/utils_tax.py": ("payroll", {
        "calculate_fiscal_year_amount", "calculate_progressive_tax", "validate_tax_bracket_structure"}),
    f"{PAYROLL}/calculation/families.py": ("payroll", {
        "description_of", "by_description", "for_arrears_key", "carried_by_family", "carried_totals"}),
    f"{ADVANCE}/utils_advance_headroom.py": ("payroll", {
        "is_capped_advance", "basic_figures", "_balance", "_recovering_this_period", "evaluate", "refusal_message",
        "refusal"}),
    f"{ADVANCE}/loan_adjustments.py": ("payroll", {"_money", "merge", "parse", "validate"}),
    f"{ADVANCE}/outstanding_skips.py": ("payroll", {"from_saved", "to_saved", "parse"}),
    "service_leave_management/utils/utils_encashment/utils_encashment_calculations.py": ("leave", {
        "months_since_joining", "eligibility_errors", "encashment_breakdown", "validate_requested_days",
        "salary_per_day_for"}),
    "service_leave_management/models.py": ("leave", {"carry_forward_days", "carries_forward"}),
    "service_payroll/reports/base/recovery.py": ("payroll", {
        "elapsed_periods", "expected_recovered_to_date", "arrears", "ageing_bucket", "forward_schedule", "affordability",
        "loan_conduct", "_skip_count_for"}),
    "service_payroll/models.py": ("payroll", {"calculate_bonus_amount", "get_bonus_amount", "salary_amount", "deducts_anything"}),
    "service_payroll/utils/bank_advice_templates/generation.py": ("payroll", {"_clean_line_amounts"}),
    "mess_fooding/util/mess_fooding_payroll_collection_util.py": ("payroll", {
        "_collected_per_employee", "_allocate_per_employee_header", "_allocate_per_header"}),
    "report_engine/formatting.py": ("payroll", {"fmt_lakh", "_words_below_hundred", "_words", "amount_in_words"}),
    "salary_appraisal/models.py": ("appraisal", {"get_final_salary", "may_be_applied", "workflow_status"}),
    "salary_appraisal/utils/utils_schedule.py": ("appraisal", {"apply_on"}),
    "salary_appraisal/serializers/salary_appraisal_serializer.py": ("appraisal", {"validate_change_by", "validate"}),
    "employee/serializer/employee_resignation/employee_resignation_serializer.py": ("offboarding", {
        "_validate_notice_days", "validate_notice_period_start_date", "validate_payment_in_lieu_amount",
        "validate_resignation_letter"}),
    "employee/serializer/employee_termination/employee_termination_serializer.py": ("offboarding", {
        "validate_actual_notice_period_days", "validate_notice_period_start_date", "_validate_amount", "_validate_document"}),
    "manage_permissions/escalation.py": ("security", {"escalation_response"}),
}
COPIED = shutil.ignore_patterns("venv", "node_modules", ".git", ".github", "Media_Files", "static", "staticfiles", "tests", "qa_tests",
                                ".env*", "__pycache__", "*.log")
COMPARE = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq,
           ast.Is: ast.IsNot, ast.IsNot: ast.Is, ast.In: ast.NotIn, ast.NotIn: ast.In}
ARITHMETIC = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult}


def mutate(node: ast.AST) -> str:
    """Change the node in place; "" when it is not one we change."""
    if isinstance(node, ast.Compare) and type(node.ops[0]) in COMPARE:
        node.ops = [COMPARE[type(node.ops[0])](), *node.ops[1:]]
    elif isinstance(node, (ast.BinOp, ast.AugAssign)) and type(node.op) in ARITHMETIC:
        node.op = ARITHMETIC[type(node.op)]()
    elif isinstance(node, ast.BoolOp):
        node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        node.op = ast.UAdd()  # "+x" keeps x's truth, so the "not" is gone
    elif isinstance(node, ast.Constant) and type(node.value) is int:
        node.value += 1
    elif isinstance(node, ast.Constant) and type(node.value) is bool:
        node.value = not node.value
    elif isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("min", "max"):
        node.func = ast.Name("max" if node.func.id == "min" else "min")
    else:
        return ""
    return ast.unparse(node).replace("\n", " ")[:110]


def mutants(file: str, functions: set):
    tree = ast.parse((API / file).read_text(encoding="utf-8"))
    functions_found = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in functions]
    for function in functions_found:
        for node in list(ast.walk(function)):
            before = dict(node.__dict__)
            what = mutate(node)
            if what:
                yield f"{file}:{node.lineno} {function.name}: {what}", file, ast.unparse(tree)
                node.__dict__.update(before)


def main() -> int:
    words = sys.argv[1:]
    todo = [(m, tests) for file, (tests, functions) in TARGETS.items() if not words or any(w in file for w in words)
            for m in mutants(file, functions)]
    # the same change can appear twice on one line: number them, so each has its own answer
    seen: dict = {}
    for i, ((name, file, source), tests) in enumerate(todo):
        seen[name] = seen.get(name, 0) + 1
        if seen[name] > 1:
            todo[i] = ((f"{name} #{seen[name]}", file, source), tests)
    workers = int(os.getenv("MUTATION_WORKERS") or 3)  # each one loads Django; more can run a PC out of memory
    with tempfile.TemporaryDirectory(prefix="hrm-mutants-") as temp:
        copies: Queue = Queue()
        for n in range(workers):
            shutil.copytree(API, Path(temp) / str(n), ignore=COPIED)
            copies.put(Path(temp) / str(n))

        def survives(job) -> str:
            (name, file, source), tests = job
            home = copies.get()
            try:
                (home / file).write_text(source, encoding="utf-8")
                done = subprocess.run(
                    [sys.executable, "-m", "pytest", "-c", str(UNIT / "pytest.ini"), f"--rootdir={UNIT}",
                     f"--confcutdir={UNIT}", "-x", "-q", str(UNIT / tests)],
                    env={**os.environ, "HRM_API_DIR": str(home), "HRM_UNIT_REQUIRED": "1", "PYTHONIOENCODING": "utf-8"},
                    capture_output=True, timeout=120, check=False)
                return name if done.returncode in (0, 4, 5) else ""  # 4 and 5: there is no test to run
            except subprocess.TimeoutExpired:
                return ""  # an endless loop is noticed too
            finally:
                shutil.copyfile(API / file, home / file)
                copies.put(home)

        # First with no mistake planted: these must all pass, or "caught" would mean nothing.
        clean = {m[1]: ((f"clean {m[1]}", m[1], ast.unparse(ast.parse((API / m[1]).read_text(encoding="utf-8")))), tests)
                 for m, tests in todo}
        # MUTATION_LOG keeps every answer, so a run that is cut off carries on where it stopped.
        log = Path(os.getenv("MUTATION_LOG") or Path(temp) / "log.txt")
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        answers = dict(line.rsplit("\t", 1) for line in lines if "\t" in line)
        with ThreadPoolExecutor(workers) as pool:
            if not all(pool.map(survives, clean.values())):
                print("The tests fail without any mistake planted. Fix that first.")
                return 1
            left_to_do = [job for job in todo if job[0][0] not in answers]
            for done, (job, name) in enumerate(zip(left_to_do, pool.map(survives, left_to_do), strict=True), 1):
                answers[job[0][0]] = "survived" if name else "caught"
                with log.open("a", encoding="utf-8") as out:
                    out.write(f"{job[0][0]}\t{answers[job[0][0]]}\n")
                if done % 25 == 0:
                    print(f"{done}/{len(left_to_do)}", file=sys.stderr, flush=True)
        survived = [m[0] for m, _t in todo if answers[m[0]] == "survived"]
    for file in TARGETS:
        total = sum(1 for (m, _t) in todo if m[1] == file)
        if total:
            left = sum(1 for name in survived if name.startswith(file + ":"))
            print(f"{(total - left) / total:4.0%} caught ({total - left}/{total})  {file}")
    print(f"\nCaught {len(todo) - len(survived)} of {len(todo)}. Survived:")
    print("\n".join(survived) or "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
