"""Checks for the translation files.

strings.json is the source text in the form hassfest checks. Like in Home
Assistant core, a config or options flow text that is the same as an earlier
one is written there as a reference ([%key:...%]) instead of a second copy.
Home Assistant only fills in those references for core integrations, so the
files it loads for this custom integration (translations/en.json and nl.json)
keep every text written out.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

import pytest

DOMAIN = "dolby_cp750"
INTEGRATION = Path(__file__).parent.parent / "custom_components" / DOMAIN
REFERENCE = re.compile(r"^\[%key:([a-z0-9_]+(?:::(?:[a-z0-9-_])+)+)%\]$")
OWN_PREFIX = f"component::{DOMAIN}::"


def _load(name: str) -> dict[str, Any]:
    return json.loads((INTEGRATION / name).read_text(encoding="utf-8"))


def _is_reference(value: Any) -> bool:
    return isinstance(value, str) and REFERENCE.match(value) is not None


def _referenced_keys(strings: dict[str, Any], found: set[str]) -> set[str]:
    """Collect the keys that references in ``strings`` point to."""
    for value in strings.values():
        if isinstance(value, dict):
            _referenced_keys(value, found)
        elif isinstance(value, str) and (match := REFERENCE.match(value)):
            found.add(match.group(1))
    return found


def find_flow_duplicates(strings: dict[str, Any]) -> list[tuple[str, str]]:
    """Return (duplicate, original) pairs of config and options flow texts.

    Follows the hassfest rule: per step the description and every field in
    data and data_description, plus every abort and error text, are compared
    with texts of the same kind. The original is the first one, config before
    options and the user step before the other steps, then in alphabetical
    order. A text that is already a reference does not count, and a duplicate
    that something else refers to is left alone (references are one level).
    """
    copies: dict[tuple[str, str], list[tuple[str, ...]]] = {}
    for flow in ("config", "options"):
        flow_strings = strings.get(flow)
        if not isinstance(flow_strings, dict):
            continue
        for step_id, step in flow_strings.get("step", {}).items():
            value = step.get("description")
            if value and not _is_reference(value):
                copies.setdefault(("description", value), []).append(
                    (flow, "step", step_id, "description")
                )
            for kind in ("data", "data_description"):
                for field, field_value in step.get(kind, {}).items():
                    if field_value and not _is_reference(field_value):
                        copies.setdefault((kind, field_value), []).append(
                            (flow, "step", step_id, kind, field)
                        )
        for kind in ("abort", "error"):
            for key, message in flow_strings.get(kind, {}).items():
                if message and not _is_reference(message):
                    copies.setdefault(("message", message), []).append((flow, kind, key))

    referenced = _referenced_keys(strings, set())
    found: list[tuple[str, str]] = []
    for paths in copies.values():
        original, *duplicates = sorted(
            paths, key=lambda path: (path[0] != "config", path[2] != "user", path)
        )
        for duplicate in duplicates:
            if OWN_PREFIX + "::".join(duplicate) in referenced:
                continue
            found.append((".".join(duplicate), ".".join(original)))
    return found


def _lookup(strings: dict[str, Any], key: str) -> Any:
    node: Any = strings
    for part in key.split("::"):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(key)
        node = node[part]
    return node


def resolve_references(strings: dict[str, Any], root: dict[str, Any] | None = None) -> Any:
    """Return ``strings`` with every reference to this integration filled in.

    A reference must point to a written-out text of this integration: never
    to another reference, never to a text of another integration.
    """
    root = strings if root is None else root
    resolved: dict[str, Any] = {}
    for key, value in strings.items():
        if isinstance(value, dict):
            resolved[key] = resolve_references(value, root)
            continue
        match = REFERENCE.match(value) if isinstance(value, str) else None
        if match is None:
            resolved[key] = value
            continue
        target = match.group(1)
        assert target.startswith(OWN_PREFIX), f"{value} points outside {DOMAIN}"
        text = _lookup(root, target.removeprefix(OWN_PREFIX))
        assert isinstance(text, str), f"{value} does not point to a text"
        assert not _is_reference(text), f"{value} points to another reference"
        resolved[key] = text
    return resolved


def _strings_of(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [text for item in value.values() for text in _strings_of(item)]
    return [value] if isinstance(value, str) else []


def _keys_of(value: Any, prefix: str = "") -> set[str]:
    if not isinstance(value, dict):
        return {prefix}
    return {key for name, item in value.items() for key in _keys_of(item, f"{prefix}.{name}")}


def test_no_duplicate_flow_texts() -> None:
    """strings.json has no config or options flow text written out twice."""
    assert find_flow_duplicates(_load("strings.json")) == []


def test_strings_match_english_translation() -> None:
    """With its references filled in, strings.json is exactly translations/en.json."""
    assert resolve_references(_load("strings.json")) == _load("translations/en.json")


@pytest.mark.parametrize("name", ["translations/en.json", "translations/nl.json"])
def test_translations_are_written_out(name: str) -> None:
    """Home Assistant does not fill in references for custom integrations."""
    assert [text for text in _strings_of(_load(name)) if "[%key:" in text] == []


def test_dutch_translation_has_the_same_keys() -> None:
    """nl.json translates every English text and nothing more."""
    assert _keys_of(_load("translations/nl.json")) == _keys_of(_load("translations/en.json"))


def test_duplicate_finder_follows_the_hassfest_rule() -> None:
    """The check itself finds duplicates and skips references, as hassfest does."""
    strings = {
        "config": {
            "step": {
                "reconfigure": {
                    "description": "Same text",
                    "data": {"host": "Host"},
                    "data_description": {"host": "[%key:component::x::y%]"},
                },
                "user": {
                    "description": "Same text",
                    "data": {"host": "Host"},
                    "data_description": {"host": "Host"},
                },
            },
            "abort": {"already_configured": "Done"},
        },
        "options": {
            "step": {"init": {"data": {"host": "Host"}}},
            "error": {"cannot_connect": "Done"},
        },
    }
    assert sorted(find_flow_duplicates(strings)) == [
        ("config.step.reconfigure.data.host", "config.step.user.data.host"),
        ("config.step.reconfigure.description", "config.step.user.description"),
        ("options.error.cannot_connect", "config.abort.already_configured"),
        ("options.step.init.data.host", "config.step.user.data.host"),
    ]

    with pytest.raises(AssertionError, match="another reference"):
        resolve_references(
            {
                "a": "[%key:component::dolby_cp750::b%]",
                "b": "[%key:component::dolby_cp750::c%]",
                "c": "Text",
            }
        )
