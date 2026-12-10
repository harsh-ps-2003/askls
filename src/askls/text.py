"""Prose: the paragraphs and sentences of a Markdown or text file, or of a code file's comments, and which rules a
sentence has the shape of."""

from __future__ import annotations

import re
from dataclasses import dataclass

WORDS = re.compile(r"[\w'’-]+")
FINISHED = re.compile(r"[.!?…][\"”’')\]]*$")  # a sentence whose full stop is typed
END = re.compile(r"(?<=[.!?])[\"”’')\]]*\s+(?=[A-Z\"'“‘])")  # a sentence's end: . ! or ?, a space, a capital
INITIAL = re.compile(r"(?:\b[A-Z]|\b(?:Mr|Mrs|Ms|Dr|St|vs|etc|e\.g|i\.e))\.[\"”’')\]]*$")  # not an end
SKIP = re.compile(r"[ \t]*(?:#|\||<|>|\[[^\]]+\]:|(?:-{3,}|\*{3,}|_{3,})[ \t]*$)")  # headings, tables, HTML, quotes
ITEM = re.compile(r"[ \t]*(?:[-*+]|\d+[.)])[ \t]+")  # a list item's marker
FENCE = re.compile(r"[ \t]*(?:```|~~~)")
LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
NOT_WORDS = re.compile(r"`[^`]*`|https?://\S+")  # code spans and URLs, which no shape should match
# a code file's comments and docstrings; group 1 is a string, matched so that a "//" or "#" inside one is no comment
COMMENT = re.compile(
    r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|/\*[\s\S]*?\*/|//[^\n]*|#[^\n]*'
    r'|("(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\')'
)
MARKER = re.compile(r'^[ \t]*(?://+|#+!?|/\*+|\*+(?!/)|"""|\'\'\')|(?:\*+/|"""|\'\'\')$', re.M)


@dataclass(frozen=True)
class Sentence:
    text: str  # line breaks and indents as single spaces, as the model reads it
    before: str  # its paragraph's text before it
    start: int  # offsets into the document
    end: int
    rules: tuple[str, ...]  # the rules whose shape it has
    comment: bool = False  # from a code file's comments


def comments(source: str) -> str:
    """A code file with all but its comments' and docstrings' words blanked, so prose offsets stay the file's own."""
    out = [c if c == "\n" else " " for c in source]
    for found in COMMENT.finditer(source):
        if not found.group(1):
            out[found.start() : found.end()] = MARKER.sub(lambda m: " " * len(m.group()), found.group())
    return "".join(out)


def paragraphs(document: str, markdown: bool = True) -> list[tuple[int, int]]:
    """The prose paragraphs as (start, end) offsets: wrapped lines joined, and in Markdown each list item its own
    paragraph, with code, headings, tables, HTML, quotes and link definitions left out."""
    found: list[tuple[int, int]] = []
    start = end = None
    fenced, previous_blank, offset = False, True, 0
    for line in document.splitlines(keepends=True):
        here, body = offset, line.rstrip("\r\n")
        offset += len(line)
        if markdown and FENCE.match(body):
            fenced = not fenced
        blank = not body.strip()
        code = markdown and (fenced or FENCE.match(body) or (previous_blank and body.startswith(("    ", "\t"))))
        item = markdown and ITEM.match(body)
        if blank or code or (markdown and SKIP.match(body)) or item:
            if start is not None:
                found.append((start, end))
            start = None
            if item and not code:
                start, end = here + item.end(), here + len(body)
            previous_blank = blank
            continue
        if start is None:
            start = here + len(body) - len(body.lstrip())
        end = here + len(body)
        previous_blank = False
    if start is not None:
        found.append((start, end))
    return [(a, b) for a, b in found if re.search(r"[A-Za-z]{3}", document[a:b])]


def shaped(sentence: str, index: int, count: int, rules: list[dict]) -> tuple[str, ...]:
    """The rules whose shape a sentence has: its `find` pattern (at least `count` times, none of `unless`), at most
    `max_words` words, at its paragraph's `edge`, in a paragraph of at least `min_sentences`."""
    words = NOT_WORDS.sub(" ", LINK.sub(r"\1", sentence))
    out = []
    for rule in rules:
        if rule.get("scope", "sentence") not in ("sentence", "paragraph"):
            continue
        if count < rule.get("min_sentences", 1):
            continue
        if "find" in rule and len(re.findall(rule["find"], words, re.IGNORECASE)) < rule.get("count", 1):
            continue
        if "unless" in rule and re.search(rule["unless"], words, re.IGNORECASE):
            continue
        if "max_words" in rule and len(WORDS.findall(words)) > rule["max_words"]:
            continue
        edge = rule.get("edge")
        if edge == "start" and index != 0 or edge == "end" and index != count - 1:
            continue
        out.append(rule["id"])
    return tuple(out)


def sentences(document: str, rules: list[dict], markdown: bool = True) -> list[Sentence]:
    found: list[Sentence] = []
    for base, stop in paragraphs(document, markdown):
        text = document[base:stop]
        pieces: list[tuple[int, int]] = []
        cursor = 0
        for gap in END.finditer(text):
            if INITIAL.search(text[cursor : gap.start()]):
                continue
            pieces.append((cursor, gap.start()))
            cursor = gap.end()
        pieces.append((cursor, len(text.rstrip())))
        for index, (a, b) in enumerate(pieces):
            sentence = " ".join(text[a:b].split())
            if sentence:
                before = " ".join(text[:a].split())
                found.append(
                    Sentence(
                        sentence, before, base + a, base + b, shaped(sentence, index, len(pieces), rules), not markdown
                    )
                )
    return found
