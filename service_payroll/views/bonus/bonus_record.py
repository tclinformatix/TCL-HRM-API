from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from django.http import HttpResponse
from openpyxl import Workbook,load_workbook
import io
from utils.date_conversion import DateConversion
from decimal import Decimal, InvalidOperation
from manage_permissions.manage_permission_decorators import require_permission

class BonusRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing bonus records.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return BonusRecord.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations)

    @require_permission(['bonus-records'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all bonus records"""
        queryset = self.get_queryset(request).select_related('employee', 'bonus_type', 'bonus_type__company', 'pay_period')
        serializer = BonusRecordListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusRecord',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_bonus_record(self, request, pk=None):
        """Fetch a single bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            serializer = BonusRecordSerializer(bonus_record)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['bonus-records'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_bonus_amount(self, request):
        """Fetch calculated bonus amount for employee and bonus type"""
        employee_id = request.query_params.get('employee_id')
        bonus_type_id = request.query_params.get('bonus_type_id')
        
        if not employee_id or not bonus_type_id:
            return Response({
                'error': 'employee_id and bonus_type_id parameters are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            bonus_type = BonusType.objects.get(id=bonus_type_id, is_active=True)
            
            # Validate cross-company relationship
            if employee.employee_company != bonus_type.company:
                return Response({
                    'error': 'Employee and bonus type must belong to the same company'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Create temporary bonus record to calculate amount
            temp_bonus_record = BonusRecord(
                employee=employee,
                bonus_type=bonus_type
            )
            
            try:
                calculated_amount = temp_bonus_record.calculate_bonus_amount()
                
                return Response({
                    'employee_id': employee_id,
                    'bonus_type_id': bonus_type_id,
                    'bonus_type_name': bonus_type.bonus_name,
                    'calculation_type': bonus_type.calculation_type,
                    'calculated_amount': str(calculated_amount),
                    'message': 'This amount can be overridden in the bonus record'
                })
                
            except ValueError as e:
                return Response({
                    'employee_id': employee_id,
                    'bonus_type_id': bonus_type_id,
                    'bonus_type_name': bonus_type.bonus_name,
                    'calculation_type': bonus_type.calculation_type,
                    'calculated_amount': '0.00',
                    'error': str(e),
                    'message': 'Please set bonus amount manually'
                })
                
        except EmployeeBasicInformation.DoesNotExist:
            return Response({
                'error': f'Employee with ID {employee_id} not found'
            }, status=status.HTTP_404_NOT_FOUND)
            
        except BonusType.DoesNotExist:
            return Response({
                'error': f'Bonus type with ID {bonus_type_id} not found or inactive'
            }, status=status.HTTP_404_NOT_FOUND)
            
        except Exception as e:
            return Response({
                'error': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch bonus records by employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = BonusRecord.objects.filter(employee__employee_id=employee_id).select_related(
                'employee', 'bonus_type', 'bonus_type__company', 'pay_period'
            )
            serializer = BonusRecordListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_status(self, request):
        """Fetch bonus records by status"""
        status_filter = request.query_params.get('status')
        if not status_filter:
            return Response({"error": "status parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = BonusRecord.objects.filter(status=status_filter).select_related(
                'employee', 'bonus_type', 'bonus_type__company', 'pay_period'
            )
            serializer = BonusRecordListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=f'status_{status_filter}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_pending_approvals(self, request):
        """Fetch bonus records pending approval"""
        queryset = BonusRecord.objects.filter(status='PENDING').select_related(
            'employee', 'bonus_type', 'bonus_type__company', 'pay_period'
        )
        serializer = BonusRecordListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusRecord',
            record_id='pending_approvals'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @require_permission(['bonus-records'],['create'])
    @action(detail=False, methods=['post'])
    def create_bonus_record(self, request):
        """Create a new bonus record"""
        serializer = BonusRecordSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    bonus_record = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='BonusRecord',
                        record_id=str(bonus_record.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['bonus-records'],['update'])
    @action(detail=True, methods=['put'])
    def update_bonus_record(self, request, pk=None):
        """Update a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            # Check if record can be updated
            if bonus_record.status in ['PAID', 'APPROVED', 'REJECTED']:
                return Response(
                    {"error": "Cannot update bonus record that has been paid, approved, or rejected"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = BonusRecordSerializer(bonus_record).data

            serializer = BonusRecordSerializer(bonus_record, data=request.data)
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
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['bonus-records'],['approve'])
    @action(detail=True, methods=['patch'])
    def approve_bonus(self, request, pk=None):
        """Approve a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            if bonus_record.status != 'PENDING':
                return Response(
                    {"error": f"Cannot approve bonus record with status '{bonus_record.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get current user's employee profile
            user_employee = getattr(request.user, 'employee_profile', None)
            if not user_employee:
                return Response(
                    {"error": "User must have an employee profile to approve bonuses"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = BonusRecordApprovalSerializer(
                data={'status': 'APPROVED', 'remarks': request.data.get('remarks', '')})
            if serializer.is_valid():
                with transaction.atomic():
                    old_status = bonus_record.status
                    bonus_record.status = 'APPROVED'
                    bonus_record.approved_by = user_employee
                    bonus_record.approved_at = timezone.now()
                    bonus_record.remarks = serializer.validated_data.get('remarks', bonus_record.remarks)
                    bonus_record.save()

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes={
                            'status': {'old': old_status, 'new': 'APPROVED'},
                            'approved_by': user_employee.employee_id,
                            'approved_at': bonus_record.approved_at.isoformat(),
                            'action': 'APPROVED'
                        }
                    )

                    return Response({
                        'id': bonus_record.id,
                        'status': bonus_record.status,
                        'approved_by': user_employee.employee_id,
                        'approved_at': bonus_record.approved_at,
                        'message': 'Bonus record approved successfully'
                    })
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['patch'])
    def reject_bonus(self, request, pk=None):
        """Reject a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            if bonus_record.status != 'PENDING':
                return Response(
                    {"error": f"Cannot reject bonus record with status '{bonus_record.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get current user's employee profile
            user_employee = getattr(request.user, 'employee_profile', None)
            if not user_employee:
                return Response(
                    {"error": "User must have an employee profile to reject bonuses"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = BonusRecordApprovalSerializer(
                data={'status': 'REJECTED', 'remarks': request.data.get('remarks', '')})
            if serializer.is_valid():
                with transaction.atomic():
                    old_status = bonus_record.status
                    bonus_record.status = 'REJECTED'
                    bonus_record.approved_by = user_employee
                    bonus_record.approved_at = timezone.now()
                    bonus_record.remarks = serializer.validated_data.get('remarks', bonus_record.remarks)
                    bonus_record.save()

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes={
                            'status': {'old': old_status, 'new': 'REJECTED'},
                            'approved_by': user_employee.employee_id,
                            'approved_at': bonus_record.approved_at.isoformat(),
                            'action': 'REJECTED'
                        }
                    )

                    return Response({
                        'id': bonus_record.id,
                        'status': bonus_record.status,
                        'approved_by': user_employee.employee_id,
                        'approved_at': bonus_record.approved_at,
                        'message': 'Bonus record rejected successfully'
                    })
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['bonus-records'],['update'])
    @action(detail=True, methods=['patch'])
    def mark_as_paid(self, request, pk=None):
        """Mark bonus record as paid"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            if bonus_record.status != 'APPROVED':
                return Response(
                    {
                        "error": f"Cannot mark bonus record as paid with status '{bonus_record.status}'. Must be approved first."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                old_status = bonus_record.status
                bonus_record.status = 'PAID'
                bonus_record.save()

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='BonusRecord',
                    record_id=str(pk),
                    changes={
                        'status': {'old': old_status, 'new': 'PAID'},
                        'action': 'MARKED_AS_PAID'
                    }
                )

                return Response({
                    'id': bonus_record.id,
                    'status': bonus_record.status,
                    'message': 'Bonus record marked as paid successfully'
                })
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['bonus-records'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_bonus_record(self, request, pk=None):
        """Delete a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            # Check if record can be deleted
            if bonus_record.status in ['APPROVED', 'PAID']:
                return Response(
                    {"error": "Cannot delete bonus record that has been approved or paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            bonus_record_data = BonusRecordSerializer(bonus_record).data

            with transaction.atomic():
                bonus_record.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='BonusRecord',
                    record_id=str(pk),
                    changes=bonus_record_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
        
    @require_permission(['bonus-records'],['create'])
    @action(detail=False, methods=['get'])
    def download_template_file(self, request):
        """Download template file for bulk bonus record creation"""
        try:
            company_pk = request.query_params.get('company_pk')
            if company_pk is None:
                return Response(
                    data={'error': "Company information is missing in the request!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Fetch the Company Object
            company_obj = Company.objects.get(pk=company_pk)
            
            # Fetch active employees of the company
            all_company_employees = EmployeeBasicInformation.objects.filter(
                employee_company=company_obj, employee_status='Active'
            ).values('employee_id', 'employee_first_name', 'employee_middle_name', 'employee_last_name')
            
            # Fetch active bonus types of the company
            all_company_bonus_types = BonusType.objects.filter(
                company=company_obj, is_active=True
            ).values('bonus_code', 'bonus_name', 'calculation_type', 'default_amount', 'percentage')
            
            # Fetch pay periods of the company
            all_company_pay_periods = PayPeriod.objects.filter(
                company=company_obj
            ).values('period_name', 'start_date', 'end_date')
            
            # Create workbook
            wb = Workbook()
            
            # 1) Template sheet
            ws = wb.active
            ws.title = 'Template - Bulk Bonus Record'
            headers = [
                'Employee ID', 'Bonus Type Code', 'Bonus Amount (Optional)', 
                'Bonus Date (YYYY-MM-DD)', 'Pay Period Name (Optional)', 'Remarks (Optional)'
            ]
            ws.append(headers)

            company_prefix = company_obj.employee_id_prefix or ''
            ws.append([f'{company_prefix}001', 'ANNUAL', '5000.00', '2024-12-15', 'Dec-2024', 'Fixed amount bonus'])
            ws.append([f'{company_prefix}002', 'PERF', '', '2024-12-20', 'Dec-2024', 'Percentage-based bonus (calculated from salary)'])
            ws.append([f'{company_prefix}003', 'VARIABLE', '2000.00', '2024-12-25', '', 'Performance bonus with base amount'])
            
            # 3) Bonus Types sheet
            ws_bonus = wb.create_sheet('Bonus Types')
            ws_bonus.append(['Bonus Code', 'Bonus Name', 'Calculation Type', 'Default Amount', 'Percentage'])
            for bt in all_company_bonus_types:
                ws_bonus.append([
                    bt['bonus_code'], bt['bonus_name'], bt['calculation_type'],
                    bt['default_amount'], bt['percentage']
                ])
        
            
            # Save in-memory buffer
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            filename = f"{company_obj.name.replace(' ', '_')}_bulk_bonus_record_template.xlsx"
            
            response = HttpResponse(
                output, 
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            self.log_action(
                request=request,
                action='CREATE',
                model_name='BonusRecord',
                record_id=company_pk
            )
            
            return response
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['bonus-records'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_add_bonus_records(self, request):
        """Bulk add bonus records from Excel file"""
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

            # Load workbook from the uploaded file
            wb = load_workbook(filename=io.BytesIO(file_obj.read()), data_only=True)
            
            try:
                ws = wb['Template - Bulk Bonus Record']
            except KeyError:
                return Response(
                    data={'error': "Template sheet not found in the uploaded file!"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            bonus_records_to_create = []
            errors = []
            
            # Skip the header row
            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                (
                    employee_id, bonus_type_code, bonus_amount,
                    bonus_date, pay_period_name, remarks
                ) = row
                
                # Validate required fields
                if not employee_id or not bonus_type_code or not bonus_date:
                    errors.append(f"Row {index}: employee_id, bonus_type_code, and bonus_date are required.")
                    continue
                
                # Look up related objects
                try:
                    employee = EmployeeBasicInformation.objects.get(
                        employee_id=employee_id, employee_company=company
                    )
                    bonus_type = BonusType.objects.get(
                        company=company, bonus_code=bonus_type_code, is_active=True
                    )
                    
                    pay_period = None
                    if pay_period_name:
                        pay_period = PayPeriod.objects.get(
                            company=company, period_name=pay_period_name
                        )
                        
                except EmployeeBasicInformation.DoesNotExist:
                    errors.append(f"Row {index}: Employee '{employee_id}' not found")
                    continue
                except BonusType.DoesNotExist:
                    errors.append(f"Row {index}: Bonus type '{bonus_type_code}' not found")
                    continue
                except PayPeriod.DoesNotExist:
                    errors.append(f"Row {index}: Pay period '{pay_period_name}' not found")
                    continue
                
                # Parse bonus date
                try:
                    bonus_date = DateConversion.convert_to_date(bonus_date)
                except ValueError:
                    errors.append(f"Row {index}: Invalid date format, the correct format is YYYY-MM-DD")
                    continue
                
                # Validate bonus amount if provided
                if bonus_amount is not None:
                    try:
                        bonus_amount = Decimal(str(bonus_amount))
                        if bonus_amount <= 0:
                            errors.append(f"Row {index}: Bonus amount must be greater than zero")
                            continue
                    except (ValueError, InvalidOperation):
                        errors.append(f"Row {index}: Invalid bonus amount format")
                        continue
                
                # Validate cross-company relationships
                if employee.employee_company != bonus_type.company:
                    errors.append(f"Row {index}: Employee and bonus type must belong to the same company")
                    continue
                
                if pay_period and pay_period.company != bonus_type.company:
                    errors.append(f"Row {index}: Pay period must belong to the same company as bonus type")
                    continue
                
                # Prepare Instance to create bonus record
                bonus_record = BonusRecord(
                    employee=employee,
                    bonus_type=bonus_type,
                    pay_period=pay_period,
                    bonus_amount=bonus_amount,
                    bonus_date=bonus_date,
                    remarks=remarks or '',
                    status='APPROVED'
                )
                
                bonus_records_to_create.append(bonus_record)
                
            # Bulk Create Bonus Records
            created_records = BonusRecord.objects.bulk_create(bonus_records_to_create)
            
            self.log_action(
                request=request,
                action='CREATE',
                model_name='BonusRecord',
                record_id=[str(record.id) for record in created_records]
            )
            
            return Response(
                data={
                    'msg': f"Successfully created {len(created_records)} bonus records.",
                    'errors': errors
                },
                status=status.HTTP_201_CREATED if not errors else status.HTTP_207_MULTI_STATUS
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
