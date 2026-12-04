# V6 Candidate Acceptance Contract

V6 candidate acceptance is scoped to one Generation Run, its source fingerprint,
its candidate fingerprint, and one Authoring Draft. A successful acceptance is
bound to the Draft revision by compare-and-swap and is committed with its audit
inside one `IMMEDIATE` SQLite transaction.

`PARTIAL` acceptance may be followed by another `PARTIAL` acceptance only when
the selected skills, constellations, numeric targets, core concept, and Typed
State scope do not overlap any successful acceptance audit for that Run. A
replayed or overlapping scope returns HTTP 409 without writing a Draft revision
or another audit. `FULL` is available only before any partial acceptance. After
a partial write, full replacement is disabled; a new Generation Run is required
to review a full candidate. A successful `FULL` acceptance is read-only history.

The audit stores the source and candidate fingerprints, a stable acceptance
fingerprint, the normalized selection, the resulting coverage state, and the
Draft revision transition. Older successful audits remain readable when their
selection and candidate fingerprint can be verified against the current Run;
an unverifiable history fails closed and cannot be applied again.
