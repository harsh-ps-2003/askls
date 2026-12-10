"""askls: a language server whose diagnostics are yes/no questions to a decision model on `ippon serve`.

    askls                 # speak LSP on stdin and stdout (an editor starts it)
    askls check FILE...   # print the diagnostics of files and exit 1 if any (pre-commit, CI)
    askls setup           # download the models askls.json names (once; ippon says the size first)

askls finds ippon's server for each model and starts one when none runs (IPPON_URL names your own instead).
Prose rules apply to Markdown and text, stale docstrings to Python (see rules.py and docstrings.py)."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx
from lsprotocol import types as lsp
from pygls.lsp.server import LanguageServer

from . import docstrings, rules, serving, text

PROSE = {"markdown", "plaintext", "text", "txt", "rst"}


@dataclass(frozen=True)
class Part:
    """One request about a sentence: the rules asked of the same state and model."""

    key: str
    state: str
    model: str
    rules: tuple[dict, ...]


class Askls(LanguageServer):
    def __init__(self) -> None:
        super().__init__("askls", "0.1.0")
        self.http = httpx.AsyncClient(timeout=60)
        self.servers = serving.Servers()
        self.settings, self.rules = rules.load(None)
        self.answers: dict[str, dict] = {}  # a part's key, or a function's -> its answers
        self.asking: set[str] = set()
        self.before: dict[str, str | None] = {}  # a Python file's path -> its text at git's last commit

    async def answer(self, state: str, questions: dict, model: str) -> dict:
        url = await self.servers.url(model)
        try:
            response = await self.http.post(
                f"{url}/v1/systemone",
                json={"model": model, "state": state, "questions": questions},
                headers={"X-Ippon-Client": "askls"},
            )
        except httpx.ConnectError:
            self.servers.forget(model)  # it stopped: the next request starts it again
            raise
        response.raise_for_status()
        return {k: a.get("noul", a.get("probabilities")) for k, a in response.json()["answers"].items()}

    # --- prose -------------------------------------------------------------------------------------------------

    def parts(self, sentence: text.Sentence) -> list[Part]:
        mine = [r for r in self.rules if r["id"] in sentence.rules and r.get("ask", True)]
        groups: dict[tuple[str, str], list[dict]] = {}
        for rule in mine:
            model = rule.get("model", self.settings["model"])
            if rule.get("scope") == "paragraph":
                label = "Last sentence" if rule.get("edge") == "end" else "Sentence"
                state = f"Paragraph: {sentence.before}\n{label}: {sentence.text}"
            else:
                state = sentence.text
            groups.setdefault((state, model), []).append(rule)
        return [
            Part(f"{model}\x00{state}\x00{','.join(r['id'] for r in group)}", state, model, tuple(group))
            for (state, model), group in groups.items()
        ]

    def score(self, sentence: text.Sentence) -> dict[str, float]:
        found = {k: v for part in self.parts(sentence) for k, v in self.answers.get(part.key, {}).items()}
        return found | {r["id"]: 1.0 for r in self.rules if r["id"] in sentence.rules and not r.get("ask", True)}

    async def ask(self, part: Part) -> None:
        questions = {r["id"]: {"type": "noul", "instructions": r["question"]} for r in part.rules}
        self.answers[part.key] = await self.answer(part.state, questions, part.model)

    def prose_flags(self, source: str) -> list[tuple[int, int, str, str]]:
        out = []
        for sentence in text.sentences(source, self.rules):
            answered = self.score(sentence)
            for rule in self.rules:
                if rule["id"] in answered and answered[rule["id"]] >= rule["bar"]:
                    out.append(
                        (sentence.start, sentence.end, f"{rule['name']} ({answered[rule['id']]:.2f})", rule["id"])
                    )
        return out

    def prose_wanted(self, source: str) -> list[Part]:
        return [
            p
            for s in text.sentences(source, self.rules)
            if text.FINISHED.search(s.text)
            for p in self.parts(s)
            if p.key not in self.answers and p.key not in self.asking
        ]

    # --- docstrings --------------------------------------------------------------------------------------------

    def plan(self, path: str, source: str):
        if path not in self.before:
            self.before[path] = docstrings.committed(path)
        return docstrings.plan(source, self.before[path])

    def docstring_flags(self, source: str, planned) -> list[tuple[int, int, str, str]]:
        out = []
        for function, mode, before in planned or []:
            key = f"{mode}:{function.key}:{hash(before)}"
            if mode != "skip":
                items, answers = self.answers.get(key, ([], []))
                out += [
                    (a, b, m, "stale-docstring") for a, b, m in docstrings.flags(source, function, mode, items, answers)
                ]
        return out

    async def ask_function(self, function, mode: str, before: str | None) -> None:
        key = f"{mode}:{function.key}:{hash(before)}"
        items, body = docstrings.request(function, mode, before, self.settings["model"])
        if not body["questions"]:
            self.answers[key] = ([], [])
            return
        answers = await self.answer(body["state"], body["questions"], body["model"])
        self.answers[key] = (items, [answers[k] for k in body["questions"]])

    def functions_wanted(self, planned):
        return [
            (f, m, b)
            for f, m, b in planned or []
            if m != "skip"
            and f"{m}:{f.key}:{hash(b)}" not in self.answers
            and f"{m}:{f.key}:{hash(b)}" not in self.asking
        ]


server = Askls()


def position(document: str, offset: int) -> lsp.Position:
    """An offset as LSP's line and character (UTF-16 code units)."""
    line = document.count("\n", 0, offset)
    start = document.rfind("\n", 0, offset) + 1
    return lsp.Position(line, len(document[start:offset].encode("utf-16-le")) // 2)


def is_python(document) -> bool:
    return document.language_id == "python" or document.uri.endswith(".py")


def publish(uri: str) -> None:
    document = server.workspace.get_text_document(uri)
    if is_python(document):
        planned = server.plan(document.path, document.source) if server.settings["docstrings"] else []
        if planned is None:
            return  # mid-edit: the file doesn't parse, so the last flags stay
        spans = server.docstring_flags(document.source, planned)
    else:
        spans = server.prose_flags(document.source)
    diagnostics = [
        lsp.Diagnostic(
            range=lsp.Range(position(document.source, a), position(document.source, b)),
            message=message,
            severity=lsp.DiagnosticSeverity.Information,
            source="askls",
            code=code,
        )
        for a, b, message, code in spans
    ]
    server.text_document_publish_diagnostics(lsp.PublishDiagnosticsParams(uri=uri, diagnostics=diagnostics))


async def check(uri: str) -> None:
    """Ask what this document's state needs and hasn't been asked, publishing as each answer lands."""
    document = server.workspace.get_text_document(uri)
    if is_python(document):
        if not server.settings["docstrings"]:
            return
        jobs = [("f", job) for job in server.functions_wanted(server.plan(document.path, document.source))]
    elif document.language_id in PROSE or document.uri.endswith((".md", ".txt", ".rst")):
        jobs = [("p", part) for part in server.prose_wanted(document.source)]
    else:
        return
    publish(uri)

    async def one(kind, job) -> None:
        key = job.key if kind == "p" else f"{job[1]}:{job[0].key}:{hash(job[2])}"
        server.asking.add(key)
        try:
            await (server.ask(job) if kind == "p" else server.ask_function(*job))
        except serving.NotReady as error:
            warn_once(str(error))
        except (httpx.HTTPError, KeyError) as error:
            server.window_log_message(lsp.LogMessageParams(lsp.MessageType.Warning, f"askls: {error}"))
        finally:
            server.asking.discard(key)
        publish(uri)

    await asyncio.gather(*(one(kind, job) for kind, job in jobs))


@server.feature(lsp.INITIALIZED)
async def ready(params: lsp.InitializedParams) -> None:
    root = server.workspace.root_path
    server.settings, server.rules = rules.load(Path(root) if root else None)
    try:
        for line in await rules.calibrate(server.answer, server.rules, server.settings["model"]):
            server.window_log_message(lsp.LogMessageParams(lsp.MessageType.Info, f"askls: {line}"))
    except serving.NotReady as error:
        warn_once(str(error))
    except httpx.HTTPError as error:
        server.window_log_message(lsp.LogMessageParams(lsp.MessageType.Warning, f"askls: {error}"))


WARNED: set[str] = set()


def warn_once(message: str) -> None:
    """A popup the first time, not on every keystroke after."""
    if message not in WARNED:
        WARNED.add(message)
        server.window_show_message(lsp.ShowMessageParams(lsp.MessageType.Warning, f"askls: {message}"))


@server.feature(lsp.TEXT_DOCUMENT_DID_OPEN)
async def opened(params: lsp.DidOpenTextDocumentParams) -> None:
    await check(params.text_document.uri)


@server.feature(lsp.TEXT_DOCUMENT_DID_CHANGE)
async def changed(params: lsp.DidChangeTextDocumentParams) -> None:
    await check(params.text_document.uri)


@server.feature(lsp.TEXT_DOCUMENT_HOVER)
def hover(params: lsp.HoverParams) -> lsp.Hover | None:
    document = server.workspace.get_text_document(params.text_document.uri)
    if is_python(document):
        return None
    lines = document.source.split("\n")
    line = lines[params.position.line] if params.position.line < len(lines) else ""
    at = sum(len(x) + 1 for x in lines[: params.position.line])
    at += len(line.encode("utf-16-le")[: params.position.character * 2].decode("utf-16-le"))
    for sentence in text.sentences(document.source, server.rules):
        answered = server.score(sentence)
        if sentence.start <= at <= sentence.end and answered:
            rows = [
                f"| {r['name']} | {answered[r['id']]:.2f} | {r['bar']:.2f} |"
                for r in server.rules
                if r["id"] in answered
            ]
            table = "\n".join(["| rule | P(yes) | bar |", "|---|---:|---:|", *rows])
            return lsp.Hover(contents=lsp.MarkupContent(lsp.MarkupKind.Markdown, table))
    return None


async def check_files(paths: list[Path]) -> int:
    """`askls check`: every sentence and function of the files asked as the editor would, flags printed as
    path:line:column, exit 1 when any is flagged. Python files are checked against git's last commit."""
    server.settings, server.rules = rules.load(paths[0].resolve().parent)
    for line in await rules.calibrate(server.answer, server.rules, server.settings["model"]):
        print(f"rule: {line}", file=sys.stderr)
    gate = asyncio.Semaphore(16)

    async def limited(coro):
        async with gate:
            await coro

    flagged = 0
    for path in paths:
        source = path.read_text()
        if path.suffix == ".py":
            if not server.settings["docstrings"]:
                continue
            planned = server.plan(str(path.resolve()), source)
            await asyncio.gather(*(limited(server.ask_function(*job)) for job in server.functions_wanted(planned)))
            spans = server.docstring_flags(source, planned)
        else:
            wanted = {p.key: p for s in text.sentences(source, server.rules) for p in server.parts(s)}
            await asyncio.gather(*(limited(server.ask(p)) for p in wanted.values() if p.key not in server.answers))
            spans = server.prose_flags(source)
        for a, _, message, _ in spans:
            at = position(source, a)
            print(f"{path}:{at.line + 1}:{at.character + 1}: {message}")
            flagged += 1
    return 1 if flagged else 0


def models(settings: dict, loaded: list[dict]) -> list[str]:
    return [settings["model"], *(r["model"] for r in loaded if "model" in r)]


def main() -> None:
    if sys.argv[1:2] == ["setup"]:
        raise SystemExit(serving.setup(models(*rules.load(Path.cwd()))))
    if sys.argv[1:2] == ["check"]:
        try:
            raise SystemExit(asyncio.run(check_files([Path(p) for p in sys.argv[2:]])))
        except serving.NotReady as error:
            print(f"askls: {error}", file=sys.stderr)
            raise SystemExit(2) from None
    server.start_io()


if __name__ == "__main__":
    main()
