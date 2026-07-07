import io
import json
import sys
import traceback
from pathlib import Path

from django.contrib import admin, messages
from django.shortcuts import render, redirect
from django.urls import path, reverse
from django.utils import timezone

from .models import EmployeeMigrationProxy, SyncOutbox


@admin.register(SyncOutbox)
class SyncOutboxAdmin(admin.ModelAdmin):
    """
    Monitor the HRM -> ERP push outbox and dead-letter queue.

    Rows in the ``failed`` state have exhausted their automatic retries; use the
    "Re-deliver selected events" action to requeue them (e.g. after ERP is back).
    """

    list_display = ['entity_type', 'entity_id', 'action', 'status',
                    'attempts', 'created_at', 'delivered_at', 'next_retry_at']
    list_filter = ['status', 'entity_type', 'action', 'created_at']
    search_fields = ['entity_id', 'entity_type', 'last_error']
    readonly_fields = ['id', 'entity_type', 'entity_id', 'action', 'payload',
                       'status', 'attempts', 'max_attempts', 'last_error',
                       'created_at', 'updated_at', 'delivered_at', 'next_retry_at']
    ordering = ['-created_at']
    actions = ['redeliver_events']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.action(description='Re-deliver selected events')
    def redeliver_events(self, request, queryset):
        from .tasks import deliver_sync_event

        requeued = 0
        for row in queryset.exclude(status=SyncOutbox.STATUS_DELIVERED):
            row.status = SyncOutbox.STATUS_PENDING
            row.next_retry_at = timezone.now()
            row.save(update_fields=['status', 'next_retry_at', 'updated_at'])
            deliver_sync_event.delay(str(row.id))
            requeued += 1

        self.message_user(
            request, f"Re-queued {requeued} event(s) for delivery.", messages.SUCCESS)


@admin.register(EmployeeMigrationProxy)
class EmployeeMigrationAdmin(admin.ModelAdmin):
    """
    Admin tool for migrating employee data from the KGeCom (old MSSQL) database
    into the NEXORA HRM (new PostgreSQL) database.
    """

    # Disable standard CRUD actions – this is a tool page, not a data list.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.is_staff

    # ------------------------------------------------------------------
    # Custom URLs
    # ------------------------------------------------------------------
    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                'run/',
                self.admin_site.admin_view(self._run_migration_view),
                name='sync_provider_run_employee_migration',
            ),
            path(
                'delete/',
                self.admin_site.admin_view(self._delete_view),
                name='sync_provider_employee_delete',
            ),
            path(
                'delete/run/',
                self.admin_site.admin_view(self._run_delete_view),
                name='sync_provider_run_employee_delete',
            ),
        ]
        return custom_urls + urls

    # ------------------------------------------------------------------
    # Override changelist → show the migration form instead of a record list
    # ------------------------------------------------------------------
    def changelist_view(self, request, extra_context=None):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Migrate Employee Data from KGeCom Database',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'default_batch_size': 100,
            'delete_url': reverse('admin:sync_provider_employee_delete'),
        }
        return render(request, 'admin/sync_provider/employee_migration_form.html', context)

    # ------------------------------------------------------------------
    # Migration execution view (POST only)
    # ------------------------------------------------------------------
    def _run_migration_view(self, request):
        if request.method != 'POST':
            return redirect(
                reverse('admin:sync_provider_employeemigrationproxy_changelist')
            )

        batch_size = max(1, int(request.POST.get('batch_size', 100) or 100))
        continue_on_error = request.POST.get('continue_on_error') == 'on'
        migrate_employees = request.POST.get('migrate_employees') == 'on'

        if not migrate_employees:
            messages.error(request, 'Please tick the employees migration checkbox to proceed.')
            return redirect(
                reverse('admin:sync_provider_employeemigrationproxy_changelist')
            )

        # Capture stdout so we can display it in the results page
        output_buffer = io.StringIO()
        old_stdout = sys.stdout
        sys.stdout = output_buffer

        stats = {}
        error_msg = None
        orchestrator = None

        try:
            from .employee_migrator_from_kgecom.connection import MSSM
            from .employee_migrator_from_kgecom.employee_migration_orchestrator import EmployeeMigrationOrchestrator

            old_conn = MSSM().get_old_db_connection()
            orchestrator = EmployeeMigrationOrchestrator(old_conn)

            orchestrator.config.CONTINUE_ON_ERROR = continue_on_error
            orchestrator.employee_migrator.config.CONTINUE_ON_ERROR = continue_on_error

            orchestrator.run_migration(batch_size=batch_size)

            stats = orchestrator.get_stats()
            old_conn.close()

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()
        finally:
            sys.stdout = old_stdout
            if orchestrator:
                try:
                    orchestrator.cleanup()
                except Exception:
                    pass

        log_output = output_buffer.getvalue()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Employee Migration Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'stats': stats,
            'error_msg': error_msg,
            'log_output': log_output,
            'batch_size': batch_size,
            'continue_on_error': continue_on_error,
        }
        return render(request, 'admin/sync_provider/employee_migration_results.html', context)

    # ------------------------------------------------------------------
    # Delete confirmation view
    # ------------------------------------------------------------------
    def _delete_view(self, request):
        from .employee_migrator_from_kgecom.config import EmployeeMigrationConfiguration
        config = EmployeeMigrationConfiguration()
        map_path = Path(config.MAPPING_FOLDER_PATH) / config.EMPLOYEE_MAPPING_FILE
        mapping = {}
        if map_path.exists():
            try:
                mapping = json.loads(map_path.read_text())
            except Exception:
                pass

        steps = [
            {
                'key': 'employees',
                'label': 'Employees (EmployeeBasicInformation)',
                'count': len(mapping.get('employees', {})),
            },
        ]
        context = {
            **self.admin_site.each_context(request),
            'title': 'Delete Employee Migration Data',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'steps': steps,
            'mapping_exists': map_path.exists(),
            'confirm_url': reverse('admin:sync_provider_run_employee_delete'),
            'back_url': reverse('admin:sync_provider_employeemigrationproxy_changelist'),
        }
        return render(request, 'admin/sync_provider/migration_delete_confirm.html', context)

    # ------------------------------------------------------------------
    # Delete execution view (POST only)
    # ------------------------------------------------------------------
    def _run_delete_view(self, request):
        if request.method != 'POST':
            return redirect(reverse('admin:sync_provider_employee_delete'))

        selected = request.POST.getlist('steps')
        deleted = {}
        error_msg = None

        try:
            from .employee_migrator_from_kgecom.config import EmployeeMigrationConfiguration
            config = EmployeeMigrationConfiguration()
            map_path = Path(config.MAPPING_FOLDER_PATH) / config.EMPLOYEE_MAPPING_FILE
            mapping = json.loads(map_path.read_text()) if map_path.exists() else {}

            if 'employees' in selected:
                from employee.models import EmployeeBasicInformation
                employee_ids = list(mapping.get('employees', {}).values())
                count, _ = EmployeeBasicInformation.objects.filter(
                    employee_id__in=employee_ids
                ).delete()
                deleted['employees'] = count
                mapping['employees'] = {}

            map_path.write_text(json.dumps(mapping, indent=2))

        except Exception as exc:
            error_msg = str(exc)
            traceback.print_exc()

        context = {
            **self.admin_site.each_context(request),
            'title': 'Employee Delete Results',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'deleted': deleted,
            'error_msg': error_msg,
            'back_url': reverse('admin:sync_provider_employeemigrationproxy_changelist'),
        }
        return render(request, 'admin/sync_provider/migration_delete_results.html', context)
