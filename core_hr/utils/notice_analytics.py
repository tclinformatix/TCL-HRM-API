import os
import io
import re

from datetime import date,timedelta
from django.conf import settings
from django.http import HttpResponse
from django.template.loader import get_template
from django.utils import timezone
from reportlab.lib.pagesizes import letter, A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.pdfgen import canvas
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from core_hr.models import Notice,NoticeStatistics,NoticeReadStatus,NoticeRecipient
from business_company.models import CompanyDepartment
from authentication.models import HRMUser

class NoticeAnalytics:
    """
    Utility class for generating notice analytics and reports.
    Updated to work with the new model structure.
    """
    
    @staticmethod
    def generate_notice_statistics(company_id=None,department_id=None,date_range=None):
        """
        Generate notice statistics.
        
        Args:
            company_id: Filter by company
            department_id: Filter by department
            date_range: Tuple of (start_date, end_date)
            
        Returns:
            dict: Statistics data
        """
        queryset = Notice.objects.all()
        
        if company_id:
            queryset = queryset.filter(company_id=company_id)
        if department_id:
            queryset = queryset.filter(department_id=department_id)
        if date_range:
            start_date, end_date = date_range
            queryset = queryset.filter(created_at__date__range=[start_date, end_date])
        
        total_notices = queryset.count()
        draft_notices = queryset.filter(status='DRAFT').count()
        published_notices = queryset.filter(status='PUBLISHED').count()

        # Get notices this month and today
        today=date.today()
        this_month_start = today.replace(day=1)
        
        notices_this_month = queryset.filter(created_at__date__gte=this_month_start).count()
        notices_today = queryset.filter(created_at__date=today).count()
        
        # Total Attachments
        total_attachments = sum(notice.attachments.count() for notice in queryset)

        # Read rate calculation
        read_statuses = NoticeReadStatus.objects.filter(notice__in=queryset)
        total_read_statuses = read_statuses.count()
        read_count = read_statuses.filter(is_read=True).count()
        
        read_rate = (read_count / total_read_statuses * 100) if total_read_statuses > 0 else 0

        return {
            'total_notices': total_notices,
            'draft_notices': draft_notices,
            'published_notices': published_notices,
            'notices_this_month': notices_this_month,
            'notices_today': notices_today,
            'total_attachments': total_attachments,
            'average_read_rate': round(read_rate, 2),
            'total_read_statuses': total_read_statuses,
            'read_count': read_count
        }
    
    @staticmethod
    def generate_department_wise_report(company_id=None):
        """
        Generate department-wise notice report.
        
        Args:
            company_id: Company ID
            
        Returns:
            list: Department-wise statistics
        """
        departments = CompanyDepartment.objects.filter(company_id=company_id)
        report = []
        
        for department in departments:
            notices = Notice.objects.filter(department_id=department)
            stats=NoticeAnalytics.generate_notice_statistics(
                company_id=company_id,
                department_id=department.id
            )
            report.append({
                'department_name': department.name,
                'department_id': department.id,
                **stats
            })
        
        return report

    @staticmethod
    def generate_user_engagement_report(company_id=None,days=30):
        """
        Generate user engagement report showing read rates by user.
        
        Args:
            company_id: Filter by company
            days: Number of days to look back
            
        Returns:
            list: User engagement data
        """
        end_date=date.today()
        start_date=end_date-timedelta(days=days)
        
        # Base QuerySet
        read_statuses = NoticeReadStatus.objects.filter(
            notice__created_at__date__range=[start_date, end_date]
        )
        if company_id:
            read_statuses = read_statuses.filter(notice__company_id=company_id)
        
        # Group by user
        user_stats = {}
        for read_status in read_statuses:
            user = read_status.user
            if user not in user_stats:
                user_stats[user] = {
                    'user_id': user.id,
                    'username': user.username,
                    'name': f"{user.employee_profile.employee_full_name()}" if user.employee_profile else user.username,
                    'total_notices': 0,
                    'read_notices': 0,
                    'unread_notices': 0,
                    'read_rate': 0.0
                }
            
            user_stats[user]['total_notices'] += 1
            if read_status.is_read:
                user_stats[user]['read_notices'] += 1
            else:
                user_stats[user]['unread_notices'] += 1
        
        # Calculate read rates
        for user, stats in user_stats.items():
            if stats['total_notices'] > 0:
                stats['read_rate'] = (stats['read_notices'] / stats['total_notices']) * 100

        # Convert to list and sort by read rate
        report = list(user_stats.values())
        report.sort(key=lambda x: x['read_rate'], reverse=True)
        
        return report
    
    @staticmethod
    def generate_recipient_type_analysis(company_id=None,days=30):
        """
        Generate analysis of recipient types usage.
        
        Args:
            company_id: Filter by company
            days: Number of days to look back
            
        Returns:
            dict: Recipient type analysis
        """
        # Get date range
        end_date = date.today()
        start_date = end_date - timedelta(days=days)
        
        notices = Notice.objects.filter(
            created_at__date__range=[start_date, end_date]
        )
        if company_id:
            notices = notices.filter(company_id=company_id)
        
        recipients = NoticeRecipient.objects.filter(notice__in=notices)

        # Count by recipient type
        type_counts = {}
        for recipient in recipients:
            recipient_type = recipient.recipient_type
            if recipient_type not in type_counts:
                type_counts[recipient_type] = {
                    'count': 0,
                    'notices': set(),
                    'total_users_reached': 0
                }
            
            type_counts[recipient_type]['count'] += 1
            type_counts[recipient_type]['notices'].add(recipient.notice.id)
            type_counts[recipient_type]['total_users_reached'] += recipient.get_recipient_count()
        
        # Convert sets to counts
        for type_name, data in type_counts.items():
            data['unique_notices'] = len(data['notices'])
            del data['notices']  # Remove set object for JSON serialization
        
        return type_counts
    
    @staticmethod
    def generate_notice_performance_report(notice_id):
        """
        Generate detailed performance report for a specific notice.
        
        Args:
            notice_id: Notice ID
            
        Returns:
            dict: Notice performance data
        """
        try:
            notice = Notice.objects.get(id=notice_id)
        except Notice.DoesNotExist:
            return {'error': 'Notice not found'}
        
        read_statuses = notice.read_statuses.all()

        total_recipients = read_statuses.count()
        read_count = read_statuses.filter(is_read=True).count()
        unread_count = total_recipients - read_count
        
        # Read rate by time periods
        now=timezone.now()
        
        read_in_1_hour = read_statuses.filter(
            is_read=True,
            read_at__lte=notice.published_at + timedelta(hours=1)
        ).count() if notice.published_at else 0
        
        read_in_24_hours = read_statuses.filter(
            is_read=True,
            read_at__lte=notice.published_at + timedelta(days=1)
        ).count() if notice.published_at else 0
        
        read_in_7_days = read_statuses.filter(
            is_read=True,
            read_at__lte=notice.published_at + timedelta(days=7)
        ).count() if notice.published_at else 0
        
        return {
            'notice_id': str(notice.id),
            'reference_number': notice.reference_number,
            'title': notice.title,
            'status': notice.status,
            'published_at': notice.published_at.isoformat() if notice.published_at else None,
            'total_recipients': total_recipients,
            'read_count': read_count,
            'unread_count': unread_count,
            'read_rate': (read_count / total_recipients * 100) if total_recipients > 0 else 0,
            'engagement_timeline': {
                'read_in_1_hour': read_in_1_hour,
                'read_in_24_hours': read_in_24_hours,
                'read_in_7_days': read_in_7_days,
            },
            'attachment_count': notice.attachments.count(),
            'recipient_summary': notice.get_recipient_summary()
        }
 
