# 1.0.0 release checklist

Use this checklist against the exact candidate commit. Passing CI is evidence
for the offline paths below; it is not evidence of live provider behavior.

- Confirm the README documents installation, supported Python versions, public
  APIs, optional dependencies, and the difference between provider data and a
  certified court record.
- Exercise exact CPF search, filters, headers and movements, empty pages with
  continuation, request limits, partial errors, and explicit monitor creation
  and reconciliation using synthetic responses. Never log identifiers or
  use real credentials, real cases, or billable calls in tests.
- Verify a write is never retried implicitly. An ambiguous monitor creation
  stays unresolved unless supported by separate evidence; a lookup shows an
  existing monitor, not which POST created it.
- Build the wheel and source distribution; install each in a fresh environment.
  Run the offline suite against the installed wheel on all CI matrix versions.
- Check that the declared version and release notes match the candidate commit.
  Record limits not verified offline, particularly billing, live provider
  behavior, and monitoring status. Publication is a separate maintainer step.
