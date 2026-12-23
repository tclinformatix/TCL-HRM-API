import re
import unicodeconverter as uc

class BengaliTextHandler:
    """
    Advanced utility class for handling complex Bengali text with multiple encodings
    within a single sentence. Solves the mixed encoding problem completely.
    """
    
    # Enhanced Bijoy to Unicode character mappings
    BIJOY_TO_UNICODE_MAP = {
        # Vowels (Swarabarna)
        'A': 'অ', 'Av': 'আ', 'B': 'ই', 'C': 'ঈ', 'D': 'উ', 'E': 'ঊ',
        'F': 'ঋ', 'G': 'এ', 'H': 'ঐ', 'I': 'ও', 'J': 'ঔ',
        
        # Consonants (Byanjanbarna)
        'K': 'ক', 'L': 'খ', 'M': 'গ', 'N': 'ঘ', 'O': 'ঙ',
        'P': 'চ', 'Q': 'ছ', 'R': 'জ', 'S': 'ঝ', 'T': 'ঞ',
        'U': 'ট', 'V': 'ঠ', 'W': 'ড', 'X': 'ঢ', 'Y': 'ণ',
        'Z': 'ত', '_': 'থ', '`': 'দ', 'a': 'ধ', 'b': 'ন',
        'c': 'প', 'd': 'ফ', 'e': 'ব', 'f': 'ভ', 'g': 'ম',
        'h': 'য', 'i': 'র', 'j': 'ল', 'k': 'শ', 'l': 'ষ',
        'm': 'স', 'n': 'হ', 'o': 'ড়', 'p': 'ঢ়', 'q': 'য়',
        'r': 'ৎ', 's': 'ং', 't': 'ঃ', 'u': 'ঁ',
        
        # Kar (vowel signs)
        'v': 'া', 'w': 'ি', 'x': 'ী', 'y': 'ু', 'z': 'ূ',
        '~': 'ৃ', '‡': 'ে', '†': 'ৈ', '‰': 'ো', 'Š': 'ৌ',
        
        # Numbers (Bengali numerals)
        '0': '০', '1': '১', '2': '২', '3': '৩', '4': '৪',
        '5': '৫', '6': '৬', '7': '৭', '8': '৮', '9': '৯',
        
        # Special characters and punctuation
        '|': '।', '||': '॥', '&': '্', '^': 'ঁ',
        '¨': 'ৗ', '©': 'ৌ', '®': 'র্', '¯': 'রু',
        
        # Extended Bijoy mappings for complex characters
        'Kv': 'কা', 'Kw': 'কি', 'Kx': 'কী', 'Ky': 'কু', 'Kz': 'কূ',
        'Lv': 'খা', 'Lw': 'খি', 'Lx': 'খী', 'Ly': 'খু', 'Lz': 'খূ',
        'Mv': 'গা', 'Mw': 'গি', 'Mx': 'গী', 'My': 'গু', 'Mz': 'গূ',
        'bv': 'না', 'bw': 'নি', 'bx': 'নী', 'by': 'নু', 'bz': 'নূ',
        'cv': 'পা', 'cw': 'পি', 'cx': 'পী', 'cy': 'পু', 'cz': 'পূ',
        'dv': 'ফা', 'dw': 'ফি', 'dx': 'ফী', 'dy': 'ফু', 'dz': 'ফূ',
        'ev': 'বা', 'ew': 'বি', 'ex': 'বী', 'ey': 'বু', 'ez': 'বূ',
        'gv': 'মা', 'gw': 'মি', 'gx': 'মী', 'gy': 'মু', 'gz': 'মূ',
        'hv': 'যা', 'hw': 'যি', 'hx': 'যী', 'hy': 'যু', 'hz': 'যূ',
        'iv': 'রা', 'iw': 'রি', 'ix': 'রী', 'iy': 'রু', 'iz': 'রূ',
        'jv': 'লা', 'jw': 'লি', 'jx': 'লী', 'jy': 'লু', 'jz': 'লূ',
        'kv': 'শা', 'kw': 'শি', 'kx': 'শী', 'ky': 'শু', 'kz': 'শূ',
        'lv': 'ষা', 'lw': 'ষি', 'lx': 'ষী', 'ly': 'ষু', 'lz': 'ষূ',
        'mv': 'সা', 'mw': 'সি', 'mx': 'সী', 'my': 'সু', 'mz': 'সূ',
        'nv': 'হা', 'nw': 'হি', 'nx': 'হী', 'ny': 'হু', 'nz': 'হূ',
        
        # Common conjuncts and special forms
        'Kª': 'ক্ক', '¯^': 'রূ', 'ï': 'ী', 'Î': 'ূ', 'š': 'ৎ',
    }
    
    # Bijoy patterns for detection
    BIJOY_PATTERNS = [
        # Vowel + kar combinations
        'Av', 'Gv', 'bv', 'cv', 'dv', 'ev', 'fv', 'gv', 'hv', 'iv', 'jv', 'kv', 'lv', 'mv', 'nv',
        'Kw', 'Lw', 'Mw', 'bw', 'cw', 'dw', 'ew', 'fw', 'gw', 'hw', 'iw', 'jw', 'kw', 'lw', 'mw', 'nw',
        'Ky', 'Ly', 'My', 'by', 'cy', 'dy', 'ey', 'fy', 'gy', 'hy', 'iy', 'jy', 'ky', 'ly', 'my', 'ny',
        'Kz', 'Lz', 'Mz', 'bz', 'cz', 'dz', 'ez', 'fz', 'gz', 'hz', 'iz', 'jz', 'kz', 'lz', 'mz', 'nz',
        
        # Special combinations
        'Kª', '¯^', 'š', '‡', '†', '‰', 'Š',
    ]
    
    # English words that might accidentally match Bijoy patterns
    ENGLISH_EXCLUSIONS = {
        'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 
        'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z',
        'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'm',
        'n', 'o', 'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y', 'z',
        'the', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'with'
    }
    
    # Two-character Bijoy sequences that end an English run.
    ENGLISH_BREAK_PAIRS = {
        'Av', 'ev', 'bv', 'cv', 'dv', 'gv', 'hv', 'iv', 'jv', 'kv', 'lv', 'mv', 'nv'
    }

    @classmethod
    def segment_mixed_text(cls, text):
        """
        Segment text into different encoding regions with improved logic.
        
        Args:
            text (str): Mixed encoding text
            
        Returns:
            list: List of segments with their encoding types
                [{'text': 'segment', 'encoding': 'bijoy|unicode|english', 'start': int, 'end': int}]
        """
        if not text:
            return [{'text': text, 'encoding': 'english', 'start': 0, 'end': 0}]
        
        segments = []
        i = 0
        
        while i < len(text):
            loop_start = i
            # Check for Unicode Bengali characters
            if re.match(r'[\u0980-\u09FF]', text[i]):
                start = i
                while i < len(text) and re.match(r'[\u0980-\u09FF]', text[i]):
                    i += 1
                segments.append({
                    'text': text[start:i],
                    'encoding': 'unicode',
                    'start': start,
                    'end': i
                })
            
            # Check for clear English patterns (letters, numbers, common punctuation)
            elif re.match(r'[a-zA-Z0-9]', text[i]) and text[i:i+2] not in cls.ENGLISH_BREAK_PAIRS:
                start = i
                # Continue collecting English characters and spaces
                while i < len(text) and re.match(r'[a-zA-Z0-9\s\.,;:!?\'"()_-]', text[i]):
                    # Stop if we hit a clear Bijoy pattern
                    if i + 1 < len(text):
                        if text[i:i+2] in cls.ENGLISH_BREAK_PAIRS:
                            break
                    i += 1
                
                # Trim trailing spaces to avoid confusion
                end = i
                while end > start and text[end-1] == ' ':
                    end -= 1
                
                if end > start:
                    segments.append({
                        'text': text[start:end],
                        'encoding': 'english',
                        'start': start,
                        'end': end
                    })
                    i = end
            
            # Everything else is treated as potential Bijoy
            else:
                start = i
                # Collect characters until we hit Unicode Bengali or clear English
                while i < len(text):
                    if re.match(r'[\u0980-\u09FF]', text[i]):
                        break
                    if re.match(r'[a-zA-Z]', text[i]) and i > start:
                        # Check if this is part of a Bijoy pattern
                        context = text[max(0, i-2):i+3]
                        is_bijoy_context = any(pattern in context for pattern in cls.BIJOY_PATTERNS)
                        if not is_bijoy_context:
                            break
                    i += 1
                
                if i > start:
                    segment_text = text[start:i]
                    # Only add non-empty, non-whitespace-only segments
                    if segment_text.strip():
                        segments.append({
                            'text': segment_text,
                            'encoding': 'bijoy',
                            'start': start,
                            'end': i
                        })
        
            if i <= loop_start:
                i = loop_start + 1

        # Clean up segments - merge adjacent segments of same type
        cleaned_segments = []
        for segment in segments:
            if cleaned_segments and cleaned_segments[-1]['encoding'] == segment['encoding']:
                # Merge with previous segment
                cleaned_segments[-1]['text'] += segment['text']
                cleaned_segments[-1]['end'] = segment['end']
            else:
                cleaned_segments.append(segment)
        
        return cleaned_segments if cleaned_segments else [{'text': text, 'encoding': 'bijoy', 'start': 0, 'end': len(text)}]
    
    @classmethod
    def convert_bijoy_segment_to_unicode(cls, bijoy_text):
        """
        Convert a Bijoy segment to Unicode with intelligent processing.
        
        Args:
            bijoy_text (str): Text segment in Bijoy encoding
            
        Returns:
            str: Unicode Bengali text
        """
        if not bijoy_text:
            return bijoy_text
        
        unicode_text = bijoy_text
        
        # Sort mappings by length (longest first) to handle multi-character sequences
        sorted_mappings = sorted(cls.BIJOY_TO_UNICODE_MAP.items(), 
                               key=lambda x: len(x[0]), reverse=True)
        
        for bijoy_char, unicode_char in sorted_mappings:
            # Skip single character conversions for common English letters
            # unless they're part of a clear Bijoy pattern
            if len(bijoy_char) == 1 and bijoy_char in cls.ENGLISH_EXCLUSIONS:
                # Only convert if it's clearly in a Bengali context
                if cls._is_in_bengali_context(unicode_text, bijoy_char):
                    unicode_text = unicode_text.replace(bijoy_char, unicode_char)
            else:
                unicode_text = unicode_text.replace(bijoy_char, unicode_char)
        
        return unicode_text
    
    @classmethod
    def _is_in_bengali_context(cls, text, char):
        """
        Determine if a character is in a Bengali context.
        
        Args:
            text (str): The text being processed
            char (str): The character to check
            
        Returns:
            bool: True if the character is likely in Bengali context
        """
        # Find occurrences of the character
        positions = [i for i, c in enumerate(text) if c == char]
        
        for pos in positions:
            # Check surrounding characters
            start = max(0, pos - 2)
            end = min(len(text), pos + 3)
            context = text[start:end]
            
            # If context contains Bijoy patterns, it's likely Bengali
            for pattern in cls.BIJOY_PATTERNS:
                if pattern in context:
                    return True
        
        return False
    
    @classmethod
    def convert_mixed_text_to_unicode(cls, mixed_text):
        """
        Convert mixed encoding text to Unicode with intelligent segmentation.
        
        Args:
            mixed_text (str): Text with mixed encodings
            
        Returns:
            dict: {
                'converted_text': str,
                'segments': list,
                'conversion_map': dict,
                'total_segments': int,
                'bijoy_segments_converted': int
            }
        """
        if not mixed_text:
            return {
                'converted_text': mixed_text,
                'segments': [],
                'conversion_map': {},
                'total_segments': 0,
                'bijoy_segments_converted': 0
            }
        
        # Segment the text
        segments = cls.segment_mixed_text(mixed_text)
        
        # Convert each segment
        converted_segments = []
        conversion_map = {}
        bijoy_converted_count = 0
        
        for i, segment in enumerate(segments):
            if segment['encoding'] == 'bijoy':
                # Convert Bijoy segment to Unicode
                converted_text = cls.convert_bijoy_segment_to_unicode(segment['text'])
                converted_segments.append(converted_text)
                conversion_map[i] = {
                    'original': segment['text'],
                    'converted': converted_text,
                    'encoding': 'bijoy',
                    'converted_to': 'unicode'
                }
                bijoy_converted_count += 1
            else:
                # Keep Unicode and English segments as they are
                converted_segments.append(segment['text'])
                conversion_map[i] = {
                    'original': segment['text'],
                    'converted': segment['text'],
                    'encoding': segment['encoding'],
                    'converted_to': segment['encoding']
                }
        
        # Join all converted segments
        final_text = ''.join(converted_segments)
        
        return {
            'converted_text': final_text,
            'segments': segments,
            'conversion_map': conversion_map,
            'total_segments': len(segments),
            'bijoy_segments_converted': bijoy_converted_count
        }
    
    @classmethod
    def detect_complex_encoding(cls, text):
        """
        Detect encoding with detailed analysis of mixed content.
        
        Args:
            text (str): Input text to analyze
            
        Returns:
            dict: Detailed encoding analysis
        """
        if not text:
            return {
                'primary_encoding': 'english',
                'has_bijoy': False,
                'has_unicode_bengali': False,
                'has_english': False,
                'encoding_segments': [],
                'confidence': 1.0
            }
        
        # Check for Unicode Bengali characters
        unicode_bengali_pattern = re.compile(r'[\u0980-\u09FF]')
        has_unicode_bengali = bool(unicode_bengali_pattern.search(text))

        # Check for Bijoy patterns
        has_bijoy = any(pattern in text for pattern in cls.BIJOY_PATTERNS)
        
        # Check for English text
        english_pattern = re.compile(r'[a-zA-Z]')
        has_english = bool(english_pattern.search(text))
        # Segment the text for detailed analysis
        segments = cls.segment_mixed_text(text)

        # Determine primary encoding
        bijoy_chars = sum(1 for seg in segments if seg['encoding'] == 'bijoy') * len([seg['text'] for seg in segments if seg['encoding'] == 'bijoy'])
        unicode_chars = sum(1 for seg in segments if seg['encoding'] == 'unicode') * len([seg['text'] for seg in segments if seg['encoding'] == 'unicode'])
        english_chars = sum(1 for seg in segments if seg['encoding'] == 'english') * len([seg['text'] for seg in segments if seg['encoding'] == 'english'])
        
        total_chars = bijoy_chars + unicode_chars + english_chars
        
        if total_chars == 0:
            primary_encoding = 'english'
            confidence = 1.0
        else:
            if bijoy_chars > unicode_chars and bijoy_chars > english_chars:
                primary_encoding = 'bijoy'
                confidence = bijoy_chars / total_chars
            elif unicode_chars > english_chars:
                primary_encoding = 'unicode'
                confidence = unicode_chars / total_chars
            else:
                primary_encoding = 'english'
                confidence = english_chars / total_chars
        
        # If multiple types exist, it's mixed
        encoding_types = sum([has_bijoy, has_unicode_bengali, has_english])
        if encoding_types > 1:
            primary_encoding = 'mixed'
        

        return {
            'primary_encoding': primary_encoding,
            'has_bijoy': has_bijoy,
            'has_unicode_bengali': has_unicode_bengali,
            'has_english': has_english,
            'encoding_segments': segments,
            'confidence': confidence,
            'segment_count': len(segments),
            'bijoy_segments': len([s for s in segments if s['encoding'] == 'bijoy']),
            'unicode_segments': len([s for s in segments if s['encoding'] == 'unicode']),
            'english_segments': len([s for s in segments if s['encoding'] == 'english'])
        }
    
    @classmethod
    def normalize_text_for_storage(cls, text):
        """
        Enhanced normalization that handles complex mixed encodings.
        
        Args:
            text (str): Input text in any encoding
            
        Returns:
            dict: Comprehensive normalization result
        """
        if not text:
            return {
                'normalized_text': text,
                'original_encoding': 'english',
                'original_text': text,
                'conversion_applied': False,
                'encoding_analysis': {},
                'conversion_details': {}
            }
        
        # Perform detailed encoding analysis
        encoding_analysis = cls.detect_complex_encoding(text)
        
        # Convert mixed text to Unicode
        conversion_result = cls.convert_mixed_text_to_unicode(text)
        
        # Determine if conversion was applied
        conversion_applied = conversion_result['bijoy_segments_converted'] > 0
        
        return {
            'normalized_text': conversion_result['converted_text'],
            'original_encoding': encoding_analysis['primary_encoding'],
            'original_text': text,
            'conversion_applied': conversion_applied,
            'encoding_analysis': encoding_analysis,
            'conversion_details': conversion_result
        }