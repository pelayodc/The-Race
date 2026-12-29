# Security and Performance Review

Code review of Discord entry points, private sessions, account linking,
subscriptions, challenge collection/rules, matchmaking, persistence, external
requests, Docker build inputs and GitHub workflows. Findings below distinguish
implemented corrections from follow-up work. This is not a penetration test or
a dependency vulnerability certification.

## Corrected

- **High: missing command authorization.** `/add`, `/remove` and
  `/admin_matchmaking` now require administrator authorization independently of
  feature toggles. Forced `/patch` checks are also restricted and rate-limited.
- **High: shared state accessible from another server.** Slash commands, public
  persistent buttons and matchmaking voice events check the configured guild.
  Matchmaking records the guild that created each set of team channels.
- **High: unverified account reservations.** A verified account owner can replace
  pending registrations claiming that PUUID; an approved registration cannot be
  overwritten. Replacement is audited.
- **High: stale snapshot writes.** Routine PostgreSQL saves update changed rows
  in one transaction and reject overlapping edits. Legacy JSON saves merge
  changes under an in-process lock. Explicit imports can still replace state.
- **Medium: pending Discord link claims.** Multiple members can request the same
  Riot account. Requests expire after 24 hours. An administrator verifies
  ownership and approves the appropriate request.
- **Medium: unvalidated patch-note redirects.** The index, articles and images
  validate each redirect destination before sending the next request. Authenticated
  Riot API calls disable redirects.
- **Medium: vulnerable runtime dependencies.** Docker and CI now use Python 3.12.
  The dependencies require Pillow 13 or later and a newer Psycopg binary. CI
  checks the version of the loaded PostgreSQL client library.
- **High: destructive integration test configuration.** The PostgreSQL fixture
  rejects database names other than `test_*` or `*_test` before initializing or
  dropping tables. Operators must still supply a disposable database and user.
- **Medium: duplicate matchmaking starts.** An in-process lock rejects concurrent
  team/channel creation. Join/leave operations stop during that transition. This
  is not a distributed lock or a guarantee across multiple bot instances.
- **Medium: voice channel permission exposure.** Generated team channels preserve
  source/category overwrites instead of explicitly granting everyone access.
- **Medium: excessive CI credentials.** Tests use read-only repository permissions
  and checkout without persisted credentials. Badge publication runs in a separate
  narrowly scoped write-enabled job after successful tests.
- **Availability hardening.** Legacy HTTP requests now have bounded timeouts;
  Riot transport failures return the existing failure tuples and record sanitized
  errors. PostgreSQL connections, pool waits, statements and row locks have bounded
  waits. Champion icon downloads use HTTPS. New summoner lookups URL-encode Riot
  IDs and pass the token in a header instead of the URL.
- **Docker build hygiene.** Environment variants, local credential/tool folders,
  logs and simulation output are excluded from the build context.

## Optimizations Implemented

- Challenge history recovery scans the channel once per publication batch rather
  than once per missing message ID, preserving crash-recovery markers.
- Challenge collection rotates the first guild each tick to prevent a fixed guild
  from consuming the shared budget every cycle. Budget cleanup runs in `finally`,
  and a failing guild no longer prevents the next guild from being processed.
- Channel IDs are persisted only when they change, avoiding recurring whole-document
  challenge writes for unchanged channels.
- Subscription writes target a single runtime value and use a PostgreSQL row lock
  rather than rewriting summoners, matches, timelines and unrelated settings.

## Follow-Up Work

1. **High availability risk: synchronous work remains on the event loop.**
   Legacy Riot collection, image generation and SQLAlchemy operations can still
   stall Discord handling, despite bounded waits. Introduce an async repository/
   HTTP layer or worker ownership for complete transactions.
2. **Medium: unbounded cache and challenge document growth.** Every legacy load
   reads cached matches/timelines, while each challenge edit rewrites all editions
   for the guild. Separate editions/records/deliveries, add retention policies,
   and update only changed records.
3. **Medium: repeated historical collection.** Each player scan still paginates
   the whole edition window. Add an incremental cursor with an overlap window and
   recovery tests before reducing the scan range. Rotation improves fairness but
   does not replace distributed rate limiting or guarantee freshness under load.
4. **Hardening: runtime and supply chain.** The Docker image still runs as root.
   Moving to a non-root user requires verifying writable asset/cache paths and
   existing mounts. Review pinned dependencies with a current vulnerability scanner,
   pin action/container digests, and configure branch protection separately.

## Verification and Limits

Automated regressions cover account-claim replacement, command authorization,
server restrictions, admin challenge entry, subscription stale-write reproduction,
safe test database selection, request timeouts, overlapping team creation,
private voice permissions, batched history recovery and scheduler fairness.
The PostgreSQL suite includes targeted-update isolation and rollback tests.

Local tests and the offline challenge simulation do not validate live Discord
permissions or Riot behavior. PostgreSQL integration tests use a disposable
database and also run in CI.
No production deployment, live load test, secrets inspection or current dependency
advisory scan was performed. Workflow permissions must also be checked against
the actual repository settings after publication.
