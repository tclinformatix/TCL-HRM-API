import io
from openpyxl import Workbook,load_workbook
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from system_manager.utils.error_handler import flatten_error
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from utils.date_conversion import DateConversion
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ...models import EmployeeDeduction,DeductionType
from ...serializers import EmployeeDeductionListSerializer,EmployeeDeductionDetailSerializer,EmployeeDeductionCreateSerializer,EmployeeDeductionUpdateSerializer


class EmployeeDeductionsUtils(AuditLogMixin):

    TEMPLATE_SHEET = 'Template - Bulk Deduction Add'
    TEMPLATE_HEADERS = [
        'Employee ID', 'Deduction Type Code', 'Amount', 'Max Deduction Amount',
        'Effective From Date', 'Effective To Date', 'Is Active', 'Remarks'
    ]
    # Reference rows only, written to a separate sheet so they are never imported.
    SAMPLE_SHEET = 'Sample Data'
    SAMPLE_ROWS = [
        ['EMP-0001', 'LOAN', 2000, 24000, '2026-01-01', '2026-12-31', 'Yes', 'Monthly loan repayment'],
        ['EMP-0002', 'PF', 1200, None, '2026-01-01', None, 'Yes', 'No end date, runs until changed'],
        ['EMP-0003', 'ADV', None, None, '2026-02-01', None, 'No', 'Blank amounts use the type defaults'],
    ]

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        deduction_type = self.request.query_params.get("deduction_type","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if deduction_type == "true":
            builder.add_deduction_type()
        return builder.build()

    def _base_queryset(self):
        return EmployeeDeduction.objects.select_related('employee','deduction_type').filter(
            employee__employee_working_location__in=self.locations
        )

    def _get_employee_deduction(self,pk,lock=False):
        queryset = EmployeeDeduction.objects.select_related('employee','deduction_type')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_deduction = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            employee_deduction.employee.employee_company_id,
            employee_deduction.employee.employee_working_location_id
        )
        return employee_deduction

    def _get_company(self,company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        PrivateUserData.can_action(self.request,company_id)
        return get_object_or_404(Company,pk=company_id)

    def _check_employee_access(self,employee):
        PrivateUserData.can_action(
            self.request,
            employee.employee_company_id,
            employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'"
        )

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            search = self.request.query_params.get("search")
            deduction_type_id = self.request.query_params.get("deduction_type_id")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            queryset = self._base_queryset().filter(
                employee__employee_company__id=company_id
            ).order_by('-created_at')

            if deduction_type_id:
                queryset = queryset.filter(deduction_type__id=deduction_type_id)
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search)|
                    Q(employee__employee_id__icontains=search)|
                    Q(deduction_type__deduction_name__icontains=search)|
                    Q(deduction_type__deduction_code__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeDeductionListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            return EmployeeDeductionDetailSerializer(self._get_employee_deduction(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            serializer = EmployeeDeductionCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            self._check_employee_access(serializer.validated_data['employee'])
            employee_deduction = serializer.save()
            data = EmployeeDeductionDetailSerializer(employee_deduction).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id=employee_deduction.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_deduction = self._get_employee_deduction(pk,lock=True)
            old_data = EmployeeDeductionDetailSerializer(employee_deduction).data
            serializer = EmployeeDeductionUpdateSerializer(employee_deduction,data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_deduction = serializer.save()
            new_data = EmployeeDeductionDetailSerializer(employee_deduction).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeDeduction',
                record_id=pk,
                changes=self._get_changes(old_data,new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            employee_deduction = self._get_employee_deduction(pk,lock=True)
            employee_deduction_data = EmployeeDeductionDetailSerializer(employee_deduction).data
            employee_deduction.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeDeduction',
                record_id=pk,
                changes=employee_deduction_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise

    @transaction.atomic
    def bulk_create(self):
        """All-or-nothing create from a JSON list under `deductions`."""
        try:
            deductions_data = self.request.data.get('deductions',[])
            if not isinstance(deductions_data,list) or not deductions_data:
                raise ValidationError("deductions must be a non-empty list")

            serializers_ = []
            errors = []
            for index,deduction_data in enumerate(deductions_data):
                serializer = EmployeeDeductionCreateSerializer(data=deduction_data)
                if not serializer.is_valid():
                    errors.append({'index':index,'errors':serializer.errors})
                    continue
                try:
                    self._check_employee_access(serializer.validated_data['employee'])
                except ValidationError as e:
                    errors.append({'index':index,'errors':flatten_error(e)})
                    continue
                serializers_.append(serializer)

            if errors:
                raise ValidationError({'details':errors})

            created = [EmployeeDeductionDetailSerializer(serializer.save()).data for serializer in serializers_]
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id='bulk',
                changes={
                    'action':'bulk_create_deductions',
                    'count':len(created),
                    'deductions':created
                }
            )
            return {
                'message':f'Successfully created {len(created)} deductions',
                'deductions':created
            }
        except Exception:
            raise

    def download_template(self):
        try:
            company = self._get_company(self.request.query_params.get('company_id'))

            employees = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_working_location__in=self.locations,
                employee_status='Active'
            ).values('employee_id','employee_first_name','employee_last_name')
            deduction_types = DeductionType.objects.filter(
                company=company,
                is_active=True
            ).values('deduction_code','deduction_name','category','calculation_type','default_amount','max_deduction_amount')

            wb = Workbook()
            ws = wb.active
            ws.title = self.TEMPLATE_SHEET
            ws.append(self.TEMPLATE_HEADERS)

            ws_sample = wb.create_sheet(self.SAMPLE_SHEET)
            ws_sample.append(self.TEMPLATE_HEADERS)
            for sample_row in self.SAMPLE_ROWS:
                ws_sample.append(sample_row)

            ws_employee = wb.create_sheet('Employees')
            ws_employee.append(['Employee ID','First Name','Last Name'])
            for employee in employees:
                ws_employee.append([employee['employee_id'],employee['employee_first_name'],employee['employee_last_name']])

            ws_deduction = wb.create_sheet('Deduction Types')
            ws_deduction.append(['Deduction Code','Deduction Name','Category','Calculation Type','Default Amount','Max Deduction Amount'])
            for deduction_type in deduction_types:
                ws_deduction.append([
                    deduction_type['deduction_code'],
                    deduction_type['deduction_name'],
                    deduction_type['category'],
                    deduction_type['calculation_type'],
                    deduction_type['default_amount'],
                    deduction_type['max_deduction_amount']
                ])

            output = io.BytesIO()
            wb.save(output)
            output.seek(0)

            filename = f"{company.name.replace(' ','_')}_bulk_deduction_add_template.xlsx"
            response = HttpResponse(
                output,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=f'template_download_{company.pk}'
            )
            return response
        except Exception:
            raise

    @staticmethod
    def _parse_is_active(value):
        if value is None or value == '':
            return True
        if isinstance(value,bool):
            return value
        if isinstance(value,(int,float)):
            return bool(value)
        return str(value).strip().lower() in ['true','yes','1','active']

    @transaction.atomic
    def bulk_create_from_excel(self):
        """
        Create deductions from the uploaded template. Valid rows are created,
        invalid rows are skipped and reported in `errors`.
        """
        try:
            company = self._get_company(self.request.data.get('company_id'))
            file_obj = self.request.FILES.get('file')
            if not file_obj:
                raise ValidationError("Excel file is required")

            wb = load_workbook(filename=io.BytesIO(file_obj.read()),data_only=True)
            if self.TEMPLATE_SHEET not in wb.sheetnames:
                raise ValidationError("Template sheet not found in the uploaded file!")
            ws = wb[self.TEMPLATE_SHEET]

            employees = {
                str(employee.employee_id):employee
                for employee in EmployeeBasicInformation.objects.filter(
                    employee_company=company,
                    employee_working_location__in=self.locations
                )
            }
            deduction_types = {
                deduction_type.deduction_code:deduction_type
                for deduction_type in DeductionType.objects.filter(company=company)
            }

            serializers_ = []
            errors = []
            seen = set()
            for index,row in enumerate(ws.iter_rows(min_row=2,values_only=True),start=2):
                if not row or all(cell in (None,'') for cell in row):
                    continue
                row = (tuple(row) + (None,)*len(self.TEMPLATE_HEADERS))[:len(self.TEMPLATE_HEADERS)]
                (
                    employee_id,deduction_type_code,amount,max_deduction_amount,
                    effective_from,effective_to,is_active,remarks
                ) = row

                if not employee_id or not deduction_type_code or not effective_from:
                    errors.append(f"Row {index}: Employee ID, Deduction Type Code and Effective From Date are required.")
                    continue

                employee = employees.get(str(employee_id).strip())
                if not employee:
                    errors.append(f"Row {index}: Employee ID '{employee_id}' not found")
                    continue
                deduction_type = deduction_types.get(str(deduction_type_code).strip())
                if not deduction_type:
                    errors.append(f"Row {index}: Deduction type code '{deduction_type_code}' not found")
                    continue

                try:
                    effective_from = DateConversion.convert_to_date(effective_from)
                    effective_to = DateConversion.convert_to_date(effective_to) if effective_to else None
                except (ValueError,AttributeError,TypeError):
                    errors.append(f"Row {index}: Invalid date format, the correct format is YYYY-MM-DD")
                    continue

                key = (employee.pk,deduction_type.pk,effective_from)
                if key in seen or EmployeeDeduction.objects.filter(
                    employee=employee,
                    deduction_type=deduction_type,
                    effective_from=effective_from
                ).exists():
                    errors.append(f"Row {index}: Deduction already exists for employee '{employee_id}' with type '{deduction_type_code}' and same effective date")
                    continue

                serializer = EmployeeDeductionCreateSerializer(data={
                    'employee':employee.pk,
                    'deduction_type':deduction_type.pk,
                    'amount':amount if amount not in (None,'') else None,
                    'max_deduction_amount':max_deduction_amount if max_deduction_amount not in (None,'') else None,
                    'effective_from':effective_from,
                    'effective_to':effective_to,
                    'is_active':self._parse_is_active(is_active),
                    'remarks':remarks or '',
                })
                if not serializer.is_valid():
                    errors.append(f"Row {index}: {flatten_error(serializer.errors)}")
                    continue
                seen.add(key)
                serializers_.append(serializer)

            created = [serializer.save() for serializer in serializers_]
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id='bulk_upload',
                changes={
                    'action':'bulk_create_deductions_from_excel',
                    'count':len(created),
                    'deductions':[
                        {
                            'id':deduction.pk,
                            'employee_id':deduction.employee.employee_id,
                            'deduction_type':deduction.deduction_type.deduction_code,
                            'amount':str(deduction.amount) if deduction.amount is not None else None,
                            'max_deduction_amount':str(deduction.max_deduction_amount) if deduction.max_deduction_amount is not None else None
                        }
                        for deduction in created
                    ]
                }
            )
            return {
                'message':f"Successfully created {len(created)} deductions.",
                'created_count':len(created),
                'errors':errors
            }
        except Exception:
            raise
