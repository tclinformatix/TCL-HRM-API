import re
import unicodeconverter as uc

class BengaliTextHandler:
    """
    Comprehensive utility class for handling Bengali text in multiple encodings.
    Ensures proper database storage and retrieval of Bengali text.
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
        'm': 's', 'n': 'হ', 'o': 'ড়', 'p': 'ঢ়', 'q': 'য়',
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
        'Kª': 'ক্ক', 'Kv': 'কা', 'Kw': 'কি', 'Kx': 'কী', 'Ky': 'কু', 'Kz': 'কূ',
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
    }
    
    # Common Bijoy patterns that indicate Bengali text
    BIJOY_PATTERNS = [
        'Av', 'Gv', 'bv', 'cv', 'dv', 'ev', 'fv', 'gv', 'hv', 'iv', 'jv', 'kv', 'lv', 'mv', 'nv',
        'Kw', 'Lw', 'Mw', 'bw', 'cw', 'dw', 'ew', 'fw', 'gw', 'hw', 'iw', 'jw', 'kw', 'lw', 'mw', 'nw',
        'Ky', 'Ly', 'My', 'by', 'cy', 'dy', 'ey', 'fy', 'gy', 'hy', 'iy', 'jy', 'ky', 'ly', 'my', 'ny'
    ]
    
    @classmethod
    def detect_text_encoding(cls, text):
        """
        Detect the encoding type of Bengali text.
        
        Args:
            text (str): Input text to analyze
            
        Returns:
            str: 'bijoy', 'unicode', 'english', or 'mixed'
        """
        if not text:
            return 'english'
        
        # Check for Unicode Bengali characters
        unicode_bengali_pattern = re.compile(r'[\u0980-\u09FF]')
        has_unicode_bengali = bool(unicode_bengali_pattern.search(text))
        
        # Check for Bijoy patterns
        has_bijoy = any(pattern in text for pattern in cls.BIJOY_PATTERNS)
        
        # Check for common Bijoy characters in isolation
        bijoy_chars = set(cls.BIJOY_TO_UNICODE_MAP.keys())
        text_chars = set(text)
        has_bijoy_chars = bool(bijoy_chars.intersection(text_chars))
        
        if has_unicode_bengali and (has_bijoy or has_bijoy_chars):
            return 'mixed'
        elif has_unicode_bengali:
            return 'unicode'
        elif has_bijoy or has_bijoy_chars:
            return 'bijoy'
        else:
            return 'english'
    
    @classmethod
    def convert_bijoy_to_unicode(cls, bijoy_text):
        """
        Convert Bijoy Bayanno encoded text to Unicode Bengali.
        
        Args:
            bijoy_text (str): Text in Bijoy encoding
            
        Returns:
            str: Unicode Bengali text
        """
        if not bijoy_text:
            return bijoy_text
        
        print(f"Bijoy Text: {bijoy_text}")
        
        unicode_text=uc.convert_bijoy_to_unicode(bijoy_text)
        
        print(f"Unicode Text: {unicode_text}")
        
        return unicode_text
    
    @classmethod
    def normalize_text_for_storage(cls, text):
        """
        Normalize text for database storage by converting all Bengali to Unicode.
        
        Args:
            text (str): Input text in any encoding
            
        Returns:
            dict: {
                'normalized_text': str,  # Unicode normalized text for storage
                'original_encoding': str,  # Original encoding detected
                'original_text': str,  # Original text for reference
                'conversion_applied': bool  # Whether conversion was needed
            }
        """
        if not text:
            return {
                'normalized_text': text,
                'original_encoding': 'english',
                'original_text': text,
                'conversion_applied': False
            }
        
        encoding = cls.detect_text_encoding(text)
        
        if encoding == 'bijoy':
            normalized = cls.convert_bijoy_to_unicode(text)
            return {
                'normalized_text': normalized,
                'original_encoding': 'bijoy',
                'original_text': text,
                'conversion_applied': True
            }
        elif encoding == 'mixed':
            # Handle mixed content by converting only Bijoy parts
            normalized = cls.convert_bijoy_to_unicode(text)
            return {
                'normalized_text': normalized,
                'original_encoding': 'mixed',
                'original_text': text,
                'conversion_applied': True
            }
        else:
            # Unicode or English - no conversion needed
            return {
                'normalized_text': text,
                'original_encoding': encoding,
                'original_text': text,
                'conversion_applied': False
            }