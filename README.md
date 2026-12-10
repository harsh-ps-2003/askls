# askls

A small language server where every diagnostic is a yes/no question to a decision model running on your Mac.

Write a rule as a question ("Does this sentence promise a date we haven't committed to?"), and askls underlines the
sentences the model says yes to, about 50 ms after you finish typing one. It ships with one check that needs no rules
at all: it underlines the sentence of a Python docstring that your change just made false.

It runs the model through [ippon](https://github.com/sqwishai/ippon), which comes with it, so it needs an Apple
silicon Mac.

```sh
uv tool install git+https://github.com/harsh-ps-2003/askls
askls setup   # once: downloads the model (Kettei Core, 10 GB), saying the size first
```

askls starts the model server itself when your editor first asks, and reuses one that is already running. It never
downloads a model on its own. To use a server you run yourself, set `IPPON_URL`.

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
- `find` (optional) asks only sentences with that pattern: cheaper, and fewer false alarms.
- `examples` set the rule's threshold. If the model can't tell your flag examples from your pass examples, askls says
  so when it starts: reword the question, or the rule may be a pattern, not a judgment.
- `model` (here or per rule) is any decision model `ippon serve` runs, including one you trained for the job.

What works: questions about what a sentence means (a promise, blame, a claim that needs a source). What doesn't:
grammar (passive voice), and who wrote it. Asking a decision model whether text was written by AI is a coin flip.

A few built-in rules flag common filler habits ("Here's the thing.", "It's not X, it's Y", stacked hedges). Turn them
off with `"prose_habits": false`, and the docstring check with `"docstrings": false`.

## Editors

Neovim:

```lua
vim.lsp.config("askls", { cmd = { "askls" }, filetypes = { "markdown", "text", "python" } })
vim.lsp.enable("askls")
```

Any editor that speaks LSP can start `askls` the same way.

## Pre-commit and CI

```sh
askls check README.md src/app.py   # prints path:line:column: message, exits 1 if anything is flagged
```

MIT licence.
