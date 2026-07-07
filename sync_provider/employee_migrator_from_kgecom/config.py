import os
from business_company.models import Company

class EmployeeMigrationConfiguration:
    
    COMPANY_ID_OLD=os.environ.get('COMPANY_ID_OLD')
    COMPANY_ID_NEW=os.environ.get('TCL_COMPANY_PK')
    
    # Get company
    try:
        COMPANY=Company.objects.get(pk=COMPANY_ID_NEW)
    except Company.DoesNotExist:
        raise ValueError(f"New Company not found with pk: {COMPANY_ID_NEW}")
    
    # Batch Processing
    BATCH_SIZE=100
    
    # Mapping folder path
    MAPPING_FOLDER_PATH="sync_provider/employee_migrator_from_kgecom/mappings"
    
    EMPLOYEE_MAPPING_FILE='employee_mappings.json'
    
    OLD_DB_TABLE={
        'employee':'dbo.Employee'
    }
    
    # Old DB stores integer ManagerId; new DB uses EmployeeModelSnapshot.employee_id (e.g. 'TCL10001')
    EMPLOYEE_ID_PREFIX = 'TCL'
    
    LOG_LEVEL = 'INFO'
    LOG_FILE = 'migration.log'
    
    DEFAULT_ADDRESS = 'N/A'
    DEFAULT_CITY = 'N/A'
    DEFAULT_ZIP_CODE = 'N/A'
    
    # ==========================================================================
    # ERROR HANDLING
    # ==========================================================================
    CONTINUE_ON_ERROR = True
    MAX_RETRY_ATTEMPTS = 3
