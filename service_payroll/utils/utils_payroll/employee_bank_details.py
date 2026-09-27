"""
Which bank account a salary goes to, for the screens that show it.

The rule is the bank advice's (``bank_advice_templates.generation._primary_payment_methods``):
an account number lives in payroll's own ``PaymentMethod`` credentials or on the
employee's profile (``EmployeeBankInformation``), and payroll's own record wins where both
exist. The bank name is taken from the same source as the account number, so a row never
shows one bank's name beside another bank's number.
"""

from employee.models import EmployeeBankInformation
from service_payroll.models import PaymentMethod

EMPTY = {'bank_name': '', 'branch_name': '', 'account_number': ''}


def _clean(value):
    return str(value or '').strip()


def bank_details(employee_ids):
    """``{employee_pk: {bank_name, branch_name, account_number}}`` in two queries.

    Employees with no account anywhere are absent; callers fall back to ``EMPTY``.
    """
    employee_ids = list(employee_ids)
    resolved = {}
    methods = (PaymentMethod.objects
               .filter(employee_id__in=employee_ids, is_active=True)
               .order_by('employee_id', '-is_primary', 'pk')
               .values_list('employee_id', 'credentials'))
    for employee_id, credentials in methods:
        credentials = credentials or {}
        account = _clean(credentials.get('account_number'))
        if account and employee_id not in resolved:
            resolved[employee_id] = {
                'bank_name': _clean(credentials.get('bank_name')),
                'branch_name': _clean(credentials.get('branch_name')),
                'account_number': account,
            }

    missing = [employee_id for employee_id in employee_ids if employee_id not in resolved]
    if missing:
        profiles = (EmployeeBankInformation.objects
                    .filter(employee_id__in=missing)
                    .exclude(account_number__isnull=True)
                    .exclude(account_number='')
                    .values_list('employee_id__employee_id', 'bank_name', 'branch_name',
                                 'account_number'))
        for employee_id, bank_name, branch_name, account_number in profiles:
            resolved[employee_id] = {
                'bank_name': _clean(bank_name),
                'branch_name': _clean(branch_name),
                'account_number': _clean(account_number),
            }
    return resolved
