import re
from typing import List, Dict, Any, Optional
from django.db import transaction
from django.contrib.auth import get_user_model

User = get_user_model()

from .employee_migration_mapper import EmployeeMigrationMapper
from .config import EmployeeMigrationConfiguration

from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeBasicInformationSerializer


class EmployeeMigrator:

    def __init__(self, old_cursor, mapper: EmployeeMigrationMapper, config: EmployeeMigrationConfiguration):
        # Bug fix: trailing commas removed (they created tuples instead of assigning values)
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}

    def fetch_employees_from_old_database(self):
        query = f"""
            SELECT Id, EmployeeId, Name
            FROM {self.config.OLD_DB_TABLE['employee']}
            WHERE CompanyId={self.config.COMPANY_ID_OLD}
        """
        print(f"\n🔍 Fetching employees from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} employees")
        return results

    def migrate_employee(self, old_employee: Dict[str, Any]):
        old_id = old_employee['Id']

        if self.mapper.has_mapping(old_id):
            existing_id = self.mapper.get_new_pk(old_id)
            print(f"  ⭐ Employee ID {old_id} already migrated ({existing_id})")
            self.stats['skipped'] += 1
            return existing_id

        try:
            name = (old_employee.get('Name') or '').strip()
            if not name:
                print(f"  ⚠️  Skipping Employee ID {old_id}: missing name")
                self.stats['failed'] += 1
                return None

            employee_id = (old_employee.get('EmployeeId') or '').strip()
            if not employee_id:
                print(f"  ⚠️  Skipping Employee ID {old_id}: missing Employee ID")
                self.stats['failed'] += 1
                return None

            # Idempotency: check by Employee ID (globally unique)
            existing = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
            if existing:
                print(f"  ℹ️  Employee '{employee_id}' already exists ({existing.employee_id})")
                self.mapper.add_mapping(old_id, existing.employee_id)
                self.stats['skipped'] += 1
                return existing.employee_id

            # Bug fix: split_name now consistently returns a tuple (first, middle, last)
            first_name, middle_name, last_name = self.split_name(full_name=name)

            serializer = EmployeeBasicInformationSerializer(
                data={
                    "employee_id": employee_id,
                    "employee_first_name": first_name,
                    "employee_middle_name": middle_name,
                    "employee_last_name": last_name,
                    "employee_company": self.config.COMPANY_ID_NEW,
                    "employee_status":"Inactive",
                }
            )
            if serializer.is_valid():
                with transaction.atomic():
                    employee = serializer.save()

                    if not User.objects.filter(username=employee.employee_id).exists():
                        user = User(
                            username=employee.employee_id,
                            employee_profile=employee,
                            is_active=False,
                            is_verified=True
                        )
                        pre_fix = employee.employee_company.employee_id_prefix
                        user.set_password(f"{pre_fix}@{employee.employee_id}")
                        user.save()

                # Bug fix: removed incorrect 'categories' argument from add_mapping
                self.mapper.add_mapping(old_id, employee.employee_id)
                print(f"  ✅ Employee: {old_id} → {employee.employee_id}")
                self.stats['migrated'] += 1
                return employee.employee_id
            else:
                print(f"  ❌ Serializer errors for Employee ID {old_id}: {serializer.errors}")
                self.stats['failed'] += 1
                return None

        except Exception as e:
            print(f"  ❌ Error migrating Employee ID {old_id}: {e}")
            import traceback; traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🗂️  STARTING EMPLOYEE MIGRATION")
        print("=" * 70)

        old_employees = self.fetch_employees_from_old_database()
        self.stats['total'] = len(old_employees)
        if not old_employees:
            print("⚠️  No employees found")
            return

        total_batches = (len(old_employees) + batch_size - 1) // batch_size
        for batch_num in range(total_batches):
            start = batch_num * batch_size
            end = min(start + batch_size, len(old_employees))
            print(f"\n📦 Batch {batch_num + 1}/{total_batches} (Records {start + 1}-{end})")
            print("-" * 70)
            for emp in old_employees[start:end]:
                self.migrate_employee(emp)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 EMPLOYEE MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total:       {self.stats['total']}")
        print(f"  ✅ Migrated:  {self.stats['migrated']}")
        print(f"  ⭐ Skipped:   {self.stats['skipped']}")
        print(f"  ❌ Failed:    {self.stats['failed']}")
        if self.stats['total'] > 0:
            rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success:     {rate:.1f}%")
        print("=" * 70 + "\n")

    def split_name(self, full_name: str):
        """
        Split a full name string into (first_name, middle_name, last_name) tuple.
        Handles titles (Mr, Dr, etc.) and suffixes (Retd, Jr, etc.).
        Always returns a tuple of three strings.
        """
        TITLES = {
            "mr", "mrs", "ms", "dr", "prof", "lt", "col", "maj", "capt",
            "sir", "madam"
        }
        SUFFIXES = {
            "retd", "retired", "jr", "sr"
        }

        name = full_name.strip()

        # Extract bracketed suffixes like (Retd)
        bracket_suffixes = re.findall(r"\(.*?\)", name)
        name = re.sub(r"\(.*?\)", "", name).strip()

        tokens = name.split()

        # Bug fix: all branches now return a consistent tuple (first, middle, last)
        if not tokens:
            return ("", "", "")

        # Step 1: Identify prefix titles
        prefix_tokens = []
        core_tokens = []
        for token in tokens:
            token_clean = token.lower().replace(".", "")
            if not core_tokens and token_clean in TITLES:
                prefix_tokens.append(token)
            else:
                core_tokens.append(token)

        # Step 2: Identify suffixes at end
        suffix_tokens = []
        while core_tokens:
            token_clean = core_tokens[-1].lower().replace(".", "")
            if token_clean in SUFFIXES:
                suffix_tokens.insert(0, core_tokens.pop())
            else:
                break

        suffix_tokens.extend(bracket_suffixes)

        # Step 3: Assign name parts
        if len(core_tokens) == 0:
            first = " ".join(prefix_tokens)
            return (first, "", "")

        elif len(core_tokens) == 1:
            first = " ".join(prefix_tokens + [core_tokens[0]])
            last = " ".join(suffix_tokens)
            return (first, "", last)

        elif len(core_tokens) == 2:
            first = " ".join(prefix_tokens + [core_tokens[0]])
            last = " ".join([core_tokens[1]] + suffix_tokens)
            return (first, "", last)

        else:
            first = " ".join(prefix_tokens + [core_tokens[0]])
            middle = " ".join(core_tokens[1:-1])
            last = " ".join([core_tokens[-1]] + suffix_tokens)
            return (first, middle, last)
