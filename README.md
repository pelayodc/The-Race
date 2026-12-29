![The Race banner](img/banner.png)

# The Race

![Coverage](img/coverage.svg)

The Race is a League of Legends Discord bot for running a Solo/Duo leaderboard and related server workflows. It tracks ranked progress, daily LP movement, recent games, MVP/crown status, patch notes, linked Discord accounts, personal reports, and matchmaking queues from Discord.

## Features

- Live Solo/Duo leaderboard with LP, rank, position, recent-game context, and live in-game status indicator (`🎮`).
- Secondary accounts hidden from the public leaderboard and daily image, with an on-demand Full leaderboard button.
- SoloQ player subscriptions via DM notifications when tracked players start or finish a ranked game.
- Daily ranking image generation and posting.
- MVP and crown tracking based on recent match performance.
- Patch note checks and manual patch lookup.
- Discord account linking for localized personal `/me` reports.
- Matchmaking queue with random, balanced-rank, and captain modes.
- Admin panel for configuration, status, logs, database backups, force refreshes, and persistent messages.
- PostgreSQL persistence with Docker Compose deployment.
- Two-week SoloQ Challenges with 72-hour registration, 15 games per week, custom points, Blue Shell challenges, and moderation through `/soloq_challenge`. See [challenge rules and setup](docs/wiki/SoloQ-Challenge.md).

To simulate a complete challenge without Discord, Riot or database access, run
`python3 scripts/simulate_challenge.py` and open `simulation-report/index.html`.
The report includes checks, standings and match histories. CI publishes the same
report as the `soloq-challenge-simulation` artifact.
- Multi-language Discord UI strings through `src/locales/`.

## Documentation

Detailed documentation is staged in [`docs/wiki/`](docs/wiki/) for GitHub Wiki publication:

- [Wiki Home](docs/wiki/Home.md)
- [Project Scope](docs/wiki/Project-Scope.md)
- [Setup and Configuration](docs/wiki/Setup-and-Configuration.md)
- [Operations Guide](docs/wiki/Operations-Guide.md)
- [Code Map](docs/wiki/Code-Map.md)
- [State and Artifacts](docs/wiki/State-and-Artifacts.md)
- [Troubleshooting](docs/wiki/Troubleshooting.md)
- [Contributing to The Race](docs/wiki/Contributing-to-The-Race.md)

The GitHub Wiki can be published manually with `scripts/publish_wiki.sh` or automatically through the `Publish GitHub Wiki` GitHub Actions workflow when `docs/wiki/**` changes on `main` or `master`.

## Quick Start

### Prerequisites

- Python 3.11+ (Docker and CI use Python 3.12)
- PostgreSQL 14+ if running without Docker
- Discord bot token
- Riot API key
- A Discord server where the bot can send messages and embeds

### Setup

1. Copy the environment template:

   ```bash
   cp .env.example .env
   ```

2. Fill in at least:

   ```env
   DISCORD_TOKEN=your-discord-token
   RIOT_API_KEY=your-riot-api-key
   DISCORD_CHANNEL=123456789012345678
   ```

3. Start the bot and database:

   ```bash
   docker compose up --build
   ```

4. In Discord, use `/admin_setup` to create the administration message, then configure the leaderboard and matchmaking channels from the admin panel.

### Local Python Setup

For development without Docker, install dependencies and point `DATABASE_URL` at a PostgreSQL database:

   ```bash
   python3 -m pip install -r requirements.txt
   python3 src/main.py
   ```

If a legacy `data.json` exists and the PostgreSQL database is empty, the bot imports it automatically on startup when `AUTO_MIGRATE_JSON=true`.

For full setup details, permissions, channel configuration, and first-run checks, see [Setup and Configuration](docs/wiki/Setup-and-Configuration.md).

## Screenshots

Ranking image:

![Ranking image](img/Rank_list1.png)

Daily ranking image:

![Daily ranking image](img/Daily_Rank_list1.png)

Command example:

![Command example](img/Screenshot_1.png)

Patch note example:

![Patch note example](img/Screenshot_4.png)

## Repository Layout

- `src/`: bot runtime, Discord commands/events, admin panel, leaderboard, SoloQ subscriptions, matchmaking, linked accounts, personal reports, state, PostgreSQL storage, localization, and utilities.
- `src/Imgs/`: rank icons, champion icons, and generated/downloaded visual assets used by image rendering.
- `tests/`: pytest unit and PostgreSQL integration test suite.
- `scripts/`: operational scripts (`publish_wiki.sh`, `export_db_backup.py`).
- `docs/wiki/`: GitHub Wiki-ready documentation.
- `Dockerfile` and `docker-compose.yml`: containerized bot and PostgreSQL runtime.

See [Code Map](docs/wiki/Code-Map.md) and [State and Artifacts](docs/wiki/State-and-Artifacts.md) for details.

## Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and [Contributing to The Race](docs/wiki/Contributing-to-The-Race.md) before changing code. Changes should preserve Discord UX, Riot API discipline, state safety, localization, and focused verification.

## Testing

Install development dependencies and run the fast local suite:

```bash
python3 -m pip install -r requirements.txt -r requirements-dev.txt
pytest -m "not postgres"
```

To run the complete suite, configure `DATABASE_URL` for a dedicated disposable PostgreSQL database and run `pytest`. Its name must start with `test_` or end with `_test` (for example, `therace_test`); the tests recreate its tables. Never use the bot's production database. Tests mock Discord/Riot interactions and do not require real tokens.

## License

The Race is licensed under the [CC BY-NC-SA 4.0 License](https://creativecommons.org/licenses/by-nc-sa/4.0/deed.en).

![Footer](img/footer.png)
