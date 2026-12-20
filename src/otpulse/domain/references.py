"""Short references people use to cite records: EVT-12, DET-3, COR-7, IMP-2."""

from __future__ import annotations


def event_ref(event_id: int) -> str:
    return f"EVT-{event_id}"


def detection_ref(detection_id: int) -> str:
    return f"DET-{detection_id}"


def correlation_ref(correlation_id: int) -> str:
    return f"COR-{correlation_id}"


def import_ref(job_id: int) -> str:
    return f"IMP-{job_id}"
