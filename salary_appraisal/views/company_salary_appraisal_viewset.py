from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db import transaction
from system_manager.utils.private_user_data import PrivateUserData
from service_leave_management.audit_utils import AuditLogMixin
from ..models import SalaryAppraisal,SalaryChangeHistory
from ..serializer import SalaryAppraisalSerializer
from business_company.models import CompanyDepartment,CompanyLocation,Designation
from service_payroll.models import SalaryStructure,EmployeeSalaryStructure
from service_payroll.serializers import EmployeeSalaryStructureSerializer,SalaryStructureSerializer
from django.utils import timezone
from employee.serializers import EmployeeBasicInformationSerializer
from business_company.serializers import CompanySerializer,CompanyLocationSerializer,CompanyDepartmentSerializer,DesignationSerializer
from manage_permissions.manage_permission_decorators import require_permission

COMPANY_SALARY_APPRAISAL = 'CompanySalaryAppraisal'

class CompanySalaryAppraisalViewSet(AuditLogMixin, viewsets.ViewSet):
    
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self, request):

        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryAppraisal.objects.filter(company__in=companies,auto_created=True).select_related('company').order_by('employee__employee_id','-created_at')
    
    @require_permission(['auto-created-appraisals'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-utils')
    def fetch_utils(self,request):
        try:

            companies, locations = PrivateUserData._get_user_company_and_location(request)
            departments = CompanyDepartment.objects.filter(company__in=companies,location__in=locations)
            designation = Designation.objects.filter(company__in=companies)
            salary_structures = SalaryStructure.objects.filter(company__in=companies)
            
            company_data = CompanySerializer(companies,many=True).data
            location_data = CompanyLocationSerializer(locations,many=True).data
            department_data = CompanyDepartmentSerializer(departments,many=True).data
            designation_data = DesignationSerializer(designation,many=True).data
            salary_structure_data = SalaryStructureSerializer(salary_structures,many=True).data

            data = {
                'companies':company_data,
                'locationies':location_data,
                'departments':department_data,
                'designations':designation_data,
                'salary_structures':salary_structure_data
            }
            
            return Response(data,status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    
    @require_permission(['auto-created-appraisals'],['view'])
    @action(detail=False,methods=['get'],url_path='fetch-auto-created-appraisal')
    def fetch_auto_created_appraisal(self,request):
        try:

            query = self.get_queryset(request)
            serializer = SalaryAppraisalSerializer(query,many=True)

            self.log_action(
                request=request,
                action='READ',
                model_name=COMPANY_SALARY_APPRAISAL,
                record_id='all'
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['auto-created-appraisals'],['view'])
    @action(detail=True,methods=['get'],url_path='fetch-an-auto-created-appraisal')
    def fetch_an_auto_created_appraisal(self,request,pk=None):
        try:

            query = self.get_queryset(request).filter(pk=pk)
            serializer = SalaryAppraisalSerializer(query,many=False)

            self.log_action(
                request=request,
                action='READ',
                model_name=COMPANY_SALARY_APPRAISAL,
                record_id=pk
            )
            return Response(serializer.data,status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['auto-created-appraisals'],['approve'])
    @action(detail=True,methods=['put'],url_path='apply-salary-appraisal')
    def apply_salary_appraisal(self,request,pk):
        try:
            
            change_by = int(request.data.get('change_by',None))
            final_designation_id = request.data.get('final_designation_id',None)
            final_salary_structure_id = request.data.get('final_salary_structure_id',None)
            final_working_location_id = request.data.get('final_working_location_id',None)
            final_department_id = request.data.get('final_department_id',None)
            try:
                salary_appraisal = SalaryAppraisal.objects.select_related('employee').get(pk=pk)
            except:
                return Response({'error':'No salary apprasial found with this id'},status=status.HTTP_400_BAD_REQUEST)

            with transaction.atomic():
                try:
                    employee_salary_structure = EmployeeSalaryStructure.objects.get(employee=salary_appraisal.employee)
                except:
                    return Response({'error':'No employee salary structure found'},status=status.HTTP_400_BAD_REQUEST)
                if change_by:
                    salary_appraisal.change_by = change_by
                    salary_appraisal.final_salary = salary_appraisal.get_final_salary()
                    employee_salary_structure.custom_base_salary = salary_appraisal.final_salary
                if final_department_id:
                    try:
                        department = CompanyDepartment.objects.get(pk=final_department_id)
                        salary_appraisal.final_department = department
                        salary_appraisal.employee.employee_department = department
                    except:
                        return Response({'error':'No final department found with this id'},status=status.HTTP_400_BAD_REQUEST)
                if final_designation_id:
                    try:
                        designation = Designation.objects.get(pk=final_designation_id)
                        salary_appraisal.final_designation = designation
                        salary_appraisal.employee.employee_designation = designation
                    except:
                        return Response({'error':'No final designation found with this id'},status=status.HTTP_400_BAD_REQUEST)
                if final_salary_structure_id:
                    try:
                        salary_structure = SalaryStructure.objects.get(pk=final_salary_structure_id)
                        salary_appraisal.final_salary_structure = salary_structure
                        employee_salary_structure.salary_structure = salary_structure
                    except:
                        return Response({'error':'No final salary structure found with this id'},status=status.HTTP_400_BAD_REQUEST)
                if final_working_location_id:
                    try:
                        working_location = CompanyLocation.objects.get(pk=final_working_location_id)
                        salary_appraisal.final_working_location = working_location
                        salary_appraisal.employee.employee_working_location = working_location
                    except:
                        return Response({'error':'No final working location found with this id'},status=status.HTTP_400_BAD_REQUEST)
                    
                salary_appraisal.employee.save()
                salary_appraisal.auto_created_approval_status = 'Approved'
                salary_appraisal.save()
                employee_salary_structure.save()
                
                salary_appraisal_serializer = SalaryAppraisalSerializer(salary_appraisal,many=False)
                empoyee_salary_structure_serializer = EmployeeSalaryStructureSerializer(employee_salary_structure,many=False)
                employee_serialzer = EmployeeBasicInformationSerializer(salary_appraisal.employee,many=False)

                history = SalaryChangeHistory.objects.create(
                    employee = salary_appraisal.employee,
                    current_salary = salary_appraisal.current_salary,
                    current_designation = salary_appraisal.current_designation,
                    current_working_location = salary_appraisal.current_working_location,
                    current_department = salary_appraisal.current_department,
                    current_salary_structure =  salary_appraisal.current_salary_structure,
                    final_salary = salary_appraisal.get_final_salary(),
                    final_designation = salary_appraisal.final_designation,
                    final_salary_structure = salary_appraisal.final_salary_structure,
                    final_working_location = salary_appraisal.final_working_location,
                    final_department = salary_appraisal.final_department,
                    effective_from = timezone.now()
                )
                history.save()


                return Response({'success':{
                    'salary_appraisal_data':salary_appraisal_serializer.data,
                    'employee_salary_structure_data':empoyee_salary_structure_serializer.data,
                    'employee_data':employee_serialzer.data
                }},status=status.HTTP_200_OK)
                    
                
            self.log_action(
                request=request,
                action='UPDATE',
                model_name=COMPANY_SALARY_APPRAISAL,
                record_id=pk
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['auto-created-appraisals'],['reject'])
    @action(detail=True,methods=['put'],url_path='reject-salary-appraisal')
    def reject_salary_appraisal(self,request,pk):

        try:
            try:
                salary_appraisal = SalaryAppraisal.objects.get(pk=pk)
            except:
                return Response({'error':'No salary appraisal found with this id'},status=status.HTTP_400_BAD_REQUEST)
            
            salary_appraisal.auto_created_approval_status = 'Rejected'
            salary_appraisal.save()
            return Response({'success':'rejected'},status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['auto-created-appraisals'],['delete'])
    @action(detail=True,methods=['delete'],url_path='delete-salary-appraisal')
    def delete_salary_appraisal(self,request,pk):

        try:

            try:
                salary_appraisal = SalaryAppraisal.objects.get(pk=pk)
            except:
                return Response({'error':'No salary appraisal found with this id'},status=status.HTTP_400_BAD_REQUEST)
            
            salary_appraisal.delete()
            return Response({'success':'deleted'},status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)