import hashlib
import json
import uuid

from django.db import models

# Create your models here.


def payload_digest(payload):
    """sha256 of ``payload`` in canonical form: equal payloads, equal digests."""
    canonical = json.dumps(payload, sort_keys=True, default=str, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

class EmployeeMigrationProxy(models.Model):
    class Meta:
        managed = False
        verbose_name = "KGeCom Employee Migration"
        verbose_name_plural = "KGeCom Employee Migrations"
        app_label = 'sync_provider'


class SyncOutbox(models.Model):
    """
    Transactional outbox for HRM -> ERP real-time push.

    Every create/update/delete of a synced entity records a row here *inside the
    same DB transaction as the business change* (so it is atomic — the event can
    never be lost if the change committed). A Celery task then delivers each row
    to the ERP webhook out-of-band, with retry/backoff. Rows that exhaust their
    retries are left in ``failed`` state and act as the dead-letter queue that an
    operator can re-deliver from the Django admin.
    """

    STATUS_PENDING = 'pending'
    STATUS_DELIVERED = 'delivered'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending'),
        (STATUS_DELIVERED, 'Delivered'),
        (STATUS_FAILED, 'Failed (dead-letter)'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # What changed
    entity_type = models.CharField(max_length=50)
    entity_id = models.CharField(max_length=100)
    action = models.CharField(max_length=20)  # created / updated / deleted

    # The full webhook envelope data (already serialized) that ERP will receive.
    payload = models.JSONField()
    # Digest of ``payload``: a save that changes nothing ERP receives is not re-sent,
    # and delivery only marks the version it actually sent as delivered.
    payload_hash = models.CharField(max_length=64, blank=True, default='')

    # Delivery state
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    attempts = models.IntegerField(default=0)
    max_attempts = models.IntegerField(default=5)
    last_error = models.TextField(blank=True, null=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    delivered_at = models.DateTimeField(blank=True, null=True)
    next_retry_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        verbose_name = 'Sync Outbox Event'
        verbose_name_plural = 'Sync Outbox Events'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['entity_type', 'entity_id']),
            # Every synced save reads the entity's latest event to dedupe against it.
            models.Index(fields=['entity_type', 'entity_id', '-created_at'],
                         name='sync_outbox_entity_latest_idx'),
        ]

    def __str__(self):
        return f"{self.entity_type}:{self.entity_id} {self.action} [{self.status}]"


class IntegrationIdentity(models.Model):
    """
    Which database this is, and which database on the other side it talks to.

    HRM and ERP each hold half of every payroll voucher: ERP the journal entry, HRM the
    reference to it. That only means anything while both halves live in a matching pair of
    databases. Nothing used to check that, so a test HRM pointed at the wrong ERP (or a
    database restored on its own) quietly wrote voucher references to entries the paired
    ERP never had - the run 298/300 drift on true_test.

    One row per database, created on first use. ``instance_id`` travels in the
    ``X-Nexora-Instance`` header of every payroll accounting call; the first peer seen is
    remembered in ``paired_peer_id`` and any other peer is refused. A database copied with
    this row keeps its identity, so restoring both sides from one snapshot stays paired and
    restoring one alone is caught on its first call. ``manage.py nexora_pairing --reset``
    clears the pairing once the two sides have been reconciled.
    """

    SINGLETON_PK = 1

    instance_id = models.UUIDField(default=uuid.uuid4, editable=False)
    paired_peer_id = models.CharField(max_length=64, blank=True, default='')
    paired_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Integration Identity'
        verbose_name_plural = 'Integration Identity'

    def __str__(self):
        return f"{self.instance_id} <-> {self.paired_peer_id or 'unpaired'}"

    @classmethod
    def current(cls):
        identity, _ = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return identity
