"""Test packages.

These ``__init__.py`` files are load-bearing, not decoration. Without them
``manage.py test tests.service_payroll`` fails inside unittest's discovery with
``TypeError: expected str, bytes or os.PathLike object, not NoneType`` — a namespace
package has no ``__file__`` for it to take the dirname of — and every suite had to be run
by naming its modules one at a time.
"""
