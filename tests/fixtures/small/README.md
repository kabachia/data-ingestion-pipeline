# Small fixture

A hand-made dataset covering each kind of problem in the real extracts, with known answers.
It is used by `tests/integration/test_pipeline.py`. Each row's purpose:

- **leads**: L-1/L-2 are one person (email case and `+tag`), before and after the program
  rename; L-3 has no email and shares Rose's phone, so it belongs to her by phone fallback;
  L-4 is identified by phone only; L-5 uses a named campaign and a text date; L-6 has an
  unknown program and is rejected. L-1 was created 14 days before the 2026-01 intake, the
  boundary of the attribution rule.
- **applications**: APP-3 names a lead that does not exist; APP-4 is applied a year after its
  decision (future date) and is rejected.
- **payments**: T-1 appears twice, identical after normalisation; T-2 is in USD; T-3 is a
  refund; T-4 has no application (an unknown student).
- **campaigns**: spend as `Ksh 30,000`, `$300` with a blank currency, and a bare number.
