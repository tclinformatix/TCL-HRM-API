from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from .external_scripts import WriteEmployeeBasicInformationFromCSV
import pandas as pd

class ExternalOperationsViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['post'])
    def write_basic_info_in_Employee_info(self, request):
        """
        Write basic information in EmployeeBasicInformation from CSV file.
        """
        # get csv filepath
        filepath='employee/employee_files/cleaned_salary_data.csv'
        df=pd.read_csv(filepath)
        WriteEmployeeBasicInformationFromCSV.writeOnlyImportantColumnsEmployeeInfo(df)
        return Response({"message": "CSV file read successfully."})