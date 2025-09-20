from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from core_hr.utils.text_handler import BengaliTextHandler

class Test(viewsets.ModelViewSet):
    
    @action(detail=False,methods=['get'])
    
    def test(self,request):
        """
        Test various mixed encoding scenarios to verify the solution works.
        """
        handler = BengaliTextHandler()
        
        test_cases = [
            {
                'name': 'Simple Bijoy',
                'input': 'Avwg evsjv wjLwQ',
                'expected_encoding': 'bijoy',
                'expected_output': 'আমি বাংলা লিখছি'
            },
            {
                'name': 'Simple Unicode',
                'input': 'আমি বাংলা লিখছি',
                'expected_encoding': 'unicode',
                'expected_output': 'আমি বাংলা লিখছি'
            },
            {
                'name': 'Simple English',
                'input': 'I am writing English',
                'expected_encoding': 'english',
                'expected_output': 'I am writing English'
            },
            {
                'name': 'Mixed Bijoy + English',
                'input': 'Avwg writing evsjv text',
                'expected_encoding': 'mixed',
                'expected_output': 'আমি writing বাংলা text'
            },
            {
                'name': 'Mixed Unicode + English',
                'input': 'আমি writing বাংলা text',
                'expected_encoding': 'mixed',
                'expected_output': 'আমি writing বাংলা text'
            },
            {
                'name': 'Complex Mixed (Bijoy + English)',
                'input': 'Office Notice - Avwg wjLwZ English text',
                'expected_encoding': 'mixed',
                'expected_output': 'Office Notice - আমি লিখছি English text'
            },
            {
                'name': 'Real World Example',
                'input': 'Office Notice - Avwg সকল employees দের জানাচ্ছি যে tomorrow evsjv 5 PM office বন্ধ।',
                'expected_encoding': 'mixed',
                'expected_output': 'Office Notice - আমি সকল employees দের জানাচ্ছি যে tomorrow বাংলা 5 PM office বন্ধ।'
            },
            {
                'name': 'No Duplication Test',
                'input': 'cvjb Avwg writing kZ text',
                'expected_encoding': 'mixed',
                'expected_output': 'পালন আমি writing শত text'
            }
        ]
        
        print("=== MIXED ENCODING TEST RESULTS ===\n")
        
        for test_case in test_cases:
            print(f"Test: {test_case['name']}")
            print(f"Input: {test_case['input']}")
            print("here")
            # Test encoding detection
            encoding_analysis = handler.detect_complex_encoding(test_case['input'])
            print(f"Detected Encoding: {encoding_analysis['primary_encoding']}")
            print(f"Expected Encoding: {test_case['expected_encoding']}")
            
            # Test normalization
            normalization_result = handler.normalize_text_for_storage(test_case['input'])
            print(f"Actual Output: {normalization_result['normalized_text']}")
            print(f"Expected Output: {test_case['expected_output']}")
            
            # Check if output matches expectation
            matches = normalization_result['normalized_text'] == test_case['expected_output']
            print(f"✅ PASS" if matches else f"❌ FAIL")
            
            print(f"Conversion Applied: {normalization_result['conversion_applied']}")
            print(f"Segments: {len(encoding_analysis['encoding_segments'])}")
            
            # Show segments breakdown
            if encoding_analysis['encoding_segments']:
                print("Segments breakdown:")
                for i, segment in enumerate(encoding_analysis['encoding_segments']):
                    print(f"  {i+1}. '{segment['text']}' -> {segment['encoding']}")
            
            print("-" * 60)
        return Response(
            status=status.HTTP_200_OK
        )
    