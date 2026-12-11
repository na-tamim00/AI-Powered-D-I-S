from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import Document, Job, ProcessingEvent
from ..models.base import utc_now


@dataclass(frozen=True)
class Lease:
    job_id: int
    document_id: UUID
    token: str
    reprocess: bool


class LeaseLost(Exception):
    """Another claim owns this job."""


def enqueue(session: Session, document: Document, settings: Settings, *, reprocess: bool = False) -> Job:
    job = Job(type="parse_document", document_id=document.id, max_attempts=settings.worker_max_attempts,
              payload={"reprocess": reprocess})
    document.status = "queued"
    document.error_code = None
    document.error_message = None
    if reprocess:
        document.pages_done = 0
    session.add(job)
    session.flush()
    session.add(ProcessingEvent(document_id=document.id, job_id=job.id, event_type="queued",
                                details={"reprocess": reprocess}))
    return job


def claim_job(sessions: sessionmaker[Session]) -> Lease | None:
    now = utc_now()
    token = uuid4().hex
    eligible = (Job.type == "parse_document", Job.status == "queued", Job.run_after <= now,
                Job.attempts < Job.max_attempts)
    candidate = select(Job.id).where(*eligible).order_by(Job.run_after, Job.id).limit(1).scalar_subquery()
    with sessions.begin() as session:
        row = session.execute(update(Job).where(Job.id == candidate, *eligible)
                              .values(status="running", locked_at=now, locked_by=token,
                                      attempts=Job.attempts + 1)
                              .returning(Job.id, Job.document_id, Job.payload)).one_or_none()
        if row is None:
            return None
        job_id, document_id, payload = row
        document = session.get_one(Document, document_id)
        document.status = "processing"
        document.pages_done = 0
        session.add(ProcessingEvent(document_id=document_id, job_id=job_id, event_type="started"))
        return Lease(job_id, document_id, token, bool(payload.get("reprocess")))


def assert_lease(session: Session, lease: Lease) -> None:
    result = session.execute(update(Job).where(Job.id == lease.job_id, Job.status == "running",
                                              Job.locked_by == lease.token)
                             .values(locked_at=utc_now()))
    if not result.rowcount:
        raise LeaseLost()


def fail_job(session: Session, job: Job, settings: Settings, code: str, *, retry: bool) -> None:
    document = session.get_one(Document, job.document_id)
    rescheduled = retry and job.attempts < job.max_attempts
    job.error = code
    job.locked_at = job.locked_by = None
    job.status = "queued" if rescheduled else "failed"
    if rescheduled:
        delay = min(300, settings.worker_retry_base_seconds * 2 ** max(0, job.attempts - 1))
        job.run_after = utc_now() + timedelta(seconds=delay)
    document.status = job.status
    document.error_code = code
    document.error_message = "Processing stopped. See the error code."
    session.add(ProcessingEvent(
        document_id=job.document_id, job_id=job.id,
        event_type="retry_scheduled" if rescheduled else "failed",
        details={"error_code": code, "attempt": job.attempts},
    ))


def recover_stale(sessions: sessionmaker[Session], settings: Settings) -> int:
    cutoff = utc_now() - timedelta(seconds=settings.worker_stale_seconds)
    with sessions.begin() as session:
        # Acquire the SQLite write lock before selecting records to recover.
        rows = session.scalars(update(Job).where(Job.status == "running",
                                                or_(Job.locked_at.is_(None), Job.locked_at <= cutoff))
                               .values(locked_at=Job.locked_at).returning(Job.id)).all()
        for job_id in rows:
            job = session.get_one(Job, job_id)
            session.add(ProcessingEvent(document_id=job.document_id, job_id=job.id,
                                        event_type="stale_lock_recovered"))
            fail_job(session, job, settings, "STALE_JOB", retry=True)
        return len(rows)
