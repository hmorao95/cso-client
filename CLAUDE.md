# CLAUDE.md

This project's agent instructions live in [AGENTS.md](AGENTS.md). Read and follow
them.

@AGENTS.md

Key reminders for this repo:

- Run the full quality gate before committing (see AGENTS.md): ruff,
  ruff-format, codespell, deptry, interrogate, mypy, ty, pytest (pytest also
  checks the version agrees across pyproject, CITATION and the README).
- Branch, open a PR, squash-merge when CI is green.
- Commit as the repository owner.
- Tests never hit the CSO API: stub HTTP with `responses`, serving the
  trimmed answers recorded in `tests/fixtures` (see its NOTICE.md).
- The API needs no key. Never commit secrets; any future credential (such as
  a PxStat subscriber key) comes from an environment variable.
- The CSO throttles anonymous data requests hard (PxStat's default is 10 per
  180 seconds). Keep `CUBE_RATE_LIMIT` at or below it; never speed it up.
- Releases bump the version in `pyproject.toml`, `CITATION.cff`,
  `src/cso/_version.py`, the README citation and `uv.lock` together.
- Citation and data terms: keep `CITATION.cff`, the README citation and the
  README "Data and terms" section up to date; CSO data is CC BY 4.0, so credit
  the Central Statistics Office (or the table's own copyright holder).
