"""
Salary Advance Approval Pipeline.

The approval workflow is identical to the loan one — same layer types, same
statuses, same ordering — so the body is shared; see
:class:`service_payroll.reports.loan_approval_pipeline.utils.ApprovalPipelineReport`.
Only the models and the FK back to the record differ.
"""

from ...models import SalaryAdvance, SalaryAdvanceSignatoryApprovalLayer
from ..loan_approval_pipeline.utils import ApprovalPipelineReport


class AdvanceApprovalPipelineReport(ApprovalPipelineReport):
    REPORT_NAME = 'Salary Advance Approval Pipeline'
    SHEET_TITLE = 'Approval Pipeline'
    RECORD_MODEL = SalaryAdvance
    LAYER_MODEL = SalaryAdvanceSignatoryApprovalLayer
    LAYER_RECORD_FIELD = 'salary_advance'
    RAISED_FIELD = 'advance_date'
    AMOUNT_FIELD = 'advance_amount'
    HAS_TYPE = False
    NOUN = 'advance'
