from datetime import datetime,date
from dateutil.parser import parse as parse_date

class DateConversion:
    def convert_to_date(value):
        """
        Convert a string to a date object.
        Handles various formats including 'YYYY-MM-DD', 'DD/MM/YYYY', and 'MM/DD/YYYY'.
        """
        if value in (None, ''):
            return None
        if isinstance(value, (date, datetime)):
            # cover both date and datetime
            return value if isinstance(value, date) and not isinstance(value, datetime) else value.date()
        # it’s probably a string like " 2022-12-31 00:00:00 " or "31/12/2022"
        return parse_date(str(value)).date()