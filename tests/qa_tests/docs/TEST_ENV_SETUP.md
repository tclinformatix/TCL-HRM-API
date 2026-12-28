# QA test environment setup (backend)

How to install and run the QA unit and API tests. Commands are for Windows PowerShell.

## 1. What is here

```
TCL-HRM-API/tests/qa_tests/
  unit/              money, time and access rules (no server, no database)
  api/               real requests against a running HRM and ERP
  core/              shared code: sign-in, test people, reports
  tools/             mutation_check.py, api_inventory.py
  .env               your settings and passwords (you create it, never committed)
  .env.example       the list of settings
  environments.json  server addresses by name
  reports/           results of the last run (never committed)
```

The other folders in `TCL-HRM-API/tests/` are the developers' Django tests. These QA tests are separate from them.

## 2. Install (first time only)

You need **Git**, **Python 3.11**, and this repository with its `venv` installed
(`requirements.txt` of the backend).

From the backend folder:

```powershell
cd tests\qa_tests
```

**API tests:**

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
```

Then open `.env` and fill in `FLOW_HR_USERNAME` and `FLOW_HR_PASSWORD`. Do not overwrite a `.env` you already have.
No browser needs to be installed.

**Unit tests** (they also need the backend's packages):

```powershell
..\..\venv\Scripts\python -m venv .venv-unit
"$((Resolve-Path ..\..\venv\Lib\site-packages).Path)" | Out-File -Encoding ascii .venv-unit\Lib\site-packages\backend.pth
.venv-unit\Scripts\python -m pip install pytest==9.2.0 pytest-cov==7.1.0
```

## 3. Check the setup works

Needs no server and no account, and changes nothing:

```powershell
.venv-unit\Scripts\python -m pytest -c unit\pytest.ini --rootdir=unit --confcutdir=unit unit
.venv\Scripts\python -m pytest --collect-only -q
```

The first runs the unit tests. The second only lists the API tests; if it lists them, the API setup is fine.

## 4. Run the unit tests

About 2 seconds. See `unit/README.md` for what they cover and the known bugs.

```powershell
# all
.venv-unit\Scripts\python -m pytest -c unit\pytest.ini --rootdir=unit --confcutdir=unit unit

# one area (change the last part)
.venv-unit\Scripts\python -m pytest -c unit\pytest.ini --rootdir=unit --confcutdir=unit unit\leave
```

## 5. Run the API tests

**On staging:** ask the team first. Only one person may run tests there at a time.

```powershell
.venv\Scripts\python -m pytest                                   # all
.venv\Scripts\python -m pytest api\01_attendance_api_test.py     # one file
.venv\Scripts\python -m pytest -k leave                          # tests with a word in the name
```

| Setting in `.env` | What it does |
|---|---|
| `E2E_TARGET=staging` | Tests the shared test server |
| `FLOW_ALLOW_WRITES=0` | On a shared server, runs only tests that change nothing |
| `FLOW_ALLOW_WRITES=1` | Also runs tests that create and change records |
| `FLOW_API_SWEEP=1` | Also tries every operation of the API (slow) |

A server on your own machine is always written to, whatever `FLOW_ALLOW_WRITES` says.

Some tests are skipped until the company has a salary structure, a loan type and pay periods. The screen flows in
the frontend repository create them.

## 6. Read the result and clean up

| File | What is in it |
|---|---|
| `reports\full-test-result.md` | Failed tests and known bugs |
| `reports\` | One file for each test file, with expected and actual result |

If a run stopped in the middle, remove the leftover test records:

```powershell
.venv\Scripts\python -m core.cleanup            # only lists them
.venv\Scripts\python -m core.cleanup --apply    # removes them
```

## 7. Rules

- Test files are named `*_test.py`. Never name a file here `test_*.py` or `tests.py`: the backend CI would run it
  as a Django test and fail.
- Never commit `.env` or share passwords.
- `core/`, `api/helpers.py`, `api/data/operations.json` and `environments.json` also exist in the frontend
  repository. Change both copies together.

## 8. If something fails

| Message | What to do |
|---|---|
| `py` is not recognized | Install Python 3.11 |
| `No module named django` in unit tests | Set up `.venv-unit` again (section 2), after the backend `venv` |
| `Set FLOW_HR_USERNAME and FLOW_HR_PASSWORD` | Fill them in `.env` |
| `tests ... are left out` | Expected on a shared server with `FLOW_ALLOW_WRITES=0` |
| `Login failed: HTTP ...` | Check the account and the server address |
