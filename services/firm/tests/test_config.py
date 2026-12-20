import threading

import pytest
from sqlalchemy import text

from orion.config.schema import KINDS, ScoringConfig
from orion.config.store import (
    Author,
    ConfigInvalid,
    ConfigStore,
    VersionConflict,
    seed_defaults,
    validate,
)

USER = Author("user", "board")


# ---------------------------------------------------------------- schema ----


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_field_has_ui_metadata(kind):
    """Every field must carry a label and section so the UI can render it with no extra code."""
    schema = KINDS[kind].model.model_json_schema()
    for name, prop in schema["properties"].items():
        assert "x-orion-label" in prop, f"{kind}.{name} has no label"
        assert "x-orion-section" in prop, f"{kind}.{name} has no section"


def test_bounds_are_enforced():
    with pytest.raises(ConfigInvalid) as exc:
        validate("risk", {"risk_per_trade_pct": 5})
    assert exc.value.errors[0]["loc"] == ["risk_per_trade_pct"]


def test_scoring_weights_must_sum_to_one():
    with pytest.raises(ConfigInvalid):
        validate("scoring", {"weight_setup": 0.9})
    assert ScoringConfig().weight_setup == 0.5


def test_unknown_fields_are_rejected():
    with pytest.raises(ConfigInvalid):
        validate("firm", {"nmae": "typo"})


# ---------------------------------------------------------------- store -----



@pytest.mark.db
def test_seed_is_idempotent(clean_engine):
    store = ConfigStore(clean_engine)
    first = seed_defaults(store)
    assert "agent/cio" in first and "risk/default" in first and "desk/index-options" in first and "desk/mcx-futures" not in first
    assert seed_defaults(store) == []


@pytest.mark.db
def test_save_creates_new_version_and_logs_activity(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    doc = store.get("risk")
    saved = store.save("risk", "default", {**doc.data, "max_open_positions": 3},
                       base_version=doc.version, author=USER, note="tighten")
    assert saved.version == doc.version + 1
    assert saved.data["max_open_positions"] == 3
    history = store.versions("risk")
    assert [v.version for v in history] == [2, 1]
    assert history[1].data["max_open_positions"] == 5  # old version untouched
    with clean_engine.connect() as conn:
        details = conn.execute(
            text("select details from activity_log where action = 'config.saved'")
        ).scalar_one()
    assert details["changed"] == ["max_open_positions"]


@pytest.mark.db
def test_stale_save_is_rejected(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    doc = store.get("firm")
    store.save("firm", "default", {**doc.data, "name": "A"}, base_version=doc.version, author=USER)
    with pytest.raises(VersionConflict) as exc:
        store.save("firm", "default", {**doc.data, "name": "B"}, base_version=doc.version, author=USER)
    assert exc.value.actual == doc.version + 1


@pytest.mark.db
def test_concurrent_saves_one_wins(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    doc = store.get("risk")
    results: list[str] = []

    def attempt(n: int):
        try:
            store.save("risk", "default", {**doc.data, "max_open_positions": n},
                       base_version=doc.version, author=USER)
            results.append("ok")
        except VersionConflict:
            results.append("conflict")

    threads = [threading.Thread(target=attempt, args=(n,)) for n in (2, 3, 4, 6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["conflict", "conflict", "conflict", "ok"]
    assert store.get("risk").version == doc.version + 1


@pytest.mark.db
def test_restore_appends_a_version(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    v1 = store.get("scoring")
    v2 = store.save("scoring", "default", {**v1.data, "score_threshold": 70}, base_version=1, author=USER)
    v3 = store.restore("scoring", "default", 1, base_version=v2.version, author=USER)
    assert v3.version == 3 and v3.data == v1.data


@pytest.mark.db
def test_noop_save_does_not_create_version(clean_engine):
    store = ConfigStore(clean_engine)
    seed_defaults(store)
    doc = store.get("paper")
    again = store.save("paper", "default", doc.data, base_version=doc.version, author=USER)
    assert again.version == doc.version
