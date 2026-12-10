---
name: askls
description: Write and test askls rules, the editor diagnostics that are yes/no questions to Kettei Core. Use when someone wants a new diagnostic, lint rule or squiggle for their writing (Markdown, text) or their code comments, or asks why an askls rule flags too much or too little.
---

# askls rules

An askls rule is a yes/no question Kettei Core answers about each sentence: of Markdown and text files, or of the
comments in the code files a rule's `files` globs name. Rules live in `askls.json` at the project root. askls sets each
rule's threshold from its examples, so the work is choosing the question and its examples.

## 1. Check that it is a judgment

Core answers questions about what a sentence **says**: a promise, blame, an admitted hack, a claim with no source, a
date. It can't judge style, grammar or who wrote the text. For those, tell the user a decision model is the wrong
tool. A plain pattern (a banned word, a length) is a regex, not a rule.

Done when you can say what a sentence must mean to be flagged.

## 2. Write the rule

```json
{
  "rules": [
    {
      "name": "Promise about later",
      "question": "Does this sentence promise a feature or change that doesn't exist yet?",
      "find": "\\b(will|soon|later|planned)\\b",
      "examples": {
        "flag": ["Windows support will arrive next month.", "We plan to add streaming soon.", "..."],
        "pass": ["The server will start when a client asks for it.", "A model that doesn't fit will be refused.", "..."]
      }
    }
  ]
}
```

- `question`: one yes/no question about one sentence, in plain words: "Does this sentence ..." or, for code, "Does
  this code comment ...".
- `find` (optional): a regex of the words flagged sentences share. Only sentences that match are asked, which cuts
  false flags and work.
- `files` (optional): globs of code files whose comments the rule reads, such as `["*.py", "*.ts"]`. Without it, the
  rule reads Markdown and text.
- `"scope": "paragraph"`: when a sentence can't be judged alone, the paragraph before it is shown too.
- `examples`: at least 3 `flag` and 3 `pass`, written as **minimal pairs**. Each pass example shares a flag example's
  topic and trigger words but answers no ("will arrive next month" against "will start when a client asks"). Pairs
  teach the threshold where the meaning changes. Examples on unrelated topics set it on the topic instead.

Done when the rule has a question, at least 3 minimal pairs, and `find` when the flagged sentences share words.

## 3. Test it

When `askls` isn't installed, install it (Apple silicon Macs only):
`uv tool install git+https://github.com/harsh-ps-2003/askls`. The first `askls check` downloads Kettei Core
(10 GB, once, with its progress on stderr) and then answers; tell the user that is what the wait is.

```sh
askls check docs/guide.md    # or a code file the rule's `files` names
```

stderr reports each rule first:

- `rule: NAME: its examples separate, bar 0.62`: the question works. The bar is the threshold on Core's P(yes); it
  varies by question, and a low one is fine.
- `rule: NAME: its examples overlap ...`: Core can't tell the pairs apart. Make the question more literal and
  narrower (ask about one thing the sentence states), fix any example that is really ambiguous, and run again.
- `rule: NAME: skipped, it needs examples (or a bar)`: add the examples.

stdout then lists the flags as `path:line:column: NAME (P(yes))`, and the exit code is 1 when anything is flagged (0
when nothing is): a flag is a result, not an error. A real sentence scoring just above the bar is a thin margin: add a
minimal pair like it and run again.

Done when the examples separate and you have shown the user each flag with its sentence, plus any sentence you
expected flagged that wasn't. After three rewordings that still overlap, tell the user Core can't make this judgment
reliably and suggest a pattern or dropping the rule.
