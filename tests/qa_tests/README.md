# QA tests of the HRM backend

pytest tests owned by QA. They are separate from the Django tests in `tests/`, and the CI's Django runner does
not pick them up.

| Folder | What it checks | Needs |
|---|---|---|
| `unit/` | Money, time and access rules. No database, no network. See `unit/README.md`. | This repository only |
| `api/` | Real requests: contracts, permissions, validation, security. | A running HRM and ERP (local or staging) |

**Naming:** test files are `*_test.py`. Do not name any file here `test_*.py` or `tests.py`, or the backend CI will
try to run it as a Django test.

## Set up and run

See [docs/TEST_ENV_SETUP.md](docs/TEST_ENV_SETUP.md).

Some API tests need a company that the screen flows have set up (salary structure, loan type, pay periods).
Those flows are in the frontend repository (`tests/hrm-system-tests/tests/flows`).

## Shared with the frontend repository

`core/`, `api/helpers.py`, `api/data/operations.json` and `environments.json` also exist in the frontend repository,
which needs them for its own tests. Change both copies together.
