import json
from core_hr.utils.text_handler import BengaliTextHandler

class NoticeStorageMixin:
    """
    Enhanced mixin that handles complex mixed encodings within single sentences.
    Solves the problem of multiple encodings in one text field.
    """
    
    BENGALI_TEXT_FIELDS=[]
    
    def save(self,*args, **kwargs):
        handler=BengaliTextHandler()
        
        for field_name in self.BENGALI_TEXT_FIELDS:
            if hasattr(self,field_name):
                original_text=getattr(self,field_name)
                
                if original_text:
                    # User normalization
                    normalization_result = handler.normalize_text_for_storage(original_text)

                    # store normalized text in the main field
                    setattr(self, field_name, normalization_result['normalized_text'])

                    # Store enhanced metadata
                    if hasattr(self, f'{field_name}_original_encoding'):
                        setattr(self, f'{field_name}_original_encoding', normalization_result['original_encoding'])
                    
                    if hasattr(self, f'{field_name}_original_text'):
                        setattr(self, f'{field_name}_original_text', normalization_result['original_text'])

                    if hasattr(self, f'{field_name}_conversion_applied'):
                        setattr(self, f'{field_name}_conversion_applied', normalization_result['conversion_applied'])

                    # Store detailed analysis if fields exist
                    if hasattr(self, f'{field_name}_encoding_analysis'):
                        setattr(self, f'{field_name}_encoding_analysis', 
                               json.dumps(normalization_result['encoding_analysis']))
                    
                    if hasattr(self, f'{field_name}_conversion_details'):
                        setattr(self, f'{field_name}_conversion_details', 
                               json.dumps(normalization_result['conversion_details']))
        
        super().save(*args, **kwargs)

    