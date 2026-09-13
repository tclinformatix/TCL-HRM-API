"""
The employee directory the access-control pages read.

Those pages used to assemble one table out of five shared endpoints:
`employees/fetch-all` (5.8s, 1,977 queries), `user-role/fetch-all` (9.8s, 3,268
queries — a nested RoleSerializer counting members per row), and the company,
location and department lookups (another ~3.4s). Their serializers are built
for employee editing screens, so every row paid for fields these pages never
render, and the detail page downloaded the whole list to find one person.

This answers the same question in five flat `values()` queries: who is employed,
where they sit, which roles they hold, and how many direct grants and denies
they carry — plus filter options derived from those same rows, so a filter never
offers a company or department that would match nobody.
"""
from django.db.models import Count, Q

from system_manager.utils.private_user_data import PrivateUserData

from ..models import UserPermission, UserRole

UserRoleThrough = UserRole.role.through
UserPermissionThrough = UserPermission.permission.through


def employee_scope(request):
    """
    `(company_ids, location_ids)` the caller may see, or None for everything.

    Mirrors `EmployeeBasicInformationViewSet.get_queryset`, which is what the
    employee list honoured before this endpoint replaced it.
    """
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False) or user.is_superuser:
        return None
    company_ids, location_ids = PrivateUserData._get_user_company_and_location(request, only_id=True)
    return set(company_ids), set(location_ids)


def user_scope_q(request):
    """The caller's data scope as a Q over HRMUser, or None for everything."""
    scope = employee_scope(request)
    if scope is None:
        return None
    company_ids, location_ids = scope
    return Q(
        employee_profile__employee_company_id__in=company_ids,
        employee_profile__employee_working_location_id__in=location_ids,
    )


def _full_name(row):
    return ' '.join(filter(None, [
        row['employee_first_name'], row['employee_middle_name'], row['employee_last_name'],
    ])) or row['employee_id']


def build_directory(request, employee_id=None):
    from authentication.models import HRMUser
    from employee.models import EmployeeBasicInformation

    from .util_default_permissions import get_default_role

    employees = EmployeeBasicInformation.objects.all()
    scope = employee_scope(request)
    if scope is not None:
        company_ids, location_ids = scope
        employees = employees.filter(
            employee_company_id__in=company_ids, employee_working_location_id__in=location_ids,
        )
    if employee_id is not None:
        employees = employees.filter(employee_id=employee_id)

    rows = list(employees.order_by('employee_id').values(
        'employee_id', 'employee_first_name', 'employee_middle_name', 'employee_last_name',
        'employee_status',
        'employee_company_id', 'employee_company__name',
        'employee_working_location_id', 'employee_working_location__name',
        'employee_department_id', 'employee_department__name',
        'employee_designation__title',
    ))
    employee_ids = [row['employee_id'] for row in rows]

    users = HRMUser.objects.filter(employee_profile__isnull=False)
    roles = UserRoleThrough.objects.filter(userrole__is_active=True, userrole__user__employee_profile__isnull=False)
    counts = UserPermissionThrough.objects.filter(
        userpermission__is_active=True, userpermission__user__employee_profile__isnull=False,
    )
    if employee_id is not None:
        users = users.filter(employee_profile_id__in=employee_ids)
        roles = roles.filter(userrole__user__employee_profile_id__in=employee_ids)
        counts = counts.filter(userpermission__user__employee_profile_id__in=employee_ids)

    logins = {
        profile_id: {'username': username, 'is_superuser': is_superuser, 'is_active': is_active}
        for profile_id, username, is_superuser, is_active in users.order_by().values_list(
            'employee_profile_id', 'username', 'is_superuser', 'is_active',
        )
    }

    roles_by_employee = {}
    for profile_id, role_id, role_name in roles.values_list(
        'userrole__user__employee_profile_id', 'role_id', 'role__name',
    ):
        roles_by_employee.setdefault(profile_id, []).append((role_name, role_id))

    grants_by_employee = {}
    for entry in counts.values(
        'userpermission__user__employee_profile_id', 'userpermission__permission_type',
    ).annotate(total=Count('id')).order_by():
        slot = grants_by_employee.setdefault(entry['userpermission__user__employee_profile_id'], {})
        slot[entry['userpermission__permission_type']] = entry['total']

    default_role = get_default_role()
    default_role_id = default_role.pk if default_role else None

    results, companies, locations, departments = [], {}, {}, {}
    for row in rows:
        profile_id = row['employee_id']
        held = sorted(roles_by_employee.get(profile_id, []))
        login = logins.get(profile_id)
        direct = grants_by_employee.get(profile_id, {})

        results.append({
            # The employee id doubles as the HRM username, which every
            # permission endpoint resolves — so it is the row id and route param.
            'id': login['username'] if login else profile_id,
            'employee_id': profile_id,
            'name': _full_name(row),
            'status': row['employee_status'],
            'company_id': row['employee_company_id'],
            'company': row['employee_company__name'] or '',
            'location_id': row['employee_working_location_id'],
            'location': row['employee_working_location__name'] or '',
            'department_id': row['employee_department_id'],
            'department': row['employee_department__name'] or '',
            'designation': row['employee_designation__title'] or '',
            'roles': [name for name, _ in held],
            'role_ids': [role_id for _, role_id in held],
            'has_default_role': default_role_id in {role_id for _, role_id in held},
            'direct_grants': direct.get('GRANT', 0),
            'direct_denies': direct.get('DENY', 0),
            'has_login': login is not None,
            'is_superuser': bool(login and login['is_superuser']),
        })

        company_id = row['employee_company_id']
        if company_id:
            companies[company_id] = row['employee_company__name']
        if row['employee_working_location_id']:
            location = locations.setdefault(row['employee_working_location_id'], {
                'id': row['employee_working_location_id'],
                'name': row['employee_working_location__name'],
                'company_ids': set(),
            })
            if company_id:
                location['company_ids'].add(company_id)
        if row['employee_department_id']:
            department = departments.setdefault(row['employee_department_id'], {
                'id': row['employee_department_id'],
                'name': row['employee_department__name'],
                'company_ids': set(),
            })
            if company_id:
                department['company_ids'].add(company_id)

    def options(entries):
        return sorted(
            ({**entry, 'company_ids': sorted(entry['company_ids'])} for entry in entries.values()),
            key=lambda entry: (entry['name'] or '').lower(),
        )

    return {
        'employees': results,
        'default_role_id': default_role_id,
        'filters': {
            'companies': sorted(
                ({'id': company_id, 'name': name} for company_id, name in companies.items()),
                key=lambda entry: (entry['name'] or '').lower(),
            ),
            'locations': options(locations),
            'departments': options(departments),
        },
    }
