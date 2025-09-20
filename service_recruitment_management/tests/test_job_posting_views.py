import os
import tempfile
from datetime import date, timedelta
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APITestCase
from rest_framework import status
from unittest.mock import patch, MagicMock

from audit.models import CRUDLog
from business_company.models import Company, CompanyLocation, CompanyDepartment
from service_recruitment_management.models import JobPosting

User = get_user_model()


class BaseJobPostingTestCase(APITestCase):
    """Base test case with common setup for JobPosting tests"""
    
    def setUp(self):
        # Create test user and authenticate
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create base test data
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Main Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='123 Test St',
            city='Test City',
            country='US'
        )
        
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Engineering'
        )
        
        # Create sample job posting
        self.job_posting = JobPosting.objects.create(
            title='Software Engineer',
            company=self.company,
            department=self.department,
            description='Test job description',
            job_type='full_time',
            office_location='Test City',
            application_start_date=date.today() + timedelta(days=1),
            application_end_date=date.today() + timedelta(days=30),
            is_published=False,
            status='draft'
        )
        
        # Mock PrivateUserData._get_user_company_and_location
        self.patcher = patch('system_manager.utils.PrivateUserData._get_user_company_and_location')
        self.mock_get_user_data = self.patcher.start()
        self.mock_get_user_data.return_value = ([self.company], [self.location])
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()
    
    def tearDown(self):
        self.patcher.stop()
        super().tearDown()


class JobPostingFetchTestCase(BaseJobPostingTestCase):
    """Test cases for fetching job postings"""
    
    def test_fetch_all_jobs(self):
        """Test fetching all job postings"""
        url = '/api/service_recruitment_management/job_posting/fetch_all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['title'], 'Software Engineer')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'JobPosting')
        self.assertEqual(log.record_id, 'all')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_all_jobs_with_filters(self):
        """Test fetching all jobs with status and job_type filters"""
        url = '/api/service_recruitment_management/job_posting/fetch_all/?status=draft&job_type=full_time'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        
        # Check audit log includes filter information
        log = CRUDLog.objects.last()
        self.assertIn('filters_applied', log.changes)
        self.assertEqual(log.changes['filters_applied']['status'], 'draft')
        self.assertEqual(log.changes['filters_applied']['job_type'], 'full_time')
    
    def test_fetch_all_published_jobs(self):
        """Test fetching all published job postings"""
        # Create published job
        JobPosting.objects.create(
            title='Published Job',
            company=self.company,
            department=self.department,
            description='Published job description',
            is_published=True,
            status='published',
            application_start_date=date.today() + timedelta(days=1),
            application_end_date=date.today() + timedelta(days=2)
        )
        
        url = '/api/service_recruitment_management/job_posting/fetch_all_published_jobs/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['title'], 'Published Job')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'published')
    
    def test_fetch_all_unpublished_jobs(self):
        """Test fetching all unpublished job postings"""
        url = '/api/service_recruitment_management/job_posting/fetch_all_unpublished_jobs/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['title'], 'Software Engineer')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'unpublished')
    
    def test_fetch_particular_job(self):
        """Test fetching a specific job posting"""
        url = f'/api/service_recruitment_management/job_posting/fetch_particular_job/?job_id={self.job_posting.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['title'], 'Software Engineer')
        self.assertEqual(response.data['id'], self.job_posting.id)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, str(self.job_posting.id))
    
    def test_fetch_particular_job_missing_id(self):
        """Test fetching job without providing job_id"""
        url = '/api/service_recruitment_management/job_posting/fetch_particular_job/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Job ID is required', response.data['error'])
    
    def test_fetch_particular_job_not_found(self):
        """Test fetching non-existent job"""
        url = '/api/service_recruitment_management/job_posting/fetch_particular_job/?job_id=999'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('Job posting not found', response.data['error'])


class JobPostingCreateTestCase(BaseJobPostingTestCase):
    """Test cases for creating job postings"""
    
    def test_create_job_posting_draft(self):
        """Test creating a draft job posting"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        data = {
            'title': 'Backend Developer',
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Backend developer position',
            'job_type': 'full_time',
            'office_location': 'Remote',
            'is_published': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['title'], 'Backend Developer')
        self.assertFalse(response.data['is_published'])
        self.assertEqual(response.data['status'], 'draft')
        
        # Verify in database
        job = JobPosting.objects.get(title='Backend Developer')
        self.assertEqual(job.company, self.company)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'JobPosting')
        self.assertEqual(log.record_id, str(job.id))
        self.assertIn('title', log.changes)
    
    def test_create_job_posting_published_with_dates(self):
        """Test creating a published job posting with application dates"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        data = {
            'title': 'Frontend Developer',
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Frontend developer position',
            'job_type': 'part_time',
            'office_location': 'New York',
            'application_start_date': str(date.today() + timedelta(days=1)),
            'application_end_date': str(date.today() + timedelta(days=30)),
            'is_published': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['title'], 'Frontend Developer')
        self.assertTrue(response.data['is_published'])
        self.assertEqual(response.data['status'], 'published')
    
    def test_create_job_posting_invalid_data(self):
        """Test creating job posting with invalid data"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        data = {
            'title': '',  # Empty title
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Test description'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('title', response.data)
    
    def test_create_job_posting_invalid_company(self):
        """Test creating job posting with invalid company"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        data = {
            'title': 'Test Job',
            'company': 999,  # Non-existent company
            'department': self.department.id,
            'description': 'Test description'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    

class JobPostingUpdateTestCase(BaseJobPostingTestCase):
    """Test cases for updating job postings"""
    
    def test_update_job_posting_draft(self):
        """Test updating a draft job posting"""
        url = f'/api/service_recruitment_management/job_posting/update_job_posting/{self.job_posting.id}/'
        data = {
            'title': 'Updated Software Engineer',
            'description': 'Updated description',
            'job_type': 'contract'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['title'], 'Updated Software Engineer')
        self.assertEqual(response.data['job_type'], 'contract')
        
        # Verify in database
        self.job_posting.refresh_from_db()
        self.assertEqual(self.job_posting.title, 'Updated Software Engineer')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.record_id, str(self.job_posting.id))
        self.assertIn('title', log.changes)
    
    def test_update_published_job_posting(self):
        """Test updating a published job posting (should fail)"""
        # Make job published
        self.job_posting.is_published = True
        self.job_posting.status = 'published'
        self.job_posting.save()
        
        url = f'/api/service_recruitment_management/job_posting/update_job_posting/{self.job_posting.id}/'
        data = {
            'title': 'Should Not Update',
            'description': 'Should not be allowed'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Published job postings can only be unpublished. To make other changes, unpublish the job first.', response.data['update_restriction'])
    
    def test_update_job_posting_not_found(self):
        """Test updating non-existent job posting"""
        url = '/api/service_recruitment_management/job_posting/update_job_posting/999/'
        data = {
            'title': 'Updated Title'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_update_job_posting_invalid_dates(self):
        """Test updating job posting with invalid date range"""
        url = f'/api/service_recruitment_management/job_posting/update_job_posting/{self.job_posting.id}/'
        data = {
            'application_start_date': str(date.today() + timedelta(days=30)),
            'application_end_date': str(date.today() + timedelta(days=1))  # End before start
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('application_end_date', response.data)


class JobPostingPublishTestCase(BaseJobPostingTestCase):
    """Test cases for publishing/unpublishing job postings"""
    
    def test_publish_single_job_posting(self):
        """Test publishing a single job posting"""
        # Set required fields for publishing
        self.job_posting.application_start_date = date.today() + timedelta(days=1)
        self.job_posting.application_end_date = date.today() + timedelta(days=30)
        self.job_posting.save()
        
        url = '/api/service_recruitment_management/job_posting/publish_job_posting/'
        data = {
            'ids': [self.job_posting.id]
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success_count'], 1)
        self.assertEqual(len(response.data['successful']), 1)
        
        # Verify in database
        self.job_posting.refresh_from_db()
        self.assertTrue(self.job_posting.is_published)
        self.assertEqual(self.job_posting.status, 'published')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['action'], 'PUBLISH')
    
    def test_publish_multiple_job_postings(self):
        """Test publishing multiple job postings"""
        # Create another job posting
        job2 = JobPosting.objects.create(
            title='Data Scientist',
            company=self.company,
            department=self.department,
            description='Data scientist position',
            application_start_date=date.today() + timedelta(days=1),
            application_end_date=date.today() + timedelta(days=30),
            is_published=False
        )
        
        # Set required fields for first job
        self.job_posting.application_start_date = date.today() + timedelta(days=1)
        self.job_posting.application_end_date = date.today() + timedelta(days=30)
        self.job_posting.save()
        
        url = '/api/service_recruitment_management/job_posting/publish_job_posting/'
        data = {
            'ids': [self.job_posting.id, job2.id]
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success_count'], 2)
        self.assertEqual(len(response.data['successful']), 2)
    
    def test_publish_job_posting_missing_requirements(self):
        """Test publishing job posting without required fields"""
        url = '/api/service_recruitment_management/job_posting/publish_job_posting/'
        
        new_job_posting = JobPosting.objects.create(
            title='Software Engineer',
            company=self.company,
            department=self.department,
            description='Test job description',
            job_type='full_time',
            office_location='Test City',
            is_published=False,
            status='draft'
        )
        new_job_posting.save()
        
        data = {
            'ids': [new_job_posting.id]  # Job doesn't have application dates
        }
        
        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error_count'], 1)
        self.assertEqual(len(response.data['failed']), 1)
    
    def test_publish_job_posting_invalid_ids(self):
        """Test publishing with invalid job IDs"""
        url = '/api/service_recruitment_management/job_posting/publish_job_posting/'
        data = {
            'ids': [999, 1000]  # Non-existent IDs
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('No valid job postings found', response.data['error'])
    
    def test_unpublish_job_posting(self):
        """Test unpublishing a published job posting"""
        # Make job published first
        self.job_posting.is_published = True
        self.job_posting.status = 'published'
        self.job_posting.save()
        
        url = '/api/service_recruitment_management/job_posting/unpublish_job_posting/'
        data = {
            'ids': [self.job_posting.id]
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success_count'], 1)
        
        # Verify in database
        self.job_posting.refresh_from_db()
        self.assertFalse(self.job_posting.is_published)
        self.assertEqual(self.job_posting.status, 'draft')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.changes['action'], 'UNPUBLISH')
    
    def test_unpublish_already_unpublished_job(self):
        """Test unpublishing already unpublished job"""
        url = '/api/service_recruitment_management/job_posting/unpublish_job_posting/'
        data = {
            'ids': [self.job_posting.id]  # Already unpublished
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['error_count'], 1)
        self.assertEqual(len(response.data['failed']), 1)
        self.assertIn('already unpublished', response.data['failed'][0]['error'])


class JobPostingDeleteTestCase(BaseJobPostingTestCase):
    """Test cases for deleting job postings"""
    
    def test_delete_unpublished_job_posting(self):
        """Test deleting an unpublished job posting"""
        job_id = self.job_posting.id
        job_title = self.job_posting.title
        
        url = '/api/service_recruitment_management/job_posting/delete_job_posting/'
        data = {
            'ids': [job_id]
        }
        
        response = self.client.delete(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success_count'], 1)
        self.assertEqual(len(response.data['successful']), 1)
        
        # Verify deletion in database
        self.assertFalse(JobPosting.objects.filter(id=job_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(job_id))
        self.assertEqual(log.changes['title'], job_title)
    
    def test_delete_published_job_posting_without_force(self):
        """Test deleting published job posting without force flag"""
        # Make job published
        self.job_posting.is_published = True
        self.job_posting.save()
        
        url = '/api/service_recruitment_management/job_posting/delete_job_posting/'
        data = {
            'ids': [self.job_posting.id],
            'force': False
        }
        
        response = self.client.delete(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['error_count'], 1)
        self.assertEqual(len(response.data['failed']), 1)
        self.assertIn('Cannot delete published', response.data['failed'][0]['error'])
        
        # Verify job still exists
        self.assertTrue(JobPosting.objects.filter(id=self.job_posting.id).exists())
    
    def test_delete_published_job_posting_with_force(self):
        """Test deleting published job posting with force flag"""
        # Make job published
        self.job_posting.is_published = True
        self.job_posting.save()
        job_id = self.job_posting.id
        
        url = '/api/service_recruitment_management/job_posting/delete_job_posting/'
        data = {
            'ids': [job_id],
            'force': True
        }
        
        response = self.client.delete(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success_count'], 1)
        
        # Verify deletion
        self.assertFalse(JobPosting.objects.filter(id=job_id).exists())
        
        # Check audit log includes force flag
        log = CRUDLog.objects.last()
        self.assertTrue(log.changes['forced'])
    
    def test_delete_multiple_job_postings(self):
        """Test deleting multiple job postings"""
        job2 = JobPosting.objects.create(
            title='Job 2',
            company=self.company,
            department=self.department,
            description='Second job',
            is_published=False
        )
        
        url = '/api/service_recruitment_management/job_posting/delete_job_posting/'
        data = {
            'ids': [self.job_posting.id, job2.id]
        }
        
        response = self.client.delete(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success_count'], 2)
        
        # Verify both jobs are deleted
        self.assertFalse(JobPosting.objects.filter(id__in=[self.job_posting.id, job2.id]).exists())
    
    @patch('os.path.isfile')
    @patch('os.remove')
    def test_delete_job_posting_with_cover_image(self, mock_remove, mock_isfile):
        """Test deleting job posting with cover image"""
        mock_isfile.return_value = True
        
        # Set a cover image path
        self.job_posting.cover_image = 'test/path/image.jpg'
        self.job_posting.save()
        
        url = '/api/service_recruitment_management/job_posting/delete_job_posting/'
        data = {
            'ids': [self.job_posting.id]
        }
        
        response = self.client.delete(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify os.remove was called to delete the image file
        mock_remove.assert_called_once()


class JobPostingUtilityTestCase(BaseJobPostingTestCase):
    """Test cases for utility endpoints"""
    
    def test_statistics(self):
        """Test job posting statistics endpoint"""
        # Create additional jobs for better statistics
        JobPosting.objects.create(
            title='Published Job',
            company=self.company,
            department=self.department,
            description='Published job',
            is_published=True,
            status='published',
            job_type='part_time',
            application_start_date= date.today() + timedelta(days=1),
            application_end_date=date.today() + timedelta(days=2),
        )
        
        url = '/api/service_recruitment_management/job_posting/statistics/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_jobs'], 2)
        self.assertEqual(response.data['published_jobs'], 1)
        self.assertEqual(response.data['draft_jobs'], 1)
        self.assertIn('jobs_by_type', response.data)
        self.assertIn('jobs_by_department', response.data)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'statistics')
    
    def test_duplicate_job(self):
        """Test duplicating a job posting"""
        url = '/api/service_recruitment_management/job_posting/duplicate_job/'
        data = {
            'job_id': self.job_posting.id
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['title'], f'Copy of {self.job_posting.title}')
        self.assertFalse(response.data['is_published'])
        self.assertEqual(response.data['status'], 'draft')
        
        # Verify in database
        self.assertEqual(JobPosting.objects.count(), 2)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.changes['action'], 'DUPLICATE')
        self.assertEqual(log.changes['original_job_id'], self.job_posting.id)
    
    def test_duplicate_job_missing_id(self):
        """Test duplicating job without providing job_id"""
        url = '/api/service_recruitment_management/job_posting/duplicate_job/'
        data = {}
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('job_id is required', response.data['error'])
    
    def test_duplicate_job_not_found(self):
        """Test duplicating non-existent job"""
        url = '/api/service_recruitment_management/job_posting/duplicate_job/'
        data = {
            'job_id': 999
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_bulk_update_status(self):
        """Test bulk updating job posting status"""
        job2 = JobPosting.objects.create(
            title='Job 2',
            company=self.company,
            department=self.department,
            description='Second job',
            is_published=False,
            status='draft'
        )
        
        url = '/api/service_recruitment_management/job_posting/bulk_update_status/'
        data = {
            'ids': [self.job_posting.id, job2.id],
            'status': 'closed'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 2)
        self.assertEqual(response.data['new_status'], 'closed')
        
        # Verify in database
        self.job_posting.refresh_from_db()
        job2.refresh_from_db()
        self.assertEqual(self.job_posting.status, 'closed')
        self.assertEqual(job2.status, 'closed')
    
    def test_bulk_update_status_published_jobs(self):
        """Test bulk updating status of published jobs (should be skipped)"""
        # Make job published
        self.job_posting.is_published = True
        self.job_posting.save()
        
        url = '/api/service_recruitment_management/job_posting/bulk_update_status/'
        data = {
            'ids': [self.job_posting.id],
            'status': 'review'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 0)  # Published jobs skipped
    
    def test_audit_history(self):
        """Test fetching audit history for a job posting"""
        # Create some audit logs first by performing operations
        self.job_posting.title = 'Updated Title'
        self.job_posting.save()
        
        # Create a manual audit log for testing
        CRUDLog.objects.create(
            user=self.user,
            action='UPDATE',
            model_name='JobPosting',
            record_id=f"{self.job_posting.id}",
            ip_address='127.0.0.1',
            changes={'title': {'old': 'Software Engineer', 'new': 'Updated Title'}}
        )
        url = f'/api/service_recruitment_management/job_posting/{self.job_posting.id}/audit_history/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['job_id'], self.job_posting.id)
        self.assertEqual(response.data['job_title'], 'Updated Title')
        self.assertGreater(len(response.data['audit_history']), 0)
        
        # Check that latest audit log was created for this request
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, f'{self.job_posting.id}')


class JobPostingAuthenticationTestCase(APITestCase):
    """Test cases for authentication and authorization"""
    
    def test_unauthenticated_access(self):
        """Test that unauthenticated users cannot access endpoints"""
        urls = [
            '/api/service_recruitment_management/job_posting/fetch_all/',
            '/api/service_recruitment_management/job_posting/create_job_posting/',
            '/api/service_recruitment_management/job_posting/statistics/'
        ]
        
        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_access_with_invalid_company(self):
        """Test access when user has no company access"""
        # Create user without company setup
        user = User.objects.create_user(
            username='nocompanyuser',
            password='testpass123'
        )
        self.client.force_authenticate(user=user)
        
        # Mock empty company list
        with patch('service_recruitment_management.views.job_posting.PrivateUserData._get_user_company_and_location') as mock:
            mock.return_value = ([], [])
            
            url = '/api/service_recruitment_management/job_posting/fetch_all/'
            response = self.client.get(url)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data['count'], 0)  # No jobs for empty company list


class JobPostingErrorHandlingTestCase(BaseJobPostingTestCase):
    """Test cases for error handling scenarios"""
    
    def test_server_error_handling(self):
        """Test handling of server errors"""
        with patch('service_recruitment_management.views.job_posting.JobPosting.objects') as mock_objects:
            mock_objects.filter.side_effect = Exception('Database error')
            
            url = '/api/service_recruitment_management/job_posting/fetch_all/'
            response = self.client.get(url)
            
            self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
            self.assertIn('Failed to fetch job postings', response.data['error'])
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)    
    
    def test_method_not_allowed(self):
        """Test handling of unsupported HTTP methods"""
        url = '/api/service_recruitment_management/job_posting/fetch_all/'
        response = self.client.post(url)  # POST not allowed on fetch endpoint
        
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class JobPostingValidationTestCase(BaseJobPostingTestCase):
    """Test cases for data validation"""
    
    def test_title_validation(self):
        """Test job title validation"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        
        # Test empty title
        data = {
            'title': '',
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Test'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test title too short
        data['title'] = 'AB'
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test title too long
        data['title'] = 'A' * 201
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_date_validation(self):
        """Test application date validation"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        
        # Test start date in past
        data = {
            'title': 'Test Job',
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Test',
            'application_start_date': str(date.today() - timedelta(days=2)),
            'application_end_date': str(date.today() + timedelta(days=30))
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test end date before start date
        data.update({
            'application_start_date': str(date.today() + timedelta(days=30)),
            'application_end_date': str(date.today() + timedelta(days=1))
        })
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_cover_image_validation(self):
        """Test cover image validation"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        
        # Test oversized image
        large_content = b'x' * (6 * 1024 * 1024)  # 6MB
        large_image = SimpleUploadedFile(
            "large_image.jpg",
            large_content,
            content_type="image/jpeg"
        )
        
        data = {
            'title': 'Test Job',
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Test',
            'cover_image': large_image
        }
        
        response = self.client.post(url, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test invalid file type
        text_file = SimpleUploadedFile(
            "test.txt",
            b"text content",
            content_type="text/plain"
        )
        
        data['cover_image'] = text_file
        response = self.client.post(url, data, format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_publishing_requirements_validation(self):
        """Test publishing requirements validation"""
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        
        # Try to publish without required fields
        data = {
            'title': 'Test Job',
            'company': self.company.id,
            'department': self.department.id,
            'description': 'Test',
            'is_published': True
            # Missing application dates
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('publishing_requirements', response.data)
    
    def test_company_department_relationship_validation(self):
        """Test company-department relationship validation"""
        # Create another company and department
        other_company = Company.objects.create(
            name='Other Company',
            short_name='OC',
            company_type='LLC',
            email='other@company.com',
            status='ACTIVE'
        )
        
        url = '/api/service_recruitment_management/job_posting/create_job_posting/'
        data = {
            'title': 'Test Job',
            'company': other_company.id,
            'department': self.department.id,  # Department belongs to different company
            'description': 'Test'
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('department', response.data)