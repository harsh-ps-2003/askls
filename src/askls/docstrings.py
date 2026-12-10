"""Stale docstrings in Python: the sentences of a function's docstring that a change to its code made false.

When a function's code changed since git's last commit and its docstring didn't, each claim of the docstring is asked
against the change (the committed code before, the current code after). A new function, or a file git doesn't track,
is asked against its code alone. A documented parameter the signature lacks is flagged without a model."""

from __future__ import annotations

import ast
import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

# the bars come from click's and flask's history; see the README for how they were set and tested
CHANGE_BAR = 0.79
CODE_BAR = 0.883
CHANGE = {
    "made-false": "The change makes the claim false",
    "still-true": "After the change, the code still does what the claim says",
    "other": "The code shown doesn't tell, or anything else",
}
CODE = {
    "matches": "The code does what the claim says",
    "contradicts": "The code does something different from what the claim says",
    "other": "The code shown doesn't show whether the claim is true, or anything else",
}
CHANGE_QUESTION = 'How does this change to the function affect this claim from its docstring: "{claim}"?'
CODE_QUESTION = 'Is this claim from the docstring true of the function\'s code: "{claim}"?'

SKIPPED = re.compile(r"^\s*\.\.\s+(code-block|code|sourcecode|doctest|seealso|image|figure)\b")
NOTE = re.compile(
    r"^\s*\.\.\s+(?:versionadded|versionchanged|deprecated|note|warning|attention|important)::\s*(?:[\d.]+)?\s*"
)
FIELD = re.compile(r"^\s*:(param|parameter|arg|argument|type|return|returns|rtype|raise|raises)\b([^:]*):\s*(.*)$")
PLAIN_FIELD = re.compile(r"^(param|parameter|arg|argument|return|returns|raise|raises)\s*(\S*)\s*:\s*(.*)$", re.S)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z`:\"'])")


def claims(doc: str) -> list[str]:
    """A docstring's checkable claims: each prose sentence (version notes and warnings included) and each :param:,
    :returns: and :raises: field, leaving out examples, code blocks and tables."""
    prose: list[str] = []
    fields: list[str] = []
    block = None  # inside an example, code block or table: the indent of its opening line
    for line in doc.splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if block is not None:
            if not stripped or indent > block:
                continue
            block = None
        if not stripped or stripped.startswith(">>>"):
            continue
        if SKIPPED.match(line) or re.fullmatch(r"[=\-+| ]{3,}", stripped) or stripped.startswith("|"):
            block = indent
            continue
        if note := NOTE.match(line):
            rest = line[note.end() :].strip()
            if rest:
                prose.append(rest if rest.endswith((".", "!", "?")) else rest + ".")
            continue
        if field := FIELD.match(line):
            kind, name, text = field.group(1), field.group(2).strip(), field.group(3).strip()
            if kind not in ("type", "rtype"):
                fields.append(f"{kind} {name}: {text}".replace("  ", " ").strip())
            continue
        if fields and indent > 0:
            fields[-1] += " " + stripped  # a field's continuation
            continue
        if stripped.endswith("::"):
            prose.append(stripped.rstrip(":") + ".")
            block = indent
            continue
        prose.append(stripped)
    sentences = [
        s.strip()
        for s in SENTENCE_END.split(" ".join(prose))
        if len(s.strip()) > 7 and not re.fullmatch(r"(?:examples?|usage|for example)\W*", s.strip(), re.I)
    ]
    return (sentences + [f for f in fields if len(f) > 7])[:24]


def sentence(claim: str) -> str:
    """A docstring field as a plain sentence, the way the model reads it best."""
    field = PLAIN_FIELD.match(claim)
    if not field:
        return claim
    kind, name, text = field.groups()
    if kind.startswith(("param", "arg")):
        return f"The parameter `{name}` is {text}" if name else claim
    if kind.startswith("return"):
        return f"It returns {text}"
    return f"It raises {name} {text}".strip()


def missing_parameters(doc: str, code: str) -> list[str]:
    """Documented parameters the signature doesn't have. A function taking **kwargs often documents the names it
    passes on, so there only a renamed parameter (a prefix of a real one) counts."""
    try:
        tree = ast.parse("if True:\n" + "\n".join("    " + line for line in code.splitlines()))
    except SyntaxError:
        return []
    function = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
    if function is None:
        return []
    args = function.args
    names = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    names |= {a.arg for a in (args.vararg, args.kwarg) if a}
    documented = {
        m.group(2).split()[-1].replace("\\", "").lstrip("*")
        for line in doc.splitlines()
        if (m := FIELD.match(line)) and m.group(1) in ("param", "parameter", "arg", "argument") and m.group(2).split()
    }
    missing = documented - names - {"self", "cls"}
    if args.kwarg:
        return sorted(d for d in missing if any(n != d and (n.startswith(d) or d.startswith(n)) for n in names))
    return sorted(missing)


@dataclass(frozen=True)
class Function:
    name: str
    code: str  # without its docstring
    doc: str
    doc_start: int  # the docstring literal's offsets in the file
    doc_end: int

    @property
    def key(self) -> str:
        return hashlib.sha1(f"{self.code}\x00{self.doc}".encode()).hexdigest()


def functions(source: str) -> list[Function] | None:
    """The file's functions with docstrings, or None while it doesn't parse (an edit in progress)."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    lines = source.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))

    def offset(line: int, column: int) -> int:
        return starts[line - 1] + len(lines[line - 1].encode()[:column].decode(errors="ignore"))

    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (doc := ast.get_docstring(node)):
            if len(node.body) < 2:
                continue
            literal = node.body[0]
            first = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            code = "".join(lines[first - 1 : literal.lineno - 1] + lines[literal.end_lineno : node.end_lineno])
            found.append(
                Function(
                    node.name,
                    code,
                    doc,
                    offset(literal.lineno, literal.col_offset),
                    offset(literal.end_lineno, literal.end_col_offset),
                )
            )
    return found


def committed(path: str) -> str | None:
    """The file as git's last commit has it, or None outside a repository or for a file git doesn't track."""
    folder = str(Path(path).parent)
    top = subprocess.run(["git", "-C", folder, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode:
        return None
    relative = Path(path).resolve().relative_to(Path(top.stdout.strip()).resolve())
    shown = subprocess.run(
        ["git", "-C", top.stdout.strip(), "show", f"HEAD:{relative.as_posix()}"], capture_output=True, text=True
    )
    return shown.stdout if shown.returncode == 0 else None


def plan(source: str, before: str | None) -> list[tuple[Function, str, str | None]] | None:
    """Each function and how to check it: "change" (code changed since the last commit, docstring didn't: asked with
    its committed code), "code" (new, or no history), or "skip" (untouched, or its docstring is being edited too)."""
    now = functions(source)
    if now is None:
        return None
    then = {f.name: f for f in functions(before) or []} if before is not None else None
    out = []
    for function in now:
        old = then.get(function.name) if then is not None else None
        if old is None:
            out.append((function, "code", None))
        elif old.code.strip() != function.code.strip() and old.doc == function.doc:
            out.append((function, "change", old.code))
        else:
            out.append((function, "skip", None))
    return out


def request(function: Function, mode: str, before: str | None, model: str) -> tuple[list[str], dict]:
    """The function's claims and the one request asking about all of them."""
    items = claims(function.doc)
    criteria, question = (CHANGE, CHANGE_QUESTION) if mode == "change" else (CODE, CODE_QUESTION)
    questions = {
        f"c{i}": {"type": "choice", "criteria": criteria, "instructions": question.format(claim=sentence(c))}
        for i, c in enumerate(items)
    }
    state = (
        f"Before the change:\n{before.strip()}\n\nAfter the change:\n{function.code.strip()}"
        if mode == "change"
        else function.code.strip()
    )
    return items, {"model": model, "state": state, "questions": questions}


def locate(source: str, function: Function, text: str) -> tuple[int, int]:
    """Where `text` sits in the function's docstring (its first words, across line breaks), else the first line."""
    words = re.escape(" ".join(text.split()[:6])).replace(r"\ ", r"\s+")
    found = re.search(words, source[function.doc_start : function.doc_end])
    line_end = lambda at: source.find("\n", at)  # noqa: E731
    if found:
        start = function.doc_start + found.start()
        end = line_end(start)
        return start, max(function.doc_start + found.end(), end if 0 <= end < function.doc_end else start)
    end = line_end(function.doc_start)
    return function.doc_start, end if 0 <= end < function.doc_end else function.doc_end


def flags(
    source: str, function: Function, mode: str, items: list[str], answers: list[dict]
) -> list[tuple[int, int, str]]:
    """(start, end, message) for each documented parameter the signature lacks and each doubted claim."""
    out = []
    for name in missing_parameters(function.doc, function.code):
        start, end = locate(source, function, f":param {name}:")
        out.append((start, end, f"`{name}` is documented, but `{function.name}` has no such parameter"))
    for claim, p in zip(items, answers):
        if mode == "change":
            doubt, bar = p["made-false"] / (p["made-false"] + p["still-true"] + 1e-9), CHANGE_BAR
            message = f"Your change may have made this out of date ({doubt:.2f})"
        else:
            doubt, bar = p["contradicts"] / (p["contradicts"] + p["matches"] + 1e-9), CODE_BAR
            message = f"The code may not do this ({doubt:.2f})"
        if doubt >= bar:
            field = PLAIN_FIELD.match(claim)
            start, end = locate(source, function, f":{field.group(1)} {field.group(2)}".rstrip() if field else claim)
            out.append((start, end, message))
    return out
