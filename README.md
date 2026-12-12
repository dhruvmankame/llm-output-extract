# llm-output-extract

**Extract and validate structured output from LLM replies: pull JSON out of Markdown code fences, prose, and XML/tool-call tags, repair common mistakes (trailing commas, single quotes, unquoted keys, comments, cut-off JSON), and check the result against a JSON Schema. Python library and CLI, zero dependencies.**

[![CI](https://github.com/metraflaxtech-png/llm-output-extract/actions/workflows/ci.yml/badge.svg)](https://github.com/metraflaxtech-png/llm-output-extract/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)

Models asked for JSON often wrap it in prose or a `json` fence, write Python-style dicts, leave trailing commas, add `// comments`, answer with XML tags, or stop mid-object when they hit the token limit. `llm-output-extract` finds the structured data, parses it, tells you exactly which repairs it had to make, and can validate it against a JSON Schema before your code uses it.

## Quick start (under a minute)

```bash
pipx install git+https://github.com/metraflaxtech-png/llm-output-extract.git
# or: uvx --from git+https://github.com/metraflaxtech-png/llm-output-extract.git llm-output-extract --help
# or: python -m pip install git+https://github.com/metraflaxtech-png/llm-output-extract.git

llm-output-extract reply.txt                    # prints the extracted JSON
cat reply.txt | llm-output-extract --schema schema.json
```

Given this saved reply ([`examples/reply.txt`](examples/reply.txt)):

````text
Sure! Here's the contact record you asked for:

```json
{
  name: 'Ada Lovelace',
  "email": "ada@example.com",
  "tags": ["math", "computing",],  // trailing comma
}
```

Let me know if you need anything else.
````

you get clean JSON, and `--report` shows what was fixed:

```text
$ llm-output-extract examples/reply.txt
{
  "name": "Ada Lovelace",
  "email": "ada@example.com",
  "tags": [
    "math",
    "computing"
  ]
}

$ llm-output-extract examples/reply.txt --report --compact
{"value":{"name":"Ada Lovelace","email":"ada@example.com","tags":["math","computing"]},"source":"fence","label":"json","start":56,"end":166,"repairs":["unquoted-keys","single-quotes","trailing-comma","comments"]}
```

## Python library

```python
from llm_output_extract import extract, extract_all, validate

reply = 'Result: {"name": "Ada", "tags": ["math",],}'

c = extract(reply)
print(c.value)     # {'name': 'Ada', 'tags': ['math']}
print(c.repairs)   # ['trailing-comma']
print(c.source)    # 'bare'  (also 'fence', 'tag', 'xml')

# Pick the candidate that matches your schema, e.g. skip a debug object the model printed first
schema = {"type": "object", "required": ["name", "tags"]}
c = extract(reply, schema=schema)

# Or validate any value yourself
errors = validate(c.value, schema)   # [] when valid; each error has .path and .message
```

`extract` returns a `Candidate` (`value`, `source`, `label`, `start`, `end`, `repairs`) and raises `ExtractionError` if nothing usable is found. `extract_all` returns every candidate, best first. `extract_tag(text, "answer")` returns the text inside `<answer>...</answer>`.

## What it handles

| Input | Example in the reply | Result |
| --- | --- | --- |
| Markdown fences | `json ...` fences, unlabelled fences, `~~~` fences, unclosed fences | JSON inside the fence |
| JSON in prose | `The result is {"a": 1} as requested.` | the object or array |
| Trailing / doubled commas | `[1, 2,]`, `[1,, 2]` | `trailing-comma`, `extra-comma` |
| Duplicate object keys | `{"a": 1, "a": 2}` | last value wins, `duplicate-keys` |
| Missing commas | `{"a": 1 "b": 2}` | `missing-comma` |
| Single or smart quotes | `{'a': 'b'}`, `{“a”: “b”}` | `single-quotes`, `smart-quotes` |
| Unquoted keys or values, `=` instead of `:` | `{name: Ada}` | `unquoted-keys`, `unquoted-value`, `equals-separator` |
| Python literals | `True`, False`, `None` | `python-literal` |
| `NaN`, `Infinity`, `undefined` | not valid JSON | `null`, reported as `nan-as-null` etc. |
| Comments | `// ...`, `/* ... */` | `comments` |
| Odd numbers | `.5`, `2.`, `+3`, `01` | `number-format`, `leading-plus` |
| Cut-off replies | `{"items": [{"id": 1}, {"id": 2` | closed brackets, `truncated` |
| Tool-call tags | `<tool_call>{"name": ...}</tool_call>`, `<json>`, `<answer>`, CDATA | the JSON inside |
| `<invoke>` / `<parameter>` tool calls | `<invoke name="search"><parameter name="q">cats</parameter></invoke>` | `{"name": "search", "arguments": {"q": "cats"}}` |
| XML answers | `<answer><city>Paris</city>...</answer>` | nested JSON; repeated sibling tags become lists |
| Reasoning blocks | `<think>...</think>` | ignored |

Exact JSON is always parsed with the standard library first. Objects with duplicate keys still keep the last value, but report `duplicate-keys` (even in otherwise exact JSON). Use `--strict` to reject this ambiguity. Exact JSON with unique keys reports no repairs.

### How the best candidate is chosen

1. JSON in a fence labelled `json` (or `jsonc`, `json5`)
2. JSON inside a known tag (`<tool_call>`, `<json>`, `<answer>`, `<result>`, ...)
3. JSON in an unlabelled fence
4. `<invoke>` / `<parameter>` tool calls
5. XML inside a known tag
6. Bare JSON in prose
7. Other XML blocks

Ties go to the candidate that needed fewer repairs, then to the one that appears later (models often show an example or a draft first and the final answer last). With `--schema`, candidates that fail validation are skipped, so an earlier debug object does not hide the real answer.

## CLI

```text
llm-output-extract [FILE] [--schema SCHEMA.json] [--all] [--report] [--strict]
                   [--no-repair] [--no-xml] [--tag NAME] [--compact] [--check]
```

| Option | Meaning |
| --- | --- |
| FILE` | file with the reply; reads stdin if omitted or `-` |
| `--schema SCHEMA.json` | keep only candidates that validate against this JSON Schema |
| `--all` | print every candidate (a JSON array), best first |
| `--report` | print `value`, `source`, `label`, offsets, and `repairs` |
| `--strict` | exit 3 if the result needed any repair |
| `--no-repair` | accept exact JSON only |
| `--no-xml` | do not convert XML-style tags |
| `--tag NAME` | print the text inside `<NAME>...</NAME>` (the last one, or all with `--all`) |
| `--compact` | one-line JSON |
| `--check` | print nothing, only set the exit code |

Exit codes: `0` ok, `1` nothing found, `2` usage or input error (missing file, unreadable or invalid schema), `3` found but invalid against the schema, or repaired while `--strict` was set.

More examples (all files are in [`examples/`](examples)):

```text
$ llm-output-extract examples/xml_answer.txt --compact
{"title":"Dune","year":1965,"genres":{"genre":["science fiction","adventure"]}}
$ llm-output-extract examples/tool_call.txt --compact
{"name":"get_weather","arguments":{"city":"Pune","units":"metric"}}
$ llm-output-extract examples/truncated.txt --compact
{"items":[{"id":1,"ok":true},{"id":2,"ok":false}]}
$ llm-output-extract examples/reply.txt --schema examples/schema.json --check; echo $?
0
$ llm-output-extract examples/reply.txt --strict > /dev/null; echo $?
3
```

The truncated example is a reply that stopped mid-value (`"ok": fa`); the missing brackets are closed and the cut-off literal is completed. Treat `truncated` results with care: use `--report` to see when it happened, or `--strict` to reject them.

## JSON Schema support

The built-in validator covers the keywords most structured-output schemas use: `type`, `properties`, `required`, `additionalProperties`, `patternProperties`, `items`, `prefixItems`, `enum`, `const`, `minimum`/`maximum`, `exclusiveMinimum`/`exclusiveMaximum` (number and draft-04 boolean forms), `multipleOf`, `minLength`/`maxLength`, `pattern`, `minItems`/`maxItems`, `uniqueItems`, `minProperties`/`maxProperties`, `allOf`, `anyOf`, `oneOf`, `not`, `if`/`then`/`else`, `dependentRequired`, and local `$ref` (`#/...`, including `$defs` and `definitions`). Unknown keywords and `format` are ignored, as the specification permits. Remote `$ref`s are rejected with a clear error.

## FAQ

**How do I extract JSON from an LLM response in Python?**
`extract(reply).value` returns the parsed object or array from a reply that may contain prose, Markdown fences, or tags. `extract(reply).repairs` lists what had to be fixed.

**How do I parse JSON from ChatGPT, Claude, or local model output that has trailing commas?**
Pass the reply as is. Trailing commas, single quotes, unquoted keys, comments, and Python `True`/False`/`None` are accepted and reported as repairs.

**How do I check that LLM output matches a JSON Schema?**
`llm-output-extract reply.txt --schema schema.json` exits 0 when a candidate validates and 3 otherwise, printing each error with its JSON path. In Python, `validate(value, schema)` returns the list of errors.

**Can it recover JSON from a response that was cut off?**
Often, yes: unclosed objects, arrays, and strings at the end of the text are closed and marked `truncated`. A cut in the middle of a key is dropped rather than guessed.

**How do I parse tool calls or XML answers from a model?**
JSON inside `<tool_call>`, `<json>`, `<answer>` and similar tags is extracted directly. `<invoke name=...><parameter name=...>` calls and plain XML blocks are converted to JSON. `--tag answer` returns the raw text inside a tag.

**Does it need any dependencies or API keys?**
No. It uses only the Python standard library (3.9+) and never calls a model.

**How is this different from JSON repair libraries?**
Repair libraries fix a JSON string you already isolated. This tool also finds the structured part of a full reply (fences, prose, tags, XML), ranks multiple candidates, reports where the data came from and what was repaired, and validates against JSON Schema, in one zero-dependency package.

## Limitations

- Repair is heuristic. Unusual breakage can be misread, so check `repairs` (or use `--strict`) when correctness matters.
- Only objects and arrays are extracted as structured data; a reply that is just a bare string or number is not.
- XML conversion is for simple element trees: attributes are ignored, and mixed text/element content puts the text under `#text`.
- Not tested against recorded outputs from specific models; the test suite uses hand-written examples of common failure patterns.

## Development

```bash
git clone https://github.com/metraflaxtech-png/llm-output-extract.git
cd llm-output-extract
python3 -m pip install -e ".[dev]"
python3 -m pytest
```

No runtime dependencies. CI runs Python 3.9–3.13 on Linux plus macOS and Windows, and runs the README examples. See [CONTRIBUTING.md](CONTRIBUTING.md) and the [good first issues](https://github.com/metraflaxtech-png/llm-output-extract/labels/good%20first%20issue). Questions or ideas? Open a [discussion](https://github.com/metraflaxtech-png/llm-output-extract/discussions). Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Contributors

Thanks to everyone who contributes. Your name goes here when your first pull request is merged.

## License

[MIT](LICENSE) © 2026 Sangram More

## More from metraflaxtech-png

- [claude-code-subagents](https://github.com/metraflaxtech-png/claude-code-subagents): ready-to-use Claude Code subagents plus a linter for subagent front matter
- [claude-code-hooks-starter](https://github.com/metraflaxtech-png/claude-code-hooks-starter): tested Claude Code hooks (protect secrets, auto-format, tests on Stop) with a settings.json generator
- [mcp-server-test-runner](https://github.com/metraflaxtech-png/mcp-server-test-runner): MCP server that lets AI coding agents discover and run tests and get structured results
- [mcp-server-git-history](https://github.com/metraflaxtech-png/mcp-server-git-history): MCP server giving AI coding agents read-only git history (log, blame, line history, churn)
- [mcp-server-repo-context](https://github.com/metraflaxtech-png/mcp-server-repo-context): MCP server giving Claude Code and Cursor token-budgeted repo context
- [mcp-server-docs-search](https://github.com/metraflaxtech-png/mcp-server-docs-search): MCP server that lets AI agents search your local Markdown docs
- [llm-tool-schema-lint](https://github.com/metraflaxtech-png/llm-tool-schema-lint): lint LLM function-calling and MCP tool schemas before your model sees them
- [agents-md-sync](https://github.com/metraflaxtech-png/agents-md-sync): one source for AGENTS.md, CLAUDE.md, Cursor rules, and Copilot instructions
- [agent-toolbelt](https://github.com/metraflaxtech-png/agent-toolbelt): ready-to-use skills, rules, and prompts for AI coding agents (Claude Code, Cursor, AGENTS.md)
- [prompttest](https://github.com/metraflaxtech-png/prompttest): regression-test LLM prompts with YAML suites in CI
