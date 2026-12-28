# Operations Guide

## SoloQ Challenge Administration

The persistent administration panel includes a **SoloQ Challenge** button. The
private administration section selector offers the same entry. Both require
Manage Server in the configured server and open the challenge administration menu.
If no edition exists, use **Create edition** to open the three-day registration.
The `/soloq_challenge` command remains available. See [[SoloQ-Challenge]].

## Server and Administrator Restrictions

The global leaderboard, linked accounts and matchmaking belong to one server.
Set `DISCORD_GUILD_ID` explicitly, or let the bot infer it from the cached
`DISCORD_CHANNEL`. If neither can identify the server, administrative access is
denied. Other servers cannot use the slash commands or administer this shared state.
`/add`, `/remove`, `/admin_matchmaking` and forced `/patch` checks require Manage
Server; enabling leaderboard chat commands does not remove this requirement.
Manual `/patch` checks have a per-server 60-second cooldown.

Run one bot instance per deployment. Matchmaking locks and Riot request budgets
are local to each process. PostgreSQL integration tests require a disposable
database named `test_*` or `*_test`.

## Scheduled Leaderboard and Daily Image Updates

`src/bot_events.py` registers `updateRaceImage`, which runs as a background loop. The loop:

- Estimates Riot API calls from configured summoners and high-elo cache age.
- Dynamically adjusts its interval using `REQUESTS`.
- Skips work while Riot backoff is active.
- Runs a daily update after the configured `DAILY` hour in Europe/Madrid time.
- Generates `Daily Rank list.png` for daily updates and sends it to `DISCORD_CHANNEL`.
- Performs normal leaderboard refreshes and edits or creates the leaderboard embed in the configured leaderboard channel.

Runtime status is stored through `set_leaderboard_runtime_status()` and `set_daily_image_status()` in `src/leaderboard.py`.

## Patch Notes Checks

`updatePatchNotes` runs every 120 minutes and uses `checkForNewPatchNotes()` in `src/utils/dataUtils.py`. When a new patch is detected, it posts the patch message and optional image to `DISCORD_CHANNEL`.

The administrator-only `/patch` command runs the same check manually with force behavior.

## Admin Panel Overview

The persistent admin message is created with `/admin_setup` and rendered by `src/admin_panel.py`. Admin actions require `Manage Server` through `require_admin_interaction()` in `src/discord_helpers.py`.

Main admin areas:

- **App settings**: channels, language, and explicit enable/disable actions for `/add /remove`.
- **Leaderboard users**: select a platform before entering a Riot ID; the routing region is automatic. Removing a summoner requires confirmation.
- **Linked accounts**: select a Discord member, then an existing summoner to link, unlink, or set as primary. The first linked account becomes primary; additional links remain secondary until explicitly changed. Unlinking requires confirmation.
- **Link requests**: select a request to inspect its user and summoner, then approve or reject it.
- **Matchmaking**: configure modes, role behavior, locks, and force start.
- **Status**: background task status, Riot backoff, health checks, and permissions.
- **Logs**: category filters, actor search, and the last 24 hours summary.
- **Maintenance**: persistent message recreation, backup download, leaderboard refresh, and daily image generation.

The public admin buttons open a private session owned by the requesting administrator. Use the section selector and Back button to navigate in the same message. Sessions expire 120 seconds after opening; navigation does not extend the deadline. Permissions are checked again for each action. Lists paginate in groups of up to 25 and are refreshed before applying changes.

## Persistent Message Management

Persistent messages are managed in `src/persistent_messages.py`.

- Admin message ID is stored in `adminMessageId`.
- Matchmaking message ID is stored in `matchmakingMessageId`.
- Leaderboard message ID is stored in `leaderboardMessageId`.

Use **Maintenance -> Recreate messages** when messages are missing, stale, or moved. The recreate flow refreshes admin and matchmaking messages and recreates the leaderboard embed from cached rank data when available.

## Force Refresh Controls

The Maintenance section exposes:

- **Force leaderboard refresh**: calls `force_leaderboard_refresh()` and updates the leaderboard embed.
- **Force daily image**: calls `force_daily_rank_image()`, regenerates `Daily Rank list.png`, sends it to `DISCORD_CHANNEL`, and records daily image status.

Both controls respect Riot backoff. If backoff is active, the operator receives a localized message with the retry time.

## Matchmaking Operations

Matchmaking behavior is implemented in `src/matchmaking.py`.

Supported team modes:

- Random
- Balanced rank
- Captains

Additional controls:

- Same-channel or separate voice channels.
- Odd-player policy.
- Role source: cached history, player selection, or admin selection.
- Role mode: off, preferred roles, or inverse roles.
- Captain draft timeout handling.

Public and administrative settings are grouped into Teams, Channels, and Roles. Public controls show current values and disable options locked by administration. Administrators assign roles by selecting a member and a role. Queue removal remains available from the administrative Matchmaking section.

Separate voice channels require Discord permissions to manage channels and move members. Empty generated team channels are cleaned up after voice state updates.

## Linked Account Operations

Linked accounts are implemented in `src/linked_accounts.py`.

Users can request a link with `/link_discord`. Requests expire after 24 hours. Multiple users can submit a claim for the same account. Verify the claimant controls the Riot account before approving a request. Approval closes the other pending claims for that account.

Admins can:

- Link a summoner to a Discord user.
- Unlink a summoner.
- Set the primary summoner.
- Approve or reject pending requests.

The link state is mirrored into summoner records and the `discordLinks` map stored in PostgreSQL runtime state.

## SoloQ Subscriptions and Secondary Account Visibility

Open Subscriptions below the leaderboard. Available players lists the Top 25 eligible primary accounts. Selecting a player shows their current server display name, summoner, and subscription state; use Subscribe or Cancel subscription to apply the change. Subscribing requires a successful confirmation DM.

My subscriptions also includes previously subscribed players outside the current eligible list, so those subscriptions can still be cancelled. The private menu lasts 120 seconds and does not change the monitoring scope. Selecting a player alone never changes a subscription.

Additional leaderboard visibility behavior (`src/solo_queue.py` and `LeaderboardView` in `src/leaderboard.py`):

- **Public leaderboard & daily image**: Secondary accounts (`discordPrimary: false`) are hidden from the public leaderboard embed and `Daily Rank list.png`; visible entries are renumbered and show linked Discord display names.
- **Full leaderboard button**: Opens an ephemeral embed including all tracked accounts (primaries and secondaries) with Riot game names and original positions.
- **Live game indicator**: Primary linked accounts currently in a Solo/Duo game (queue ID `420`) display `🎮` next to their name and as the leading slot in the last-5-games column (shifting recent history).
- **Start/finish & pending finish retries**: When a tracked player starts a SoloQ game, subscribers receive a DM. When the game ends, if the final match payload is not yet cached, it is queued under `soloQueuePendingFinish` and retried on subsequent refreshes until the result and LP delta can be sent.

## Data Backup

The **Maintenance -> Download backup** action attaches the PostgreSQL runtime state as JSON and audit events as JSONL to the private menu. Download the files before navigating away or the session expires. Use this before manual data recovery or migration work.

For command-line backups, run:

```bash
python3 scripts/export_db_backup.py > data-backup.json
```

Legacy `data.json` is only used as an import source when migrating an empty database.

## CI Validation and Coverage Badge

The `CI` workflow (`.github/workflows/ci.yml`) runs on pushes and pull requests to `main`/`master`/`develop` with a PostgreSQL 16 service container. It:

1. Compiles Python modules (`python -m compileall -q src scripts`).
2. Validates all locale JSON files in `src/locales/`.
3. Runs `pytest --cov=src --cov-report=term-missing --cov-report=xml`.
4. Generates `img/coverage.svg` via `genbadge coverage` and commits the updated badge on pushes to `main` or `master` when it changes.

## Publishing the GitHub Wiki

The repository keeps wiki source pages in `docs/wiki/`.

Manual publication:

```bash
scripts/publish_wiki.sh
```

Automatic publication:

- The `Publish GitHub Wiki` GitHub Actions workflow runs when `docs/wiki/**`, `scripts/publish_wiki.sh`, or the workflow file changes on `main` or `master`.
- The workflow uses `GITHUB_TOKEN` to push to `<repository>.wiki.git`.
- The GitHub Wiki must be enabled and initialized at least once in repository settings.

If the wiki remote cannot be cloned, confirm that the wiki is enabled and that the repository token has permission to write contents.
