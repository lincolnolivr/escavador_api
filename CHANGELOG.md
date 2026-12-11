# Changelog

## 1.0.0 (2026-12-11)

- Search cases by exact CPF, without homonym expansion; filter by party,
  process type, or description. Read headers alone or include available
  movement history. Export to JSON or a DataFrame with the optional extra.
- Create monitors explicitly by CPF or case number. Check existing monitors
  separately after an ambiguous create, without repeating it.
- Bound requests and per-request timeouts. Preserve partial results, including
  pagination across empty pages, and report sanitized failures without
  starting new monitor writes after an incomplete read.
- Verify installed wheel and source distributions in CI. Offline tests use
  synthetic data; they do not verify real Escavador calls, billing, or
  monitor activation.

No earlier version was published as a project release.
