import os
import traceback

from datetime import timezone
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.exceptions import APIException
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.shortcuts import get_object_or_404
from django.db import transaction

from ..utils import QuestionResponseHandler
from ..models import *
from ..serializers import FileUploadAnswersSerializer, JobPostingListSerializer,JobPostingDetailSerializer,JobDefaultQuestionAnswerApplicantSerializer,JobDefaultQuestionAnswerApplicantReadSerializer, JobSpecificQuestionnaireResponseCreateSerializer, JobSpecificQuestionnaireResponseSerializer, QuestionResponseSerializer

from audit.utils import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData

class ApplicantJobViewSets(AuditLogMixin,viewsets.ViewSet):
    """
    Viewsets for applicant to apply for jobs andto interact with job default questions.
    Applicants can:
    - View their own applications
    - Submit new applications (one per job per email)
    - Cannot modify or delete existing applications
    """

    
    permission_classes=[IsAuthenticated]
    
    @action(detail=False,methods=['get'])
    def fetch_all_published_jobs(self,request):
        try:
            company_id=request.query_params.get('company_id')
            if company_id:
                try:
                    get_company=Company.objects.get(id=company_id)
                except Company.DoesNotExist:
                    return Response(
                        {"error:":f"No company exists with ID: {company_id}"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                queryset=JobPosting.objects.filter(
                    company=get_company,is_published=True,status='published'
                ).order_by('-created_at')
                
                fetched_job_ids=[]
                for job in queryset:
                    fetched_job_ids.append(job.id)
                
                try:
                    serializer=JobPostingListSerializer(queryset,many=True)
                except ValidationError as e:
                    return Response(
                        {'error':f'{e}'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='JobPosting',
                    record_id=f'Published jobs: {fetched_job_ids}',
                    changes={'record_count':queryset.count()}
                )
                return Response(
                    {
                        'count':queryset.count(),
                        'results':serializer.data
                    },status=status.HTTP_200_OK
                )
                
            else:
                return Response(
                    {"error":"Company ID is required!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        except Exception as e:
            print(f"Exception occured: {e}")
            return Response(
                {'error':"An unexpected error occured!"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['get'])
    def get_job_posting_details(self,request):
        try:
            job_id=request.query_params.get('job_id')
            if job_id:
                try:
                    get_job=JobPosting.objects.get(id=job_id)
                except JobPosting.DoesNotExist:
                    return Response({
                        'error':f"Job posting with {job_id} was not found"
                    },status=status.HTTP_404_NOT_FOUND)
                
                try:
                    if not (get_job.is_published):
                        return Response({
                            'error':"No job exists with this ID"
                        },status=status.HTTP_400_BAD_REQUEST)
                        
                    serializer=JobPostingDetailSerializer(get_job,many=False)
                    self.log_action(
                        request=request,
                        action='READ',
                        model_name='JobPosting',
                        record_id=job_id,
                        operation="Details of job"
                    )
                    return Response({
                        'data':serializer.data
                    },status=status.HTTP_200_OK)
                    
                except ValidationError as e:
                    return Response({
                        'error':f"Error {serializer.error_messages}"
                    },status=status.HTTP_400_BAD_REQUEST)
            else:
                return Response(
                    {'error': 'Job ID is required'},
                    status=status.HTTP_400_BAD_REQUEST
                )
        except Exception as e:
            print(f"Exception occured: {e}")
            return Response(
                {'error':"An unexpected error occured!"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['post'])
    def submit_default_questionnaire(self,request):
        """Submit a new job application"""
        try:
            serializer=JobDefaultQuestionAnswerApplicantSerializer(data=request.data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    application=serializer.save()
                    
                    # log the action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='JobDefaultQuestionAnswer',
                        record_id=str(application.id),
                        changes=serializer.data
                    )
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            print(f"Exception occured: {e}")
            traceback.print_exc()
            return Response({
                'error':"An unexpected error occured!"
            },status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False,methods=['post'])
    def submit_questionnaire_response(self,request):
        try:
            respondent_email = request.data.get('respondent_email')
            questionnaire_responses_data = request.data.get('questionnaire_responses', [])
            file_uploads_data = request.data.get('file_uploads', [])

            if not respondent_email or not questionnaire_responses_data:
                return Response(
                    {"error": "respondent_email and questionnaire_responses are required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            created_responses = []
            created_question_responses=[]
            with transaction.atomic():
                for qr_data in questionnaire_responses_data:
                    questionnaire_id=qr_data.get('questionnaire')
                    if not questionnaire_id:
                        return Response(
                            {'error':'questionnaire_id was not submitted in the payload!'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
                    # get questionnaire object
                    try:
                        questionnaire=JobSpecificQuestionnaireSections(id=questionnaire_id,status="PUBLISHED")
                    except JobSpecificQuestionnaireSections.DoesNotExist:
                        return Response(
                            {'error':"No published questionnaire section was found with this ID"}
                        )
                    # Check for existing response
                    existing_response = JobSpecificQuestionnaireResponse.objects.filter(
                        questionnaire=questionnaire,
                        respondent_email=respondent_email
                    ).first()
                    
                    if existing_response:
                        return Response(
                            {"error": f"Response already exists for questionnaire {questionnaire_id}"}, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    # Create questionnaire response
                    response_data = {
                        'questionnaire': questionnaire_id,
                        'respondent_email': respondent_email,
                        'respondent_ip_address': PrivateUserData._get_client_ip(request=request),
                        'respondent_user_agent': request.META.get('HTTP_USER_AGENT', '')
                    }
                    
                    response_serializer = JobSpecificQuestionnaireResponseCreateSerializer(data=response_data)
                    if not response_serializer.is_valid():
                        return Response(response_serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                    
                    questionnaire_response = response_serializer.save()
                    created_responses.append(questionnaire_response)
                    
                    # First, validate all responses before saving anything
                    validation_errors = []
                    validated_responses = []
                    
                    # Handling question responses
                    question_responses_data=qr_data.get('question_responses',[])
                    for question_data in question_responses_data:
                        question_id=question_data.get('question')
                        if not question_id:
                            return Response(
                                {'error':"Question ID was not submitted in the payload!"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        try:
                            question=Question.objects.get(id=question_id,questionnaire=questionnaire)
                        except Question.DoesNotExist:
                            return Response(
                                {'error':f"Question with ID: {question_id} does not exist or deos not belong to questionnaire {questionnaire.id}"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        
                        # Validate response according to question type and requirements
                        response_validation = QuestionResponseHandler._validate_question_response(question,question_data)
                        
                        if response_validation['errors']:
                            validation_errors.append({
                                'question': question_id,
                                'question_text': question.question_text,
                                'errors': response_validation['errors']
                            })
                        else:
                            validated_responses.append((question, qr_data))
                    
                    if validation_errors:
                        return Response(
                            {
                                "error": "Validation failed for one or more questions",
                                "validation_errors": validation_errors
                            },status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    # All validations passed, now save the responses
                    created_question_responses = []
                    for question,question_data in validated_responses:
                        # Prepare question response data
                        question_response_data = {
                            'questionnaire_response': questionnaire_response.id,
                            'question': question.id,
                            'text_response': qr_data.get('text_response'),
                            'grid_response': qr_data.get('grid_response'),
                            'scale_value': qr_data.get('scale_value'),
                            'date_response': qr_data.get('date_response'),
                            'time_response': qr_data.get('time_response'),
                            'number_response': qr_data.get('number_response'),
                            'other_text': qr_data.get('other_text')
                        }
                    question_response_serializer=QuestionResponseSerializer(data=question_response_data)
                    if not question_response_serializer.is_valid():
                        return Response(
                            {
                                "error": f"Serializer validation failed for question {question.id} - {question.question_text}",
                                "details": question_response_serializer.errors
                            }, 
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    question_response = question_response_serializer.save()
                    # Handle selected options for multiple choice questions
                    selected_options = qr_data.get('selected_options', [])
                    if selected_options:
                        question_response.selected_options.set(selected_options)

                    created_question_responses.append(question_response)
                
                    # Process file uploads
                    created_file_uploads=[]
                    
                    for file_upload_data in file_uploads_data:
                        question_id=file_upload_data.get('question')
                        files=file_upload_data.get('files',[])
                        
                        if not question_id or files:
                            continue
                        
                        # Validate question exists and is file upload type
                        try:
                            question = Question.objects.get(
                                id=question_id, 
                                questionnaire=questionnaire,
                                question_type='FILE_UPLOAD'
                            )
                        except Question.DoesNotExist:
                            return Response(
                                {"error": f"File upload question {question_id} not found"}, 
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        
                        file_upload_objects=[]
                        for file_obj in files:
                            file_name=file_obj.name
                            extension:str = os.path.splitext(file_name)[1].lstrip(".")
                            size_in_mb = file_obj.size / (1024*1024)
                            
                            allowed_file_types_for_question=question.allowed_file_types
                            max_size_of_file_for_question=question.max_file_size_mb
                            
                            if extension.lower() not in allowed_file_types_for_question:
                                return Response(
                                    {'error':f".{extension} type of file is not allowed"},
                                    status=status.HTTP_400_BAD_REQUEST                                    
                                )
                            if size_in_mb>max_size_of_file_for_question:
                                return Response(
                                    {'error':f"File exceeds size limit of {max_size_of_file_for_question} mb"}
                                )
                            file_data={
                                'question':question_id,
                                'file':file_obj
                            }     
                            file_serializer=FileUploadAnswersSerializer(data=file_data)
                            
                            if not file_serializer.is_valid():
                                return Response(
                                    {
                                        "error": f"Invalid file upload for question {question_id}",
                                        "details": file_serializer.errors
                                    }, status=status.HTTP_400_BAD_REQUEST
                                )

                            file_upload=file_serializer.save()
                            file_upload_objects.append(file_upload)
                            created_file_uploads.append(file_upload)
                        
                        question_response=QuestionResponse.objects.get(
                            questionnaire_response=questionnaire_response,
                            question=question
                        )
                        question_response.uploaded_files.set(file_upload_objects)                 

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='JobSpecificQuestionnaireResponse',
                        record_id=str(questionnaire_response.id),
                        changes={
                            'questionnaire_id': str(questionnaire_id),
                            'respondent_email': respondent_email,
                            'total_question_responses': len(created_question_responses),
                            'total_file_uploads': len(created_file_uploads)
                        }
                    )
                    # Return Complete response
                    return_serializer = JobSpecificQuestionnaireResponseSerializer(questionnaire_response)
                    return Response(return_serializer.data, status=status.HTTP_201_CREATED)
                                  
        except Exception as e:
            print(f"Error occured: {str(e)}")
            return Response(
                {'error':f'Failed to submit response: {e}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )