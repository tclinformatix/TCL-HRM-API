"""
Cache invalidation for analytics results.

A dashboard that is fifteen minutes stale after someone fixes an attendance
record is a dashboard people stop trusting, and then stop using. But invalidating
per model would mean maintaining a list of every table each widget touches, which
drifts the moment a provider adds a join.

So: seven DOMAIN counters. A provider declares which domains it reads; a write to
any model in a domain bumps that domain's counter; the counter is part of the
cache key. Adding a model to a domain is one line here, and every widget that
reads that domain is invalidated by it automatically.

Connected without a `sender`, filtering on `_meta.label_lower`, for the same
reason `manage_permissions/signals.py` does: importing thirty model classes into
a signals module invites import cycles, and a dict lookup per save is cheaper
than thirty registered receivers.

Everything runs through `transaction.on_commit`, so a rolled-back write never
invalidates and the bump lands after the data is visible to other connections.
"""
import logging

from django.db import transaction
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver

from dashboard.core import cache as analytics_cache

logger = logging.getLogger(__name__)

# `app_label.modelname` (lowercase) -> the domains a write to it invalidates.
#
# A model may belong to several domains: an employee's company changing moves
# them between scopes, which changes headcount AND every attendance rate whose
# denominator counted them.
DOMAIN_MODELS = {
    # --- attendance -------------------------------------------------------
    'attendance.attendancerecord': (analytics_cache.DOMAIN_ATTENDANCE,),
    'attendance.attendanceregularizationrequest': (
        analytics_cache.DOMAIN_ATTENDANCE, analytics_cache.DOMAIN_APPROVAL,
    ),
    'attendance.workshift': (analytics_cache.DOMAIN_ATTENDANCE,),
    'attendance.attendancesettings': (
        analytics_cache.DOMAIN_ATTENDANCE, analytics_cache.DOMAIN_HOLIDAY,
    ),
    'employee.employeeworkschedule': (analytics_cache.DOMAIN_ATTENDANCE,),

    # --- leave ------------------------------------------------------------
    'service_leave_management.leaverequest': (
        analytics_cache.DOMAIN_LEAVE, analytics_cache.DOMAIN_ATTENDANCE,
    ),
    'service_leave_management.leaverequestapproval': (
        analytics_cache.DOMAIN_LEAVE, analytics_cache.DOMAIN_APPROVAL,
    ),
    'service_leave_management.employeeleavebalance': (analytics_cache.DOMAIN_LEAVE,),
    'service_leave_management.companyleavepolicy': (analytics_cache.DOMAIN_LEAVE,),
    'service_leave_management.encashmentrequest': (
        analytics_cache.DOMAIN_LEAVE, analytics_cache.DOMAIN_APPROVAL,
    ),

    # --- payroll ----------------------------------------------------------
    'service_payroll.payrollrun': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.payrollrecord': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.payperiod': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.employeesalarystructure': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.employeeloan': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.salaryadvance': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.salaryadvanceloanadjustment': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.attendancepayrollrule': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.payrollsettings': (analytics_cache.DOMAIN_PAYROLL,),
    # What the net pay projection reads beyond the above.
    'service_payroll.employeeallowance': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.employeededuction': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.overtimerecord': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.bonusrecord': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.employeetax': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.taxbracket': (analytics_cache.DOMAIN_PAYROLL,),
    'service_payroll.outstandingdeductions': (analytics_cache.DOMAIN_PAYROLL,),
    'mess_fooding.messfoodingheader': (analytics_cache.DOMAIN_PAYROLL,),
    'mess_fooding.messfoodingdebited': (analytics_cache.DOMAIN_PAYROLL,),

    # --- employee ---------------------------------------------------------
    'employee.employeebasicinformation': (
        analytics_cache.DOMAIN_EMPLOYEE, analytics_cache.DOMAIN_ATTENDANCE,
    ),
    'employee.employeebankinformation': (analytics_cache.DOMAIN_EMPLOYEE,),
    'employee.employeepersonalinformation': (analytics_cache.DOMAIN_EMPLOYEE,),
    'employee.employeecontactinformation': (analytics_cache.DOMAIN_EMPLOYEE,),
    'employee.employeeresignation': (
        analytics_cache.DOMAIN_EMPLOYEE, analytics_cache.DOMAIN_APPROVAL,
    ),
    'employee.companytermination': (
        analytics_cache.DOMAIN_EMPLOYEE, analytics_cache.DOMAIN_APPROVAL,
    ),
    'employee.employeeinvestments': (analytics_cache.DOMAIN_APPROVAL,),
    'employee.employeeworkinglocationtransferrequest': (
        analytics_cache.DOMAIN_EMPLOYEE, analytics_cache.DOMAIN_APPROVAL,
    ),

    # --- salary appraisal -------------------------------------------------
    'salary_appraisal.salaryincrementsignatoryapprovallayer': (
        analytics_cache.DOMAIN_APPROVAL,
    ),
    'salary_appraisal.salaryappraisal': (analytics_cache.DOMAIN_PAYROLL,),

    # --- company-wide calendar -------------------------------------------
    'business_company.holiday': (
        analytics_cache.DOMAIN_HOLIDAY, analytics_cache.DOMAIN_ATTENDANCE,
    ),
    'employee.employeespecificholiday': (
        analytics_cache.DOMAIN_HOLIDAY, analytics_cache.DOMAIN_ATTENDANCE,
    ),

    # --- org chart --------------------------------------------------------
    'employee.employeereportinghierarchy': (analytics_cache.DOMAIN_HIERARCHY,),
}


def _bump(domains):
    def run():
        try:
            analytics_cache.bump_domains(domains)
        except Exception:
            # A cache outage must not roll back or break the write that
            # triggered it. Stale analytics are recoverable; a failed payroll
            # save is not.
            logger.exception('Failed to invalidate analytics domains %s', domains)

    try:
        transaction.on_commit(run)
    except Exception:
        logger.exception('Could not schedule analytics invalidation for %s', domains)


@receiver(post_save)
@receiver(post_delete)
def _invalidate_on_write(sender, **kwargs):
    domains = DOMAIN_MODELS.get(sender._meta.label_lower)
    if domains:
        _bump(domains)


@receiver(m2m_changed)
def _invalidate_on_m2m(sender, instance, action, **kwargs):
    # `PayrollRun.employees` and `WorkShift.company/location` are m2m, and a
    # change to either alters what a widget reports without ever firing a
    # post_save on the row itself.
    if action not in ('post_add', 'post_remove', 'post_clear'):
        return
    domains = DOMAIN_MODELS.get(instance._meta.label_lower)
    if domains:
        _bump(domains)
