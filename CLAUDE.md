# CLAUDE.md

Read [SKILL.md](SKILL.md) first: it has the project map, the invariants that must not break,
how to run and verify changes, and recipes for common edits.

Working rules for this repo:
- Keep it small. `index.html` is one file with no build step, `server.py` needs only the standard library and numpy.
- Make surgical changes; don't reformat or refactor code you weren't asked to touch.
- Verify before saying it works: `python -m unittest discover -s tests`, then drive the page in a browser.
- Never write tokens or API keys into files, logs or commit messages.
