from .models import Question
from datetime import datetime
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError


class QuestionResponseHandler:
    
    def _validate_question_response(question:Question,response_data):
        """
        Validate question response according to question type and requirements.
        Returns dict with 'errors' list containing validation errors if any.
        """
        errors = []
        qtype = question.question_type
        
        #  Helper function to check if response has value
        def has_response_value():
            if qtype in {'SHORT_TEXT', 'LONG_TEXT', 'EMAIL', 'URL', 'PHONE'}:
                return bool(response_data.get('text_response', '').strip())
            elif qtype == 'NUMBER':
                return response_data.get('number_response') is not None
            elif qtype == 'LINEAR_SCALE':
                return response_data.get('scale_value') is not None
            elif qtype in {'MULTIPLE_CHOICE', 'CHECKBOXES', 'DROPDOWN'}:
                return bool(response_data.get('selected_options')) or bool(response_data.get('other_text', '').strip())
            elif qtype == 'FILE_UPLOAD':
                return bool(response_data.get('uploaded_files'))
            elif qtype == 'DATE':
                return response_data.get('date_response') is not None
            elif qtype == 'TIME':
                return response_data.get('time_response') is not None
            elif qtype in {'MULTIPLE_CHOICE_GRID', 'CHECKBOX_GRID'}:
                return bool(response_data.get('grid_response'))
            return False
        
        # Required field validation
        if question.is_required and not has_response_value():
            errors.append("This question is required")
        
        # Type-specific validation
        if qtype in {'SHORT_TEXT', 'LONG_TEXT'}:
            text = response_data.get('text_response', '')
            if text:
                if question.min_length and len(text) < question.min_length:
                    errors.append(f"Minimum length is {question.min_length}")
                if question.max_length and len(text) > question.max_length:
                    errors.append(f"Maximum length is {question.max_length}")
        
        elif qtype=='EMAIL':
            email=response_data.get('email_response')
            if email is not None:
                if email.count('@')!=1:
                    errors.append("No @ was found in Email address")
                local_part, domain_part = email.split('@')
                if(len(local_part)==0 or len(domain_part)==0):
                    errors.append("Invalid email address")
                if domain_part.find('.') == -1:
                    errors.append('Invalid email address')

        elif qtype=='DATE':
            date=response_data.get('date_response')
            if date is not None:
                try:
                    datetime.strptime(date, "%Y-%m-%d")
                except ValueError:
                    errors.append("Invalid date format")
        
        elif qtype=='TIME':
            time=response_data.get('time_response')
            if time is not None:
                try:
                    datetime.strptime(time,"%H:%M:%S")
                except ValueError:
                    errors.append("Invalid time format")

        elif qtype=='URL':
            validator=URLValidator()
            url=response_data.get('url_response')
            try:
                validator(url)
            except ValidationError:
                errors.append("Not a valid URL")
        
        elif qtype == 'NUMBER':
            number = response_data.get('number_response')
            if number is not None:
                try:
                    float(number)
                except ValueError:
                    errors.append(f"Enter a number value only.")
        
        elif qtype == 'LINEAR_SCALE':
            scale_value = response_data.get('scale_value')
            if scale_value is not None:
                if question.scale_min is None or question.scale_max is None:
                    errors.append("Question has invalid scale configuration")
                elif not (question.scale_min <= scale_value <= question.scale_max):
                    errors.append(f"Must be between {question.scale_min} and {question.scale_max}")
        
        elif qtype in {'MULTIPLE_CHOICE', 'DROPDOWN'}:
            selected_options = response_data.get('selected_options', [])
            other_text = response_data.get('other_text', '').strip()
            
            if selected_options and len(selected_options) > 1:
                errors.append("Only one option can be selected")
            
            # Validate options belong to this question
            if selected_options:
                from .models import QuestionOption
                valid_options = QuestionOption.objects.filter(
                    question=question, 
                    id__in=selected_options
                ).count()
                if valid_options != len(selected_options):
                    errors.append("Invalid option selected")
                    
        elif qtype == 'CHECKBOXES':
            selected_options = response_data.get('selected_options', [])
            
            # Validate options belong to this question
            if selected_options:
                from .models import QuestionOption
                valid_options = QuestionOption.objects.filter(
                    question=question, 
                    id__in=selected_options
                ).count()
                if valid_options != len(selected_options):
                    errors.append("Invalid option selected")
                    
        elif qtype in {'MULTIPLE_CHOICE_GRID', 'CHECKBOX_GRID'}:
            grid_response = response_data.get('grid_response')
            if grid_response and not isinstance(grid_response, dict):
                errors.append("Grid response must be an object")
        
        elif qtype=='FILE_UPLOAD':
            pass
        
        return {'errors':errors}
        

                    

        

        
        