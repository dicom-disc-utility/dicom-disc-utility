"""A stand-in gateway for the bench. NOT part of the product.

Answers test (C-ECHO), search (C-FIND), retrieve (C-MOVE) and receive (C-STORE)
from a folder of DICOM files, so the Disc Utility can be exercised with no real
gateway and no patient data.

  py tests/fake_gateway.py --port 11112 --ae PACS ^
       --known DISCUTILITY=127.0.0.1:1004 --data C:\\temp\\testdicom --inbox C:\\temp\\gateway_inbox

--data   folder of DICOM files it serves (default: pydicom's built-in samples)
--inbox  folder where anything sent to it is saved
--known  a workstation it will send to, as NAME=address:port (repeatable)
"""
from __future__ import annotations

import argparse
import fnmatch
import time
from pathlib import Path

import pydicom
from pydicom.dataset import Dataset
from pynetdicom import AE, ALL_TRANSFER_SYNTAXES, AllStoragePresentationContexts, build_context, evt
from pynetdicom.sop_class import (
    StudyRootQueryRetrieveInformationModelFind as FIND,
    StudyRootQueryRetrieveInformationModelMove as MOVE,
    Verification,
)


def _sample_files() -> list[Path]:
    from pydicom.data import get_testdata_file
    return [Path(get_testdata_file(n)) for n in ("CT_small.dcm", "MR_small.dcm")]


class FakeGateway:
    def __init__(self, ae_title="PACS", port=11112, data: Path | None = None,
                 inbox: Path | None = None, known: dict | None = None):
        self.ae_title, self.port = ae_title, port
        self.inbox = inbox
        self.known = known or {}
        self.received: list[Dataset] = []
        files = sorted(p for p in data.rglob("*") if p.is_file()) if data else _sample_files()
        self.items = []
        for p in files:
            try:
                self.items.append((p, pydicom.dcmread(p, stop_before_pixels=True)))
            except Exception:
                pass
        self.server = None

    # -- handlers
    def _find(self, event):
        q = event.identifier
        studies = {}
        for _, ds in self.items:
            studies.setdefault(str(ds.StudyInstanceUID), []).append(ds)
        for uid, group in studies.items():
            a = group[0]
            if not self._match(q, a):
                continue
            r = Dataset()
            r.QueryRetrieveLevel = "STUDY"
            r.RetrieveAETitle = self.ae_title
            for tag in ("PatientName", "PatientID", "PatientBirthDate", "StudyDate",
                        "StudyDescription", "AccessionNumber", "StudyInstanceUID"):
                setattr(r, tag, a.get(tag, ""))
            r.ModalitiesInStudy = sorted({str(d.get("Modality", "")) for d in group})
            r.NumberOfStudyRelatedSeries = len({str(d.SeriesInstanceUID) for d in group})
            r.NumberOfStudyRelatedInstances = len(group)
            yield 0xFF00, r

    @staticmethod
    def _match(q, a) -> bool:
        for tag in ("PatientName", "PatientID", "AccessionNumber", "StudyInstanceUID"):
            want = str(q.get(tag, "") or "")
            if want and not fnmatch.fnmatchcase(str(a.get(tag, "")).upper(), want.upper()):
                return False
        for tag in ("StudyDate", "PatientBirthDate"):
            want, have = str(q.get(tag, "") or ""), str(a.get(tag, "") or "")
            if want:
                lo, _, hi = want.partition("-") if "-" in want else (want, "", want)
                if not ((not lo or have >= lo) and (not hi or have <= hi)):
                    return False
        return True

    def _move(self, event):
        dest = str(event.move_destination).strip()
        if dest not in self.known:
            yield None, None                                   # -> A801 move destination unknown
            return
        uid = str(event.identifier.get("StudyInstanceUID", ""))
        hits = [p for p, ds in self.items if str(ds.StudyInstanceUID) == uid]
        full = [pydicom.dcmread(p) for p in hits]
        cxs = {(str(d.SOPClassUID), str(d.file_meta.TransferSyntaxUID)) for d in full}
        yield (*self.known[dest], {"contexts": [build_context(a, t) for a, t in sorted(cxs)]})
        yield len(full)
        for ds in full:
            if event.is_cancelled:
                yield 0xFE00, None
                return
            yield 0xFF00, ds

    def _store(self, event):
        ds = event.dataset
        ds.file_meta = event.file_meta
        self.received.append(ds)
        if self.inbox:
            self.inbox.mkdir(parents=True, exist_ok=True)
            ds.save_as(self.inbox / f"{ds.SOPInstanceUID}.dcm", enforce_file_format=True)
        return 0x0000

    # -- life cycle
    def start(self):
        ae = AE(ae_title=self.ae_title)
        ae.add_supported_context(Verification)
        ae.add_supported_context(FIND)
        ae.add_supported_context(MOVE)
        for cx in AllStoragePresentationContexts:
            ae.add_supported_context(cx.abstract_syntax, ALL_TRANSFER_SYNTAXES)
        self.server = ae.start_server(("0.0.0.0", self.port), block=False, evt_handlers=[
            (evt.EVT_C_FIND, self._find), (evt.EVT_C_MOVE, self._move), (evt.EVT_C_STORE, self._store)])
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ae", default="PACS")
    ap.add_argument("--port", type=int, default=11112)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--inbox", type=Path)
    ap.add_argument("--known", action="append", default=[], metavar="NAME=address:port")
    a = ap.parse_args()
    known = {}
    for k in a.known:
        name, _, addr = k.partition("=")
        host, _, port = addr.rpartition(":")
        known[name] = (host, int(port))
    gw = FakeGateway(a.ae, a.port, a.data, a.inbox, known).start()
    print(f"Fake gateway {a.ae} listening on port {a.port} with {len(gw.items)} images. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        gw.stop()
