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
ACTIVITY_HOST=0.0.0.0
ACTIVITY_PORT=8080
DISCORD_CLIENT_ID=your-discord-application-id
DISCORD_CLIENT_SECRET=your-discord-oauth2-client-secret
ACTIVITY_SESSION_SECRET=optional-random-string
```

If `ACTIVITY_SESSION_SECRET` is omitted, a random secret is generated on each bot startup.

## Discord Developer Portal Setup

1. Open your bot application in the **Discord Developer Portal**.
2. Go to **Activities → Settings** and enable **Activities**.
3. Under **OAuth2**, copy the **Client ID** and **Client Secret** into `.env`.
4. Expose `ACTIVITY_PORT` (`8080`) over **HTTPS** using a reverse proxy (Caddy/Nginx) or **Cloudflare Tunnel**.
5. Under **Activities → URL Mappings**, map `/` to your public HTTPS domain (without `https://`).
6. Launch the Activity in any voice channel of your server when a Captains draft is active.

## Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/` | Public | Static draft board UI (`src/activity/index.html`) |
| `GET` | `/api/config` | Public | Returns `{ clientId, enabled }` |
| `POST` | `/api/token` | OAuth2 code | Verifies guild + member and issues HMAC session token |
| `GET` | `/api/draft` | Bearer / `?token=` | Current draft snapshot JSON |
| `POST` | `/api/draft/pick` | Bearer / `?token=` | Submits a pick (turn captain only) |
| `GET` | `/api/draft/stream` | Bearer / `?token=` | Server-Sent Events stream of live draft updates |
