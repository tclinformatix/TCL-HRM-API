from django.db import IntegrityError
import pandas as pd
import numpy as np
import os
import csv

from .models import EmployeeBasicInformation,EmployeeBankInformation
from business_company.models import Company,CompanyLocation

class WriteEmployeeBasicInformationFromCSV:
    
    def writeOnlyImportantColumnsEmployeeInfo(df):
        """
        Write only important columns to a CSV file.
        """
        # Select only the important columns
        
        try:
            for i in range(len(df)):
                try:
                    new_employee = EmployeeBasicInformation(
                        employee_id=df['Employee_ID'][i],
                        employee_first_name=df['First_Name'][i],
                        employee_middle_name=df['Middle_Name'][i],
                        employee_last_name=df['Last_Name'][i],
                        employee_joining_date=df['Joining_Date'][i],
                        employee_appointment_location=CompanyLocation.objects.get(pk=df['Appointment'][i]),
                        employee_working_location=CompanyLocation.objects.get(pk=df['Site_Location'][i]),
                        employee_company=Company.objects.get(pk=1),
                    )
                    new_employee.save()
                    print(f"Employee {i+1}: {new_employee.employee_id}-{new_employee.employee_full_name()} saved successfully.")
                except IntegrityError as e:
                    continue
                if df['Bank_Account_Number'][i] == 'nan':
                    continue
                try:
                    new_bank_account = EmployeeBankInformation(
                        employee_id=new_employee,
                        bank_name=df['Bank_name'][i],
                        branch_name="Gulshan Corporate Branch",

                        account_number=df['Bank_Account_Number'][i],
                    )
                    new_bank_account.save()
                    print(f"Bank account for Employee saved successfully.")
                except IntegrityError as e:
                    continue
        except Exception as e:
            print(e)
            pass