"""Translate explicitly supplied user exports into untrusted review candidates."""

from .core import PROTOCOL_VERSION


def portable(data):
    if isinstance(data, dict) and "format_version" in data:
        return data
    if isinstance(data, dict) and "text" in data and "type" in data:
        data = [data]
    if not isinstance(data, list):
        raise ValueError("Supply a SpecMem bundle, SpecBlock or list of memory objects")
    records = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("Each import must be an object")
        if item.get("status", "active") not in ("accepted", "active", "proposed"):
            continue
        text = item.get("text") or item.get("memory")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Missing text or memory field")
        records.append(
            {
                "id": item.get("id", ""),
                "text": text,
                "tags": item.get("tags", []),
                "kind": {"design": "decision", "requirement": "requirement"}.get(
                    item.get("type"), "observation"
                ),
            }
        )
    return {"format_version": PROTOCOL_VERSION, "exporter": "json", "records": records}
