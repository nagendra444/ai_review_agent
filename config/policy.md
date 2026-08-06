# Review standards

Edit this file to match how your team actually works. The agent injects
this text directly into its system prompt, so plain language is fine —
no special format required.

- Flag missing error handling around I/O, network, and external API calls.
- Flag functions over ~50 lines as candidates for splitting up.
- Require type hints on new public functions (Python) / exported functions (TS).
- Flag any new dependency added without a comment explaining why it's needed.
- Do not flag formatting issues that a linter/formatter already catches
  automatically (e.g. line length, import order) — only real logic or
  design concerns.
- Security: flag any string-built SQL, unvalidated user input passed to
  shell commands, or secrets that look hardcoded.
