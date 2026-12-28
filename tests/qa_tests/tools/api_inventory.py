"""List every operation (method + path) the backend offers, from its own URL configuration.

    python tools/api_inventory.py            # rewrite api/data/operations.json
    python tools/api_inventory.py --check    # fail if the backend and the inventory differ

The backend repository is found next to this one; set HRM_API_REPO if it is elsewhere. Nothing is
started and no database is touched: Django only loads its URL configuration.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
INVENTORY = HERE.parents[1] / "api" / "data" / "operations.json"
METHODS = ("get", "post", "put", "patch", "delete")


def normalise(route: str) -> str | None:
    """One spelling per path: router regexes and `<int:pk>` become `{}`, `<uuid:pk>` becomes `{uuid}`;
    the `.json` duplicates DRF routers add are dropped."""
    if "a-z0-9]+)/?$" in route or "drf_format_suffix" in route:
        return None
    route = re.sub(r"<uuid:[^>]+>", "{uuid}", route)
    route = re.sub(r"<[^>]+>", "{}", route)
    route = route.replace("(?:get-)?", "")
    route = re.sub(r"\(\?P\{\}(?:\[[^\]]*\][+*]?|\\.|[^()\\])*\)", "{}", route)
    route = route.replace("^", "").replace("$", "").replace("\\", "")
    return "/" + re.sub("/+", "/", route)


def dump() -> None:
    """Runs inside the backend's own Python environment."""
    sys.path.insert(0, os.getcwd())
    import django

    django.setup()
    from django.urls import URLPattern, get_resolver

    found = {}

    def walk(patterns, prefix=""):
        for pattern in patterns:
            route = prefix + str(pattern.pattern)
            if not isinstance(pattern, URLPattern):
                walk(pattern.url_patterns, route)
                continue
            path = normalise(route)
            if path is None or not path.startswith("/api/"):
                continue
            view = pattern.callback
            actions = getattr(view, "actions", None)
            cls = getattr(view, "cls", None) or getattr(view, "view_class", None)
            if actions:
                methods = [m for m in actions if m in METHODS]
            elif cls:
                methods = [m for m in METHODS if hasattr(cls, m)]
            else:
                methods = ["get"]
            for method in methods:
                found[(path, method.upper())] = getattr(view, "__module__", "")

    walk(get_resolver().url_patterns)
    print(json.dumps([{"method": m, "path": p, "view": v} for (p, m), v in sorted(found.items())]))


def operations() -> list[dict]:
    repo = Path(os.getenv("HRM_API_REPO") or HERE.parents[3])
    python = next((p for p in (repo / "venv/Scripts/python.exe", repo / "venv/bin/python",
                               repo / ".venv/Scripts/python.exe", repo / ".venv/bin/python") if p.exists()), None)
    if python is None:
        sys.exit(f"No backend virtualenv under {repo}. Set HRM_API_REPO.")
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "tcl_hrm_api.settings.dev", "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([str(python), str(HERE), "--dump"], cwd=repo, env=env, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"Could not load the backend URLs:\n{done.stderr[-2000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def main() -> int:
    if "--dump" in sys.argv:
        dump()
        return 0
    live = operations()
    if "--check" in sys.argv:
        known = {(o["method"], o["path"]) for o in json.loads(INVENTORY.read_text(encoding="utf-8"))}
        now = {(o["method"], o["path"]) for o in live}
        for label, diff in (("NEW in the backend, not tested", now - known), ("GONE from the backend", known - now)):
            for method, path in sorted(diff):
                print(f"{label}: {method} {path}")
        return 0 if now == known else 1
    INVENTORY.parent.mkdir(parents=True, exist_ok=True)
    INVENTORY.write_text(json.dumps(live, indent=0) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(live)} operations on {len({o['path'] for o in live})} paths -> {INVENTORY}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
