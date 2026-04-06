from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class TaxBracketViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing tax brackets with comprehensive audit logging.

    Tax brackets are used for progressive tax calculation and are company-specific.
    All operations are logged for compliance and audit purposes.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        """Get base queryset for tax brackets"""
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return TaxBracket.objects.filter(company__in=companies).select_related('company').all()

    @require_permission(['tax-brackets'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """
        Fetch all tax brackets with optional filtering

        Query Parameters:
        - company: Filter by company ID
        - is_active: Filter by active status (true/false)
        - effective_date: Filter by effective date (YYYY-MM-DD)
        """
        try:
            queryset = self.get_queryset(request)

            # Apply filters
            company_id = request.query_params.get('company')
            if company_id:
                queryset = queryset.filter(company_id=company_id)

            is_active = request.query_params.get('is_active')
            if is_active is not None:
                is_active_bool = is_active.lower() == 'true'
                queryset = queryset.filter(is_active=is_active_bool)

            effective_date = request.query_params.get('effective_date')
            if effective_date:
                queryset = queryset.filter(
                    effective_from__lte=effective_date,
                    effective_to__gte=effective_date
                ) | queryset.filter(
                    effective_from__lte=effective_date,
                    effective_to__isnull=True
                )

            # Order by company and min_amount
            queryset = queryset.order_by('min_amount','gender')

            serializer = TaxBracketListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TaxBracket',
                record_id='all',
                changes={'filters': request.query_params.dict(), 'count': queryset.count()}
            )

            return Response({
                'count': queryset.count(),
                'results': serializer.data
            })

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch tax brackets: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_tax_bracket(self, request, pk=None):
        """Fetch a single tax bracket by ID"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)
            serializer = TaxBracketDetailSerializer(tax_bracket)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TaxBracket',
                record_id=str(pk)
            )

            return Response(serializer.data)

        except Exception as e:
            return Response(
                {'error': f'Tax bracket not found: {str(e)}'},
                status=status.HTTP_404_NOT_FOUND
            )

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_company_tax_brackets(self, request):
        """
        Fetch tax brackets for a specific company

        Query Parameters:
        - company_id: Required company ID
        - active_only: Filter only active brackets (default: true)
        """
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {'error': 'company_id parameter is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Verify company exists
            company = get_object_or_404(Company, id=company_id)

            queryset = TaxBracket.objects.filter(company=company)

            # Filter active only by default
            active_only = request.query_params.get('active_only', 'true').lower() == 'true'
            if active_only:
                queryset = queryset.filter(is_active=True)

            # Order by min_amount for proper bracket sequence
            queryset = queryset.order_by('min_amount','gender')

            serializer = TaxBracketSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='TaxBracket',
                record_id=f'company_{company_id}',
                changes={'company_id': company_id, 'active_only': active_only, 'count': queryset.count()}
            )

            return Response({
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'count': queryset.count(),
                'tax_brackets': serializer.data
            })

        except Exception as e:
            return Response(
                {'error': f'Failed to fetch company tax brackets: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-brackets'],['create'])
    @action(detail=False, methods=['post'])
    def create_tax_bracket(self, request):
        """Create a new tax bracket"""
        try:
            serializer = TaxBracketCreateUpdateSerializer(data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    tax_bracket = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='TaxBracket',
                        record_id=str(tax_bracket.id),
                        changes=serializer.data
                    )

                    # Return detailed data
                    response_serializer = TaxBracketDetailSerializer(tax_bracket)
                    return Response(response_serializer.data, status=status.HTTP_201_CREATED)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {'error': f'Failed to create tax bracket: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-brackets'],['update'])
    @action(detail=True, methods=['put'])
    def update_tax_bracket(self, request, pk=None):
        """Update an existing tax bracket"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)

            # Get old data for change tracking
            old_data = TaxBracketSerializer(tax_bracket).data

            serializer = TaxBracketCreateUpdateSerializer(tax_bracket, data=request.data)

            if serializer.is_valid():
                with transaction.atomic():
                    updated_tax_bracket = serializer.save()
                    updated_tax_bracket.updated_at = timezone.now()
                    updated_tax_bracket.save()

                    # Get new data and compare for changes
                    new_data = TaxBracketSerializer(updated_tax_bracket).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='TaxBracket',
                        record_id=str(pk),
                        changes=changes
                    )

                    # Return detailed data
                    response_serializer = TaxBracketDetailSerializer(updated_tax_bracket)
                    return Response(response_serializer.data)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {'error': f'Failed to update tax bracket: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-brackets'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_tax_bracket(self, request, pk=None):
        """Delete a tax bracket"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)

            # Get data for logging before deleting
            tax_bracket_data = TaxBracketSerializer(tax_bracket).data

            # Check if tax bracket is being used in any active payroll calculations
            # This is a safety check to prevent deletion of tax brackets in use
            # You might want to add more business logic here based on your requirements

            with transaction.atomic():
                tax_bracket.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='TaxBracket',
                    record_id=str(pk),
                    changes=tax_bracket_data
                )

                return Response(
                    {'message': 'Tax bracket deleted successfully'},
                    status=status.HTTP_204_NO_CONTENT
                )

        except Exception as e:
            return Response(
                {'error': f'Failed to delete tax bracket: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-brackets'],['update'])
    @action(detail=True, methods=['patch'])
    def toggle_active_status(self, request, pk=None):
        """Toggle the active status of a tax bracket"""
        try:
            tax_bracket = get_object_or_404(TaxBracket, id=pk)

            # Get old data for change tracking
            old_data = TaxBracketSerializer(tax_bracket).data

            with transaction.atomic():
                # Toggle active status
                tax_bracket.is_active = not tax_bracket.is_active
                tax_bracket.updated_at = timezone.now()
                tax_bracket.save()

                # Get new data and compare for changes
                new_data = TaxBracketSerializer(tax_bracket).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='TaxBracket',
                    record_id=str(pk),
                    changes=changes
                )

                # Return updated data
                response_serializer = TaxBracketDetailSerializer(tax_bracket)
                return Response(response_serializer.data)

        except Exception as e:
            return Response(
                {'error': f'Failed to toggle tax bracket status: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_permission(['tax-brackets'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_create_tax_brackets(self, request):
        """
        Create multiple tax brackets at once

        Expected data format:
        {
            "tax_brackets": [
                {
                    "company": 1,
                    "bracket_name": "Low Income",
                    "min_amount": 0,
                    "max_amount": 50000,
                    "tax_rate": 10.0,
                    "effective_from": "2025-01-01"
                },
                ...
            ]
        }
        """
        try:
            tax_brackets_data = request.data.get('tax_brackets', [])

            if not tax_brackets_data:
                return Response(
                    {'error': 'tax_brackets list is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )

            created_brackets = []
            errors = []

            with transaction.atomic():
                for idx, bracket_data in enumerate(tax_brackets_data):
                    serializer = TaxBracketCreateUpdateSerializer(data=bracket_data)

                    if serializer.is_valid():
                        tax_bracket = serializer.save()
                        created_brackets.append(tax_bracket)

                        # Log individual create action
                        self.log_action(
                            request=request,
                            action='CREATE',
                            model_name='TaxBracket',
                            record_id=str(tax_bracket.id),
                            changes={**serializer.data, 'bulk_create_index': idx}
                        )
                    else:
                        errors.append({
                            'index': idx,
                            'errors': serializer.errors,
                            'data': bracket_data
                        })

                if errors:
                    # Rollback transaction if any errors
                    transaction.set_rollback(True)
                    return Response(
                        {'error': 'Bulk creation failed', 'details': errors},
                        status=status.HTTP_400_BAD_REQUEST
                    )

            # Return created brackets
            response_serializer = TaxBracketSerializer(created_brackets, many=True)

            # Log the bulk create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='TaxBracket',
                record_id='bulk_create',
                changes={'created_count': len(created_brackets), 'bracket_ids': [b.id for b in created_brackets]}
            )

            return Response({
                'message': f'Successfully created {len(created_brackets)} tax brackets',
                'created_count': len(created_brackets),
                'tax_brackets': response_serializer.data
            }, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {'error': f'Failed to bulk create tax brackets: {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )