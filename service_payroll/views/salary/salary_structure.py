from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class SalaryStructureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structures.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryStructure.objects.filter(company__in=companies).select_related('company', 'salary_grade').all()

    @require_permission(['salary-allowance-deduction','salary-structures','employee-salary-management', 'salary-increment-approval'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary structures"""
        queryset = self.get_queryset(request)
        serializer = SalaryStructureSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryStructure',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['salary-allowance-deduction','salary-structures'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_salary_structure(self, request, pk=None):
        """Fetch a single salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)
            serializer = SalaryStructureDetailSerializer(salary_structure)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructure',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['create'])
    @action(detail=False, methods=['post'])
    def create_salary_structure(self, request):
        """Create a new salary structure"""
        serializer = SalaryStructureSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                salary_structure = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructure',
                    record_id=str(salary_structure.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-structures'],['update'])
    @action(detail=True, methods=['put'])
    def update_salary_structure(self, request, pk=None):
        """Update a salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)

            # Get old data for change tracking
            old_data = SalaryStructureSerializer(salary_structure).data

            serializer = SalaryStructureSerializer(salary_structure, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryStructure',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_salary_structure(self, request, pk=None):
        """Delete a salary structure"""
        try:
            salary_structure = get_object_or_404(SalaryStructure, pk=pk)

            # Get data for logging before deleting
            salary_structure_data = SalaryStructureSerializer(salary_structure).data

            with transaction.atomic():
                salary_structure.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructure',
                    record_id=pk,
                    changes=salary_structure_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def get_related_data(self, request):
        """Get related data for salary structure creation/editing"""
        try:
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            company_ids = [pk.pk for pk in companies]
            # Get companies
            companies = Company.objects.filter(status='ACTIVE',pk__in=company_ids)
            companies_data = CompanyListSerializer(companies, many=True).data

            # Get salary grades
            salary_grades = SalaryGrade.objects.filter(is_active=True)
            salary_grades_data = SalaryGradeListSerializer(salary_grades, many=True).data

            data = {
                'companies': companies_data,
                'salary_grades': salary_grades_data,
            }

            return Response(data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)