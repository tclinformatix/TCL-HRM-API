"""
Writing a calculated payroll out: the record, its mirror, and their line items.

Payroll keeps two copies of every record. ``PayrollRecord`` is the live one, which the sheet
edits and the disbursement pays; ``PayrollRecordSystemGenerated`` is the untouched "as
calculated" original, kept so an edited payroll can always be compared against what the
system originally produced. Same for line items and for carried-forward arrears.

The two copies are identical in every field except the ones the deduction waterfall
decides: the mirror collects its own ``OutstandingDeductionsSystemGenerated`` rows, and once
arrears are collected between this month's deductions (deduction policy v2) the salary left
at every stage can differ between the copies. So the paid deduction dicts, the shortfall,
``net_salary``, ``total_deductions`` and ``arrears_owed_at_period_start`` are per copy.
Everything else is the same value written twice.

It used to be written out twice too: ~200 lines of field-by-field constructor, duplicated
with three names changed. This module takes one payload and writes both, so a new field
cannot be added to one and forgotten on the other.
"""

#: Keys the calculation carries on a line-item dict that are not model fields.
#: ``calculation_type`` is used to decide formatting; ``overtime_paid`` is a flag the overtime
#: builder sets for itself.
NON_MODEL_LINE_ITEM_KEYS = ('calculation_type', 'overtime_paid')


def line_item_kwargs(item_data):
    return {key: value for key, value in item_data.items()
            if key not in NON_MODEL_LINE_ITEM_KEYS}


def write_record(record_model, payload, totals, originals):
    """
    Build and save one payroll record.

    ``payload`` is everything both copies share; ``totals`` is what differs between them
    (``total_deductions``, ``net_salary`` and ``arrears_owed_at_period_start``, all three of
    which the arrears recovery decides against a different set of rows per copy);
    ``originals`` is the pre-waterfall snapshot.

    A field that differs per copy must go in ``totals``, never in ``payload`` — ``payload``
    is by definition the values both copies hold identically, and putting a per-copy value
    there silently gives the mirror the live record's number.

    Saved with ``skip_recalculate=True``: the values here are the waterfall's, and letting
    ``PayrollRecord.save()`` re-derive them from the JSON blobs would quietly discard the
    part-payment the waterfall decided on.
    """
    record = record_model(**payload, **totals)
    for field, value in originals.items():
        setattr(record, field, value)
    record.save(skip_recalculate=True)
    return record


def write_line_items(line_item_model, record, line_items):
    line_item_model.objects.bulk_create([
        line_item_model(payroll_record=record, **line_item_kwargs(item_data))
        for item_data in line_items
    ])


def write_outstanding(outstanding_model, employee, payroll_run, record,
                      total_outstanding, outstanding, outstanding_sources=None,
                      outstanding_families=None):
    """Raise this month's shortfall, for a later run to collect.

    ``outstanding_sources`` names the advance or loan behind each carried key, so the later
    run collects the arrear *instead of* re-billing the balance rather than as well as it.
    """
    return outstanding_model.objects.create(
        employee=employee,
        payroll_run=payroll_run,
        payroll_record=record,
        total_outstanding=total_outstanding,
        outstanding=outstanding,
        outstanding_sources=outstanding_sources or {},
        # The family each key was raised from, so a v2 run collects it in that slot.
        outstanding_families=outstanding_families or {},
    )
