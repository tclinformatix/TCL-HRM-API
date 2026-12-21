from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from attendance.models import WorkShift
from employee.models import EmployeeWorkSchedule,EmployeeBasicInformation
from business_company.models import Company,CompanyLocation,CompanyDepartment
from employee.serializers import EmployeeWorkScheduleSerializer,EmployeeBasicInformationListSerializer
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from ...serializers.workshift_serializer import WorkShiftSerializer,WorkShiftListSerializer
from django.db import transaction
from django.db.models import Q
from system_manager.utils.name_search import NameSearch
from django.shortcuts import get_object_or_404
from ...signals import disable_company_attendance_schedule
import datetime

class WorkShiftUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):

        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")
        department = self.request.query_params.get("department","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        if department == "true":
            builder.add_department()

        return builder.build()

    def fetch_workshifts(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = WorkShift.objects.filter(company__id=company_id,location__in=self.locations).order_by('-created_at')
            location_id = self.request.query_params.get('location_id')

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            department_id = self.request.query_params.get('department_id')
            search = self.request.query_params.get('search')

            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if department_id:
                queryset = queryset.filter(department__id=department_id)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)|
                    Q(location__name__icontains=search)|
                    Q(department__name__icontains=search)
                )

            # location/department are M2M: the joins above yield one row per
            # matching related row, so the same shift repeats without distinct().
            queryset = queryset.distinct()

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = WorkShiftListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='WorkShift',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def detail(self,pk):
        try:
            workshift = get_object_or_404(WorkShift, id=pk)
            PrivateUserData.can_action_bulk(self.request,list(workshift.company.values_list('id', flat=True)),list(workshift.location.values_list('id', flat=True)),
                                                        "You do not have permission to view the companies and locations in the workshift")
            return WorkShiftSerializer(workshift).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            PrivateUserData.can_action_bulk(self.request,self.request.data.get('company'),self.request.data.get('location'),
                                            "You do not have permission to create the companies and locations in the workshift")
            serializer = WorkShiftSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            workshift = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='WorkShift',
                record_id=str(workshift.id),
                changes=serializer.data
            )
            return WorkShiftSerializer(workshift).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            workshift = get_object_or_404(WorkShift, id=pk)
            PrivateUserData.can_action_bulk(self.request,list(workshift.company.values_list('id', flat=True)),list(workshift.location.values_list('id', flat=True)),
                                            "You do not have permission to update the companies and locations in the workshift")
            old_data = WorkShiftSerializer(workshift).data
            serializer = WorkShiftSerializer(workshift, data=self.request.data)
            serializer.is_valid(raise_exception=True)
            PrivateUserData.can_action_bulk(
                self.request,
                [c.pk for c in serializer.validated_data.get('company', [])],
                [l.pk for l in serializer.validated_data.get('location', [])],
            )
            serializer.save()
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='WorkShift',
                record_id=str(pk),
                changes=changes
                )
            return WorkShiftSerializer(workshift).data
        except Exception:
            raise

    def fetch_employees_in_workshift(self,pk):
        try:
            workshift = get_object_or_404(WorkShift, id=pk)
            PrivateUserData.can_action_bulk(self.request,list(workshift.company.values_list('id', flat=True)),list(workshift.location.values_list('id', flat=True)),
                                                        "You do not have permission to update the companies and locations in the workshift")
            employee_ids = EmployeeWorkSchedule.objects.filter(workshift=workshift).values_list('employee_id', flat=True)
            employees = EmployeeBasicInformation.objects.filter(employee_id__in=employee_ids)
            search  = self.request.query_params.get("search",None)
            if search:
                employees = NameSearch.annotate(employees)
                employees = employees.filter(
                    NameSearch.build_q(search)|
                    Q(employee_id__icontains=search)|
                    Q(employee_department__name__icontains=search)|
                    Q(employee_designation__title__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(employees, self.request)
            serializer = EmployeeBasicInformationListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            workshift = get_object_or_404(WorkShift, id=pk)
            PrivateUserData.can_action_bulk(self.request,list(workshift.company.values_list('id', flat=True)),list(workshift.location.values_list('id', flat=True)),
                                            "You do not have permission to delete the companies and locations in the workshift")
            workshift_data = WorkShiftSerializer(workshift).data
            companies = list(workshift.company.all()) 
            for company in companies:
                disable_company_attendance_schedule(company.id,workshift.pk)
            workshift.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='WorkShift',
                record_id=str(pk),
                changes=workshift_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise 

    def fetch_employees_workschedule(self):
        try:
            company_id = self.request.query_params.get('company_id')
            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')
            response = []

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            if not company_id:
                raise ValidationError("Company ID is requried")
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                raise ValidationError("Company does not exists for this ID")

            employees = EmployeeBasicInformation.objects.filter(employee_company=company)
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id,company=company)
                except CompanyLocation.DoesNotExist:
                    raise ValidationError("Location does not exits for this ID")
                employees = employees.filter(employee_working_location=location)

            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id,company=company)
                except CompanyDepartment.DoesNotExist:
                    raise ValidationError("Department does not exists for this ID")
                employees = employees.filter(employee_department=department)

            for emp in employees:
                try:
                    workschedule = EmployeeWorkSchedule.objects.get(employee=emp)
                except EmployeeWorkSchedule.DoesNotExist:
                    workschedule = None

                work_serailizer = EmployeeWorkScheduleSerializer(workschedule).data
                employee_serializer = EmployeeBasicInformationListSerializer(emp).data
                response.append({
                    'employee':employee_serializer,
                    'work_schedule':work_serailizer
                })
            paginator = Pagination()
            page = paginator.paginate_queryset(response, self.request)
            return paginator.get_paginated_response(page)
        except Exception:
            raise

    def bulk_employee_workshift(self):
        try:
            workshift_id = self.request.data.get('workshift_id')
            employee_list = self.request.data.getlist('employee_id_list')
            effective_from = self.request.data.get('effective_from')
            effective_to = self.request.data.get('effective_to')
            is_current = self.request.data.get('is_current',False)

            error_count = []
            employee_workschedule_response = []

            if is_current == "true":
                is_current = True
            else:
                is_current = False

            if not employee_list:
                raise ValidationError("Atleast one employee is required")   
            if not workshift_id:
                raise ValidationError("Workshift ID is required")       
            if not effective_from:
                raise ValidationError("Effective from date is required")
            if not effective_to:
                raise ValidationError("Effective to date is required")
            
            effective_from = datetime.datetime.strptime(effective_from, '%Y-%m-%d').date()
            effective_to = datetime.datetime.strptime(effective_to, '%Y-%m-%d').date()
            if effective_from > effective_to:
                raise ValidationError("Effective from date cannot be after the effective to date")
            try:
                workshift = WorkShift.objects.get(id=workshift_id)
            except WorkShift.DoesNotExist:
                raise ValidationError("WorkShift does not exists for this ID")
            shift_company_ids = set(workshift.company.values_list('id', flat=True))

            for x in employee_list:
                employee = EmployeeBasicInformation.objects.get(employee_id=x)
                PrivateUserData.can_action(self.request, employee.employee_company_id)
                if shift_company_ids and employee.employee_company_id not in shift_company_ids:
                    raise ValidationError("This workshift does not belong to the employee's company")
                try:
                    employee_workschedule,created = EmployeeWorkSchedule.objects.get_or_create(employee = employee)
                    employee_workschedule.workshift = workshift
                    employee_workschedule.effective_from = effective_from
                    employee_workschedule.effective_to = effective_to
                    employee_workschedule.is_current = is_current
                    employee_workschedule.save()
                    serializer = EmployeeWorkScheduleSerializer(employee_workschedule).data
                    self.log_action(
                        request=self.request,
                        action='UPDATE',
                        model_name='EmployeeWorkSchedule',
                        record_id=f"{str(employee_workschedule.pk)}"
                    )
                    
                    employee_workschedule_response.append(serializer)
                except:
                    error ={
                        'employee_id':employee.employee_id,
                        'error':'Could not register workshift for this employee'
                    }
                    error_count.append(error)
            return {
                'employee_workschedule_response':employee_workschedule_response,
                'error_count':error_count
            }
        except Exception:
            raise