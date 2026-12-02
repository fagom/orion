# Configuration

Every setting (firm, desks, agents, setups, scoring, risk, paper fills, account guard, recorder, alerts,
long-term limits, appearance) is a Pydantic model in `services/firm/orion/config/schema.py`, declared with
`param(...)` (label, section, bounds, widget, risk direction). The dashboard builds every form from the exported
JSON Schema, so a new field needs no frontend code.

- Each save creates a new **immutable version**. Stale saves are rejected (409), and every change goes to the
  activity log with a diff.
- Every decision stores the config versions it used, so any trade can be explained later.
- Defaults are seeded on first start (`config/defaults.py`). New desks and agents are added on upgrade; your
  edits are never overwritten.

![Desk settings](/screenshots/desk.png){.shot}

After changing the schema, refresh the UI test fixture:

```sh
cd services/firm && uv run python -c "import json; from orion.config.schema import KINDS; print(json.dumps([{'kind':k.kind,'title':k.title,'description':k.description,'singleton':k.singleton,'group':k.group,'schema':k.model.model_json_schema()} for k in KINDS.values()]))" > ../../apps/web/src/test/kinds.fixture.json
```
