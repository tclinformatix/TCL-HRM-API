import traceback

from datetime import timezone
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction

from audit.utils import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from ..models import *
from ..serializers import *

class RecruiterSideViewsets(AuditLogMixin,viewsets.ViewSet):
    permission_classes=[IsAuthenticated]
    '''Enhanced viewset for managing job applications'''
    
    def get_queryset(self,request):
        '''Return job postings filtered by the user's company'''
        companies,locations=PrivateUserData._get_user_company_and_location(
            request=request
        )
        return JobPosting.objects.filter(
            company__in=companies
        ).exclude(status='draft').order_by('-created_at')

    @action(detail=False,methods=['get'])
    def fetch_job_cards_with_stats(self,request):
        try:
            # fetch only published jobs.
            queryset=self.get_queryset(request=request).select_related('company')
            
            serializer = JobCardsAnalyticsSerializer(queryset,many=True)
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name="JobPosting",
                record_id=",".join(map(str, queryset.values_list("id", flat=True))),
                operation=f"Fetching jobs in recruiter side views. Fetched Jobs: {queryset.count()}"
            )
            return Response(
                {
                    'count':queryset.count(),
                    'results':serializer.data
                },status=status.HTTP_200_OK
            )
        except Exception as e:
            print(f"Error occured while fetching jobs for recruiter: {e}")
            traceback.print_exc()
            return Response(
                {'error':f"Failed to fetch jobs: {e}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['get'])
    def fetch_response_cards_by_job(self,request):
        try:
            try:
                job=JobPosting.objects.get(id=request.query_params.get('job_id'))
                
            except JobPosting.DoesNotExist:
                return Response(
                    {'error':f"Job with id: {request.query_params.get('job_id')} was not found."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            applications=JobDefaultQuestionAnswer.objects.filter(
                job_posting=job,
            ).select_related("job_posting").order_by("-submitted_at", "-created_at")
            serializer=JobResponseCardsSerializer(applications,many=True)
            return Response(
                {
                        'count':applications.count(),
                        'cards_data':serializer.data,
                    },status=status.HTTP_200_OK
            )
        except Exception as e:
            print(f"Error occured while fetching response for job: {e}")
            traceback.print_exc()
            return Response(
                {'error':f"Failed to fetch job responses. {e}"}
            )
    
    @action(detail=False,methods=['get'])
    def get_response_details(self,request):
        try:
            try:
                response_id=request.query_params.get('response_id')
                if response_id is None:
                    return Response(
                        {'error':"response_id is required"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                response=JobDefaultQuestionAnswer.objects.get(id=response_id)
                serializer=JobApplicationDetailWithQuestionnairesSerializer(response)
                return Response(
                    serializer.data,status=status.HTTP_200_OK
                )
            except JobDefaultQuestionAnswer.DoesNotExist:
                return Response(
                    {'error':"No response found with this id"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            
        except Exception as e:
            return Response(
                {'error':"Error occured while fetching applicant response."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @action(detail=False,methods=['post'])
    def shortlist_applicants(self,request):
        '''Shortlist applicants for a job posting (bulk or single operation)'''
        try:
            application_ids=request.data.get('application_ids',[])
            if not application_ids:
                return Response(
                    {'error':"application_ids is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            with transaction.atomic():
                applications=JobDefaultQuestionAnswer.objects.filter(
                    id__in=application_ids
                ).select_for_update()
                if applications.count()!=len(application_ids):
                    return Response(
                        {'error':"One or more application_ids are invalid."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                updated_count=applications.update(
                    status='SHORTLISTED'
                )
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name="JobDefaultQuestionAnswer",
                    record_id=",".join(map(str, applications.values_list("id", flat=True))),
                    operation=f"Shortlisted {updated_count} applicants."
                )
                return Response(
                    {'message':f"Successfully shortlisted {updated_count} applicants."},
                    status=status.HTTP_200_OK
                )
        except Exception as e:
            print(e)
            traceback.print_exc()
            return Response(
                {'error':"Shortlisting applicants failed."},
                status=status.HTTP_400_BAD_REQUEST
            )

        
