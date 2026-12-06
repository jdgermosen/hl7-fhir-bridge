"""Apply a mapped update to the stored resource.

Messages can arrive late or out of order: an interface engine retries, a queue backs up, or a
discharge (A03) is sent before the admit (A01) it belongs to. Two rules keep the stored data right:

1. Newer wins. An update from a message *older* than the stored data never overwrites or removes
   anything. It can only fill in elements that are still missing (a late A01 can still supply the
   admit time of an encounter first seen through its A03).
2. Encounter status only moves forward: planned -> arrived -> in-progress -> finished. A late
   admit cannot reopen a finished encounter. (Undoing a discharge is a separate HL7 event, A13,
   which this service does not support.)
"""

from __future__ import annotations

import copy
from typing import Any

from .mapping import REMOVE, Elements, EncounterUpdate, PatientUpdate

STATUS_ORDER = ["planned", "arrived", "in-progress", "finished"]


def merge_patient(stored: dict | None, update: PatientUpdate, newer: bool) -> dict:
    resource = copy.deepcopy(stored) if stored else {"resourceType": "Patient"}
    _apply(resource, update.elements, newer or stored is None)
    return resource


def merge_encounter(
    stored: dict | None, update: EncounterUpdate, patient_id: str, newer: bool
) -> dict:
    resource = copy.deepcopy(stored) if stored else {"resourceType": "Encounter"}
    _apply(resource, update.elements, newer or stored is None)
    resource["subject"] = {"reference": f"Patient/{patient_id}"}

    candidates = [s for s in (resource.get("status"), update.status) if s]
    if not candidates:  # first seen through an A08
        candidates = ["finished" if resource.get("period", {}).get("end") else "in-progress"]
    resource["status"] = max(candidates, key=STATUS_ORDER.index)
    return resource


def _apply(resource: dict, elements: Elements, newer: bool) -> None:
    for path, value in elements.items():
        parent, key = _parent(resource, path)
        if not newer and key in parent:
            continue  # stale message: never overwrite or remove newer data
        if value is REMOVE:
            parent.pop(key, None)
        else:
            parent[key] = copy.deepcopy(value)
    # Drop containers emptied by removals, e.g. "period": {}
    for key in [k for k, v in resource.items() if v == {}]:
        del resource[key]


def _parent(resource: dict, path: str) -> tuple[dict[str, Any], str]:
    *parents, key = path.split(".")
    node = resource
    for name in parents:
        node = node.setdefault(name, {})
    return node, key
