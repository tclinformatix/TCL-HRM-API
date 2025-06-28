from datetime import timedelta

from django.db.models import Sum, Count, Avg
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from service_payroll.utils.utils_loan import LoanAnalytics


class LoanAnalyticsViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for loan analytics and reporting.
    """
    permission_classes = [AllowAny]

    @action(detail=False, methods=['get'])
    def portfolio_summary(self, request):
        """Get comprehensive loan portfolio summary"""
        try:
            company_id = request.query_params.get('company_id')

            summary = LoanAnalytics.get_loan_portfolio_summary(
                company_id=int(company_id) if company_id else None
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id='portfolio_summary'
            )

            return Response(summary)
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def disbursement_trend(self, request):
        """Get monthly loan disbursement trend"""
        try:
            months = int(request.query_params.get('months', 12))
            company_id = request.query_params.get('company_id')

            trend_data = LoanAnalytics.get_monthly_disbursement_trend(
                months=months,
                company_id=int(company_id) if company_id else None
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id='disbursement_trend'
            )

            return Response({
                'period_months': months,
                'trend_data': trend_data
            })
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def repayment_performance(self, request):
        """Get repayment performance analytics"""
        try:
            company_id = request.query_params.get('company_id')

            performance_data = LoanAnalytics.get_repayment_performance(
                company_id=int(company_id) if company_id else None
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id='repayment_performance'
            )

            return Response(performance_data)
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def loan_type_analysis(self, request):
        """Get performance analysis by loan type"""
        try:
            company_id = request.query_params.get('company_id')

            analysis_data = LoanAnalytics.get_loan_type_analysis(
                company_id=int(company_id) if company_id else None
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id='loan_type_analysis'
            )

            return Response(analysis_data)
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def overdue_payments(self, request):
        """Get loans with overdue payments"""
        try:
            days_overdue = int(request.query_params.get('days_overdue', 30))

            overdue_data = LoanAnalytics.identify_overdue_payments(
                days_overdue=days_overdue
            )

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id='overdue_payments'
            )

            return Response({
                'days_overdue_threshold': days_overdue,
                'overdue_count': len(overdue_data),
                'overdue_loans': overdue_data
            })
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def monthly_collections(self, request):
        """Get monthly collection summary - database agnostic version"""
        from django.db.models.functions import TruncMonth
        
        try:
            months = int(request.query_params.get('months', 12))
            company_id = request.query_params.get('company_id')

            # Build queryset
            queryset = LoanRepayment.objects.all()
            if company_id:
                queryset = queryset.filter(loan__loan_type__company_id=company_id)

            # Get monthly collections for the specified period
            end_date = date.today()
            start_date = end_date - timedelta(days=months * 30)

            # Database-agnostic approach using TruncMonth
            monthly_data_qs = queryset.filter(
                repayment_date__gte=start_date,
                repayment_date__lte=end_date
            ).annotate(
                month=TruncMonth('repayment_date')
            ).values('month').annotate(
                total_collections=Sum('amount_paid'),
                repayment_count=Count('id'),
                avg_repayment=Avg('amount_paid')
            ).order_by('month')

            # Format the data with properly formatted month strings
            collections_data = []
            for item in monthly_data_qs:
                collections_data.append({
                    'month': item['month'].strftime('%Y-%m'),
                    'total_collections': item['total_collections'],
                    'repayment_count': item['repayment_count'],
                    'avg_repayment': item['avg_repayment']
                })

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id='monthly_collections'
            )

            return Response({
                'period_months': months,
                'collections_data': collections_data
            })
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['get'])
    def employee_loan_summary(self, request):
        """Get loan summary for a specific employee"""
        try:
            employee_id = request.query_params.get('employee_id')
            if not employee_id:
                return Response(
                    {"error": "employee_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            employee_loans = EmployeeLoan.objects.filter(
                employee__employee_id=employee_id
            ).select_related('loan_type')

            if not employee_loans.exists():
                return Response({
                    'employee_id': employee_id,
                    'total_loans': 0,
                    'loans': []
                })

            # Calculate summary
            total_loans = employee_loans.count()
            total_borrowed = employee_loans.aggregate(Sum('loan_amount'))['loan_amount__sum'] or Decimal('0')
            total_outstanding = employee_loans.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or Decimal(
                '0')
            total_paid = employee_loans.aggregate(Sum('total_paid'))['total_paid__sum'] or Decimal('0')

            # Get loan details
            loan_details = []
            for loan in employee_loans:
                loan_details.append({
                    'id': loan.id,
                    'loan_type': loan.loan_type.loan_name,
                    'loan_amount': loan.loan_amount,
                    'remaining_balance': loan.remaining_balance,
                    'total_paid': loan.total_paid,
                    'status': loan.status,
                    'loan_date': loan.loan_date,
                    'installment_amount': loan.installment_amount,
                    'repayments_made': loan.repayments.count(),
                    'total_installments': loan.total_installments
                })

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanAnalytics',
                record_id=f'employee_summary_{employee_id}'
            )

            return Response({
                'employee_id': employee_id,
                'total_loans': total_loans,
                'total_borrowed': total_borrowed,
                'total_outstanding': total_outstanding,
                'total_paid': total_paid,
                'active_loans': employee_loans.filter(status='ACTIVE').count(),
                'completed_loans': employee_loans.filter(status='COMPLETED').count(),
                'loans': loan_details
            })
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )