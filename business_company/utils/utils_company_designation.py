from rest_framework import status
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction, IntegrityError
from django.db.models import Q

from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination

from ..models import Designation, Company, CompanyDepartment
from ..serializers import CompanyListSerializer
from ..serializer.company_designation_serializer import (
    CompanyDesignationListSerializer,
    CompanyDesignationDropdownSerializer,
    CompanyDesignationDetailSerializer,
    CompanyDesignationCreateSerializer,
    CompanyDesignationUpdateSerializer,
)


class CompanyDesignationUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_designation_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        employee = self.request.query_params.get("employee", "false")
        department = self.request.query_params.get("department", "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)

        if department == "true":
            builder.add_department()

        if employee == "true":
            builder.add_employee(status=['Active'])

        return builder.build()

    def fetch_all_designations(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError({"company_id": "Company ID is required."})

            queryset = Designation.objects.select_related('company').filter(company__id=company_id).order_by('-created_at')

            department_id = self.request.query_params.get("department_id")
            if department_id:
                queryset = queryset.filter(employeebasicinformation__employee_department_id=department_id).distinct()


            is_management = self.request.query_params.get("is_management")
            if is_management is not None and is_management != "":
                queryset = queryset.filter(is_management=(str(is_management).lower() == "true"))

            is_executive = self.request.query_params.get("is_executive")
            if is_executive is not None and is_executive != "":
                queryset = queryset.filter(is_executive=(str(is_executive).lower() == "true"))

            search = self.request.query_params.get("search")
            if search:
                queryset = queryset.filter(
                    Q(title__icontains=search) |
                    Q(designation_code__icontains=search) |
                    Q(description__icontains=search)
                ).distinct()

            paginated = self.request.query_params.get("paginated", "false")
            page = self.request.query_params.get("page")

            if paginated == "true" or page is not None:
                paginator = Pagination()
                page_queryset = paginator.paginate_queryset(queryset, self.request)
                serializer = CompanyDesignationListSerializer(page_queryset, many=True, context={'request': self.request})
                data = paginator.get_paginated_response(serializer.data)
            else:
                serializer = CompanyDesignationListSerializer(queryset, many=True, context={'request': self.request})
                data = serializer.data

            self.log_action(
                request=self.request,
                action='READ',
                model_name='Designation',
                record_id='All'
            )
            return data

        except Exception:
            raise

    def details(self, pk):
        try:
            instance = get_object_or_404(
                Designation.objects.select_related('company'),
                pk=pk
            )
            self.log_action(
                request=self.request,
                action='READ',
                model_name='Designation',
                record_id=instance.pk
            )
            return CompanyDesignationDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def create_company_designation(self):
        try:
            serializer = CompanyDesignationCreateSerializer(data=self.request.data, context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='Designation',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyDesignationDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company_designation(self, pk):
        try:
            designation = get_object_or_404(Designation, pk=pk)
            old_data = CompanyDesignationDetailSerializer(designation, context={'request': self.request}).data
            serializer = CompanyDesignationUpdateSerializer(
                designation, data=self.request.data, partial=True, context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='Designation',
                record_id=designation.pk,
                changes=changes
            )
            return CompanyDesignationDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company_designation(self, pk):
        try:
            designation = get_object_or_404(Designation, pk=pk)
            if designation.employeebasicinformation_set.exists():
                raise ValidationError(
                    "This designation cannot be deleted because employees are assigned to it. "
                    "Reassign or remove them first."
                )
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='Designation',
                record_id=designation.pk
            )
            designation.delete()
            return {'message': 'Designation deleted successfully'}
        except Exception:
            raise

    @transaction.atomic
    def bulk_create_designations(self):
        try:
            designations_data = self.request.data.get("designations", self.request.data)
            if not isinstance(designations_data, list) or not designations_data:
                raise ValidationError("designations list is required and cannot be empty.")

            created_designations = []
            validation_errors = []

            for i, data in enumerate(designations_data):
                serializer = CompanyDesignationCreateSerializer(data=data, context={'request': self.request})
                if not serializer.is_valid():
                    validation_errors.append({
                        'index': i,
                        'title': data.get('title', f'Designation {i+1}'),
                        'errors': serializer.errors
                    })

            if validation_errors:
                raise ValidationError({
                    'error': 'Validation failed for some designations',
                    'validation_errors': validation_errors,
                    'total_requested': len(designations_data),
                    'failed_validations': len(validation_errors)
                })

            for data in designations_data:
                serializer = CompanyDesignationCreateSerializer(data=data, context={'request': self.request})
                serializer.is_valid(raise_exception=True)
                instance = serializer.save()
                created_designations.append(
                    CompanyDesignationDetailSerializer(instance, context={'request': self.request}).data
                )

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='Designation',
                record_id='bulk_create',
                changes={
                    'operation': 'bulk_create_designations',
                    'total_created': len(created_designations)
                }
            )

            return {
                'message': f'Successfully created {len(created_designations)} designations',
                'summary': {
                    'total_requested': len(designations_data),
                    'successfully_created': len(created_designations),
                },
                'created_designations': created_designations
            }
        except Exception:
            raise

    @transaction.atomic
    def assign_employee_to_designation(self):
        try:
            from employee.models import EmployeeBasicInformation

            employee_id = self.request.data.get('employee_id')
            designation_id = self.request.data.get('designation_id')

            if not employee_id or not designation_id:
                raise ValidationError("employee_id and designation_id are required.")

            employee = get_object_or_404(EmployeeBasicInformation, pk=employee_id)
            designation = get_object_or_404(Designation, pk=designation_id)

            if designation.company != employee.employee_company:
                raise ValidationError("Designation does not belong to employee company.")

            old_designation = employee.employee_designation
            employee.employee_designation = designation
            employee.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='Designation, EmployeeBasicInformation',
                record_id=f"Designation {designation_id}, Employee {employee_id}",
                changes={
                    'old_designation': old_designation.title if old_designation else None,
                    'new_designation': designation.title
                }
            )

            return {
                'message': 'Employee designation updated successfully',
                'employee': {
                    'id': employee.employee_id,
                    'name': employee.employee_full_name(),
                    'old_designation': old_designation.title if old_designation else None,
                    'new_designation': designation.title
                }
            }
        except Exception:
            raise

    @transaction.atomic
    def remove_employee_designation(self):
        try:
            from employee.models import EmployeeBasicInformation

            employee_id = self.request.data.get('employee_id')
            designation_id = self.request.data.get('designation_id')

            if not employee_id:
                raise ValidationError("employee_id is required.")

            employee = get_object_or_404(EmployeeBasicInformation, pk=employee_id)

            if designation_id:
                designation = get_object_or_404(Designation, pk=designation_id)
                if designation.company != employee.employee_company:
                    raise ValidationError("Designation does not belong to employee company.")

            old_designation = employee.employee_designation
            employee.employee_designation = None
            employee.save()

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='Designation, EmployeeBasicInformation',
                record_id=f"Employee {employee_id}",
                changes={
                    'old_designation': old_designation.title if old_designation else None,
                    'new_designation': None
                }
            )

            return {
                'message': 'Employee designation removed successfully',
                'employee': {
                    'id': employee.employee_id,
                    'name': employee.employee_full_name(),
                    'old_designation': old_designation.title if old_designation else None,
                    'new_designation': None
                }
            }
        except Exception:
            raise

    def get_designation_employees(self, pk):
        try:
            from employee.models import EmployeeBasicInformation

            designation = get_object_or_404(Designation, pk=pk)
            employees = EmployeeBasicInformation.objects.filter(
                employee_designation=designation,
                employee_status='Active'
            ).select_related('employee_department', 'employee_company', 'employee_working_location')

            employees_data = []
            for emp in employees:
                employees_data.append({
                    'employee_id': emp.employee_id,
                    'full_name': emp.employee_full_name(),
                    'department': emp.employee_department.name if emp.employee_department else None,
                    'location': emp.employee_working_location.name if emp.employee_working_location else None,
                    'status': emp.employee_status,
                    'joining_date': emp.employee_joining_date
                })

            self.log_action(
                request=self.request,
                action='READ',
                model_name='Designation, EmployeeBasicInformation',
                record_id=designation.pk
            )

            return {
                'designation': {
                    'id': designation.id,
                    'title': designation.title,
                    'is_management': designation.is_management,
                    'is_executive': designation.is_executive
                },
                'total_employees': len(employees_data),
                'employees': employees_data
            }
        except Exception:
            raise

    def get_by_department(self, department_id):
        try:
            department = get_object_or_404(CompanyDepartment, pk=department_id)
            designations = Designation.objects.filter(company=department.company).order_by('-designation_weight', 'title')
            serializer = CompanyDesignationDropdownSerializer(designations, many=True, context={'request': self.request})

            self.log_action(
                request=self.request,
                action='READ',
                model_name='Designation, CompanyDepartment',
                record_id=f"Department {department.name}",
            )

            return {
                'department_id': department_id,
                'department_name': department.name,
                'designations': serializer.data
            }
        except Exception:
            raise

    @transaction.atomic
    def bulk_assign_employees(self):
        try:
            from employee.models import EmployeeBasicInformation

            employee_ids = self.request.data.get('employee_ids', [])
            designation_id = self.request.data.get('designation_id')

            if not employee_ids or not designation_id:
                raise ValidationError("employee_ids and designation_id are required.")

            if not isinstance(employee_ids, list):
                raise ValidationError("employee_ids must be a list.")

            designation = get_object_or_404(Designation, pk=designation_id)
            employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)

            updated_employees = []
            skipped_employees = []

            for employee in employees:
                if designation.company != employee.employee_company:
                    skipped_employees.append({
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'reason': 'Employee and designation belong to different companies'
                    })
                    continue

                old_designation = employee.employee_designation
                employee.employee_designation = designation
                employee.save()

                updated_employees.append({
                    'employee_id': employee.employee_id,
                    'name': employee.employee_full_name(),
                    'old_designation': old_designation.title if old_designation else None,
                    'new_designation': designation.title
                })

            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='Designation, EmployeeBasicInformation',
                record_id=f"Bulk assign designation {designation.title}",
                changes={'updated': updated_employees, 'skipped': skipped_employees}
            )

            return {
                'message': f'Successfully assigned {designation.title} to {len(updated_employees)} employees',
                'updated_employees': updated_employees,
                'skipped_employees': skipped_employees
            }
        except Exception:
            raise
