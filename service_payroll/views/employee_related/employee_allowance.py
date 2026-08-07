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

class EmployeeAllowanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee allowances.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeAllowance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'allowance_type', 'allowance_type__company'
        ).all()

    @require_permission(['employee-allowances'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee allowances"""
        queryset = self.get_queryset(request)
        serializer = EmployeeAllowanceSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeAllowance',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_allowance(self, request, pk=None):
        """Fetch a single employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)
            serializer = EmployeeAllowanceSerializer(allowance)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch allowances for a specific employee"""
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

            serializer = EmployeeAllowanceSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-allowances'],['create'])
    @action(detail=False, methods=['post'])
    def create_allowance(self, request):
        """Create a new employee allowance"""
        serializer = EmployeeAllowanceSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                allowance = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeAllowance',
                    record_id=str(allowance.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-allowances'],['update'])
    @action(detail=True, methods=['put'])
    def update_allowance(self, request, pk=None):
        """Update an employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)

            # Get old data for change tracking
            old_data = EmployeeAllowanceSerializer(allowance).data

            serializer = EmployeeAllowanceSerializer(allowance, data=request.data)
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
                        model_name='EmployeeAllowance',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-allowances'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_allowance(self, request, pk=None):
        """Delete an employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)

            # Get data for logging before deleting
            allowance_data = EmployeeAllowanceSerializer(allowance).data

            with transaction.atomic():
                allowance.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeAllowance',
                    record_id=pk,
                    changes=allowance_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-allowances'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_create_allowances(self, request):
        """Bulk create allowances for multiple employees"""
        allowances_data = request.data.get('allowances', [])

        if not isinstance(allowances_data, list):
            return Response(
                {"error": "allowances must be a list"},
                status=status.HTTP_400_BAD_REQUEST
            )

        created_allowances = []
        errors = []

        with transaction.atomic():
            for idx, allowance_data in enumerate(allowances_data):
                serializer = EmployeeAllowanceSerializer(data=allowance_data)
                if serializer.is_valid():
                    allowance = serializer.save()
                    created_allowances.append(serializer.data)
                else:
                    errors.append({
                        'index': idx,
                        'data': allowance_data,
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
                model_name='EmployeeAllowance',
                record_id='bulk',
                changes={
                    'action': 'bulk_create_allowances',
                    'count': len(created_allowances),
                    'allowances': created_allowances
                }
            )

            return Response({
                'message': f'Successfully created {len(created_allowances)} allowances',
                'allowances': created_allowances
            }, status=status.HTTP_201_CREATED)

    @require_permission(['employee-allowances'],['view'])
    @action(detail=False, methods=['get'])
    def get_allowance_types(self, request):
        """Get available allowance types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            allowance_types = AllowanceType.objects.filter(
                company_id=company_id,
                is_active=True
            )
            serializer = AllowanceTypeListSerializer(allowance_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-allowances'],['create'])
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
            
            # Fetch all allowance types of the company
            all_company_allowance_types = AllowanceType.objects.filter(
                company=company_obj, is_active=True
            ).values('allowance_code', 'allowance_name', 'calculation_type', 'default_amount')
            
            # Create workbook
            wb = Workbook()
            
            ws = wb.active
            ws.title = 'Template - Bulk Allowance Add'
            headers = [
                'Employee ID', 'Allowance Type Code', 'Amount', 
                'Effective From Date', 'Effective To Date', 'Is Active', 'Remarks'
            ]
            ws.append(headers)
            
            # 2) Employees sheet
            ws_emp = wb.create_sheet('Employees')
            ws_emp.append(['Employee ID', 'First Name', 'Last Name'])
            for emp in all_company_employees:
                ws_emp.append([emp['employee_id'], emp['employee_first_name'], emp['employee_last_name']])
            
            # 3) Allowance Types sheet
            ws_allowance = wb.create_sheet('Allowance Types')
            ws_allowance.append(['Allowance Code', 'Allowance Name', 'Calculation Type', 'Default Amount'])
            for allowance in all_company_allowance_types:
                ws_allowance.append([
                    allowance['allowance_code'], 
                    allowance['allowance_name'], 
                    allowance['calculation_type'],
                    allowance['default_amount']
                ])
            
            # Save in-memory buffer
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            filename = f"{company_obj.name.replace(' ', '_')}_bulk_allowance_add_template.xlsx"
            
            response = HttpResponse(
                output, 
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            self.log_action(
                request=request,
                action='CREATE',
                model_name='EmployeeAllowance',
                record_id=f'template_download_{company_pk}'
            )
            
            return response
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['employee-allowances'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_add_allowances(self, request):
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
                ws = wb['Template - Bulk Allowance Add']
            except KeyError:
                return Response(
                    data={'error': "Template sheet not found in the uploaded file!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            allowances_to_create = []
            allowances_created_info = []
            errors = []
            
            # Skip the header row
            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                (
                    employee_id, allowance_type_code, amount,
                    effective_from_date, effective_to_date, is_active, remarks
                ) = row
                
                # Validate required fields
                if not employee_id or not allowance_type_code or not effective_from_date:
                    errors.append(f"Row {index}: employee_id, allowance_type_code, effective_from_date are required.")
                    continue
                
                # Look up related objects
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                    allowance_type = AllowanceType.objects.get(
                        company=company, allowance_code=allowance_type_code
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    errors.append(f"Row {index}: Employee ID '{employee_id}' not found")
                    continue
                except AllowanceType.DoesNotExist:
                    errors.append(f"Row {index}: Allowance type code '{allowance_type_code}' not found")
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
                
                # Parse is_active
                parsed_is_active = True
                if is_active is not None:
                    if isinstance(is_active, bool):
                        parsed_is_active = is_active
                    elif isinstance(is_active, str):
                        parsed_is_active = is_active.lower() in ['true', 'yes', '1', 'active']
                    elif isinstance(is_active, (int, float)):
                        parsed_is_active = bool(is_active)
                
                # Check for duplicate allowance for same employee and type
                existing_allowance = EmployeeAllowance.objects.filter(
                    employee=employee,
                    allowance_type=allowance_type,
                    effective_from=effective_from_date
                ).exists()
                
                if existing_allowance:
                    errors.append(f"Row {index}: Allowance already exists for employee '{employee_id}' with type '{allowance_type_code}' and same effective date")
                    continue
                
                # Prepare instance to create allowance
                allowance = EmployeeAllowance(
                    employee=employee,
                    allowance_type=allowance_type,
                    amount=parsed_amount,
                    effective_from=effective_from_date,
                    effective_to=effective_to_date,
                    is_active=parsed_is_active,
                    remarks=remarks or ''
                )
                
                allowances_to_create.append(allowance)
                allowances_created_info.append({
                    'employee_id': employee_id,
                    'allowance_type': allowance_type_code,
                    'amount': parsed_amount
                })
            
            # Bulk create allowances
            with transaction.atomic():
                created_allowances = EmployeeAllowance.objects.bulk_create(allowances_to_create)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeAllowance',
                    record_id='bulk_upload',
                    changes={
                        'action': 'bulk_create_allowances_from_excel',
                        'count': len(created_allowances),
                        'allowances': allowances_created_info
                    }
                )
            
            return Response(
                data={
                    'message': f"Successfully created {len(created_allowances)} allowances.",
                    'errors': errors,
                    'created_count': len(created_allowances)
                },
                status=status.HTTP_201_CREATED if not errors else status.HTTP_207_MULTI_STATUS
            )
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)