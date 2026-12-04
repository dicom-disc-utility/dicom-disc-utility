"""DICOM network engine: test connection, search, retrieve and send.

Everything here talks to ONE place, the PACS or gateway named in the
settings, using standard DICOM:

  echo      C-ECHO   is the gateway there and does it know us
  find      C-FIND   search for studies / look a patient up     (outbound)
  send      C-STORE  send an imported disc to the gateway       (outbound)
  retrieve  C-MOVE   ask the gateway to send a study to this PC (INBOUND:
                     this PC listens on local_port while it runs, so the
                     gateway must have this PC registered and the PC's
                     firewall must allow the port)

No keys, tokens or passwords are used or stored. Files on a patient's disc
are never changed: corrections are applied to the copy in memory as it is sent.
"""
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

import pydicom
from pydicom.dataset import Dataset
from pydicom.filewriter import write_file_meta_info
from pydicom.uid import UID
from pynetdicom import AE, ALL_TRANSFER_SYNTAXES, AllStoragePresentationContexts, evt
from pynetdicom.sop_class import (
    StudyRootQueryRetrieveInformationModelFind as FIND,
    StudyRootQueryRetrieveInformationModelMove as MOVE,
    Verification,
)

from .brand import B
PRODUCT = B["product"]
# The only tags that may be corrected before sending (import side only).
EDITABLE = ("PatientID", "PatientName", "PatientBirthDate", "AccessionNumber")
_MAX_CONTEXTS = 120                      # DICOM allows 128 per connection; stay under it
log = logging.getLogger("cdtool.net")

Progress = Callable[[int, int], None]    # (done, total)


class NetError(Exception):
    """A problem worth showing to the person at the desk, in plain words."""


@dataclass
class Conn:
    host: str
    port: int = 104
    gateway_ae: str = B["gateway_ae"]
    local_ae: str = "DISCUTILITY"
    local_port: int = 1004
    timeout: int = 30

    def where(self) -> str:
        return f"{self.gateway_ae} at {self.host}:{self.port}"


# ---------------------------------------------------------------- helpers
def to_da(text: str) -> str:
    """'04/07/1961' or '1961-07-04' or '19610704' -> '19610704' ('' if not a date)."""
    t = (text or "").strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y%m%d")
        except ValueError:
            pass
    return ""


def _ae(conn: Conn) -> AE:
    ae = AE(ae_title=conn.local_ae)
    ae.acse_timeout = ae.network_timeout = conn.timeout
    ae.dimse_timeout = max(conn.timeout, 120)
    return ae


def _connect(ae: AE, conn: Conn):
    log.info("connect: calling %s -> called %s at %s:%s, %d image type(s) offered", conn.local_ae, conn.gateway_ae,
             conn.host, conn.port, len(ae.requested_contexts))
    assoc = ae.associate(conn.host, int(conn.port), ae_title=conn.gateway_ae)
    if assoc.is_established:
        log.info("connect: accepted, %d type(s) agreed", len(assoc.accepted_contexts))
        return assoc
    log.warning("connect: not established (rejected=%s aborted=%s)", assoc.is_rejected, assoc.is_aborted)
    if assoc.is_rejected:
        raise NetError(f"The gateway refused the connection. Check that this computer "
                       f"({conn.local_ae}) is registered on the gateway and the gateway name "
                       f"({conn.gateway_ae}) is right.")
    import socket
    try:                                     # something may be listening there that is not a DICOM gateway
        socket.create_connection((conn.host, int(conn.port)), timeout=4).close()
        listening = True
    except OSError:
        listening = False
    if listening:
        raise NetError(f"Something is listening at {conn.host}:{conn.port}, but it did not answer as a DICOM "
                       f"gateway. It may be a different kind of service (for example an HL7 listener). "
                       f"Check the port.")
    raise NetError(f"No answer from the gateway ({conn.where()}). Check the address, the port "
                   f"and the network.")


def _text(ds: Dataset, tag: str) -> str:
    v = ds.get(tag, "")
    if isinstance(v, (list, pydicom.multival.MultiValue)):
        return "/".join(str(x) for x in v)
    return str(v or "")


def _int(ds: Dataset, tag: str) -> int:
    try:
        return int(ds.get(tag, 0) or 0)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- echo
def echo(conn: Conn) -> None:
    """Raises NetError unless the gateway answers a C-ECHO."""
    ae = _ae(conn)
    ae.add_requested_context(Verification)
    assoc = _connect(ae, conn)
    try:
        status = assoc.send_c_echo()
        if not status or status.Status != 0x0000:
            raise NetError("The gateway connected but did not answer the test.")
    finally:
        assoc.release()


# ---------------------------------------------------------------- find
def find_studies(conn: Conn, name: str = "", patient_id: str = "", accession: str = "",
                 study_date: str = "", birth_date: str = "", limit: int = 200) -> list[dict]:
    """Study-level search. study_date is 'YYYYMMDD' or a range 'YYYYMMDD-YYYYMMDD'."""
    if not any((name.strip(), patient_id.strip(), accession.strip(), study_date.strip())):
        raise NetError("Enter a patient name, patient ID, accession number or date to search.")
    q = Dataset()
    q.QueryRetrieveLevel = "STUDY"
    name = name.strip().replace(" ", "^")
    q.PatientName = f"*{name}*" if name else ""
    q.PatientID = patient_id.strip()
    q.AccessionNumber = accession.strip()
    q.StudyDate = study_date.strip()
    q.PatientBirthDate = birth_date.strip()
    for tag in ("StudyInstanceUID", "StudyDescription", "ModalitiesInStudy",
                "NumberOfStudyRelatedSeries", "NumberOfStudyRelatedInstances"):
        setattr(q, tag, "")
    ae = _ae(conn)
    ae.add_requested_context(FIND)
    assoc = _connect(ae, conn)
    out: list[dict] = []
    try:
        for status, ident in assoc.send_c_find(q, FIND):
            if status is None:
                raise NetError("The gateway stopped answering during the search.")
            if status.Status in (0xFF00, 0xFF01) and ident is not None:
                out.append({
                    "study_uid": _text(ident, "StudyInstanceUID"),
                    "patient_name_raw": _text(ident, "PatientName"),
                    "patient_name": _text(ident, "PatientName").replace("^", " ").strip(),
                    "patient_id": _text(ident, "PatientID"),
                    "birth_date": _text(ident, "PatientBirthDate"),
                    "study_date": _text(ident, "StudyDate"),
                    "description": _text(ident, "StudyDescription"),
                    "accession": _text(ident, "AccessionNumber"),
                    "modality": _text(ident, "ModalitiesInStudy"),
                    "series": _int(ident, "NumberOfStudyRelatedSeries"),
                    "images": _int(ident, "NumberOfStudyRelatedInstances"),
                })
                if len(out) >= limit:
                    assoc.send_c_cancel(1, FIND)
                    break
            elif status.Status not in (0x0000, 0xFE00):
                raise NetError(f"The gateway could not run the search (code {status.Status:04X}).")
    finally:
        assoc.release()
    log.info("search: %d stud(ies) found", len(out))
    return [s for s in out if s["study_uid"]]


def find_patients(conn: Conn, name: str = "", birth_date: str = "", patient_id: str = "") -> list[dict]:
    """Patients the gateway knows, worked out from their studies (one row per patient ID)."""
    seen: dict[str, dict] = {}
    for s in find_studies(conn, name=name, patient_id=patient_id, birth_date=birth_date,
                          study_date="" if (name or patient_id) else "19000101-"):
        p = seen.setdefault(s["patient_id"], {
            "id": s["patient_id"], "name": s["patient_name"], "name_raw": s["patient_name_raw"],
            "birth_date": s["birth_date"], "studies": 0, "latest": ""})
        p["studies"] += 1
        p["latest"] = max(p["latest"], s["study_date"])
    return sorted(seen.values(), key=lambda p: (p["name"], p["id"]))


# ---------------------------------------------------------------- retrieve
def retrieve(conn: Conn, study_uids: Iterable[str], dest: str | Path,
             on_progress: Progress | None = None, expected: int = 0) -> dict:
    """C-MOVE each study to this PC and save what arrives into dest.

    Returns {"received": n, "failed": n, "problems": [..]}. dest then holds plain
    DICOM files that ingest() can read like any downloaded exam.
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    got = {"n": 0}

    def on_store(event):
        try:
            sop = str(event.request.AffectedSOPInstanceUID)
            with open(dest / f"{sop}.dcm", "wb") as f:      # written as received, never re-encoded
                f.write(b"\x00" * 128 + b"DICM")
                write_file_meta_info(f, event.file_meta)
                f.write(event.request.DataSet.getvalue())
            got["n"] += 1
            if on_progress:
                on_progress(got["n"], expected)
            return 0x0000
        except OSError:
            return 0xA700                                   # out of resources (disk)

    ae = _ae(conn)
    for cx in AllStoragePresentationContexts:
        ae.add_supported_context(cx.abstract_syntax, ALL_TRANSFER_SYNTAXES)
    ae.add_requested_context(MOVE)
    try:
        server = ae.start_server(("0.0.0.0", int(conn.local_port)), block=False,
                                 evt_handlers=[(evt.EVT_C_STORE, on_store)])
    except OSError as exc:
        raise NetError(f"This computer could not listen on port {conn.local_port} "
                       f"({exc.strerror or exc}). Another program may be using it.") from exc
    failed, problems = 0, []
    try:
        assoc = _connect(ae, conn)
        try:
            for uid in study_uids:
                q = Dataset()
                q.QueryRetrieveLevel = "STUDY"
                q.StudyInstanceUID = uid
                last = None
                for status, _ in assoc.send_c_move(q, conn.local_ae, MOVE):
                    if status is None:
                        raise NetError("The gateway stopped answering during the retrieve.")
                    last = status
                code = last.Status if last is not None else 0xC000
                failed += int(getattr(last, "NumberOfFailedSuboperations", 0) or 0)
                log.info("retrieve study %s -> status %04X, %d received so far", uid, code, got["n"])
                if code == 0xA801:
                    raise NetError(f"The gateway does not know this computer as {conn.local_ae}. "
                                   f"It must be registered on the gateway with this address and "
                                   f"port {conn.local_port}.")
                if code not in (0x0000, 0xB000):
                    problems.append(f"Study {uid}: the gateway reported code {code:04X}")
        finally:
            assoc.release()
    finally:
        server.shutdown()
    log.info("retrieve done: %d received, %d failed, problems: %s", got["n"], failed, problems or "none")
    if not got["n"] and not problems:
        problems.append("The gateway accepted the request but nothing arrived. Check that this "
                        f"computer's firewall allows port {conn.local_port}.")
    return {"received": got["n"], "failed": failed, "problems": problems}


# ---------------------------------------------------------------- send
def relabel(ds: Dataset, changes: dict[str, str]) -> list[str]:
    """Apply corrections to ds in memory. Returns the names of the tags that changed.

    The values being replaced are kept inside the image itself, in the standard
    Original Attributes Sequence, so the receiving system can always see what
    the disc said.
    """
    old = Dataset()
    changed = []
    for tag in EDITABLE:
        new = changes.get(tag)
        if new is None or str(new) == "":
            continue
        cur = ds.get(tag, None)
        if str(cur if cur is not None else "") == str(new):
            continue
        if cur is not None:
            old[tag] = copy.deepcopy(ds[tag])       # a copy: the element itself is about to change
        setattr(ds, tag, new)
        changed.append(tag)
    if changed:
        item = Dataset()
        item.ModifiedAttributesSequence = [old]
        item.AttributeModificationDateTime = datetime.now().strftime("%Y%m%d%H%M%S")
        item.ModifyingSystem = PRODUCT
        item.SourceOfPreviousValues = "Patient disc"
        item.ReasonForTheAttributeModification = "COERCE"
        ds.OriginalAttributesSequence = list(ds.get("OriginalAttributesSequence", [])) + [item]
    return changed


def _peek(path: Path) -> tuple[str, str]:
    ds = pydicom.dcmread(path, stop_before_pixels=True, specific_tags=["SOPClassUID"])
    return str(ds.SOPClassUID), str(ds.file_meta.TransferSyntaxUID)


def send(conn: Conn, files: list[tuple[str | Path, dict[str, str]]],
         on_progress: Progress | None = None) -> dict:
    """C-STORE every file to the gateway. files = [(path, corrections), ...].

    Returns {"sent": n, "failed": [(file, reason)], "changed": n}.
    """
    files = [(Path(p), c or {}) for p, c in files]
    if not files:
        raise NetError("Nothing was selected to send.")
    kinds = [_peek(p) for p, _ in files]
    # one connection can only carry so many image types, so group the files into batches
    batches, cur, cur_kinds = [], [], set()
    for entry, kind in zip(files, kinds):
        if kind not in cur_kinds and len(cur_kinds) >= _MAX_CONTEXTS:
            batches.append((cur, cur_kinds))
            cur, cur_kinds = [], set()
        cur.append(entry)
        cur_kinds.add(kind)
    batches.append((cur, cur_kinds))

    sent = changed = done = 0
    failed: list[tuple[str, str]] = []
    for batch, batch_kinds in batches:
        ae = _ae(conn)
        for sop_class, ts in sorted(batch_kinds):
            ae.add_requested_context(sop_class, ts)
        assoc = _connect(ae, conn)
        try:
            for path, changes in batch:
                done += 1
                try:
                    ds = pydicom.dcmread(path)
                    n = len(relabel(ds, changes))
                    status = assoc.send_c_store(ds)
                    code = status.Status if status else None
                    if code is None:
                        raise NetError("no answer from the gateway")
                    log.debug("send %s: patient %s accession %s study %s sop %s -> status %04X (%d tag(s) changed)",
                              path.name, ds.get("PatientID", ""), ds.get("AccessionNumber", ""),
                              ds.get("StudyInstanceUID", ""), ds.get("SOPInstanceUID", ""), code, n)
                    if code == 0x0000 or (code & 0xF000) == 0xB000:      # success or warning
                        sent += 1
                        changed += 1 if n else 0
                    else:
                        failed.append((path.name, f"the gateway refused it (code {code:04X})"))
                except ValueError:
                    ts = UID(str(pydicom.dcmread(path, stop_before_pixels=True).file_meta.TransferSyntaxUID))
                    failed.append((path.name, f"the gateway does not accept this image format ({ts.name})"))
                except NetError as exc:
                    failed.append((path.name, str(exc)))
                except Exception as exc:
                    failed.append((path.name, f"{type(exc).__name__}: {exc}"))
                if on_progress:
                    on_progress(done, len(files))
                if not assoc.is_established:
                    failed.extend((p.name, "the connection to the gateway was lost")
                                  for p, _ in batch[batch.index((path, changes)) + 1:])
                    done = sum(len(b) for b, _ in batches[:batches.index((batch, batch_kinds)) + 1])
                    break
        finally:
            if assoc.is_established:
                assoc.release()
    log.info("send done: %d sent, %d failed, %d relabelled, %d batch(es)", sent, len(failed), changed, len(batches))
    for f, why in failed:
        log.warning("send failed: %s - %s", f, why)
    return {"sent": sent, "failed": failed, "changed": changed}
