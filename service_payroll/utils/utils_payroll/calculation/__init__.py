"""
The payroll calculation engine, split by concern.

:mod:`outstanding` owns the one part of calculation that writes to rows the run does not
own — the deductions earlier periods could not collect and carried forward. Everything else
a calculation touches belongs to the run and is rebuilt wholesale when it recalculates;
these rows are not, so consuming them has to be reversible.
"""

from .outstanding import consume, reverse_consumption

__all__ = ['consume', 'reverse_consumption']
