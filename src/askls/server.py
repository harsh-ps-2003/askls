"""askls: a language server whose diagnostics are yes/no questions to Kettei Core, running on this Mac with ippon.

    askls                 # speak LSP on stdin and stdout (an editor starts it)
    askls check FILE...   # print the diagnostics of files and exit 1 if any (pre-commit, CI)

Rules read Markdown and text files, or the comments of the files their `files` globs name (rules.py); stale
docstrings are checked in Python files (docstrings.py). askls finds ippon's server, or starts one, downloading
Kettei Core the first time (serving.py; IPPON_URL names a server of your own instead)."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx
from lsprotocol import types as lsp
from pygls.lsp.server import LanguageServer

from . import docstrings, rules, serving, text

Span = tuple[int, int, str, str]  # start, end, message, code


@dataclass(frozen=True)
class Part:
    """One request about a sentence: the rules asked of the same state."""

    key: str
    state: str
    rules: tuple[dict, ...]


def function_key(function: docstrings.Function, mode: str, before: str | None) -> str:
    return f"{mode}:{function.key}:{hash(before)}"


class Askls(LanguageServer):
    def __init__(self) -> None:
        super().__init__("askls", "0.1.0")
        self.http = httpx.AsyncClient(timeout=60)
        self.servers = serving.Servers(self.say, shown=False)
        self.settings, self.rules = rules.load(None)
        self.answers: dict[str, object] = {}  # a part's or a function's key -> its answers
        self.asking: set[str] = set()
        self.before: dict[str, str | None] = {}  # a Python file's path -> its text at git's last commit

    def say(self, message: str) -> None:
        self.window_show_message(lsp.ShowMessageParams(lsp.MessageType.Info, f"askls: {message}"))

    async def answer(self, state: str, questions: dict) -> dict:
        url = await self.servers.url(rules.MODEL)
        try:
            response = await self.http.post(
                f"{url}/v1/systemone",
                json={"model": rules.MODEL, "state": state, "questions": questions},
                headers={"X-Ippon-Client": "askls"},
            )
        except httpx.ConnectError:
            self.servers.forget(rules.MODEL)  # it stopped: the next request starts it again
            raise
        response.raise_for_status()
        return {k: a.get("noul", a.get("probabilities")) for k, a in response.json()["answers"].items()}

    # --- rules -------------------------------------------------------------------------------------------------

    def sentences(self, path: str, source: str) -> list[text.Sentence]:
        """The sentences the rules for this file read: a prose file's own, or any other file's comments."""
        mine = [r for r in self.rules if rules.applies(r, path)]
        if not mine:
            return []
        prose = rules.is_prose(path)
        return text.sentences(source if prose else text.comments(source), mine, markdown=prose)

    def parts(self, sentence: text.Sentence) -> list[Part]:
        groups: dict[str, list[dict]] = {}
        for rule in self.rules:
            if rule["id"] in sentence.rules and rule.get("ask", True):
                # Kettei Core separates comment rules' examples better when told the text is a code comment
                if rule.get("scope") == "paragraph":
                    label = "Last sentence" if rule.get("edge") == "end" else "Sentence"
                    whole = "Code comment" if sentence.comment else "Paragraph"
                    state = f"{whole}: {sentence.before}\n{label}: {sentence.text}"
                else:
                    state = f"Code comment: {sentence.text}" if sentence.comment else sentence.text
                groups.setdefault(state, []).append(rule)
        return [
            Part(f"{state}\x00{','.join(r['id'] for r in group)}", state, tuple(group))
            for state, group in groups.items()
        ]

    def score(self, sentence: text.Sentence) -> dict[str, float]:
        found = {k: v for part in self.parts(sentence) for k, v in self.answers.get(part.key, {}).items()}
        return found | {r["id"]: 1.0 for r in self.rules if r["id"] in sentence.rules and not r.get("ask", True)}

    async def ask(self, part: Part) -> None:
        questions = {r["id"]: {"type": "noul", "instructions": r["question"]} for r in part.rules}
        self.answers[part.key] = await self.answer(part.state, questions)

    def rule_flags(self, path: str, source: str) -> list[Span]:
        out = []
        for sentence in self.sentences(path, source):
            answered = self.score(sentence)
            for rule in self.rules:
                # a rule flags once its bar is set (its examples are asked when askls starts)
                if rule["id"] in answered and "bar" in rule and answered[rule["id"]] >= rule["bar"]:
                    message = f"{rule['name']} ({answered[rule['id']]:.2f})"
                    out.append((sentence.start, sentence.end, message, rule["id"]))
        return out

    def parts_wanted(self, path: str, source: str, finished_only: bool) -> list[Part]:
        """The parts not asked yet; while typing, only those of sentences whose full stop is typed."""
        wanted = {
            p.key: p
            for s in self.sentences(path, source)
            if not finished_only or text.FINISHED.search(s.text)
            for p in self.parts(s)
        }
        return [p for k, p in wanted.items() if k not in self.answers and k not in self.asking]

    # --- docstrings --------------------------------------------------------------------------------------------

    def plan(self, path: str, source: str):
        """Each function of a Python file and how to check it; [] for other files, None while it doesn't parse."""
        if not path.endswith(".py") or not self.settings["docstrings"]:
            return []
        if path not in self.before:
            self.before[path] = docstrings.committed(path)
        return docstrings.plan(source, self.before[path])

    def docstring_flags(self, source: str, planned) -> list[Span]:
        out = []
        for function, mode, before in planned:
            if mode != "skip":
                items, answers = self.answers.get(function_key(function, mode, before), ([], []))
                found = docstrings.flags(source, function, mode, items, answers)
                out += [(a, b, m, "stale-docstring") for a, b, m in found]
        return out

    async def ask_function(self, function: docstrings.Function, mode: str, before: str | None) -> None:
        items, body = docstrings.request(function, mode, before, rules.MODEL)
        answers = await self.answer(body["state"], body["questions"]) if body["questions"] else {}
        self.answers[function_key(function, mode, before)] = (items, [answers[k] for k in body["questions"]])

    def functions_wanted(self, planned) -> list[tuple]:
        return [
            job
            for job in planned
            if job[1] != "skip" and function_key(*job) not in self.answers and function_key(*job) not in self.asking
        ]


server = Askls()


def position(document: str, offset: int) -> lsp.Position:
    """An offset as LSP's line and character (UTF-16 code units)."""
    line = document.count("\n", 0, offset)
    start = document.rfind("\n", 0, offset) + 1
    return lsp.Position(line, len(document[start:offset].encode("utf-16-le")) // 2)


def publish(uri: str) -> None:
    document = server.workspace.get_text_document(uri)
    planned = server.plan(document.path, document.source)
    if planned is None:
        return  # mid-edit: the Python file doesn't parse, so the last flags stay
    spans = server.docstring_flags(document.source, planned) + server.rule_flags(document.path, document.source)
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
    planned = server.plan(document.path, document.source)
    jobs = [("p", part) for part in server.parts_wanted(document.path, document.source, finished_only=True)]
    jobs += [("f", job) for job in server.functions_wanted(planned or [])]
    publish(uri)

    async def one(kind: str, job) -> None:
        key = job.key if kind == "p" else function_key(*job)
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
        for line in await rules.calibrate(server.answer, server.rules):
            server.window_log_message(lsp.LogMessageParams(lsp.MessageType.Info, f"askls: {line}"))
        for uri in list(server.workspace.text_documents):  # files opened meanwhile: flag with the bars now set
            publish(uri)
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
    lines = document.source.split("\n")
    line = lines[params.position.line] if params.position.line < len(lines) else ""
    at = sum(len(x) + 1 for x in lines[: params.position.line])
    at += len(line.encode("utf-16-le")[: params.position.character * 2].decode("utf-16-le"))
    for sentence in server.sentences(document.path, document.source):
        answered = server.score(sentence)
        if sentence.start <= at <= sentence.end and answered:
            rows = [
                f"| {r['name']} | {answered[r['id']]:.2f} | {r['bar']:.2f} |"
                for r in server.rules
                if r["id"] in answered and "bar" in r
            ]
            table = "\n".join(["| rule | P(yes) | bar |", "|---|---:|---:|", *rows])
            return lsp.Hover(contents=lsp.MarkupContent(lsp.MarkupKind.Markdown, table))
    return None


async def check_files(paths: list[Path]) -> int:
    """`askls check`: every sentence and function of the files asked as the editor would, flags printed as
    path:line:column, exit 1 when any is flagged. Python files are checked against git's last commit."""
    server.settings, server.rules = rules.load(paths[0].resolve().parent)
    server.servers = serving.Servers(lambda message: print(f"askls: {message}", file=sys.stderr), shown=True)
    for line in await rules.calibrate(server.answer, server.rules):
        print(f"rule: {line}", file=sys.stderr)
    gate = asyncio.Semaphore(16)

    async def limited(coro) -> None:
        async with gate:
            await coro

    flagged = 0
    for path in paths:
        name, source = str(path.resolve()), path.read_text()
        planned = server.plan(name, source) or []
        asks = [server.ask(p) for p in server.parts_wanted(name, source, finished_only=False)]
        asks += [server.ask_function(*job) for job in server.functions_wanted(planned)]
        await asyncio.gather(*(limited(a) for a in asks))
        for a, _, message, _ in server.docstring_flags(source, planned) + server.rule_flags(name, source):
            at = position(source, a)
            print(f"{path}:{at.line + 1}:{at.character + 1}: {message}")
            flagged += 1
    return 1 if flagged else 0


def main() -> None:
    if sys.argv[1:2] == ["check"]:
        try:
            raise SystemExit(asyncio.run(check_files([Path(p) for p in sys.argv[2:]])))
        except serving.NotReady as error:
            print(f"askls: {error}", file=sys.stderr)
            raise SystemExit(2) from None
    server.start_io()


if __name__ == "__main__":
    main()
