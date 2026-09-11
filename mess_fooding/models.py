from django.db import models
from business_company.models import Company,CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import PayPeriod
from django.core.validators import MinValueValidator

# Create your models here.
class MessFooding(models.Model):

    company = models.ForeignKey(Company,on_delete=models.PROTECT,related_name='mess_fooding')
    location = models.ForeignKey(CompanyLocation,on_delete=models.PROTECT,related_name='mess_fooding')

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Mess Fooding"

    def __str__(self):
        return f"Mess Fooding for the company: {self.company.name}, location: {self.location.name}"
    

class MessFoodingHeader(models.Model):

    STATUS_CHOICES = [
        ('DRAFT','Draft'),
        ('SUBMITTED','Submitted'),
        ('FINALIZED','Finalized'),
        ('COLLECTED','Collected')
    ]

    mess_fooding = models.ForeignKey(MessFooding,on_delete=models.PROTECT,related_name='mess_fooding_header')
    pay_period = models.ForeignKey(PayPeriod,on_delete=models.PROTECT,related_name='mess_fooding_header')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES,default='DRAFT')

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Header"

    def __str__(self):
        return f"Mess Fooding Header for the pay period: {self.pay_period.period_name}"
    

class MessFoodingCredited(models.Model):

    mess_fooding_header = models.ForeignKey(MessFoodingHeader,on_delete=models.CASCADE,related_name='mess_fooding_credited')
    date = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Credited"

    def __str__(self):
        return f"{self.date} - {self.amount}"
    
class MessFoodingDebited(models.Model):

    mess_fooding_header = models.ForeignKey(MessFoodingHeader,on_delete=models.CASCADE,related_name='mess_fooding_debited',null=True,blank=True)
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.PROTECT,related_name='mess_fooding_debited')
    date = models.DateField()
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Debited"

    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()}({self.employee.employee_id}) - ({self.date})Amount: {self.amount}"


class MessFoodingPayrollCollection(models.Model):
    """
    What a payroll run actually collected against one mess fooding header.

    The sheet said what each employee owed for their meals; :class:`MessFoodingDebited`
    records that. What nothing recorded was the other half — that payroll then withheld it,
    for how much, and on which voucher. The header flipped to COLLECTED and the money
    appeared in the ledger under a cost centre, and there was no way back from the mess
    fooding pages to either fact. This is that row.

    **One row per (header, run), which is one row per cost centre.** A header belongs to a
    :class:`MessFooding`, which is a company *and a location* — and ERP derives the voucher's
    cost centre from exactly that location. So grouping by header is grouping by cost centre,
    said in HRM's own vocabulary rather than by snapshotting an ERP id HRM cannot verify.
    (A cost centre carries its project, so this is equally the per-project split.)

    **``amount`` is what payroll withheld, not what the sheet charged.** The two differ
    whenever a salary could not cover the deduction and the remainder went to arrears, and it
    is ``amount`` that the accrual voucher credits. A report that showed the debited figure
    beside a voucher built from the collected one would not tie out, so both are stored and
    ``shortfall`` is the difference — the number that answers "did payroll get all of it".

    **No voucher FK.** Approval writes these rows; the accrual voucher is posted afterwards
    by a Celery task, so at write time there is nothing to point at. The voucher is found by
    its natural key instead — ``ERPVoucherReference(SOURCE_PAYROLL_ACCRUAL, payroll_run_id)``,
    which is unique and indexed — so the status shown on the mess fooding pages is whatever
    the existing ``refresh_payroll_run_statuses`` poll last read. Nothing here needs keeping
    in sync, and a run whose voucher never posted simply has no voucher to show.
    """

    mess_fooding_header = models.ForeignKey(
        MessFoodingHeader, on_delete=models.CASCADE,
        related_name='payroll_collections',
    )
    payroll_run = models.ForeignKey(
        'service_payroll.PayrollRun', on_delete=models.CASCADE,
        related_name='mess_fooding_collections',
    )

    #: Withheld from salaries by this run for this header — what the voucher credits.
    amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
    )
    #: What the sheet charged the same employees. Equal to ``amount`` in the normal case.
    debited_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
    )
    employee_count = models.PositiveIntegerField(default=0)

    collected_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Mess Fooding Payroll Collection"
        # A run collects against a header once. Re-approving after a reversal deletes the old
        # row and writes a fresh one rather than accumulating a second.
        unique_together = ('mess_fooding_header', 'payroll_run')
        indexes = [
            models.Index(fields=['payroll_run']),
        ]
        ordering = ['-collected_at']

    def __str__(self):
        return f"{self.payroll_run_id} collected {self.amount} for header {self.mess_fooding_header_id}"

    @property
    def shortfall(self):
        """What the sheet charged but payroll could not withhold. Normally zero."""
        return (self.debited_amount or 0) - (self.amount or 0)

