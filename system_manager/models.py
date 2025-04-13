from django.db import models

# Create your models here.

class ErrorLogs(models.Model):
    """
    Model to store error logs.
    """
    timestamp = models.DateTimeField(auto_now_add=True,null=True)  # Automatically logs the time of the error
    error_type = models.CharField(max_length=255,null=True,blank=True)  # The type of error, e.g., "DatabaseError"
    error_message = models.TextField(null=True,blank=True)  # The detailed error message
    error_traceback=models.TextField(null=True,blank=True)
    error_class=models.CharField(null=True,blank=True,max_length=200)
    error_function=models.CharField(null=True,blank=True,max_length=200)
    
    class Meta:
        verbose_name = "Error Log"
        verbose_name_plural = "Error Logs"
        ordering = ['-timestamp']  # Orders the errors by latest timestamp first

    def __str__(self):
        return f"{self.timestamp} - {self.error_type}"