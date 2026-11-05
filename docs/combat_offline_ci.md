# Combat offline acceptance

The `combat-offline-contract` job in the existing CI workflow runs the bounded
selectors in `scripts/ci/combat_acceptance.py`. The command is also the local
entry point:

```powershell
py scripts/ci/combat_acceptance.py backend
py scripts/ci/combat_acceptance.py browser
```

Browser mode requires the existing frontend at `127.0.0.1:3000`. CI starts and
stops its own frontend; local acceptance can use an already running frontend.
The browser intercepts every API call into the existing TestClient and writes
only to `tmp_path` SQLite. It does not require a backend on 18501 or a real API
key. Python Playwright is declared in the existing development extra.

## Isolation contract

`tests/synthetic_combat_world.py` constructs characters, a faction, public Lore,
native skill profiles and six constellations from code. Stage A/B fixtures and
Authoring Draft fixtures retain their mechanism scenarios with synthetic role
identities. No packaged data is copied to create this world.

The Combat autouse fixture injects that root into existing loader seams and
uses an unmanaged empty Reference Corpus for this non-reference test scope.
It redirects default Provider settings and SQLite to temporary paths and
rejects packaged/private Canon file opens, user app-data access, non-temporary
SQLite connections and external socket connections. An import subprocess also
checks that importing the main modules does not open private Canon.

The production data-root completeness check, Canon readers and application
behavior are unchanged. These injections apply only to Combat tests.

`COMBAT_CI=1` rejects selected `private_canon` tests and fails on skipped selected
tests. This makes missing browser prerequisites or local-only fixtures visible
failures rather than apparent acceptance passes. `combat_browser` identifies
the explicitly opted-in browser cases.

Outside CI, selecting a local-only test also requires the explicit
`COMBAT_PRIVATE_CANON=1` opt-in; otherwise it fails before opening any private
data. The main pytest CI command explicitly deselects `private_canon` rather than
silently treating unavailable historical data as a successful test.

## Explicit exclusions

Stage B and optional-R stored-response regressions now construct independent
synthetic attempts and round-trip them through the existing artifact store using
the test protector. Decision-review tests build a 33-entry synthetic numeric
audit in temporary SQLite. These cases run offline without local artifact roots,
DPAPI, or the retained private numeric JSON. No original artifact is modified.

Tests of the actual approved design catalog remain explicitly `private_canon`
and outside the minimum job. Their private assets need separate authorization;
they are not counted as CI passes. The bounded backend job also includes the six
V1 compiler compatibility cases; V1 keeps its legacy duration targets and does
not acquire a fabricated V2 Mechanic Program.

The older Node product E2E suite using `combat_authoring_fake_server.py` is not
an implicit dependency of this job. Its backend now constructs synthetic data,
but the suite still needs its own explicit orchestration before it is activated
as an additional CI gate.

## Private resource and package boundary

The current `src/along_street_resources/data` is not an approved public synthetic
example set. It contains actual project Canon/Lore alongside schemas and a
Reference Corpus that need their own review. The setuptools `package-data`
configuration includes YAML, YML and Markdown below it. Several of these paths
already exist in HEAD; ignore rules do not remove historical content.

Do not stage, relocate or rewrite these resources as part of Combat isolation.
A separately approved migration should enumerate each resource and consumer,
provide a complete public synthetic runtime dataset, and keep private production
data on the existing explicit external-data-root route. It must cover default
CanonChecker, KnowledgeResolver, Story loaders, Reference Corpus and runtime
package smoke tests before changing package inclusion. No such migration or Git
history operation is implemented here.

The Phase 2A acceptance report distinguishes the bounded local gate from the
extended compatibility suite. Existing V1 IR compilation failures are not hidden
by skips, xfail or weaker assertions. A clean-checkout CI pass can only be claimed
after the approved dependency files have actually entered version control.
