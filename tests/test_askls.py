import asyncio
import subprocess
import sys

import httpx
import pytest

from askls import docstrings, rules, text


def test_prose_reads_only_sentences_at_their_offsets() -> None:
    """Headings, code, tables and link targets are not prose; wrapped lines join; offsets point into the file."""
    doc = (
        "# Title\n\nFirst sentence here. It wraps\nonto a second line.\n\n```python\nx = 'not prose. no.'\n```\n\n"
        "| a | b |\n|---|---|\n\n- A list item is its own paragraph.\n\nSee [the docs](https://e.com/maker).\n"
    )
    found = text.sentences(doc, [])
    assert [s.text for s in found] == [
        "First sentence here.",
        "It wraps onto a second line.",
        "A list item is its own paragraph.",
        "See [the docs](https://e.com/maker).",
    ]
    assert all(" ".join(doc[s.start : s.end].split()) == s.text for s in found)
    maker = {"id": "maker", "find": r"\bmaker\b"}
    assert text.sentences("See [the docs](https://e.com/maker).", [maker])[0].rules == ()  # URLs aren't words


def test_rules_read_the_comments_of_the_files_they_name() -> None:
    """A code file's comments become prose at their own offsets; a // or # inside a string is no comment."""
    code = 'url = "http://x.com/#a"  // Retries once. A hack for now.\n/* Block note.\n * Second line. */\nx()\n'
    found = text.sentences(text.comments(code), [], markdown=False)
    assert [s.text for s in found] == ["Retries once.", "A hack for now.", "Block note.", "Second line."]
    assert all(code[s.start : s.end] == s.text for s in found)
    js = {"id": "js", "files": ["*.js"]}
    assert rules.applies(js, "src/app.js") and not rules.applies(js, "README.md")
    assert rules.applies({"id": "prose"}, "docs/guide.md") and not rules.applies({"id": "prose"}, "app.js")


def test_docstring_claims_keep_version_notes_and_skip_code() -> None:
    doc = """Generate an etag for some data.

    .. versionchanged:: 2.0
        Use SHA-1.

    .. code-block:: python

        x = 1. Not a claim.

    Example::

        etag(b"x")

    :param data: the bytes to hash.
        More about data.
    :raises ValueError: if data is empty.
    """
    assert docstrings.claims(doc) == [
        "Generate an etag for some data.",
        "Use SHA-1.",
        "param data: the bytes to hash. More about data.",
        "raises ValueError: if data is empty.",
    ]


def test_documented_parameters_the_signature_lacks() -> None:
    assert docstrings.missing_parameters(":param encoding: x", "def f(path):\n    pass") == ["encoding"]
    # names passed on through **kwargs are documented too, but a renamed parameter is still caught
    assert docstrings.missing_parameters(":param timeout: x", "def get(url, **kwargs):\n    pass") == []
    assert docstrings.missing_parameters(
        ":param template_name: x", "def render(template_name_or_list, **context):\n    pass"
    ) == ["template_name"]
    assert docstrings.missing_parameters(":param \\*\\*kwargs: x", "def f(**kwargs):\n    pass") == []


def test_only_functions_changed_without_their_docstring_are_asked_about_the_change() -> None:
    before = 'def a():\n    """Doc a."""\n    return 1\n\n\ndef b():\n    """Doc b."""\n    return 2\n'
    after = before.replace("return 1", "return 3") + '\n\ndef c():\n    """Doc c."""\n    return 4\n'
    modes = {f.name: mode for f, mode, _ in docstrings.plan(after, before)}
    assert modes == {"a": "change", "b": "skip", "c": "code"}
    assert docstrings.plan("def broken(:\n", before) is None  # mid-edit: keep the last flags


def ippon_serving() -> bool:
    try:
        return httpx.get("http://127.0.0.1:8000/v1/models", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.mark.skipif(not ippon_serving(), reason="needs `ippon serve kettei-core` on port 8000")
def test_check_flags_a_slogan_and_leaves_a_fact(tmp_path) -> None:
    """End to end with the built-in rules: the same shape, a slogan flagged and a plain fact left alone."""
    draft = tmp_path / "draft.md"
    draft.write_text(
        "Writing is not just about words, it's about connection.\n\nWhales are not fish, they are mammals.\n"
    )
    done = subprocess.run([sys.executable, "-m", "askls.server", "check", str(draft)], capture_output=True, text=True)
    lines = done.stdout.splitlines()
    assert done.returncode == 1
    assert len(lines) == 1
    assert ":1:1: Not X but Y" in lines[0]


def test_a_project_rule_needs_examples_or_a_bar(tmp_path) -> None:
    """Core's answers sit in different ranges per question, so a rule with no way to set its threshold is skipped."""
    (tmp_path / "askls.json").write_text(
        '{"prose_habits": false, "rules": [{"name": "Dates", "question": "Q?"}, {"name": "Own", "question": "Q?", '
        '"bar": 0.7}]}'
    )
    _, loaded = rules.load(tmp_path / "docs")
    report = asyncio.run(rules.calibrate(None, loaded))
    assert [r["name"] for r in loaded] == ["Own"]
    assert report == ["Dates: skipped, it needs examples (or a bar) to set its threshold"]
