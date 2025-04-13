from system_manager.models import ErrorLogs

class ExceptionManager:
    
    def __init__(self,error_class=None,error_function=None):
        self.error_class = error_class
        self.error_function = error_function
    
    def create_error_log(self,error_type,error_message,error_traceback):
        """
        Create an error log entry in the database.
        """
        try:
            new_error_log = ErrorLogs.objects.create(
                error_class=self.error_class,
                error_function=self.error_function,
                error_type=error_type,
                error_message=error_message,
                error_traceback=error_traceback
            )
            new_error_log.save()
            return True
        except Exception as e:
            # Handle any exceptions that occur while creating the error log
            print(f"Failed to create error log: {str(e)}")
            return False
            