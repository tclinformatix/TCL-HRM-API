from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q

from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination

from ..models import (
    EmployeeIDCreationSettings,
    Company,
    CompanyLocation,
    CompanyDepartment,
)
from ..serializers import CompanyListSerializer
from ..serializer.company_location_serializer import CompanyLocationDropdownSerializer
from ..serializer.company_department_serializer import CompanyDepartmentDropdownSerializer
from ..serializer.employee_id_settings_serializer import (
    EmployeeIDSettingsListSerializer,
    EmployeeIDSettingsDetailSerializer,
    EmployeeIDSettingsCreateSerializer,
    EmployeeIDSettingsUpdateSerializer,
)


class CompanyEmployeeIdSettingsUtils(AuditLogMixin):
    """Business logic and data access layer for Employee ID Settings."""

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def employee_id_settings_utils(self):
        """Build metadata for filter selects and create/edit forms."""
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        location = self.request.query_params.get("location", "false")
        department = self.request.query_params.get("department", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("id_format", EmployeeIDCreationSettings.ID_FORMAT_CHOICES)
            builder.add_choices("padding_type", EmployeeIDCreationSettings.PADDING_CHOICES)
            builder.add_choices("case_format", [
                ('upper', 'UPPERCASE'),
                ('lower', 'lowercase'),
                ('title', 'Title Case'),
                ('original', 'Original Case'),
            ])

        if location == "true":
            builder.add_location()

        if department == "true":
            builder.add_department()

        return builder.build()

    def fetch_all_employee_id_settings(self):
        """Retrieve paginated employee ID settings filtered by company and search."""
        try:
            queryset = (
                EmployeeIDCreationSettings.objects.select_related('company')
                .filter(company__in=self.companies)
                .order_by('-created_at')
            )

            company_id = self.request.query_params.get("company_id")

            if not company_id:
                raise ValidationError({"company_id": "Company ID is required."})

            if company_id:
                queryset = queryset.filter(company__id=company_id)

            is_active = self.request.query_params.get("is_active")
            if is_active is not None and is_active != "":
                if is_active.lower() == 'true':
                    queryset = queryset.filter(is_active=True)
                elif is_active.lower() == 'false':
                    queryset = queryset.filter(is_active=False)

            id_format = self.request.query_params.get("id_format")
            if id_format:
                queryset = queryset.filter(id_format=id_format)

            search = self.request.query_params.get("search")
            if search:
                queryset = queryset.filter(
                    Q(company__name__icontains=search) |
                    Q(id_format__icontains=search) |
                    Q(case_format__icontains=search) |
                    Q(separator__icontains=search)
                ).distinct()

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeIDSettingsListSerializer(page, many=True, context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)

            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeIDCreationSettings',
                record_id='All'
            )
            return data

        except Exception:
            raise

    def details(self, pk):
        """Retrieve full details for a single employee ID setting."""
        try:
            instance = get_object_or_404(
                EmployeeIDCreationSettings.objects.select_related('company'),
                pk=pk
            )
            data = EmployeeIDSettingsDetailSerializer(instance, context={'request': self.request}).data
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeIDCreationSettings',
                record_id=instance.pk
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def create_employee_id_settings(self):
        """Create new employee ID settings."""
        try:
            serializer = EmployeeIDSettingsCreateSerializer(data=self.request.data, context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeIDCreationSettings',
                record_id=instance.pk,
                changes=serializer.data
            )
            return EmployeeIDSettingsDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_employee_id_settings(self, pk):
        """Update existing employee ID settings."""
        try:
            instance = get_object_or_404(EmployeeIDCreationSettings, pk=pk)
            old_data = EmployeeIDSettingsDetailSerializer(instance, context={'request': self.request}).data
            serializer = EmployeeIDSettingsUpdateSerializer(
                instance,
                data=self.request.data,
                partial=True,
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()

            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeIDCreationSettings',
                record_id=instance.pk,
                changes=changes
            )
            return EmployeeIDSettingsDetailSerializer(updated_instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_employee_id_settings(self, pk):
        """Delete employee ID settings."""
        try:
            instance = get_object_or_404(EmployeeIDCreationSettings, pk=pk)
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeIDCreationSettings',
                record_id=instance.pk
            )
            instance.delete()
            return {"message": "Employee ID settings deleted successfully."}
        except Exception:
            raise

    def preview_employee_id(self):
        """
        Preview what an employee ID will look like without generating it.
        Accepts location_id, optional department_id, and optional company_id / setting_id.
        """
        location_id = self.request.data.get('location_id')
        department_id = self.request.data.get('department_id')
        company_id = self.request.data.get('company_id')
        setting_id = self.request.data.get('setting_id')

        if not location_id:
            raise ValidationError({'location_id': 'location_id is required.'})

        location = get_object_or_404(CompanyLocation, pk=location_id)
        department = None
        if department_id:
            department = get_object_or_404(CompanyDepartment, pk=department_id)

        target_company = location.company
        if company_id:
            target_company = get_object_or_404(Company, pk=company_id)

        if setting_id:
            settings = get_object_or_404(EmployeeIDCreationSettings, pk=setting_id)
        else:
            settings = get_object_or_404(EmployeeIDCreationSettings, company=target_company)

        preview = settings.preview_format(location=location, department=department)

        self.log_action(
            request=self.request,
            action='READ',
            model_name='EmployeeIDCreationSettings',
            record_id=str(settings.id),
            changes={'preview': preview}
        )
        return {
            'company': target_company.name,
            'location': location.name,
            'department': department.name if department else None,
            **preview
        }

    @transaction.atomic
    def generate_employee_id(self):
        """
        Generate a new sequential employee ID based on location and optional department.
        """
        location_id = self.request.data.get('location_id')
        department_id = self.request.data.get('department_id')

        if not location_id:
            raise ValidationError({'location_id': 'location_id is required.'})

        location = get_object_or_404(CompanyLocation, pk=location_id)
        department = None
        if department_id:
            department = get_object_or_404(CompanyDepartment, pk=department_id)

        settings = get_object_or_404(EmployeeIDCreationSettings, company=location.company)
        new_employee_id = settings.generate_employee_id(location=location, department=department)

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EmployeeIDCreationSettings',
            record_id=str(settings.id),
            changes={
                'location_id': location.pk,
                'department_id': department.pk if department else None,
                'generated_employee_id': new_employee_id
            }
        )

        return {
            'employee_id': new_employee_id,
            'location': location.name,
            'location_id': location.id,
            'department': department.name if department else None,
            'department_id': department.id if department else None,
            'company': location.company.name,
            'company_id': location.company.id,
        }

    def analyze_existing_ids(self, pk):
        """Analyze existing employee IDs across all combinations for a company."""
        settings = get_object_or_404(EmployeeIDCreationSettings, pk=pk)
        stats = settings.get_stats_by_combination()

        self.log_action(
            request=self.request,
            action='READ',
            model_name='EmployeeIDCreationSettings',
            record_id=str(settings.id),
            changes={'operation': 'AnalyzeExistingIDs', 'stats_count': len(stats)}
        )

        return {
            'company_id': settings.company.id,
            'company_name': settings.company.name,
            'analysis_results': stats,
            'total_combinations': len(stats)
        }

    def analyze_specific_combination(self):
        """Analyze IDs for a specific location/department combination."""
        location_id = self.request.data.get('location_id')
        department_id = self.request.data.get('department_id')

        if not location_id:
            raise ValidationError({'location_id': 'location_id is required.'})

        location = get_object_or_404(CompanyLocation, pk=location_id)
        department = None
        if department_id:
            department = get_object_or_404(CompanyDepartment, pk=department_id)

        settings = get_object_or_404(EmployeeIDCreationSettings, company=location.company)
        analysis = settings.analyze_existing_employee_ids(location=location, department=department)

        return {
            'company': location.company.name,
            'location': location.name,
            'department': department.name if department else None,
            'analysis': analysis
        }

    def validate_settings(self, pk):
        """Validate settings configuration against active locations."""
        settings = get_object_or_404(EmployeeIDCreationSettings, pk=pk)
        settings.clean()

        validation_results = []
        locations = CompanyLocation.objects.filter(company=settings.company)[:5]

        for location in locations:
            try:
                preview = settings.preview_format(location=location)
                validation_results.append({
                    'location_id': location.id,
                    'location_name': location.name,
                    'preview_id': preview.get('preview_id'),
                    'valid': True,
                    'message': 'Valid configuration'
                })
            except Exception as e:
                validation_results.append({
                    'location_id': location.id,
                    'location_name': location.name,
                    'preview_id': None,
                    'valid': False,
                    'message': str(e)
                })

        return {
            'settings_valid': True,
            'company': settings.company.name,
            'validation_results': validation_results
        }

    @transaction.atomic
    def sync_with_existing_data(self, pk):
        """Synchronize settings with existing database records."""
        settings = get_object_or_404(EmployeeIDCreationSettings, pk=pk)
        stats = settings.get_stats_by_combination()

        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='EmployeeIDCreationSettings',
            record_id=str(settings.id),
            changes={'synced_combinations': len(stats)}
        )

        return {
            'message': 'Successfully synchronized with existing data.',
            'combinations_analyzed': len(stats),
            'stats': stats
        }

    def usage_statistics(self):
        """Retrieve overall usage statistics for Employee IDs."""
        from employee.models import EmployeeBasicInformation
        total_employees = EmployeeBasicInformation.objects.count()
        total_companies = Company.objects.count()
        companies_with_settings = EmployeeIDCreationSettings.objects.count()

        company_stats = []
        for comp in Company.objects.filter(id__in=[c.id for c in self.companies]):
            emp_count = EmployeeBasicInformation.objects.filter(employee_company=comp).count()
            has_settings = EmployeeIDCreationSettings.objects.filter(company=comp).exists()
            company_stats.append({
                'company_id': comp.id,
                'company_name': comp.name,
                'employee_count': emp_count,
                'has_id_settings': has_settings
            })

        return {
            'overall_stats': {
                'total_employees': total_employees,
                'total_companies': total_companies,
                'companies_with_settings': companies_with_settings,
            },
            'company_breakdown': company_stats
        }

    def validate_employee_id(self):
        """Validate if an employee ID string matches company format rules."""
        from employee.models import EmployeeBasicInformation
        employee_id = self.request.data.get('employee_id')
        company_id = self.request.data.get('company_id')

        if not employee_id or not company_id:
            raise ValidationError({
                'error': 'employee_id and company_id are required.'
            })

        company = get_object_or_404(Company, pk=company_id)
        settings = get_object_or_404(EmployeeIDCreationSettings, company=company)
        exists = EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists()

        locations = CompanyLocation.objects.filter(company=company)
        valid_format = False
        matched_location = None

        for location in locations:
            expected_prefix = settings.build_expected_prefix(location=location)
            if employee_id.startswith(expected_prefix):
                valid_format = True
                matched_location = location.name
                break

        return {
            'employee_id': employee_id,
            'company': company.name,
            'exists': exists,
            'valid_format': valid_format,
            'matched_location': matched_location
        }
