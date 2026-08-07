from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from openpyxl import Workbook,load_workbook
import io
from django.http import HttpResponse
from manage_permissions.manage_permission_decorators import require_permission


class EmployeeDeductionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee deductions.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeDeduction.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'deduction_type', 'deduction_type__company'
        ).all()

    @require_permission(['employee-deductions'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee deductions"""
        queryset = self.get_queryset(request)
        serializer = EmployeeDeductionSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeDeduction',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_deduction(self, request, pk=None):
        """Fetch a single employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)
            serializer = EmployeeDeductionSerializer(deduction)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch deductions for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        active_only = request.query_params.get('active_only', 'false').lower() == 'true'

        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = self.get_queryset(request).filter(employee_id=employee_id)

            if active_only:
                today = timezone.now().date()
                queryset = queryset.filter(
                    effective_from__lte=today,
                    is_active=True
                ).filter(
                    models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
                )

            serializer = EmployeeDeductionSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-deductions'],['create'])
    @action(detail=False, methods=['post'])
    def create_deduction(self, request):
        """Create a new employee deduction"""
        serializer = EmployeeDeductionSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                deduction = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeDeduction',
                    record_id=str(deduction.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-deductions'],['update'])
    @action(detail=True, methods=['put'])
    def update_deduction(self, request, pk=None):
        """Update an employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)

            # Get old data for change tracking
            old_data = EmployeeDeductionSerializer(deduction).data

            serializer = EmployeeDeductionSerializer(deduction, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeDeduction',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-deductions'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_deduction(self, request, pk=None):
        """Delete an employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)

            # Get data for logging before deleting
            deduction_data = EmployeeDeductionSerializer(deduction).data

            with transaction.atomic():
                deduction.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeDeduction',
                    record_id=pk,
                    changes=deduction_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-deductions'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_create_deductions(self, request):
        """Bulk create deductions for multiple employees"""
        deductions_data = request.data.get('deductions', [])

        if not isinstance(deductions_data, list):
            return Response(
                {"error": "deductions must be a list"},
                status=status.HTTP_400_BAD_REQUEST
            )

        created_deductions = []
        errors = []

        with transaction.atomic():
            for idx, deduction_data in enumerate(deductions_data):
                serializer = EmployeeDeductionSerializer(data=deduction_data)
                if serializer.is_valid():
                    deduction = serializer.save()
                    created_deductions.append(serializer.data)
                else:
                    errors.append({
                        'index': idx,
                        'data': deduction_data,
                        'errors': serializer.errors
                    })

            if errors:
                transaction.set_rollback(True)
                return Response(
                    {"error": "Validation errors", "details": errors},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Log the bulk create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id='bulk',
                changes={
                    'action': 'bulk_create_deductions',
                    'count': len(created_deductions),
                    'deductions': created_deductions
                }
            )

            return Response({
                'message': f'Successfully created {len(created_deductions)} deductions',
                'deductions': created_deductions
            }, status=status.HTTP_201_CREATED)

    @require_permission(['employee-deductions'],['view'])
    @action(detail=False, methods=['get'])
    def get_deduction_types(self, request):
        """Get available deduction types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            deduction_types = DeductionType.objects.filter(
                company_id=company_id,
                is_active=True
            )
            serializer = DeductionTypeListSerializer(deduction_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-deductions'],['create'])
    @action(detail=False, methods=['get'])
    def download_template_file(self, request):
        try:
            company_pk = request.query_params.get('company_pk')
            if company_pk is None:
                return Response(
                    data={'error': "Company information is missing in the request!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Fetch the Company Object
            company_obj = Company.objects.get(pk=company_pk)
            
            # Fetch all employees of the company
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            all_company_employees = EmployeeBasicInformation.objects.filter(
                employee_company__in=companies,
                employee_working_location__in=locations
            ).values('employee_id', 'employee_first_name', 'employee_last_name')
            
            # Fetch all deduction types of the company
            all_company_deduction_types = DeductionType.objects.filter(
                company=company_obj, is_active=True
            ).values('deduction_code', 'deduction_name', 'calculation_type', 'default_amount', 'max_deduction_amount')
            
            # Create workbook
            wb = Workbook()
            
            # 1) Template sheet
            ws = wb.active
            ws.title = 'Template - Bulk Deduction Add'
            headers = [
                'Employee ID', 'Deduction Type Code', 'Amount', 'Max Deduction Amount',
                'Effective From Date', 'Effective To Date', 'Is Active', 'Remarks'
            ]
            ws.append(headers)
            
            # 2) Employees sheet
            ws_emp = wb.create_sheet('Employees')
            ws_emp.append(['Employee ID', 'First Name', 'Last Name'])
            for emp in all_company_employees:
                ws_emp.append([emp['employee_id'], emp['employee_first_name'], emp['employee_last_name']])
            
            # 3) Deduction Types sheet
            ws_deduction = wb.create_sheet('Deduction Types')
            ws_deduction.append(['Deduction Code', 'Deduction Name', 'Calculation Type', 'Default Amount', 'Max Deduction Amount'])
            for deduction in all_company_deduction_types:
                ws_deduction.append([
                    deduction['deduction_code'], 
                    deduction['deduction_name'], 
                    deduction['calculation_type'],
                    deduction['default_amount'],
                    deduction['max_deduction_amount']
                ])
            
            # Save in-memory buffer
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            filename = f"{company_obj.name.replace(' ', '_')}_bulk_deduction_add_template.xlsx"
            
            response = HttpResponse(
                output, 
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            self.log_action(
                request=request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id=f'template_download_{company_pk}'
            )
            
            return response
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['employee-deductions'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_add_deductions(self, request):
        try:
            company_pk = request.data.get('company_pk')
            file_obj = request.FILES.get('file')
            
            if not company_pk:
                return Response({'error': 'company_pk is required'}, status=status.HTTP_400_BAD_REQUEST)
            if not file_obj:
                return Response({'error': 'Excel file is required'}, status=status.HTTP_400_BAD_REQUEST)
            
            try:
                company = Company.objects.get(pk=company_pk)
            except Company.DoesNotExist:
                return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
            
            # Load workbook from uploaded file
            wb = load_workbook(filename=io.BytesIO(file_obj.read()), data_only=True)
            
            try:
                ws = wb['Template - Bulk Deduction Add']
            except KeyError:
                return Response(
                    data={'error': "Template sheet not found in the uploaded file!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            deductions_to_create = []
            deductions_created_info = []
            errors = []
            
            # Skip the header row
            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                (
                    employee_id, deduction_type_code, amount, max_deduction_amount,
                    effective_from_date, effective_to_date, is_active, remarks
                ) = row
                
                # Validate required fields
                if not employee_id or not deduction_type_code or not effective_from_date:
                    errors.append(f"Row {index}: employee_id, deduction_type_code, effective_from_date are required.")
                    continue
                
                # Look up related objects
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                    deduction_type = DeductionType.objects.get(
                        company=company, deduction_code=deduction_type_code
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    errors.append(f"Row {index}: Employee ID '{employee_id}' not found")
                    continue
                except DeductionType.DoesNotExist:
                    errors.append(f"Row {index}: Deduction type code '{deduction_type_code}' not found")
                    continue
                
                # Parse dates
                try:
                    from utils.date_conversion import DateConversion
                    effective_from_date = DateConversion.convert_to_date(effective_from_date)
                    effective_to_date = DateConversion.convert_to_date(effective_to_date) if effective_to_date else None
                except (ValueError, AttributeError):
                    errors.append(f"Row {index}: Invalid date format, the correct format is YYYY-MM-DD")
                    continue
                
                # Parse amount (optional)
                parsed_amount = None
                if amount:
                    try:
                        parsed_amount = float(amount)
                    except (ValueError, TypeError):
                        errors.append(f"Row {index}: Invalid amount format")
                        continue
                
                # Parse max_deduction_amount (optional)
                parsed_max_deduction_amount = None
                if max_deduction_amount:
                    try:
                        parsed_max_deduction_amount = float(max_deduction_amount)
                    except (ValueError, TypeError):
                        errors.append(f"Row {index}: Invalid max deduction amount format")
                        continue
                
                # Parse is_active
                parsed_is_active = True
                if is_active is not None:
                    if isinstance(is_active, bool):
                        parsed_is_active = is_active
                    elif isinstance(is_active, str):
                        parsed_is_active = is_active.lower() in ['true', 'yes', '1', 'active']
                    elif isinstance(is_active, (int, float)):
                        parsed_is_active = bool(is_active)
                
                # Check for duplicate deduction for same employee and type
                existing_deduction = EmployeeDeduction.objects.filter(
                    employee=employee,
                    deduction_type=deduction_type,
                    effective_from=effective_from_date
                ).exists()
                
                if existing_deduction:
                    errors.append(f"Row {index}: Deduction already exists for employee '{employee_id}' with type '{deduction_type_code}' and same effective date")
                    continue
                
                # Prepare instance to create deduction
                deduction = EmployeeDeduction(
                    employee=employee,
                    deduction_type=deduction_type,
                    amount=parsed_amount,
                    max_deduction_amount=parsed_max_deduction_amount,
                    effective_from=effective_from_date,
                    effective_to=effective_to_date,
                    is_active=parsed_is_active,
                    remarks=remarks or ''
                )
                
                deductions_to_create.append(deduction)
                deductions_created_info.append({
                    'employee_id': employee_id,
                    'deduction_type': deduction_type_code,
                    'amount': parsed_amount,
                    'max_deduction_amount': parsed_max_deduction_amount
                })
            
            # Bulk create deductions
            with transaction.atomic():
                created_deductions = EmployeeDeduction.objects.bulk_create(deductions_to_create)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeDeduction',
                    record_id='bulk_upload',
                    changes={
                        'action': 'bulk_create_deductions_from_excel',
                        'count': len(created_deductions),
                        'deductions': deductions_created_info
                    }
                )
            
            return Response(
                data={
                    'message': f"Successfully created {len(created_deductions)} deductions.",
                    'errors': errors,
                    'created_count': len(created_deductions)
                },
                status=status.HTTP_201_CREATED if not errors else status.HTTP_207_MULTI_STATUS
            )
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
