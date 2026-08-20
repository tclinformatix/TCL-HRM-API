from django.db import transaction
from django.db.models import Q, Max, Min
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class SalaryGradeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary grades.
    Handles company-specific compensation level management.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryGrade.objects.filter(company__in=companies).select_related('company')

    @require_permission(['salary-grades'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary grades"""
        queryset = self.get_queryset(request)

        data=[]
        for queries in queryset:
            data.append(
                    {
                        'id': queries.pk,
                        'company_pk': queries.company.pk if queries.company else None,
                        'company_name': queries.company.name if queries.company else None,
                        'grade_name': queries.grade_name,
                        'grade_code': queries.grade_code,
                        'min_salary': queries.min_salary,
                        'max_salary': queries.max_salary,
                        'salary_range': f"{queries.min_salary} - {queries.max_salary}",
                        'description': queries.description,
                        'is_active': queries.is_active,
                        'created_at': queries.created_at,
                        'updated_at': queries.updated_at 
                    }
            )

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryGrade',
            record_id='all'
        )

        return Response(data, status=status.HTTP_200_OK)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_salary_grade(self, request, pk=None):
        """Fetch salary grade by ID"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)
            serializer = SalaryGradeSerializer(salary_grade)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch salary grades by company ID"""
        company_id = request.query_params.get('company_id')

        if not company_id:
            return Response(
                {"error": "company_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = SalaryGrade.objects.filter(company_id=company_id).select_related('company')
            serializer = SalaryGradeListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=f"company_{company_id}"
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Failed to fetch salary grades for company"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_active_grades(self, request):
        """Fetch active salary grades"""
        company_id = request.query_params.get('company_id')

        queryset = SalaryGrade.objects.filter(is_active=True).select_related('company')

        if company_id:
            queryset = queryset.filter(company_id=company_id)

        serializer = SalaryGradeListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryGrade',
            record_id='active_grades' + (f"_company_{company_id}" if company_id else "")
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_salary_range(self, request):
        """Fetch salary grades by salary range"""
        company_id = request.query_params.get('company_id')
        min_salary = request.query_params.get('min_salary')
        max_salary = request.query_params.get('max_salary')

        queryset = SalaryGrade.objects.select_related('company')

        if company_id:
            queryset = queryset.filter(company_id=company_id)

        if min_salary:
            try:
                min_sal = float(min_salary)
                queryset = queryset.filter(min_salary__gte=min_sal)
            except ValueError:
                return Response(
                    {"error": "Invalid min_salary value"},
                    status=status.HTTP_400_BAD_REQUEST
                )

        if max_salary:
            try:
                max_sal = float(max_salary)
                queryset = queryset.filter(max_salary__lte=max_sal)
            except ValueError:
                return Response(
                    {"error": "Invalid max_salary value"},
                    status=status.HTTP_400_BAD_REQUEST
                )

        serializer = SalaryGradeListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryGrade',
            record_id=f"salary_range_{min_salary}_{max_salary}" + (f"_company_{company_id}" if company_id else "")
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['salary-grades'],['create'])
    @action(detail=False, methods=['post'])
    def create_salary_grade(self, request):
        """Create new salary grade"""
        serializer = SalaryGradeSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    salary_grade = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryGrade',
                        record_id=str(salary_grade.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except ValidationError as e:
                return Response(
                    {"error": str(e)},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except Exception as e:
                return Response(
                    {"error": "Failed to create salary grade"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-grades'],['update'])
    @action(detail=True, methods=['put'])
    def update_salary_grade(self, request, pk=None):
        """Update salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)

            # Get old data for change tracking
            old_data = SalaryGradeSerializer(salary_grade).data

            serializer = SalaryGradeSerializer(salary_grade, data=request.data)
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
                        model_name='SalaryGrade',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['patch'])
    def partial_update_salary_grade(self, request, pk=None):
        """Partially update salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)

            # Get old data for change tracking
            old_data = SalaryGradeSerializer(salary_grade).data

            serializer = SalaryGradeSerializer(salary_grade, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = SalaryGradeSerializer(salary_grade).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryGrade',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-grades'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_salary_grade(self, request, pk=None):
        """Delete salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)

            # Get data for logging before deleting
            salary_grade_data = SalaryGradeSerializer(salary_grade).data

            with transaction.atomic():
                salary_grade.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryGrade',
                    record_id=str(pk),
                    changes=salary_grade_data
                )

                return Response(
                    {"message": "Salary grade deleted successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-grades'],['update'])
    @action(detail=True, methods=['post'])
    def toggle_status(self, request, pk=None):
        """Toggle active/inactive status of salary grade"""
        try:
            salary_grade = get_object_or_404(SalaryGrade, id=pk)

            # Get old data for change tracking
            old_data = SalaryGradeSerializer(salary_grade).data

            # Toggle status
            salary_grade.is_active = not salary_grade.is_active
            salary_grade.save()

            # Get new data and compare for changes
            new_data = SalaryGradeSerializer(salary_grade).data
            changes = self._get_changes(old_data, new_data)

            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='SalaryGrade',
                record_id=str(pk),
                changes={
                    'action': 'TOGGLE_STATUS',
                    **(changes or {})
                }
            )

            return Response(new_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Salary grade not found"},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['salary-grades'],['update'])
    @action(detail=False, methods=['post'])
    def bulk_status_update(self, request):
        """Bulk update status of multiple salary grades"""
        grade_ids = request.data.get('grade_ids', [])
        is_active = request.data.get('is_active')

        if not grade_ids:
            return Response(
                {"error": "grade_ids list is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if is_active is None:
            return Response(
                {"error": "is_active status is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            updated_grades = []

            with transaction.atomic():
                for grade_id in grade_ids:
                    try:
                        salary_grade = SalaryGrade.objects.get(id=grade_id)

                        # Get old data for change tracking
                        old_data = SalaryGradeSerializer(salary_grade).data

                        # Update status
                        salary_grade.is_active = is_active
                        salary_grade.save()

                        # Get new data and compare for changes
                        new_data = SalaryGradeSerializer(salary_grade).data
                        changes = self._get_changes(old_data, new_data)

                        # Log individual updates
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='SalaryGrade',
                            record_id=str(grade_id),
                            changes={
                                'action': 'BULK_STATUS_UPDATE',
                                **(changes or {})
                            }
                        )

                        updated_grades.append(new_data)
                    except SalaryGrade.DoesNotExist:
                        return Response(
                            {"error": f"Salary grade {grade_id} not found"},
                            status=status.HTTP_404_NOT_FOUND
                        )

            return Response({
                "message": f"Updated {len(updated_grades)} salary grades",
                "updated_grades": updated_grades
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-grades'],['view'])
    @action(detail=False, methods=['get'])
    def get_grade_statistics(self, request):
        """Get salary grade statistics for a company"""
        company_id = request.query_params.get('company_id')

        if not company_id:
            return Response(
                {"error": "company_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            grades = SalaryGrade.objects.filter(company_id=company_id)

            stats = {
                'total_grades': grades.count(),
                'active_grades': grades.filter(is_active=True).count(),
                'inactive_grades': grades.filter(is_active=False).count(),
                'min_salary_range': grades.aggregate(
                    min_salary=Min('min_salary'),
                    max_salary=Max('max_salary')
                )
            }

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=f"statistics_company_{company_id}"
            )

            return Response(stats, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Failed to fetch statistics"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['salary-grades'],['create'])
    @action(detail=False, methods=['post'])
    def clone_grade(self, request):
        """Clone salary grade to another company or within same company"""
        source_grade_id = request.data.get('source_grade_id')
        target_company_id = request.data.get('target_company_id')
        new_grade_code = request.data.get('new_grade_code')
        new_grade_name = request.data.get('new_grade_name')

        if not source_grade_id:
            return Response(
                {"error": "source_grade_id is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not target_company_id:
            return Response(
                {"error": "target_company_id is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not new_grade_code:
            return Response(
                {"error": "new_grade_code is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            source_grade = get_object_or_404(SalaryGrade, id=source_grade_id)
            target_company = get_object_or_404(Company, id=target_company_id)

            # Check if grade code already exists in target company
            if SalaryGrade.objects.filter(company=target_company, grade_code=new_grade_code).exists():
                return Response(
                    {"error": f"Grade code '{new_grade_code}' already exists in target company"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Clone the grade
                new_grade = SalaryGrade.objects.create(
                    company=target_company,
                    grade_name=new_grade_name or source_grade.grade_name,
                    grade_code=new_grade_code,
                    min_salary=source_grade.min_salary,
                    max_salary=source_grade.max_salary,
                    description=source_grade.description,
                    is_active=source_grade.is_active
                )

                serializer = SalaryGradeSerializer(new_grade)

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryGrade',
                    record_id=str(new_grade.id),
                    changes={
                        'action': 'CLONE',
                        'source_id': str(source_grade_id),
                        'source_company': source_grade.company.name,
                        'target_company': target_company.name,
                        **serializer.data
                    }
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def search_grades(self, request):
        """Search salary grades by name or code"""
        search_term = request.query_params.get('search')
        company_id = request.query_params.get('company_id')

        if not search_term:
            return Response(
                {"error": "search parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = SalaryGrade.objects.select_related('company')

            if company_id:
                queryset = queryset.filter(company_id=company_id)

            # Search in grade_name and grade_code
            queryset = queryset.filter(
                Q(grade_name__icontains=search_term) |
                Q(grade_code__icontains=search_term)
            )

            serializer = SalaryGradeListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryGrade',
                record_id=f"search_{search_term}" + (f"_company_{company_id}" if company_id else "")
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Search failed"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )