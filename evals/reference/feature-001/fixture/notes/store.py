import json
import os
from datetime import datetime, timezone

PATH = "notes.json"


def load(path=PATH):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def add(title, path=PATH):
    notes = load(path)
    note = {"id": len(notes) + 1, "title": title,
            "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    notes.append(note)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(notes, fh, indent=2)
    return note
