from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Dict, List

from django.db.models import Sum, Avg, Count
from django.utils import timezone

from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    PayrollRun, PayrollRecord, PayrollLineItem, PaymentMethod,
    EmployeeLoan, SalaryAdvance
)


class PayrollReportingManager:
    """
    Comprehensive reporting manager for payroll data analysis and reporting.
    """

    def __init__(self, company_id: int = None):
        self.company_id = company_id

    def generate_payroll_summary_report(self, payroll_run_id: int) -> Dict:
        """
        Generate comprehensive payroll summary report for a specific payroll run.

        Args:
            payroll_run_id: PayrollRun ID

        Returns:
            Dictionary with comprehensive payroll summary data
        """
        try:
            payroll_run = PayrollRun.objects.get(id=payroll_run_id)
            records = payroll_run.payroll_records.all()

            # Basic summary
            basic_summary = {
                'payroll_run_info': {
                    'id': payroll_run.id,
                    'name': payroll_run.run_name,
                    'company': payroll_run.company.name,
                    'pay_period': payroll_run.pay_period.period_name,
                    'start_date': payroll_run.pay_period.start_date,
                    'end_date': payroll_run.pay_period.end_date,
                    'status': payroll_run.status,
                    'calculation_date': payroll_run.calculation_completed_at,
                    'approval_date': payroll_run.approved_at,
                    'finalization_date': payroll_run.finalized_at
                },
                'financial_summary': {
                    'total_employees': records.count(),
                    'total_base_salary': records.aggregate(Sum('base_salary'))['base_salary__sum'] or 0,
                    'total_allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
                    'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                    'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
                    'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                    'total_tax_deductions': records.aggregate(Sum('tax_deductions'))['tax_deductions__sum'] or 0,
                    'total_loan_deductions': records.aggregate(Sum('loan_deductions'))['loan_deductions__sum'] or 0,
                    'total_advance_deductions': records.aggregate(Sum('advance_deductions'))[
                                                    'advance_deductions__sum'] or 0,
                    'total_other_deductions': 0,  # Will be calculated below
                    'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                    'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                    'average_gross_salary': records.aggregate(Avg('gross_salary'))['gross_salary__avg'] or 0,
                    'average_net_salary': records.aggregate(Avg('net_salary'))['net_salary__avg'] or 0
                }
            }

            # Calculate other deductions
            other_deductions = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='DEDUCTION'
            ).aggregate(Sum('amount'))['amount__sum'] or 0

            basic_summary['financial_summary']['total_other_deductions'] = other_deductions

            # Department-wise breakdown
            department_breakdown = self._get_department_breakdown(records)

            # Line item breakdown
            line_item_breakdown = self._get_line_item_breakdown(payroll_run)

            # Payment method breakdown
            payment_method_breakdown = self._get_payment_method_breakdown(records)

            # Statistical analysis
            statistical_analysis = self._get_statistical_analysis(records)

            return {
                'basic_summary': basic_summary,
                'department_breakdown': department_breakdown,
                'line_item_breakdown': line_item_breakdown,
                'payment_method_breakdown': payment_method_breakdown,
                'statistical_analysis': statistical_analysis,
                'generated_at': timezone.now()
            }

        except Exception as e:
            return {'error': f'Failed to generate payroll summary report: {str(e)}'}

    def generate_comparative_payroll_report(self, payroll_run_ids: List[int]) -> Dict:
        """
        Generate comparative payroll report for multiple payroll runs.

        Args:
            payroll_run_ids: List of PayrollRun IDs to compare

        Returns:
            Dictionary with comparative analysis
        """
        try:
            payroll_runs = PayrollRun.objects.filter(id__in=payroll_run_ids).order_by('pay_period__start_date')

            comparison_data = []

            for payroll_run in payroll_runs:
                records = payroll_run.payroll_records.all()

                run_data = {
                    'payroll_run_id': payroll_run.id,
                    'run_name': payroll_run.run_name,
                    'pay_period': payroll_run.pay_period.period_name,
                    'start_date': payroll_run.pay_period.start_date,
                    'end_date': payroll_run.pay_period.end_date,
                    'total_employees': records.count(),
                    'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                    'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                    'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                    'average_gross_salary': records.aggregate(Avg('gross_salary'))['gross_salary__avg'] or 0,
                    'average_net_salary': records.aggregate(Avg('net_salary'))['net_salary__avg'] or 0,
                    'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                    'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0
                }

                comparison_data.append(run_data)

            # Calculate trends
            trends = self._calculate_payroll_trends(comparison_data)

            return {
                'comparison_data': comparison_data,
                'trends': trends,
                'generated_at': timezone.now()
            }

        except Exception as e:
            return {'error': f'Failed to generate comparative payroll report: {str(e)}'}

    def generate_employee_payroll_history(self, employee_id: str,
                                          start_date: datetime.date = None,
                                          end_date: datetime.date = None) -> Dict:
        """
        Generate payroll history report for a specific employee.

        Args:
            employee_id: Employee ID
            start_date: Start date for the report period
            end_date: End date for the report period

        Returns:
            Dictionary with employee payroll history
        """
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)

            # Filter payroll records
            records_query = PayrollRecord.objects.filter(employee=employee)

            if start_date:
                records_query = records_query.filter(payroll_run__pay_period__start_date__gte=start_date)
            if end_date:
                records_query = records_query.filter(payroll_run__pay_period__end_date__lte=end_date)

            records = records_query.select_related(
                'payroll_run', 'payroll_run__pay_period'
            ).order_by('-payroll_run__pay_period__start_date')

            # Employee basic info
            employee_info = {
                'employee_id': employee.employee_id,
                'full_name': f"{employee.employee_first_name} {employee.employee_last_name}",
                'company': employee.employee_company.name if employee.employee_company else None,
                'department': employee.employee_department.name if employee.employee_department else None,
                'designation': employee.employee_designation.title if employee.employee_designation else None,
                'joining_date': employee.employee_joining_date,
                'status': employee.employee_status
            }

            # Payroll history
            payroll_history = []
            total_gross = Decimal('0.00')
            total_net = Decimal('0.00')
            total_deductions = Decimal('0.00')

            for record in records:
                payroll_history.append({
                    'payroll_run_id': record.payroll_run.id,
                    'pay_period': record.payroll_run.pay_period.period_name,
                    'start_date': record.payroll_run.pay_period.start_date,
                    'end_date': record.payroll_run.pay_period.end_date,
                    'base_salary': record.base_salary,
                    'total_allowances': record.total_allowances,
                    'total_overtime': record.total_overtime,
                    'total_bonuses': record.total_bonuses,
                    'gross_salary': record.gross_salary,
                    'total_deductions': record.total_deductions,
                    'tax_deductions': record.tax_deductions,
                    'loan_deductions': record.loan_deductions,
                    'advance_deductions': record.advance_deductions,
                    'net_salary': record.net_salary,
                    'overtime_hours': record.overtime_hours,
                    'is_paid': record.is_paid,
                    'payment_date': record.payment_date
                })

                total_gross += record.gross_salary
                total_net += record.net_salary
                total_deductions += record.total_deductions

            # Summary statistics
            summary_stats = {
                'total_payrolls': len(payroll_history),
                'total_gross_earned': total_gross,
                'total_net_earned': total_net,
                'total_deductions': total_deductions,
                'average_gross_salary': total_gross / len(payroll_history) if payroll_history else 0,
                'average_net_salary': total_net / len(payroll_history) if payroll_history else 0,
                'highest_gross_salary': max([p['gross_salary'] for p in payroll_history], default=0),
                'lowest_gross_salary': min([p['gross_salary'] for p in payroll_history], default=0)
            }

            return {
                'employee_info': employee_info,
                'payroll_history': payroll_history,
                'summary_stats': summary_stats,
                'generated_at': timezone.now()
            }

        except Exception as e:
            return {'error': f'Failed to generate employee payroll history: {str(e)}'}

    def generate_payroll_cost_analysis(self, company_id: int = None,
                                       start_date: datetime.date = None,
                                       end_date: datetime.date = None) -> Dict:
        """
        Generate payroll cost analysis report.

        Args:
            company_id: Company ID (optional, uses instance company_id if not provided)
            start_date: Analysis start date
            end_date: Analysis end date

        Returns:
            Dictionary with cost analysis data
        """
        try:
            company_id = company_id or self.company_id

            # Filter payroll runs
            runs_query = PayrollRun.objects.filter(company_id=company_id, status__in=['FINALIZED', 'PAID'])

            if start_date:
                runs_query = runs_query.filter(pay_period__start_date__gte=start_date)
            if end_date:
                runs_query = runs_query.filter(pay_period__end_date__lte=end_date)

            payroll_runs = runs_query.order_by('pay_period__start_date')

            # Monthly cost breakdown
            monthly_costs = defaultdict(lambda: {
                'total_gross': Decimal('0.00'),
                'total_net': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'employee_count': 0,
                'payroll_runs': []
            })

            total_cost = Decimal('0.00')
            total_employees = 0

            for run in payroll_runs:
                month_key = run.pay_period.start_date.strftime('%Y-%m')

                monthly_costs[month_key]['total_gross'] += run.total_gross_pay
                monthly_costs[month_key]['total_net'] += run.total_net_pay
                monthly_costs[month_key]['total_deductions'] += run.total_deductions
                monthly_costs[month_key]['employee_count'] = max(
                    monthly_costs[month_key]['employee_count'],
                    run.total_employees
                )
                monthly_costs[month_key]['payroll_runs'].append({
                    'id': run.id,
                    'name': run.run_name,
                    'gross_pay': run.total_gross_pay,
                    'net_pay': run.total_net_pay
                })

                total_cost += run.total_gross_pay
                total_employees = max(total_employees, run.total_employees)

            # Department-wise cost analysis
            department_costs = self._get_department_cost_analysis(company_id, start_date, end_date)

            # Cost trends
            monthly_trend = []
            for month, data in sorted(monthly_costs.items()):
                monthly_trend.append({
                    'month': month,
                    'total_gross': data['total_gross'],
                    'total_net': data['total_net'],
                    'total_deductions': data['total_deductions'],
                    'employee_count': data['employee_count'],
                    'average_cost_per_employee': data['total_gross'] / data['employee_count'] if data[
                                                                                                     'employee_count'] > 0 else 0
                })

            # Cost category breakdown
            cost_categories = self._get_cost_category_breakdown(payroll_runs)

            return {
                'summary': {
                    'total_payroll_cost': total_cost,
                    'total_employees': total_employees,
                    'average_cost_per_employee': total_cost / total_employees if total_employees > 0 else 0,
                    'analysis_period': {
                        'start_date': start_date,
                        'end_date': end_date
                    },
                    'total_payroll_runs': payroll_runs.count()
                },
                'monthly_trend': monthly_trend,
                'department_costs': department_costs,
                'cost_categories': cost_categories,
                'generated_at': timezone.now()
            }

        except Exception as e:
            return {'error': f'Failed to generate payroll cost analysis: {str(e)}'}

    def _get_department_breakdown(self, records) -> List[Dict]:
        """Get department-wise breakdown of payroll records"""
        department_data = defaultdict(lambda: {
            'employee_count': 0,
            'total_gross': Decimal('0.00'),
            'total_net': Decimal('0.00'),
            'total_deductions': Decimal('0.00'),
            'average_gross': Decimal('0.00'),
            'average_net': Decimal('0.00')
        })

        for record in records:
            dept_name = record.employee.employee_department.name if record.employee.employee_department else 'No Department'

            department_data[dept_name]['employee_count'] += 1
            department_data[dept_name]['total_gross'] += record.gross_salary
            department_data[dept_name]['total_net'] += record.net_salary
            department_data[dept_name]['total_deductions'] += record.total_deductions

        # Calculate averages
        for dept_name, data in department_data.items():
            if data['employee_count'] > 0:
                data['average_gross'] = data['total_gross'] / data['employee_count']
                data['average_net'] = data['total_net'] / data['employee_count']

        return [{'department': dept, **data} for dept, data in department_data.items()]

    def _get_line_item_breakdown(self, payroll_run) -> Dict:
        """Get breakdown of payroll line items"""
        line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run
        ).values('line_item_type', 'description').annotate(
            total_amount=Sum('amount'),
            count=Count('id')
        ).order_by('line_item_type', '-total_amount')

        breakdown = defaultdict(list)

        for item in line_items:
            breakdown[item['line_item_type']].append({
                'description': item['description'],
                'total_amount': item['total_amount'],
                'count': item['count']
            })

        return dict(breakdown)

    def _get_payment_method_breakdown(self, records) -> List[Dict]:
        """Get payment method breakdown"""
        payment_method_data = defaultdict(lambda: {
            'employee_count': 0,
            'total_amount': Decimal('0.00')
        })

        for record in records:
            primary_method = PaymentMethod.objects.filter(
                employee=record.employee,
                is_primary=True,
                is_active=True
            ).first()

            method_type = primary_method.method_type if primary_method else 'UNKNOWN'

            payment_method_data[method_type]['employee_count'] += 1
            payment_method_data[method_type]['total_amount'] += record.net_salary

        return [{'method_type': method, **data} for method, data in payment_method_data.items()]

    def _get_statistical_analysis(self, records) -> Dict:
        """Get statistical analysis of payroll data"""
        if not records:
            return {}

        gross_salaries = [record.gross_salary for record in records]
        net_salaries = [record.net_salary for record in records]
        deductions = [record.total_deductions for record in records]

        return {
            'gross_salary_stats': {
                'mean': sum(gross_salaries) / len(gross_salaries),
                'median': sorted(gross_salaries)[len(gross_salaries) // 2],
                'min': min(gross_salaries),
                'max': max(gross_salaries),
                'std_dev': self._calculate_std_dev(gross_salaries)
            },
            'net_salary_stats': {
                'mean': sum(net_salaries) / len(net_salaries),
                'median': sorted(net_salaries)[len(net_salaries) // 2],
                'min': min(net_salaries),
                'max': max(net_salaries),
                'std_dev': self._calculate_std_dev(net_salaries)
            },
            'deduction_stats': {
                'mean': sum(deductions) / len(deductions),
                'median': sorted(deductions)[len(deductions) // 2],
                'min': min(deductions),
                'max': max(deductions),
                'std_dev': self._calculate_std_dev(deductions)
            }
        }

    def _calculate_std_dev(self, values: List[Decimal]) -> Decimal:
        """Calculate standard deviation"""
        if len(values) < 2:
            return Decimal('0.00')

        mean = sum(values) / len(values)
        variance = sum((x - mean) ** 2 for x in values) / (len(values) - 1)
        return (variance ** Decimal('0.5')).quantize(Decimal('0.01'))

    def _calculate_payroll_trends(self, comparison_data: List[Dict]) -> Dict:
        """Calculate trends across payroll runs"""
        if len(comparison_data) < 2:
            return {'error': 'Insufficient data for trend analysis'}

        trends = {}

        # Calculate percentage changes
        fields_to_analyze = [
            'total_employees', 'total_gross_pay', 'total_net_pay',
            'total_deductions', 'average_gross_salary', 'average_net_salary'
        ]

        for field in fields_to_analyze:
            values = [data[field] for data in comparison_data]

            # Calculate period-over-period changes
            changes = []
            for i in range(1, len(values)):
                if values[i - 1] != 0:
                    change = ((values[i] - values[i - 1]) / values[i - 1]) * 100
                    changes.append(change)
                else:
                    changes.append(0)

            trends[field] = {
                'values': values,
                'changes': changes,
                'average_change': sum(changes) / len(changes) if changes else 0,
                'trend_direction': 'increasing' if sum(changes) > 0 else 'decreasing' if sum(changes) < 0 else 'stable'
            }

        return trends

    def _get_department_cost_analysis(self, company_id: int,
                                      start_date: datetime.date = None,
                                      end_date: datetime.date = None) -> List[Dict]:
        """Get department-wise cost analysis"""
        records_query = PayrollRecord.objects.filter(
            payroll_run__company_id=company_id,
            payroll_run__status__in=['FINALIZED', 'PAID']
        )

        if start_date:
            records_query = records_query.filter(payroll_run__pay_period__start_date__gte=start_date)
        if end_date:
            records_query = records_query.filter(payroll_run__pay_period__end_date__lte=end_date)

        department_costs = records_query.values(
            'employee__employee_department__name'
        ).annotate(
            total_cost=Sum('gross_salary'),
            total_net=Sum('net_salary'),
            employee_count=Count('employee', distinct=True),
            payroll_count=Count('id')
        ).order_by('-total_cost')

        return [
            {
                'department': item['employee__employee_department__name'] or 'No Department',
                'total_cost': item['total_cost'],
                'total_net': item['total_net'],
                'employee_count': item['employee_count'],
                'payroll_count': item['payroll_count'],
                'average_cost_per_employee': item['total_cost'] / item['employee_count'] if item['employee_count'] > 0 else 0
            }
            for item in department_costs
        ]

    def _get_cost_category_breakdown(self, payroll_runs) -> Dict:
        """Get breakdown of costs by category"""
        category_totals = {
            'base_salaries': Decimal('0.00'),
            'allowances': Decimal('0.00'),
            'overtime': Decimal('0.00'),
            'bonuses': Decimal('0.00'),
            'tax_deductions': Decimal('0.00'),
            'loan_deductions': Decimal('0.00'),
            'advance_deductions': Decimal('0.00'),
            'other_deductions': Decimal('0.00')
        }

        for run in payroll_runs:
            records = run.payroll_records.all()

            category_totals['base_salaries'] += records.aggregate(
                Sum('base_salary'))['base_salary__sum'] or 0
            category_totals['allowances'] += records.aggregate(
                Sum('total_allowances'))['total_allowances__sum'] or 0
            category_totals['overtime'] += records.aggregate(
                Sum('total_overtime'))['total_overtime__sum'] or 0
            category_totals['bonuses'] += records.aggregate(
                Sum('total_bonuses'))['total_bonuses__sum'] or 0
            category_totals['tax_deductions'] += records.aggregate(
                Sum('tax_deductions'))['tax_deductions__sum'] or 0
            category_totals['loan_deductions'] += records.aggregate(
                Sum('loan_deductions'))['loan_deductions__sum'] or 0
            category_totals['advance_deductions'] += records.aggregate(
                Sum('advance_deductions'))['advance_deductions__sum'] or 0

        # Calculate other deductions
        other_deductions = PayrollLineItem.objects.filter(
            payroll_record__payroll_run__in=payroll_runs,
            line_item_type='DEDUCTION'
        ).aggregate(Sum('amount'))['amount__sum'] or 0

        category_totals['other_deductions'] = other_deductions

        return category_totals


class PayrollAnalyticsManager:
    """
    Advanced analytics manager for payroll insights and predictions.
    """

    def __init__(self, company_id: int = None):
        self.company_id = company_id

    def generate_payroll_dashboard_data(self, company_id: int = None) -> Dict:
        """
        Generate dashboard data for payroll overview.

        Args:
            company_id: Company ID (optional)

        Returns:
            Dictionary with dashboard data
        """
        try:
            company_id = company_id or self.company_id

            # Current month data
            current_date = timezone.now().date()
            current_month_start = current_date.replace(day=1)

            # Recent payroll runs
            recent_runs = PayrollRun.objects.filter(
                company_id=company_id,
                created_at__gte=current_date - timedelta(days=90)
            ).order_by('-created_at')[:5]

            # Key metrics
            total_employees = EmployeeBasicInformation.objects.filter(
                employee_company_id=company_id,
                employee_status='ACTIVE'
            ).count()

            # Latest completed payroll
            latest_payroll = PayrollRun.objects.filter(
                company_id=company_id,
                status__in=['FINALIZED', 'PAID']
            ).order_by('-finalized_at').first()

            key_metrics = {
                'total_active_employees': total_employees,
                'pending_payroll_runs': PayrollRun.objects.filter(
                    company_id=company_id,
                    status__in=['DRAFT', 'PROCESSING', 'CALCULATED', 'APPROVED']
                ).count(),
                'latest_payroll_amount': latest_payroll.total_net_pay if latest_payroll else 0,
                'latest_payroll_date': latest_payroll.finalized_at if latest_payroll else None
            }

            # Monthly trends (last 12 months)
            monthly_trends = self._get_monthly_trends(company_id, 12)

            # Department distribution
            department_distribution = self._get_department_distribution(company_id)

            # Upcoming payroll obligations
            upcoming_obligations = self._get_upcoming_obligations(company_id)

            # Cost breakdown
            cost_breakdown = self._get_recent_cost_breakdown(company_id)

            return {
                'key_metrics': key_metrics,
                'recent_payroll_runs': [
                    {
                        'id': run.id,
                        'name': run.run_name,
                        'status': run.status,
                        'total_amount': run.total_net_pay,
                        'created_at': run.created_at
                    }
                    for run in recent_runs
                ],
                'monthly_trends': monthly_trends,
                'department_distribution': department_distribution,
                'upcoming_obligations': upcoming_obligations,
                'cost_breakdown': cost_breakdown,
                'generated_at': timezone.now()
            }

        except Exception as e:
            return {'error': f'Failed to generate dashboard data: {str(e)}'}

    def _get_monthly_trends(self, company_id: int, months: int) -> List[Dict]:
        """Get monthly payroll trends"""
        end_date = timezone.now().date()
        start_date = end_date - timedelta(days=months * 30)

        monthly_data = PayrollRun.objects.filter(
            company_id=company_id,
            status__in=['FINALIZED', 'PAID'],
            pay_period__start_date__gte=start_date
        ).extra(
            select={'month': "DATE_FORMAT(pay_period__start_date, '%%Y-%%m')"}
        ).values('month').annotate(
            total_gross=Sum('total_gross_pay'),
            total_net=Sum('total_net_pay'),
            employee_count=Sum('total_employees'),
            payroll_count=Count('id')
        ).order_by('month')

        return list(monthly_data)

    def _get_department_distribution(self, company_id: int) -> List[Dict]:
        """Get employee distribution by department"""
        distribution = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_status='ACTIVE'
        ).values(
            'employee_department__name'
        ).annotate(
            employee_count=Count('id')
        ).order_by('-employee_count')

        return [
            {
                'department': item['employee_department__name'] or 'No Department',
                'employee_count': item['employee_count']
            }
            for item in distribution
        ]

    def _get_upcoming_obligations(self, company_id: int) -> Dict:
        """Get upcoming payroll obligations"""
        # Active loans requiring payments
        active_loans = EmployeeLoan.objects.filter(
            employee__employee_company_id=company_id,
            status='ACTIVE',
            remaining_balance__gt=0
        ).aggregate(
            total_outstanding=Sum('remaining_balance'),
            monthly_installments=Sum('installment_amount')
        )

        # Approved salary advances requiring recovery
        active_advances = SalaryAdvance.objects.filter(
            employee__employee_company_id=company_id,
            status='APPROVED',
            remaining_balance__gt=0
        ).aggregate(
            total_outstanding=Sum('remaining_balance'),
            monthly_recovery=Sum('installment_amount')
        )

        return {
            'loan_obligations': {
                'total_outstanding': active_loans['total_outstanding'] or 0,
                'monthly_installments': active_loans['monthly_installments'] or 0
            },
            'advance_obligations': {
                'total_outstanding': active_advances['total_outstanding'] or 0,
                'monthly_recovery': active_advances['monthly_recovery'] or 0
            }
        }

    def _get_recent_cost_breakdown(self, company_id: int) -> Dict:
        """Get recent cost breakdown"""
        # Get latest finalized payroll run
        latest_run = PayrollRun.objects.filter(
            company_id=company_id,
            status__in=['FINALIZED', 'PAID']
        ).order_by('-finalized_at').first()

        if not latest_run:
            return {}

        records = latest_run.payroll_records.all()

        return {
            'base_salaries': records.aggregate(Sum('base_salary'))['base_salary__sum'] or 0,
            'allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
            'overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
            'bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
            'deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0
        }

    def predict_payroll_costs(self, company_id: int, months_ahead: int = 3) -> Dict:
        """
        Predict future payroll costs based on historical data.

        Args:
            company_id: Company ID
            months_ahead: Number of months to predict

        Returns:
            Dictionary with cost predictions
        """
        try:
            # Get historical data (last 12 months)
            end_date = timezone.now().date()
            start_date = end_date - timedelta(days=365)

            historical_runs = PayrollRun.objects.filter(
                company_id=company_id,
                status__in=['FINALIZED', 'PAID'],
                pay_period__start_date__gte=start_date
            ).order_by('pay_period__start_date')

            if historical_runs.count() < 3:
                return {'error': 'Insufficient historical data for prediction'}

            # Calculate average monthly costs
            monthly_costs = []
            for run in historical_runs:
                monthly_costs.append({
                    'total_gross': run.total_gross_pay,
                    'total_net': run.total_net_pay,
                    'employee_count': run.total_employees
                })

            # Simple trend-based prediction
            avg_gross = sum(cost['total_gross'] for cost in monthly_costs) / len(monthly_costs)
            avg_net = sum(cost['total_net'] for cost in monthly_costs) / len(monthly_costs)
            avg_employees = sum(cost['employee_count'] for cost in monthly_costs) / len(monthly_costs)

            # Calculate growth rate
            if len(monthly_costs) >= 6:
                first_half_avg = sum(cost['total_gross'] for cost in monthly_costs[:len(monthly_costs) // 2]) / (
                            len(monthly_costs) // 2)
                second_half_avg = sum(cost['total_gross'] for cost in monthly_costs[len(monthly_costs) // 2:]) / (
                            len(monthly_costs) // 2)
                growth_rate = (second_half_avg - first_half_avg) / first_half_avg if first_half_avg > 0 else 0
            else:
                growth_rate = 0

            # Generate predictions
            predictions = []
            for month in range(1, months_ahead + 1):
                predicted_gross = avg_gross * (1 + growth_rate * month / 12)
                predicted_net = avg_net * (1 + growth_rate * month / 12)

                prediction_date = end_date + timedelta(days=30 * month)

                predictions.append({
                    'month': prediction_date.strftime('%Y-%m'),
                    'predicted_gross_cost': predicted_gross,
                    'predicted_net_cost': predicted_net,
                    'estimated_employees': avg_employees,
                    'confidence_level': max(0.5, 1 - (month * 0.1))  # Decreasing confidence over time
                })

            return {
                'predictions': predictions,
                'historical_average': {
                    'gross_cost': avg_gross,
                    'net_cost': avg_net,
                    'employee_count': avg_employees
                },
                'growth_rate': growth_rate,
                'data_points_used': len(monthly_costs),
                'generated_at': timezone.now()
            }

        except Exception as e:
            return {'error': f'Failed to predict payroll costs: {str(e)}'}