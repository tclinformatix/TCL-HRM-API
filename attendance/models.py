from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from business_company.models import Company,CompanyDepartment,CompanyLocation
from multiselectfield import MultiSelectField
from django.contrib.auth.models import User
from django.conf import settings 
from django.contrib.auth import get_user_model 


User = get_user_model()


class AttendanceStatus(models.TextChoices):
    """
    Single source of truth for attendance status values.

    Migrations 0050/0051 normalised the stored values to the underscore form, but
    several writers kept emitting the legacy space-separated variants ('on leave',
    'half day', 'exchanged leave') and kept re-polluting the table. Everything that
    reads or writes a status must go through these constants.
    """
    PRESENT = 'present', 'Present'
    ABSENT = 'absent', 'Absent'
    LATE = 'late', 'Late'
    HALF_DAY = 'half_day', 'Half Day'
    ON_LEAVE = 'on_leave', 'On Leave'
    EXCHANGED_LEAVE = 'exchanged_leave', 'Exchanged Leave'
    HOLIDAY = 'holiday', 'Holiday'


#: Legacy space-separated spellings mapped to their canonical value. Used by the
#: normalisation data migration and by any lingering external input.
LEGACY_ATTENDANCE_STATUS_MAP = {
    'half day': AttendanceStatus.HALF_DAY,
    'on leave': AttendanceStatus.ON_LEAVE,
    'exchanged leave': AttendanceStatus.EXCHANGED_LEAVE,
}


class AttendanceRecordQuerySet(models.QuerySet):

    def mutable(self):
        """
        Rows an automated process (device sync, leave rollout, scheduled task) is
        permitted to overwrite.

        A record is off-limits once it is locked (closed payroll period) or
        regularized (a human has set its values deliberately). Automated writes must
        go through this, not through hand-rolled boolean checks - an inverted one of
        those is what let the sync wipe manual attendance in the first place.
        """
        return self.filter(is_locked=False, is_regularized=False)


class AttendanceSettings(models.Model):

    """
    This model is for storing attendance settings for a single company
    """

    TRACKING_METHOD_CHOICES = [
        ('biometric', 'Biometric'),
        ('card', 'Card'),
        ('mobile', 'Mobile'),
        ('manual', 'Manual'),
    ]
    
    DAY_CHOICES = [
        ('monday', 'Monday'),
        ('tuesday', 'Tuesday'),
        ('wednesday', 'Wednesday'),
        ('thursday', 'Thursday'),
        ('friday', 'Friday'),
        ('saturday', 'Saturday'),
        ('sunday', 'Sunday'),
    ]

    company  = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='attendance_settings')
    
    tracking_methods = MultiSelectField(max_length=255, choices=TRACKING_METHOD_CHOICES)
    working_days = MultiSelectField(max_length=200, choices=DAY_CHOICES)
    standard_work_hours = models.DecimalField(
        max_digits=4, 
        decimal_places=2,
        validators=[MinValueValidator(1), MaxValueValidator(24)]
    )
    overtime_enabled = models.BooleanField(default=False)
    geolocation_required = models.BooleanField(default=False)
    strict_attendance = models.BooleanField(default=False)

    auto_lock_enabled = models.BooleanField(default=True, help_text="Enable automatic monthly attendance locking")
    lock_day_of_month = models.IntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Day of the month when previous month's attendance gets locked (e.g., 5 means lock on 5th of each month)"
    )
    time_zone = models.CharField(max_length=100,null=True,blank=True,default="Asia/Dhaka")

    week_start_date = models.IntegerField(default=5) #0=monday, 6=Sunday
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"Attendance Settings for {self.company.name}"
    
    class Meta:
        verbose_name = "Attendance Setting"
        verbose_name_plural = "Attendance Settings"


class WorkShift(models.Model):

    """
    This model is for storing WorkShifts of a company
    """
    company=models.ManyToManyField(Company,related_name='workshifts')
    department=models.ManyToManyField(CompanyDepartment)
    location=models.ManyToManyField(CompanyLocation)
    name=models.CharField(max_length=255,null=False,blank=False)
    start_time=models.TimeField(auto_now=False, auto_now_add=False)
    end_time=models.TimeField(auto_now=False, auto_now_add=False)
    break_duration_minutes=models.IntegerField()
    flexible_hours=models.BooleanField(default=False)
    grace_period_minutes=models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(120)])
    
    is_night_shift=models.BooleanField(default=False)
    repeat_late_schedule = models.IntegerField(default=0)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_24_hour_shift(self):
        return self.start_time == self.end_time

    def __str__(self):
        try:
            company_names = list(self.company.values_list('name', flat=True))
            department_names = list(self.department.values_list('name', flat=True))
            return f"WorkShift: {self.name} - {', '.join(company_names)} - {', '.join(department_names)}"
        except:
            return f"WorkShift: {self.name}"
        
    def clean(self):
        super().clean()

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)
         
    class Meta:
        verbose_name="WorkShift"
        verbose_name_plural="WorkShifts"

class AttendanceRecord(models.Model):
    """
    This model is for storing an employees attendance record
    """

    ATTENDANCE_STATUS = AttendanceStatus.choices

    ATTENDANCE_METHOD_CHOICES = [
        ('biometric', 'Biometric'),
        ('card', 'Card'),
        ('mobile', 'Mobile'),
        ('manual', 'Manual'),
    ]

    employee = models.ForeignKey(
        'employee.EmployeeBasicInformation',  
        on_delete=models.CASCADE,
        related_name="attendance_records"
    )
    date=models.DateField(auto_now=False, auto_now_add=False)  
    check_in_time=models.DateTimeField(auto_now=False, auto_now_add=False,null=True,blank=True)  
    check_out_time=models.DateTimeField(auto_now=False, auto_now_add=False,null=True,blank=True) 
    status=models.CharField(max_length=255,choices=ATTENDANCE_STATUS)
    check_in_method=models.CharField(max_length=255,choices=ATTENDANCE_METHOD_CHOICES)
    check_out_method=models.CharField(max_length=255,choices=ATTENDANCE_METHOD_CHOICES)
    check_in_location=models.CharField(max_length=255,blank=False,null=False)
    check_out_location=models.CharField(max_length=255,blank=False,null=False)
    # new fields
    late_minutes = models.IntegerField(default=0, help_text="Minutes late beyond grace period")
    
    workhours=models.DecimalField(max_digits=5, decimal_places=2,null=True,blank=True)  
    overtime_hours=models.DecimalField(max_digits=5, decimal_places=2,null=True,blank=True)  
    is_regularized=models.BooleanField(default=False)
    notes=models.TextField(blank=True,null=True)
    manually_attendance_notes = models.TextField(blank=True,null=True)
    
    is_locked = models.BooleanField(default=False, help_text="Is this record in a locked period?")
    locked_at = models.DateTimeField(null=True,blank=True)
    locked_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='attendance_locked_records', 
        null=True, 
        blank=True,
    )
    created_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='manual_attendance_created_by', 
        null=True, 
        blank=True,
    )
    updated_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='manual_attendance_updated_by', 
        null=True, 
        blank=True,
    )
    
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    objects = AttendanceRecordQuerySet.as_manager()

    def __str__(self):
        status_display = dict(self.ATTENDANCE_STATUS).get(self.status, self.status)
        return f"{self.employee} - {self.date.strftime('%Y-%m-%d')} - {status_display}"

    @property
    def is_protected(self):
        """True when no automated process may overwrite this record."""
        return bool(self.is_locked or self.is_regularized)

    def save(self, *args, **kwargs):
        # Late minutes are computed by attendance.attendance_calculator, which is the
        # single owner of shift maths, and written by whoever sets check_in_time.
        #
        # This used to recompute them here on *every* save, with a second, separate
        # implementation that resolved the workshift differently (and got night shifts
        # wrong). It cost two extra queries per save - so ~2N queries on a sync that
        # touches N records - and it silently overwrote the value the caller had just
        # computed correctly. Callers that legitimately need a recompute go through
        # ``recompute_late_minutes()`` explicitly.
        super().save(*args, **kwargs)

    def recompute_late_minutes(self, window=None, save=True):
        """
        Recompute ``late_minutes`` for this record from its work shift.

        Only for callers that change ``check_in_time`` outside the sync engine
        (manual entry, regularization approval). The bulk engine computes this
        in-memory for the whole batch and never calls this.

        ``window`` may be a pre-resolved
        :class:`attendance.shift_resolver.ShiftWindow` to avoid the lookup.
        """
        from attendance.attendance_calculator import late_minutes_for
        from attendance.shift_resolver import resolve_window

        if window is None:
            window = resolve_window(self.employee, self.date)

        self.late_minutes = late_minutes_for(self.check_in_time, window)
        if save:
            super().save(update_fields=['late_minutes', 'updated_at'])
        return self.late_minutes

    @property
    def late_hours(self):
        """Convert late minutes to hours for reporting"""
        return round(self.late_minutes / 60, 2) if self.late_minutes > 0 else 0

    class Meta:
        verbose_name="AttendanceRecord"
        verbose_name_plural="AttendanceRecords"

        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'date'],
                name='unique_employee_date_attendance'
            )
        ]

        # Migration 0047 added these and 0048 removed them again the same day, with no
        # stated reason. They are needed: every listing, report and sync scopes by date
        # (usually without an employee, so the unique constraint's index does not help),
        # and the auto-lock sweep scopes by (is_locked, date). Re-added concurrently.
        indexes = [
            models.Index(fields=['date'], name='attendance_date_idx'),
            models.Index(fields=['date', 'status'], name='attendance_date_status_idx'),
            models.Index(fields=['is_locked', 'date'], name='attendance_locked_date_idx'),
        ]

class AttendanceRegularizationRequest(models.Model):
    """
    This model is for storing attendance regularization requests
    """

    ATTENDANCE_STATUS = AttendanceStatus.choices

    STATUS_CHOICES=[
        ('draft','Draft'),
        ('pending','Pending'),
        ('approved','Approved'),
        ('rejected','Rejected')
    ]
    attendance_record=models.OneToOneField(AttendanceRecord,on_delete=models.CASCADE,related_name='attendance_regularization_request')
    # new field
    requested_status=models.CharField(max_length=50,choices=ATTENDANCE_STATUS,default='',null=True,blank=True)
    employee=models.ForeignKey('employee.EmployeeBasicInformation',on_delete=models.CASCADE)
    date=models.DateField(auto_now=False,auto_now_add=False)
    current_check_in_time = models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    current_check_out_time = models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    # Snapshot of the attendance record's own fields at request-creation time,
    # so an approval can be fully reverted if the request is rejected afterwards.
    current_status=models.CharField(max_length=255,choices=ATTENDANCE_STATUS,null=True,blank=True)
    current_workhours=models.DecimalField(max_digits=5,decimal_places=2,null=True,blank=True)
    current_overtime_hours=models.DecimalField(max_digits=5,decimal_places=2,null=True,blank=True)
    requested_check_in_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    requested_check_out_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    status=models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    requested_leave_type=models.ForeignKey('service_leave_management.CompanyLeavePolicy',null=True,blank=True,on_delete=models.CASCADE, related_name='attendance_regularization_requests')

    # HR Approvaal
    approved_check_in_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    approved_check_out_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    approved_requested_status=models.CharField(max_length=50,choices=ATTENDANCE_STATUS,default='',null=True,blank=True)

    reason=models.TextField()
    reviewed_by = models.ForeignKey(User,on_delete=models.DO_NOTHING,related_name='attendance_regularization_request',null=True,blank=True)
    reviewed_at=models.DateTimeField(auto_now_add=True)
    reviewer_comments=models.TextField()
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    def __str__(self):
        employee_name = str(self.employee)
        date_str = self.date.strftime('%Y-%m-%d') if self.date else "No date"
        
        # Use approval status based on whether reviewed_at is set
        # (This is just an approximation, you should ideally have a proper status field)
        if self.reviewer_comments:
            status = "Reviewed"
        else:
            status = "Pending"
        
        return f"Regularization request by {employee_name} for {date_str} - {status}"

    class Meta:
        verbose_name="AttendanceRegularizationRequest"
        verbose_name_plural="AttendanceRegularizationRequests"

    def _get_department_heads(self, employee):
        from django.db.models import Max
        from employee.models import EmployeeBasicInformation
        if not employee.employee_department:
            return None
        
        department_employees = EmployeeBasicInformation.objects.filter(
            employee_status = 'Active',
            employee_department=employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')
        
        if not department_employees.exists():
            return None
        
        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']
        
        if highest_weight is None:
            return None
        
        department_heads = list(department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        ).exclude(pk=employee.pk))
        
        return department_heads if department_heads else None

class BioTime(models.Model):

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='bio_time')
    terminals = models.JSONField(default = list,null=True,blank=True)

    #apis for biotime
    bio_time_base_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_username = models.CharField(max_length=100,null=True,blank=True)
    bio_time_password = models.CharField(max_length=100, null=True, blank=True)
    bio_time_auth_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_transaction_url = models.CharField(max_length=1000,null=True,blank=True)

    # The BioTime host in front of us serves an untrusted certificate over https and
    # emits plain-http links of its own. Rather than have the client guess, the
    # operator states it here; the default matches the historical `requests` behaviour.
    bio_time_verify_tls = models.BooleanField(
        default=True,
        help_text="Verify the BioTime server's TLS certificate. Turn off only for a "
                  "self-signed certificate on a trusted network.",
    )


class PunchState(models.IntegerChoices):
    """
    BioTime's ``punch_state``.

    All four of these occur in real traffic. A sampled production day was
    1251 CHECK_IN / 214 CHECK_OUT / 292 UNKNOWN / 15 BREAK_OUT - so roughly one
    punch in six is *not* a plain in/out, and some days contain no CHECK_OUT at
    all. Any logic that reads only 0 and 1 silently discards that sixth, which is
    exactly what the old strict-mode branch did.
    """
    CHECK_IN = 0, 'Check In'
    CHECK_OUT = 1, 'Check Out'
    BREAK_IN = 3, 'Break In'
    BREAK_OUT = 2, 'Break Out'
    OVERTIME_IN = 4, 'Overtime In'
    OVERTIME_OUT = 5, 'Overtime Out'
    UNKNOWN = 255, 'Unknown'


class BiotimePunch(models.Model):
    """
    A single raw punch as reported by BioTime, stored verbatim and permanently.

    This table is the reason the system can be both real-time and fast. Before it
    existed, ``AttendanceRecord`` was the only storage, so *every* recomputation -
    a resync, a report, a shift correction - had to re-crawl the BioTime HTTP API.
    Punches are immutable facts; derived attendance is not. Keeping the facts means
    a recompute is a pure database operation.

    Ingest is idempotent through the uniqueness constraint below, which is what
    lets the poller re-read overlapping time windows without deduplicating in
    Python. That overlap is not an optimisation detail - it is load-bearing. See
    ``attendance.biotime_client`` for why a high-water-mark cursor cannot work
    against this API.
    """

    SOURCE_POLL = 'poll'
    SOURCE_RECONCILE = 'reconcile'
    SOURCE_BACKFILL = 'backfill'
    SOURCE_MANUAL = 'manual'
    SOURCE_CHOICES = (
        (SOURCE_POLL, 'Real-time poll'),
        (SOURCE_RECONCILE, 'Reconciliation sweep'),
        (SOURCE_BACKFILL, 'Historical backfill'),
        (SOURCE_MANUAL, 'Manual import'),
    )

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='biotime_punches')

    # emp_code is BioTime's identifier and is *not* necessarily our employee_id -
    # it may be missing the company prefix. `employee` is resolved at ingest where
    # possible and left null when the code matches nobody (a device registered to a
    # person we have not onboarded yet), so the punch survives to be claimed later.
    emp_code = models.CharField(max_length=50)
    employee = models.ForeignKey(
        'employee.EmployeeBasicInformation',
        on_delete=models.SET_NULL,
        related_name='biotime_punches',
        null=True,
        blank=True,
    )

    punch_time = models.DateTimeField()
    punch_state = models.IntegerField(default=PunchState.UNKNOWN, choices=PunchState.choices)

    area_alias = models.CharField(max_length=255, blank=True, default='')
    terminal_alias = models.CharField(max_length=255, blank=True, default='')
    terminal_sn = models.CharField(max_length=255, blank=True, default='')

    # BioTime's own row id. This build ignores `id__gte` and `ordering` as query
    # parameters, so it cannot be used as a server-side cursor - but it is still the
    # right tiebreak for two punches on the same second, and it makes a duplicate
    # traceable back to the source row.
    biotime_id = models.BigIntegerField(null=True, blank=True)

    # When BioTime received the punch, as opposed to when it happened. The gap
    # reaches ~13 hours in practice and is the reason reconciliation exists.
    upload_time = models.DateTimeField(null=True, blank=True)

    source = models.CharField(max_length=20, choices=SOURCE_CHOICES, default=SOURCE_POLL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'BioTime Punch'
        verbose_name_plural = 'BioTime Punches'
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'emp_code', 'punch_time', 'punch_state'],
                name='unique_biotime_punch',
            )
        ]
        indexes = [
            models.Index(fields=['company', 'punch_time'], name='biotime_punch_co_time_idx'),
            models.Index(fields=['employee', 'punch_time'], name='biotime_punch_emp_time_idx'),
            models.Index(fields=['company', 'emp_code', 'punch_time'], name='biotime_punch_code_idx'),
        ]

    def __str__(self):
        return f"{self.emp_code} @ {self.punch_time:%Y-%m-%d %H:%M:%S} ({self.get_punch_state_display()})"


class BiotimeSyncState(models.Model):
    """
    Per-company health and progress of BioTime ingestion.

    Deliberately *not* a correctness cursor. Because the only server-side filter
    BioTime offers is a ``punch_time`` range, and punches can be uploaded up to
    ~13 hours after they happened, a high-water mark on punch_time would advance
    past late arrivals and lose them permanently. The poller therefore re-reads
    overlapping windows and relies on ``BiotimePunch``'s unique constraint. These
    fields exist for observability, alerting, and backoff.
    """

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='biotime_sync_state')

    enabled = models.BooleanField(default=True)

    last_poll_at = models.DateTimeField(null=True, blank=True)
    last_reconcile_at = models.DateTimeField(null=True, blank=True)
    last_sweep_at = models.DateTimeField(null=True, blank=True)

    #: Latest ``punch_time`` ever ingested. Diagnostic only - never used to bound a fetch.
    last_punch_time_seen = models.DateTimeField(null=True, blank=True)
    punches_ingested_total = models.BigIntegerField(default=0)

    last_error = models.TextField(null=True, blank=True)
    last_error_at = models.DateTimeField(null=True, blank=True)
    consecutive_failures = models.IntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'BioTime Sync State'
        verbose_name_plural = 'BioTime Sync States'

    def __str__(self):
        return f"BioTime sync state for {self.company.name}"


class AttendanceRecomputeQueue(models.Model):
    """
    Durable dirty-set of ``(employee, date)`` pairs whose attendance needs rebuilding.

    Ingest decides *what* changed; this table remembers it until the recompute
    actually succeeds. Modelled on the existing ``sync_provider.SyncOutbox``: a row
    that fails to process stays put and is retried, rather than being lost with the
    task that was holding it.
    """

    employee = models.ForeignKey(
        'employee.EmployeeBasicInformation',
        on_delete=models.CASCADE,
        related_name='attendance_recompute_requests',
    )
    date = models.DateField()
    reason = models.CharField(max_length=100, blank=True, default='')

    attempts = models.IntegerField(default=0)
    last_error = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Attendance Recompute Request'
        verbose_name_plural = 'Attendance Recompute Queue'
        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'date'],
                name='unique_attendance_recompute_pair',
            )
        ]
        indexes = [
            models.Index(fields=['created_at'], name='att_recompute_created_idx'),
        ]

    def __str__(self):
        return f"recompute {self.employee_id} on {self.date}"



