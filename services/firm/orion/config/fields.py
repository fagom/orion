"""Field helper that attaches UI and governance metadata to config parameters.

Every customizable value is declared with `param(...)`. The metadata travels
into the JSON Schema that FastAPI exports, and the web UI renders forms from it
with no per-field frontend code:

* `x-orion-label`, `x-orion-help`, `x-orion-unit`, `x-orion-step`: presentation.
* `x-orion-widget`: input widget override (slider, select, toggle, cron, time,
  prompt-editor, symbol-list, agent-ref, multiselect, color, secret-ref).
* `x-orion-section`: groups fields into form sections, like Paperclip's agent
  config form (Execution / Adapter / Permissions / Run Policy).
* `x-orion-risk`: which direction of change raises risk ("increase",
  "decrease", "enable"). The self-tuning loop may apply a change on its own
  only when it moves *against* this direction; risk-raising changes always
  go to the board for approval.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

RiskDirection = Literal["increase", "decrease", "enable"]

Widget = Literal[
    "slider",
    "number",
    "text",
    "textarea",
    "select",
    "multiselect",
    "toggle",
    "time",
    "cron",
    "prompt-editor",
    "symbol-list",
    "agent-ref",
    "color",
    "secret-ref",
]


def param(
    default: Any = ...,
    *,
    label: str,
    help: str | None = None,
    section: str = "General",
    unit: str | None = None,
    step: float | None = None,
    widget: Widget | None = None,
    risk: RiskDirection | None = None,
    tunable: bool = False,
    ge: float | None = None,
    le: float | None = None,
    min_length: int | None = None,
    max_length: int | None = None,
    default_factory: Any = None,
) -> Any:
    extra: dict[str, Any] = {"x-orion-label": label, "x-orion-section": section}
    if help:
        extra["x-orion-help"] = help
    if unit:
        extra["x-orion-unit"] = unit
    if step is not None:
        extra["x-orion-step"] = step
    if widget:
        extra["x-orion-widget"] = widget
    if risk:
        extra["x-orion-risk"] = risk
    if tunable:
        extra["x-orion-tunable"] = True

    kwargs: dict[str, Any] = {"json_schema_extra": extra, "title": label}
    if help:
        kwargs["description"] = help
    if ge is not None:
        kwargs["ge"] = ge
    if le is not None:
        kwargs["le"] = le
    if min_length is not None:
        kwargs["min_length"] = min_length
    if max_length is not None:
        kwargs["max_length"] = max_length
    if default_factory is not None:
        return Field(default_factory=default_factory, **kwargs)
    return Field(default, **kwargs)
