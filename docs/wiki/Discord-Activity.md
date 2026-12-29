# Discord Activity — Captain Draft

The Race includes an optional, lightweight **Discord Activity** served directly from the bot container (`aiohttp` + static HTML/CSS/JS) to display and run the Captain Draft visually inside Discord.

## Privacy Model

The Activity is restricted **only to servers where the bot is installed** (and allowed by `DISCORD_GUILD_ID` when set):

1. In the **Discord Developer Portal**, keep the Activity **unlisted / private** (do **not** submit it for public discovery, and restrict installation to Guild Install).
2. The backend (`src/activity_server.py`) performs server-side Discord OAuth2 token exchange (`POST /api/token`), checks that `guild_id` is in `bot.guilds` and passes `guild_is_allowed(guild)`, and verifies the user is a member of that guild.
3. Unauthorized guilds or unauthenticated requests receive `401` / `403`.
4. Authenticated sessions receive an HMAC-SHA256 signed token used for `GET /api/draft`, `POST /api/draft/pick`, and the real-time SSE stream (`GET /api/draft/stream`).

## Environment Variables

```env
ACTIVITY_ENABLED=true
ACTIVITY_DOMAIN=your-subdomain.duckdns.org
ACTIVITY_HOST=0.0.0.0
ACTIVITY_PORT=8080
DISCORD_CLIENT_ID=your-discord-application-id
DISCORD_CLIENT_SECRET=your-discord-oauth2-client-secret
ACTIVITY_SESSION_SECRET=optional-random-string
```

If `ACTIVITY_SESSION_SECRET` is omitted, a random secret is generated on each bot startup.

## Running with Bundled Caddy (Automatic HTTPS)

The repository includes a `Caddyfile` and an optional `caddy:2-alpine` service in `docker-compose.yml` under the `activity` profile. You do not need to install Caddy on the host OS:

1. Point a domain (e.g. a free [DuckDNS](https://www.duckdns.org/) subdomain) at your VM's public IP and set `ACTIVITY_DOMAIN` in `.env`.
2. Open TCP ports `80` and `443` in your firewall (no need to expose `8080`).
3. Start the stack with the `activity` profile:

   ```bash
   docker compose --profile activity up -d --build
   ```

Caddy reaches the bot internally at `bot:8080`, obtains a Let's Encrypt certificate automatically, and persists it in the `caddy-data` / `caddy-config` Docker volumes.

## Discord Developer Portal Setup

1. Open your bot application in the **Discord Developer Portal**.
2. Go to **Activities → Settings** and enable **Activities**.
3. Under **OAuth2**, copy the **Client ID** and **Client Secret** into `.env`.
4. Under **Activities → URL Mappings**, map `/` to your `ACTIVITY_DOMAIN` (without `https://`).
5. Launch the Activity in any voice channel of your server when a Captains draft is active.

## Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/` | Public | Static draft board UI (`src/activity/index.html`) |
| `GET` | `/api/config` | Public | Returns `{ clientId, enabled }` |
| `POST` | `/api/token` | OAuth2 code | Verifies guild + member and issues HMAC session token |
| `GET` | `/api/draft` | Bearer / `?token=` | Current draft snapshot JSON |
| `POST` | `/api/draft/pick` | Bearer / `?token=` | Submits a pick (turn captain only) |
| `GET` | `/api/draft/stream` | Bearer / `?token=` | Server-Sent Events stream of live draft updates |
