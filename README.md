# AI code reviewer

A LangGraph agent that reviews PR diffs, optionally checks itself against a
linter, and posts inline review comments on GitHub.

## How it works

`pull_request` event → GitHub Actions workflow checks out the code → fetches
the diff → runs the LangGraph agent (`agent → tools → agent` loop) → prints
or posts the resulting issues as inline PR comments.

## Setup

1. **Add repo secrets** (Settings → Secrets and variables → Actions):
   - `ANTHROPIC_API_KEY` — your Anthropic API key.
   - `GITHUB_TOKEN` is provided automatically by Actions; no setup needed.

2. **Drop this repo's contents into your target repo** (or copy just
   `.github/workflows/ai-review.yml`, `reviewer/`, `config/`, and
   `requirements.txt` into it).

3. **Edit `config/policy.md`** to reflect your team's actual standards.

4. **Open a test PR.** With `POST_COMMENTS: "false"` (the default in the
   workflow), it will run and print results to the Action logs without
   posting anything — use this to sanity-check accuracy first.

5. **Flip `POST_COMMENTS` to `"true"`** in `ai-review.yml` once you trust
   the output, so it starts posting real inline comments on PRs.

## Local testing (no GitHub API calls)

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-...
git diff main > /tmp/diff.txt
DIFF_OVERRIDE="$(cat /tmp/diff.txt)" python -m reviewer.main
```

This bypasses the GitHub API entirely (`DIFF_OVERRIDE` short-circuits the
fetch) so you can iterate on prompt/policy/tools quickly.

## Project structure

```
ai-code-reviewer/
├── .github/workflows/ai-review.yml   # CI trigger on PR events
├── reviewer/
│   ├── agent.py            # LangGraph agent: reasoning + tools loop
│   ├── github_client.py    # fetch diff / post comments via GitHub API
│   └── main.py              # entrypoint wiring the two together
├── config/policy.md         # editable team review standards
└── requirements.txt
```

## Extending it

<!-- - **More tools**: add a `search_codebase` tool (ripgrep) so the agent can
  check "is this function used elsewhere" instead of guessing. Register it
  in `TOOLS` in `agent.py` — nothing else needs to change. -->
- **Structured output**: swap the manual `json.loads` in `agent.py` for a
  proper tool-based structured output call so malformed JSON can't slip
  through silently.
- **Webhook server**: once this proves itself, `reviewer/agent.py` is
  reusable as-is inside a FastAPI service — only `github_client.py` and
  the trigger mechanism change.
