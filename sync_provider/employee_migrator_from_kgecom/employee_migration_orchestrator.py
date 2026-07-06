import os
from .config import EmployeeMigrationConfiguration
from .employee_migration_mapper import EmployeeMigrationMapper
from .employee_migrator import EmployeeMigrator


class EmployeeMigrationOrchestrator:
    """
    Orchestrates the employee migration pipeline:
      Step 1 – Employees  (dbo.Employee → EmployeeBasicInformation)
    """

    def __init__(self, old_connection):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()

        self.config = EmployeeMigrationConfiguration()

        map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.EMPLOYEE_MAPPING_FILE,
        )
        self.mapper = EmployeeMigrationMapper(mapping_file_path=map_path)

        self.employee_migrator = EmployeeMigrator(
            self.old_db_cursor, self.mapper, self.config
        )

    # ------------------------------------------------------------------
    # Run helpers
    # ------------------------------------------------------------------

    def run_migration(self, batch_size: int = 100) -> None:
        """Run the full migration pipeline."""
        self.employee_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    # ------------------------------------------------------------------
    # Stats / Cleanup
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Return per-step stats for display in the admin results page."""
        return {
            'employees': dict(self.employee_migrator.stats),
        }

    def cleanup(self) -> None:
        """Close the old DB cursor."""
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
