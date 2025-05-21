import pandas as pd
import numpy as np
import os
import csv

from .serializers import EmployeeBasicInformationSerializer

class WriteEmployeeBasicInformationFromCSV:
    
    def writeOnlyImportantColumnsEmployeeInfo(df):
        """
        Write only important columns to a CSV file.
        """
        # Select only the important columns
        important_columns = ['Employee_ID', 'First_Name','Middle_Name','Last_Name','Joining_Date']
        df_important = df[important_columns]
        
        