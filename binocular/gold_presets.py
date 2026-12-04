"""Store Gold preset revisions independently of research job lifetime."""
import sqlite3
from hashlib import sha256
import json
from time import time
from uuid import uuid4

from pydantic import BaseModel, Field
from typing import Literal

from .gold_unified import UnifiedGoldConfig


def json_snapshot(config):
    snapshot = config.model_dump(mode="json")
    for session in snapshot.get("sessions", []):
        session["closed_dates"].sort()
    return snapshot


def effective_config(manifest, result):
    return UnifiedGoldConfig.model_validate(manifest["config"] | result.get("filters", {}) |
                                            (result.get("parameters") or {}))


class PresetPayload(BaseModel):
    schema_version: Literal[1] = 1
    engine_version: str = "Unified Gold"
    config: UnifiedGoldConfig
    source_run: str | None = None
    source_result: int | None = None
    methodology: str | None = None
    periods: dict[str, tuple[int, int]] = Field(default_factory=dict)
    metrics: dict[str, dict] = Field(default_factory=dict)
    status: Literal["untested", "historically_evaluated"] = "untested"


class PresetWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    description: str = Field("", max_length=2000)
    payload: PresetPayload | None = None
    run_id: str | None = None
    result_id: int | None = None
    holdout_start: int | None = None
    holdout_end: int | None = None
    expected_revision: int | None = Field(None, ge=1)


class PresetRecord(BaseModel):
    id: str
    name: str
    description: str
    created: int
    modified: int
    archived: bool
    revision: int
    configuration_hash: str
    payload: PresetPayload


class GoldPresets:
    def __init__(self, db):
        self.db = db

    def get(self, identifier, revision=None):
        row = self.db.execute("""SELECT p.id,p.name,p.description,p.created,p.modified,p.archived,
            r.revision,r.configuration_hash,r.payload FROM gold_preset p JOIN gold_preset_revision r
            ON p.id=r.preset_id AND r.revision=coalesce(?,p.revision) WHERE p.id=?""", (revision, identifier)).fetchone()
        if row is None:
            return None
        return dict(id=row[0], name=row[1], description=row[2], created=row[3], modified=row[4],
                    archived=bool(row[5]), revision=row[6], configuration_hash=row[7], payload=json.loads(row[8]))

    def list(self, archived=False):
        return [self.get(row[0]) for row in self.db.execute(
            "SELECT id FROM gold_preset WHERE archived=? ORDER BY modified DESC,name", (int(archived),))]

    def save(self, write, payload, identifier=None):
        now = int(time())
        name = write.name.strip()
        data = payload.model_dump(mode="json")
        data["config"] = json_snapshot(payload.config)
        digest = sha256(json.dumps(data["config"], sort_keys=True).encode()).hexdigest()
        try:
            with self.db:
                if identifier:
                    revision = (write.expected_revision or 0)+1
                    changed = self.db.execute("""UPDATE gold_preset SET name=?,description=?,modified=?,revision=?
                        WHERE id=? AND revision=? AND archived=0""",
                        (name, write.description, now, revision, identifier, write.expected_revision)).rowcount
                    if not changed:
                        raise ValueError("Preset changed or was archived. Reload it before saving a revision.")
                else:
                    identifier, revision = uuid4().hex, 1
                    self.db.execute("INSERT INTO gold_preset VALUES (?,?,?,?,?,0,?)",
                                    (identifier, name, write.description, now, now, revision))
                self.db.execute("INSERT INTO gold_preset_revision VALUES (?,?,?,?,?)",
                                (identifier, revision, now, digest, json.dumps(data)))
        except sqlite3.IntegrityError as error:
            raise ValueError("A preset with that name or revision already exists") from error
        return self.get(identifier)

    def archive(self, identifier, revision):
        with self.db:
            changed = self.db.execute("UPDATE gold_preset SET archived=1,modified=? WHERE id=? AND revision=? AND archived=0",
                                      (int(time()), identifier, revision)).rowcount
        if not changed:
            raise ValueError("Preset changed or is already archived")
        return self.get(identifier)
