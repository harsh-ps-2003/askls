"""Rules: a project's askls.json, the built-in prose habits, and bars set from a rule's own examples.

askls.json, at a project's root:

    {
      "prose_habits": true,            // the built-in rules (data/prose-habits.json)
      "docstrings": true,              // stale docstrings in Python files
      "rules": [
        {"name": "Promise about later",
         "question": "Does this sentence promise a feature or change that doesn't exist yet?",
         "find": "\\b(will|soon|later)\\b",                       // optional: ask only sentences with this shape
         "scope": "sentence",                                     // or "paragraph": the paragraph before it too
         "files": ["*.md", "*.txt", "*.rst"],                     // the default; any other file: its comments
         "examples": {"flag": ["Windows support will arrive next month."],
                      "pass": ["The server will start when a client asks."]}}
      ]
    }

A rule with examples gets its bar from the model's answers about them (midway between the two groups when they
separate), and a report line says when they don't: then the question needs rewording, or the rule is a pattern, not a
judgment. A rule needs examples or a `bar` of its own: Kettei Core's answers sit in different ranges for different
questions, so no one default bar fits. Every question goes to Kettei Core."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from importlib.resources import files
from pathlib import Path, PurePath

CONFIG = "askls.json"
MODEL = "kettei-core"
PROSE_FILES = ("*.md", "*.markdown", "*.txt", "*.rst")


def is_prose(path: str) -> bool:
    return any(PurePath(path).match(glob) for glob in PROSE_FILES)


def applies(rule: dict, path: str) -> bool:
    """Whether a rule reads this file: one of its `files` globs (Markdown and text by default) matches."""
    globs = rule.get("files", PROSE_FILES)
    return any(PurePath(path).match(glob) for glob in ([globs] if isinstance(globs, str) else globs))


def find_config(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        if (folder / CONFIG).is_file():
            return folder / CONFIG
    return None


def load(root: Path | None) -> tuple[dict, list[dict]]:
    """A project's settings and rules: the built-in prose habits (unless "prose_habits": false), then its own."""
    path = find_config(root) if root else None
    settings = {"prose_habits": True, "docstrings": True}
    if path:
        settings |= json.loads(path.read_text())
    rules = (
        json.loads(files("askls").joinpath("data/prose-habits.json").read_text()) if settings["prose_habits"] else []
    )
    for index, rule in enumerate(settings.get("rules", [])):
        rules.append({"id": rule.get("id", f"rule-{index + 1}")} | rule)
    return settings, rules


async def calibrate(answer: Callable[[str, dict], Awaitable[dict[str, float]]], rules: list[dict]) -> list[str]:
    """Set each rule with examples' bar from the model's answers about them, and drop a rule with neither examples nor
    a bar; one report line for each such rule."""
    report = []
    for rule in [r for r in rules if "bar" not in r and not r.get("examples")]:
        rules.remove(rule)
        report.append(f"{rule.get('name', rule['id'])}: skipped, it needs examples (or a bar) to set its threshold")

    async def one(rule: dict) -> None:
        examples = rule.get("examples")
        if not examples:
            return
        question = {rule["id"]: {"type": "noul", "instructions": rule["question"]}}
        if "files" in rule:  # a comment rule's examples are comments, asked as askls asks the file's
            examples = {k: [f"Code comment: {t}" for t in v] for k, v in examples.items()}
        flag = [a[rule["id"]] for a in await asyncio.gather(*(answer(t, question) for t in examples.get("flag", [])))]
        keep = [a[rule["id"]] for a in await asyncio.gather(*(answer(t, question) for t in examples.get("pass", [])))]
        highest = max(keep, default=0.0)
        if flag and min(flag) > highest:
            rule["bar"] = round((min(flag) + highest) / 2, 3)
            report.append(f"{rule['name']}: its examples separate, bar {rule['bar']:.2f}")
        else:
            rule["bar"] = round(min(1.0, highest + 0.001), 3)
            caught = sum(p >= rule["bar"] for p in flag)
            report.append(
                f"{rule['name']}: its examples overlap (bar {rule['bar']:.2f} catches {caught} of "
                f"{len(flag)}): reword the question, or make it a pattern"
            )

    await asyncio.gather(*(one(rule) for rule in rules))
    return report
