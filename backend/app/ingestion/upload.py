from hashlib import sha256
from pathlib import Path, PureWindowsPath
from typing import BinaryIO
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..config import PROJECT_ROOT, Settings
from ..models import Document, Job
from ..workflow.queue import enqueue
from .inspect_file import MIME_TYPES, inspect_file
from .types import ERROR_MESSAGES, IngestionError


class UploadResult(BaseModel):
    filename: str
    status: str
    document_id: UUID | None = None
    job_id: int | None = None
    error_code: str | None = None
    error_message: str | None = None


def upload_file(
    client_filename: str,
    stream: BinaryIO,
    batch_id: UUID,
    settings: Settings,
    sessions: sessionmaker[Session],
) -> UploadResult:
    filename = PureWindowsPath(client_filename).name
    extension = Path(filename).suffix.lower()
    filename = filename[:255]
    target: Path | None = None
    owns_file = False
    keep_file = False
    try:
        if extension not in MIME_TYPES:
            raise IngestionError("UNSUPPORTED_EXTENSION")
        root = (PROJECT_ROOT / settings.upload_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        doc_id = uuid4()
        target = root / f"{doc_id}{extension}"
        digest = sha256()
        size = 0
        with target.open("xb") as output:
            owns_file = True
            while chunk := stream.read(256 * 1024):
                size += len(chunk)
                if size > settings.upload_max_bytes:
                    raise IngestionError("FILE_TOO_LARGE")
                digest.update(chunk)
                output.write(chunk)
        if not size:
            raise IngestionError("EMPTY_FILE")
        page_count = inspect_file(target, extension, settings)
        file_hash = digest.hexdigest()
        try:
            with sessions.begin() as session:
                document = Document(
                    id=doc_id, sha256=file_hash, original_filename=filename,
                    stored_path=str(target), mime_type=MIME_TYPES[extension],
                    extension=extension, size_bytes=size, page_count=page_count, batch_id=batch_id,
                )
                session.add(document)
                session.flush()
                job_id = enqueue(session, document, settings).id
        except IntegrityError:
            with sessions.begin() as session:
                existing_id = session.scalar(select(Document.id).where(Document.sha256 == file_hash))
                if existing_id is None:
                    raise
                existing_job = session.scalar(select(Job.id).where(Job.document_id == existing_id)
                                              .order_by(Job.id.desc()).limit(1))
            return UploadResult(filename=filename, status="duplicate", document_id=existing_id,
                                job_id=existing_job)

        keep_file = True
        return UploadResult(filename=filename, status="queued", document_id=doc_id, job_id=job_id)
    except IngestionError as exc:
        code = exc.code
    except (OSError, SQLAlchemyError):
        code = "STORAGE_ERROR"
    finally:
        if target is not None and owns_file and not keep_file:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                # Return the isolated file error even if local cleanup is unavailable.
                pass

    return UploadResult(filename=filename, status="rejected", error_code=code,
                        error_message=ERROR_MESSAGES[code])
