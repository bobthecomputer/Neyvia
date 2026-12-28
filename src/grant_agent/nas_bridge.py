from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .plain_names import plain_file, plain_name, same_text


BRIDGE_SCHEMA = "fluxio.nas_bridge.v1"
MESSAGE_SCHEMA = "fluxio.nas_message.v1"
TRANSFER_SCHEMA = "fluxio.nas_transfer.v1"
DEFAULT_CHUNK_BYTES = 8 * 1024 * 1024
_BLOB_LOCKS = tuple(threading.RLock() for _ in range(64))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_name(value: object, fallback: str = "item") -> str:
    return plain_name(value, _letters, fallback=fallback, limit=120)


def _letters(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip(".-")[:120]


def _for_another(path: Path, recipient: object) -> bool:
    """Whether this message, found under the name another computer shares with this one, says that it is for the other."""
    try:
        to = json.loads(path.read_text(encoding="utf-8")).get("to")
    except (OSError, ValueError, AttributeError):
        return False  # receiving it says what is wrong with it
    return isinstance(to, str) and same_text(to) != same_text(recipient)


def _sha256(path: Path, chunk_bytes: int = DEFAULT_CHUNK_BYTES) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_bytes):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


@dataclass
class TransferReceipt:
    transfer_id: str
    source: str
    destination: str
    sha256: str
    size_bytes: int
    bytes_transferred: int
    reused_bytes: int
    resumed_from_bytes: int
    duration_ms: int
    throughput_mbps: float
    status: str
    transport: str = "buffered_smb"
    schema: str = TRANSFER_SCHEMA
    created_at: str = field(default_factory=_utc_now)


class NasBridge:
    """Content-addressed message and attachment exchange for a mounted NAS root.

    The protocol keeps large payloads out of JSON envelopes, resumes interrupted
    writes from a partial file, and transfers a given SHA-256 blob only once.
    """

    def __init__(self, local_root: str | Path, nas_root: str | Path) -> None:
        self.local_root = Path(local_root).expanduser().resolve()
        self.nas_root = Path(nas_root).expanduser().resolve()
        self.bridge_root = self.nas_root / ".agent_control" / "neyvia_bridge"
        self.blob_root = self.bridge_root / "blobs" / "sha256"
        self.message_root = self.bridge_root / "messages"
        self.receipt_root = self.bridge_root / "receipts"

    @property
    def available(self) -> bool:
        from .nas_transfer import nas_connected
        return self.nas_root.is_dir() and nas_connected(self.nas_root)

    def _require_nas(self) -> None:
        if not self.available:
            raise RuntimeError(f"The NAS is not connected: {self.nas_root}. Connect it, then try again.")

    def status(self) -> dict[str, Any]:
        return {
            "schema": BRIDGE_SCHEMA,
            "available": self.available,
            "localRoot": str(self.local_root),
            "nasRoot": str(self.nas_root),
            "bridgeRoot": str(self.bridge_root),
            "transport": "mounted-filesystem",
            "features": [
                "sha256_deduplication",
                "resumable_partial_writes",
                "atomic_message_envelopes",
                "parallel_attachment_uploads",
                "verified_receive",
            ],
        }

    def _blob_path(self, digest: str) -> Path:
        return self.blob_root / digest[:2] / digest[2:4] / digest

    @staticmethod
    def _blob_metadata_path(blob_path: Path) -> Path:
        return Path(f"{blob_path}.meta.json")

    def _existing_blob_is_valid(self, blob_path: Path, digest: str, size_bytes: int) -> bool:
        # Always the bytes themselves: the note beside a blob still names the right checksum after the blob was damaged,
        # and sending that file again then failed every time.
        return blob_path.is_file() and blob_path.stat().st_size == size_bytes and _sha256(blob_path) == digest

    def _copy_resumable(self, source: Path, destination: Path, digest: str) -> TransferReceipt:
        # Independent bridge instances and attachment workers share the same
        # content-addressed partial. Keep copy, admission and metadata in one
        # lease; a process exit releases the OS guard while retaining the prefix.
        from .harness_jobs import _exclusive_job_lock
        destination.parent.mkdir(parents=True, exist_ok=True)
        shard = zlib.crc32(os.path.normcase(str(destination.resolve())).encode("utf-8")) % len(_BLOB_LOCKS)
        with _BLOB_LOCKS[shard], _exclusive_job_lock(destination, timeout_seconds=120):
            return self._copy_resumable_locked(source, destination, digest)

    def _copy_resumable_locked(self, source: Path, destination: Path, digest: str) -> TransferReceipt:
        started = time.perf_counter()
        transfer_id = f"transfer_{uuid.uuid4().hex[:12]}"
        size_bytes = source.stat().st_size
        destination.parent.mkdir(parents=True, exist_ok=True)

        if self._existing_blob_is_valid(destination, digest, size_bytes):
            return TransferReceipt(
                transfer_id=transfer_id,
                source=str(source),
                destination=str(destination),
                sha256=digest,
                size_bytes=size_bytes,
                bytes_transferred=0,
                reused_bytes=size_bytes,
                resumed_from_bytes=size_bytes,
                duration_ms=max(1, int((time.perf_counter() - started) * 1000)),
                throughput_mbps=0.0,
                status="deduplicated",
            )

        partial = destination.with_suffix(".partial")
        while True:
            resumed_from = partial.stat().st_size if partial.is_file() else 0
            if resumed_from > size_bytes:
                partial.unlink()
                resumed_from = 0

            mode = "ab" if resumed_from else "wb"
            with source.open("rb") as source_handle, partial.open(mode) as destination_handle:
                source_handle.seek(resumed_from)
                while chunk := source_handle.read(DEFAULT_CHUNK_BYTES):
                    destination_handle.write(chunk)
                destination_handle.flush()
                os.fsync(destination_handle.fileno())

            if partial.stat().st_size != size_bytes:
                raise RuntimeError(
                    f"NAS transfer stopped at {partial.stat().st_size} of {size_bytes} bytes; partial data was kept for resume."
                )
            if _sha256(partial) == digest:
                break
            # A damaged beginning can never become this file: it goes, and the file is copied once from the start.
            partial.unlink()
            if not resumed_from:
                raise RuntimeError(
                    f"NAS transfer checksum mismatch: {source.name} changed while it was copied, or the copy was damaged. "
                    "Send it again."
                )

        os.replace(partial, destination)
        _atomic_json(
            self._blob_metadata_path(destination),
            {
                "schema": TRANSFER_SCHEMA,
                "sha256": digest,
                "sizeBytes": size_bytes,
                "verifiedAt": _utc_now(),
            },
        )
        elapsed = max(time.perf_counter() - started, 0.000001)
        bytes_transferred = max(size_bytes - resumed_from, 0)
        return TransferReceipt(
            transfer_id=transfer_id,
            source=str(source),
            destination=str(destination),
            sha256=digest,
            size_bytes=size_bytes,
            bytes_transferred=bytes_transferred,
            reused_bytes=0,
            resumed_from_bytes=resumed_from,
            duration_ms=max(1, int(elapsed * 1000)),
            throughput_mbps=round((bytes_transferred * 8 / 1_000_000) / elapsed, 2),
            status="completed",
        )

    def send_file(self, source: str | Path) -> dict[str, Any]:
        source_path = Path(source).expanduser().resolve()
        if not source_path.is_file():
            raise FileNotFoundError(f"Attachment does not exist: {source_path}")
        self._require_nas()
        digest = _sha256(source_path)
        receipt = self._copy_resumable(source_path, self._blob_path(digest), digest)
        receipt_path = self.receipt_root / f"{receipt.transfer_id}.json"
        receipt_payload = asdict(receipt)
        receipt_payload["receiptPath"] = str(receipt_path)
        _atomic_json(receipt_path, receipt_payload)
        return {
            "name": source_path.name,
            "sha256": digest,
            "sizeBytes": source_path.stat().st_size,
            "blobPath": str(self._blob_path(digest)),
            "transfer": receipt_payload,
        }

    def send_message(
        self,
        *,
        sender: str,
        recipient: str,
        message: str,
        attachments: Iterable[str | Path] = (),
    ) -> dict[str, Any]:
        self._require_nas()
        sender_id = _safe_name(str(sender or "").strip() or "local", "computer")
        recipient_id = _safe_name(str(recipient or "").strip() or "nas", "computer")
        attachment_paths = [Path(item).expanduser().resolve() for item in attachments]
        with ThreadPoolExecutor(max_workers=min(4, max(1, len(attachment_paths)))) as pool:
            uploaded = list(pool.map(self.send_file, attachment_paths)) if attachment_paths else []

        message_id = f"msg_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        envelope = {
            "schema": MESSAGE_SCHEMA,
            "messageId": message_id,
            "sender": sender_id,
            "recipient": recipient_id,
            "to": str(recipient or "").strip() or "nas",
            "message": str(message or "").strip(),
            "attachments": uploaded,
            "createdAt": _utc_now(),
        }
        inbox_path = self.message_root / "inbox" / recipient_id / f"{message_id}.json"
        outbox_path = self.message_root / "outbox" / sender_id / f"{message_id}.json"
        _atomic_json(inbox_path, envelope)
        _atomic_json(outbox_path, envelope)
        return {
            **envelope,
            "inboxPath": str(inbox_path),
            "outboxPath": str(outbox_path),
            "transferredBytes": sum(int(item["transfer"]["bytes_transferred"]) for item in uploaded),
            "reusedBytes": sum(int(item["transfer"]["reused_bytes"]) for item in uploaded),
        }

    @staticmethod
    def _save_received(blob: Path, output_root: Path, name: str, digest: str) -> TransferReceipt:
        """Put one attachment in the person's folder. A file already there is never replaced: the same bytes are
        reused, anything else keeps its place and the attachment becomes "name (2)"."""
        started = time.perf_counter()
        size_bytes = blob.stat().st_size
        stem, suffix = Path(name).stem, Path(name).suffix

        def receipt(destination: Path, copied: int, status: str) -> TransferReceipt:
            elapsed = max(time.perf_counter() - started, 0.000001)
            return TransferReceipt(
                transfer_id=f"transfer_{uuid.uuid4().hex[:12]}", source=str(blob), destination=str(destination),
                sha256=digest, size_bytes=size_bytes, bytes_transferred=copied, reused_bytes=size_bytes - copied,
                resumed_from_bytes=0, duration_ms=max(1, int(elapsed * 1000)),
                throughput_mbps=round((copied * 8 / 1_000_000) / elapsed, 2), status=status)

        temporary = output_root / f".{uuid.uuid4().hex}.neyvia-partial"
        number, checked = 1, False
        try:
            while True:
                destination = output_root / (name if number == 1 else f"{stem} ({number}){suffix}")
                if os.path.lexists(destination):
                    if (destination.is_file() and destination.stat().st_size == size_bytes
                            and _sha256(destination) == digest):
                        return receipt(destination, 0, "deduplicated")
                    number += 1
                    continue
                if not checked:
                    with blob.open("rb") as reader, temporary.open("xb") as writer:
                        while chunk := reader.read(DEFAULT_CHUNK_BYTES):
                            writer.write(chunk)
                        writer.flush()
                        os.fsync(writer.fileno())
                    if _sha256(temporary) != digest:
                        raise RuntimeError(f"{name} arrived damaged from the NAS and was not saved. Ask for it to be sent again.")
                    checked = True
                try:
                    destination.open("xb").close()  # take the name, so a second reader cannot take it too
                except FileExistsError:
                    continue
                try:
                    os.replace(temporary, destination)
                except OSError:
                    destination.unlink(missing_ok=True)
                    raise
                return receipt(destination, size_bytes, "completed")
        finally:
            temporary.unlink(missing_ok=True)

    def receive_messages(
        self,
        *,
        recipient: str,
        output_dir: str | Path,
        limit: int = 20,
        acknowledge: bool = False,
    ) -> dict[str, Any]:
        self._require_nas()
        recipient_id = _safe_name(str(recipient or "").strip() or "local", "computer")
        # A name that is not in plain letters used to lose them, and another computer may still send to that folder.
        boxes = dict.fromkeys([_letters(str(recipient or "")), recipient_id])
        inboxes = [self.message_root / "inbox" / box for box in boxes if box]
        acks = self.message_root / "acks"
        output_root = Path(output_dir).expanduser().resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        # An acknowledged message was handed over and is not repeated, so the ones after it get their turn.
        # (macOS leaves "._name" side files on some network drives; they are not messages.)
        waiting = [path for inbox in inboxes for path in sorted(inbox.glob("*.json"))
                   if not path.name.startswith(".") and not (acks / inbox.name / path.name).is_file()
                   and (inbox.name == recipient_id or not _for_another(path, recipient))]
        messages: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        failure: Exception | None = None
        for envelope_path in waiting:
            if len(messages) >= max(1, int(limit)):
                break
            try:
                envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
                if not isinstance(envelope, dict) or not isinstance(envelope.get("messageId"), str):
                    raise ValueError("this is not a complete Neyvia message")
                # Half an emoji from another program cannot be passed on as UTF-8; the answer failed after the acknowledgement.
                envelope = json.loads(json.dumps(envelope, ensure_ascii=False).encode("utf-8", "replace"))
                materialized: list[dict[str, Any]] = []
                for attachment in envelope.get("attachments", []):
                    digest = str(attachment.get("sha256") or "")
                    name = plain_file(attachment.get("name"), _letters, fallback=digest[:12] or "attachment", limit=120)
                    receipt = self._save_received(self._blob_path(digest), output_root, name, digest)
                    materialized.append({"name": name, "path": receipt.destination, "transfer": asdict(receipt)})
                envelope["receivedAttachments"] = materialized
                envelope["envelopePath"] = str(envelope_path)
                if acknowledge:
                    ack_path = acks / envelope_path.parent.name / envelope_path.name
                    _atomic_json(
                        ack_path,
                        {
                            "schema": MESSAGE_SCHEMA,
                            "messageId": envelope.get("messageId"),
                            "recipient": recipient_id,
                            "acknowledgedAt": _utc_now(),
                        },
                    )
                    envelope["ackPath"] = str(ack_path)
            except (OSError, ValueError, RuntimeError, AttributeError, TypeError) as exc:
                # A damaged message stays in the mailbox, is named, and does not hold back the ones after it. What was
                # received so far is still returned: an acknowledged message would not come again.
                failure = failure or exc
                failed.append({"envelopePath": str(envelope_path), "error": str(exc)})
                if isinstance(exc, OSError) and not isinstance(exc, (FileNotFoundError, IsADirectoryError, PermissionError)):
                    break  # the disk or the network, not this one message
                continue
            messages.append(envelope)
        if failure is not None and not messages:
            if isinstance(failure, OSError):
                raise failure  # it names the file
            raise RuntimeError(f"{Path(failed[0]['envelopePath']).name} could not be received: {failure}") from failure
        result: dict[str, Any] = {"schema": MESSAGE_SCHEMA, "recipient": recipient_id, "messages": messages,
                                  "remaining": len(waiting) - len(messages)}
        if failed:
            result["failed"] = failed
        if messages and not acknowledge:
            result["next"] = "These messages come again until they are received with acknowledge=true."
        elif result["remaining"] > len(failed):
            result["next"] = "More messages are waiting. Receive again to get them."
        return result


def configured_nas_root(root: str | Path, explicit: str | Path | None = None) -> Path | None:
    from .caller_paths import on_other_server
    from .nas_transfer import _read_cowork_config, named_nas_shares
    root_path = Path(root).expanduser().resolve()
    if explicit and on_other_server(explicit, lambda: [root_path, *named_nas_shares()], windows=os.name == "nt"):
        explicit = None  # only looking at it would sign in to a server nobody named
    named = str(_read_cowork_config().get("target_root") or "").strip() if os.name == "nt" else ""
    mounted_project = Path(named) / root_path.name if named else None
    candidates = [
        explicit,
        os.environ.get("NEYVIA_NAS_ROOT"),
        os.environ.get("FLUXIO_NAS_ROOT"),
        mounted_project,
    ]
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if path.exists() and path.is_dir():
            return path.resolve()
    return None


from .proofs_d_runtime import checked as _checked
NasBridge._copy_resumable = _checked("d.runtime.bridge.bytes", NasBridge._copy_resumable)
NasBridge.send_message = _checked("d.runtime.bridge.envelope", NasBridge.send_message)
NasBridge.receive_messages = _checked("d.runtime.bridge.receive", NasBridge.receive_messages)
