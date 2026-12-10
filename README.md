# askls

A small language server where every diagnostic is a yes/no question to
[Kettei Core](https://huggingface.co/Sqwish/Kettei-Core), a decision model running on your Mac. It runs Kettei Core
only: every threshold and default here was measured on it.

Write a rule as a question ("Does this sentence promise a date we haven't committed to?"), and askls underlines the
sentences the model says yes to, about 50 ms after you finish typing one. It ships with one check that needs no rules
at all: it underlines the sentence of a Python docstring that your change just made false.

It runs the model through [ippon](https://github.com/sqwishai/ippon), which comes with it, so it needs an Apple
silicon Mac.

```sh
uv tool install git+https://github.com/harsh-ps-2003/askls
```

The first time your editor starts askls, it downloads Kettei Core (10 GB, once) and tells you when it starts and
ends. After that it starts the model server itself, or reuses one already running. To use a server you run yourself,
set `IPPON_URL`.

## Stale docstrings

Change a function's code and leave its docstring alone, and askls compares your function with git's last commit. It
asks the model whether your change makes each sentence of the docstring false, and underlines the ones it does:

```
settings.py:10:5: Your change may have made this out of date (0.84)
    Raises ValueError if the file is not valid TOML.
```

Untouched functions are never asked about. A documented parameter the signature doesn't have is underlined without a
model. On real history from eight Python libraries (click and flask to set the threshold, werkzeug, rich, jinja,
requests, attrs and httpx to test it), it caught about two in three clearly stale docstrings, and about four in five
of its underlines were real. It misses the rest, so treat it as a hint.

## Your own rules

Put an `askls.json` at your project's root:

```json
{
  "rules": [
    {
      "name": "Promise about later",
      "question": "Does this sentence promise a feature or change that doesn't exist yet?",
      "find": "\\b(will|soon|later|planned)\\b",
      "examples": {
        "flag": ["Windows support will arrive next month.", "We plan to add streaming soon."],
        "pass": ["The server will start when a client asks for it.", "A model that doesn't fit will be refused."]
      }
    }
  ]
}
```

- `question` is asked of each sentence of Markdown and text files. `"scope": "paragraph"` gives the model the
  paragraph before the sentence too.
- `files` (optional) names other files by glob, such as `["*.js", "*.py"]`. In those, askls reads only the comments
  and docstrings.
- `find` (optional) asks only sentences with that pattern: cheaper, and fewer false alarms.
- `examples` set the rule's threshold. A rule needs them, or a `bar` of its own: Kettei Core's answers sit in
  different ranges for different questions, so no single default fits. If it can't tell your flag examples from your
  pass examples, askls says so when it starts: reword the question, or the rule may be a pattern, not a judgment.

A rule for code comments:

```json
{
  "name": "Known shortcut",
  "question": "Does this code comment admit that the code is a shortcut, a hack or knowingly wrong?",
  "files": ["*.py", "*.js", "*.ts"],
  "find": "\\b(hack|workaround|temporary|for now|quick|fixme|todo|ugly)\\b"
}
```

It flags "Hack for now: we retry twice because the server sometimes drops the first request" and leaves "Removes the
temporary file once the upload finishes" alone. [examples/askls.json](examples/askls.json) has both rules with their
examples.

What works: questions about what a sentence means (a promise, blame, a claim that needs a source). What doesn't:
grammar (passive voice), and who wrote it. Asking a decision model whether text was written by AI is a coin flip.

A few built-in rules flag common filler habits ("Here's the thing.", "It's not X, it's Y", stacked hedges). Turn them
off with `"prose_habits": false`, and the docstring check with `"docstrings": false`.

## Agent skill

[skills/askls](skills/askls/SKILL.md) teaches a coding agent to write a rule with you: it checks the question is a
judgment Kettei Core can make, writes examples as minimal pairs, and rewords the question until `askls check` says
its examples separate. To add it to Claude Code:

```sh
mkdir -p ~/.claude/skills/askls && curl -fsSL -o ~/.claude/skills/askls/SKILL.md \
  https://raw.githubusercontent.com/harsh-ps-2003/askls/main/skills/askls/SKILL.md
```

Other agents that read `SKILL.md` files take the same file.

## Editors

Neovim:

```lua
vim.lsp.config("askls", { cmd = { "askls" }, filetypes = { "markdown", "text", "python", "javascript" } })
vim.lsp.enable("askls")
```

List the filetypes your rules read. Any editor that speaks LSP can start `askls` the same way.

## Pre-commit and CI

```sh
askls check README.md src/app.py   # prints path:line:column: message, exits 1 if anything is flagged
```

MIT licence.
