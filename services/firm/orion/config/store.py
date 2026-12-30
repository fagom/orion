"""Versioned config store.

Each entity (kind + key) points at its active version. Saving never mutates a
version: it validates the data against the kind's schema, appends version N+1,
and moves the pointer, all under a row lock on the entity. A save must name
the version it was based on; if someone else saved in between, it is refused
with VersionConflict (the UI turns that into "reload and re-apply").
Every write is recorded in activity_log in the same transaction.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, text

from orion.config.schema import get_kind

AuthorType = Literal["user", "agent", "system"]


class ConfigNotFound(LookupError):
    pass


class VersionConflict(RuntimeError):
    def __init__(self, kind: str, key: str, expected: int, actual: int):
        super().__init__(
            f"{kind}/{key} is at version {actual}, but the save was based on version {expected}"
        )
        self.actual = actual


class ConfigInvalid(ValueError):
    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__("Config failed validation")
        self.errors = errors


@dataclass(frozen=True)
class Author:
    type: AuthorType
    id: str | None = None


@dataclass(frozen=True)
class ConfigDoc:
    kind: str
    key: str
    version: int
    data: dict[str, Any]
    updated_at: datetime
    archived: bool


@dataclass(frozen=True)
class VersionInfo:
    version: int
    data: dict[str, Any]
    author_type: str
    author_id: str | None
    note: str | None
    created_at: datetime


def validate(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    model = get_kind(kind).model
    try:
        return model.model_validate(data).model_dump(mode="json")
    except ValidationError as exc:
        raise ConfigInvalid(
            [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        ) from None


def normalize(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    """Read-side view of stored data through the current schema.

    Fields added since the version was saved get their defaults; fields since
    removed are dropped. Data the current schema rejects is returned as stored
    so the operator can see and fix it.
    """
    model = get_kind(kind).model
    try:
        return model.model_validate(data).model_dump(mode="json")
    except ValidationError:
        known = {k: v for k, v in data.items() if k in model.model_fields}
        try:
            return model.model_validate(known).model_dump(mode="json")
        except ValidationError:
            return data


class ConfigStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    # -- reads ------------------------------------------------------------

    def get(self, kind: str, key: str = "default") -> ConfigDoc:
        get_kind(kind)
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select e.kind, e.key, e.active_version, v.data, e.updated_at, e.archived_at
                    from config_entities e
                    join config_versions v on v.entity_id = e.id and v.version = e.active_version
                    where e.kind = :kind and e.key = :key
                    """
                ),
                {"kind": kind, "key": key},
            ).one_or_none()
        if row is None:
            raise ConfigNotFound(f"{kind}/{key}")
        return ConfigDoc(row.kind, row.key, row.active_version, normalize(row.kind, row.data), row.updated_at,
                         row.archived_at is not None)

    def list(self, kind: str, *, include_archived: bool = False) -> list[ConfigDoc]:
        get_kind(kind)
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select e.kind, e.key, e.active_version, v.data, e.updated_at, e.archived_at
                    from config_entities e
                    join config_versions v on v.entity_id = e.id and v.version = e.active_version
                    where e.kind = :kind and (:all or e.archived_at is null)
                    order by e.key
                    """
                ),
                {"kind": kind, "all": include_archived},
            ).all()
        return [ConfigDoc(r.kind, r.key, r.active_version, normalize(r.kind, r.data), r.updated_at,
                          r.archived_at is not None) for r in rows]

    def versions(self, kind: str, key: str = "default") -> list[VersionInfo]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select v.version, v.data, v.author_type, v.author_id, v.note, v.created_at
                    from config_versions v
                    join config_entities e on e.id = v.entity_id
                    where e.kind = :kind and e.key = :key
                    order by v.version desc
                    """
                ),
                {"kind": kind, "key": key},
            ).all()
        if not rows:
            raise ConfigNotFound(f"{kind}/{key}")
        return [VersionInfo(r.version, r.data, r.author_type, r.author_id, r.note, r.created_at) for r in rows]

    # -- writes -----------------------------------------------------------

    def create(self, kind: str, key: str, data: dict[str, Any], author: Author, note: str | None = None) -> ConfigDoc:
        clean = validate(kind, data)
        with self.engine.begin() as conn:
            entity_id = conn.execute(
                text(
                    """
                    insert into config_entities (kind, key, active_version)
                    values (:kind, :key, 1)
                    on conflict (kind, key) do nothing
                    returning id
                    """
                ),
                {"kind": kind, "key": key},
            ).scalar_one_or_none()
            if entity_id is None:
                raise VersionConflict(kind, key, 0, self._active_version(conn, kind, key))
            self._insert_version(conn, entity_id, 1, clean, author, note or "created")
            self._log(conn, author, "config.created", kind, key, {"version": 1})
        return self.get(kind, key)

    def save(
        self,
        kind: str,
        key: str,
        data: dict[str, Any],
        *,
        base_version: int,
        author: Author,
        note: str | None = None,
    ) -> ConfigDoc:
        clean = validate(kind, data)
        with self.engine.begin() as conn:
            entity = conn.execute(
                text(
                    "select id, active_version from config_entities "
                    "where kind = :kind and key = :key for update"
                ),
                {"kind": kind, "key": key},
            ).one_or_none()
            if entity is None:
                raise ConfigNotFound(f"{kind}/{key}")
            if entity.active_version != base_version:
                raise VersionConflict(kind, key, base_version, entity.active_version)
            current = conn.execute(
                text("select data from config_versions where entity_id = :id and version = :v"),
                {"id": entity.id, "v": entity.active_version},
            ).scalar_one()
            if current == clean:
                return self.get(kind, key)
            new_version = entity.active_version + 1
            self._insert_version(conn, entity.id, new_version, clean, author, note)
            conn.execute(
                text("update config_entities set active_version = :v, updated_at = now() where id = :id"),
                {"v": new_version, "id": entity.id},
            )
            self._log(
                conn, author, "config.saved", kind, key,
                {"version": new_version, "changed": sorted(_changed_keys(current, clean)), "note": note},
            )
        return self.get(kind, key)

    def restore(self, kind: str, key: str, version: int, *, base_version: int, author: Author) -> ConfigDoc:
        old = next((v for v in self.versions(kind, key) if v.version == version), None)
        if old is None:
            raise ConfigNotFound(f"{kind}/{key}@{version}")
        return self.save(kind, key, normalize(kind, old.data), base_version=base_version, author=author,
                         note=f"restored version {version}")

    def set_archived(self, kind: str, key: str, archived: bool, author: Author) -> ConfigDoc:
        with self.engine.begin() as conn:
            updated = conn.execute(
                text(
                    "update config_entities set archived_at = case when :a then now() else null end, "
                    "updated_at = now() where kind = :kind and key = :key returning id"
                ),
                {"a": archived, "kind": kind, "key": key},
            ).scalar_one_or_none()
            if updated is None:
                raise ConfigNotFound(f"{kind}/{key}")
            self._log(conn, author, "config.archived" if archived else "config.unarchived", kind, key, {})
        return self.get(kind, key)

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _active_version(conn: Connection, kind: str, key: str) -> int:
        return conn.execute(
            text("select active_version from config_entities where kind = :kind and key = :key"),
            {"kind": kind, "key": key},
        ).scalar_one()

    @staticmethod
    def _insert_version(conn: Connection, entity_id: Any, version: int, data: dict, author: Author,
                        note: str | None) -> None:
        conn.execute(
            text(
                """
                insert into config_versions (entity_id, version, data, author_type, author_id, note)
                values (:entity_id, :version, cast(:data as jsonb), :author_type, :author_id, :note)
                """
            ),
            {
                "entity_id": entity_id,
                "version": version,
                "data": json.dumps(data),
                "author_type": author.type,
                "author_id": author.id,
                "note": note,
            },
        )

    @staticmethod
    def _log(conn: Connection, author: Author, action: str, kind: str, key: str, details: dict) -> None:
        conn.execute(
            text(
                """
                insert into activity_log (actor_type, actor_id, action, entity_kind, entity_key, details)
                values (:t, :id, :action, :kind, :key, cast(:details as jsonb))
                """
            ),
            {"t": author.type, "id": author.id, "action": action, "kind": kind, "key": key,
             "details": json.dumps(details)},
        )


def _changed_keys(before: dict, after: dict) -> set[str]:
    return {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


def seed_defaults(store: ConfigStore) -> list[str]:
    """Create any missing default entities. Never overwrites an existing one."""
    from orion.config.defaults import default_agents, default_contracts, default_desks, default_singletons

    system = Author("system", "seed")
    created: list[str] = []
    wanted: list[tuple[str, str, dict]] = [(k, "default", d) for k, d in default_singletons().items()]
    wanted += [("agent", key, a.model_dump(mode="json")) for key, a in default_agents().items()]
    wanted += [("desk", key, d.model_dump(mode="json")) for key, d in default_desks().items()]
    wanted += [("contract", key, c.model_dump(mode="json")) for key, c in default_contracts().items()]
    for kind, key, data in wanted:
        try:
            doc = store.get(kind, key)
            # An agent that was only a placeholder when first seeded, and that nobody has edited since.
            if (kind, key) == ("agent", "strategy-researcher") and doc.version == 1 and doc.data != data:
                store.save(kind, key, data, base_version=1, author=system, note="the researcher now runs")
        except ConfigNotFound:
            try:
                store.create(kind, key, data, system, note="default")
                created.append(f"{kind}/{key}")
            except VersionConflict:
                pass  # created concurrently
    return created
