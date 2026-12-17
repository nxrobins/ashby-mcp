"""Markdown tables, records and JSON for policy-filtered results."""

import json
import os
from collections.abc import Callable, Sequence
from functools import partial
from typing import Any

Accessor = str | Callable[[Any], Any]
Column = tuple[str, Accessor] | tuple[str, Accessor, int]
TABLE_CELL_CHARS = 60
RECORD_FIELD_CHARS = 1200
RECORD_LIST_ITEMS = 20
format_json = partial(json.dumps, indent=2)


def reads(*paths: str):
    """Declare computed response paths for spec checks and expansion deduplication."""

    def decorate(fn):
        fn.reads = paths
        return fn

    return decorate


def accessor_paths(accessor: Accessor) -> tuple[str, ...]:
    return getattr(accessor, "reads", ()) if callable(accessor) else (accessor,)


def output_format() -> str:
    return os.getenv("ASHBY_OUTPUT", "markdown").strip().lower()


def get_value(obj: Any, accessor: Accessor, default: Any = "—") -> Any:
    """A missing path or failing optional computation must leave the other fields intact."""
    if obj is None:
        return default
    try:
        if callable(accessor):
            obj = accessor(obj)
        else:
            for part in accessor.split("."):
                obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    except Exception:
        return default
    return default if obj is None or obj == "" else obj


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), default=str, ensure_ascii=False)
    return str(value)


def _cell(value: Any, width=TABLE_CELL_CHARS, limit=3) -> str:
    if isinstance(value, list):
        text = ", ".join(map(_scalar, value[:limit])) if value else "—"
        if len(value) > limit:
            text += "…"
    else:
        text = _scalar(value)
    text = text.replace("|", "\\|").replace("\n", " ").strip()
    return text if len(text) <= width else text[: max(0, width - 3)] + "…"


def table(rows: Sequence[Any], columns: Sequence[Column]) -> str:
    if not rows:
        return "_(no results)_"
    lines = ["| " + " | ".join(c[0] for c in columns) + " |", "|" + " --- |" * len(columns)]
    for row in rows:
        cells = (_cell(get_value(row, key), *width) for _, key, *width in columns)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def format_list(response: Any, title: str, columns: Sequence[Column]) -> str:
    if not isinstance(response, dict):
        return format_json(response)
    results = response.get("results", [])
    count = response.get("total")
    count = len(results) if count is None else count
    more = ", more available" if response.get("moreDataAvailable") else ""
    lines = [f"## {title} ({count}{more})", ""]
    meta = []
    if cursor := response.get("nextCursor"):
        meta.append(f"Next cursor: `{cursor}`")
    if sync := response.get("syncToken"):
        meta.append(f"Sync token: `{sync}`")
    if meta:
        lines += ["", " · ".join(meta)]
    if response.get("truncated"):
        if cursor:
            lines += [
                "",
                f"_Truncated at {count} results — more exist. "
                "Continue from the cursor above with a paginated list call._",
            ]
        else:
            lines.append("_Search capped. Narrow the filters or use a paginated list._")
    return "\n".join([*lines, "", table(results, columns)])


def _record_cell(value, width=RECORD_FIELD_CHARS):
    return _cell(value, width, RECORD_LIST_ITEMS)


def format_record(record: Any, title_accessor: Accessor, fields: Sequence[Column], hide=()) -> str:
    """Append nonempty expansions that weren't consumed by a configured field."""
    if not isinstance(record, dict):
        return format_json(record)
    title = get_value(record, title_accessor, str(record.get("id", "Record")))
    rid = record.get("id")
    suffix = f" (`{rid}`)" if rid and str(rid) != str(title) else ""
    lines = [f"## {_record_cell(title)}{suffix}", ""]
    consumed = {"id", *hide}
    for key in [title_accessor, *(col[1] for col in fields)]:
        consumed.update(path.split(".")[0] for path in accessor_paths(key))
    for label, key, *width in fields:
        lines.append(f"- **{label}**: {_record_cell(get_value(record, key), *width)}")
    for key in sorted(record.keys() - consumed):
        if record[key] not in (None, "", [], {}):
            lines.append(f"- **{key}**: {_record_cell(record[key])}")
    return "\n".join(lines)
