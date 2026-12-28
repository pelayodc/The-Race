const RANK_ICON_NAMES = {
  IRON: "Iron.png",
  BRONZE: "Bronze.png",
  SILVER: "Silver.png",
  GOLD: "Gold.png",
  PLATINUM: "Platinum.png",
  EMERALD: "Emerald.png",
  DIAMOND: "Diamond.png",
  MASTER: "Master.png",
  GRANDMASTER: "Grandmaster.png",
  CHALLENGER: "Challenger.png",
};

let sessionToken = null;
let eventSource = null;
let currentState = null;
let timerInterval = null;
let remainingSeconds = 0;
let timeoutSeconds = 90;

const els = {
  authScreen: document.getElementById("auth-screen"),
  authTitle: document.getElementById("auth-title"),
  authMessage: document.getElementById("auth-message"),
  emptyScreen: document.getElementById("empty-screen"),
  queuePill: document.getElementById("queue-pill"),
  modePill: document.getElementById("mode-pill"),
  draftBoard: document.getElementById("draft-board"),
  turnBanner: document.getElementById("turn-banner"),
  turnText: document.getElementById("turn-text"),
  timerSeconds: document.getElementById("timer-seconds"),
  timerFill: document.getElementById("timer-fill"),
  connectionDot: document.getElementById("connection-dot"),
  connectionLabel: document.getElementById("connection-label"),
  teamOneList: document.getElementById("team-one-list"),
  teamTwoList: document.getElementById("team-two-list"),
  poolList: document.getElementById("pool-list"),
  blueScore: document.getElementById("blue-score"),
  redScore: document.getElementById("red-score"),
  poolCount: document.getElementById("pool-count"),
  pickOrderBar: document.getElementById("pick-order-bar"),
  pickOrderStrip: document.getElementById("pick-order-strip"),
  toast: document.getElementById("toast"),
};

function showToast(message, durationMs = 3000) {
  els.toast.textContent = message;
  els.toast.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => els.toast.classList.add("hidden"), durationMs);
}

function showAuthError(title, message) {
  els.authTitle.textContent = title;
  els.authMessage.textContent = message;
  const spinner = els.authScreen.querySelector(".spinner");
  if (spinner) spinner.classList.add("hidden");
  els.authScreen.classList.remove("hidden");
  els.emptyScreen.classList.add("hidden");
  els.draftBoard.classList.add("hidden");
  els.turnBanner.classList.add("hidden");
  els.pickOrderBar.classList.add("hidden");
}

function setConnection(online, label) {
  els.connectionDot.className = `dot ${online ? "online" : "offline"}`;
  els.connectionLabel.textContent = label;
}

function renderTimer() {
  els.timerSeconds.textContent = `${remainingSeconds}s`;
  const pct = timeoutSeconds > 0 ? Math.max(0, Math.min(100, (remainingSeconds / timeoutSeconds) * 100)) : 0;
  els.timerFill.style.width = `${pct}%`;
  els.timerFill.classList.toggle("urgent", remainingSeconds <= 15);
}

function startTimer(seconds, total) {
  remainingSeconds = Math.max(0, seconds);
  timeoutSeconds = Math.max(1, total || 90);
  renderTimer();
  clearInterval(timerInterval);
  timerInterval = setInterval(() => {
    if (remainingSeconds > 0) {
      remainingSeconds -= 1;
      renderTimer();
    }
  }, 1000);
}

function buildPlayerCard(player, { showPick = false, canPick = false } = {}) {
  const card = document.createElement("div");
  card.className = "player-card";
  if (player.isCaptain) card.classList.add("captain");
  if (showPick && canPick) card.classList.add("pickable");

  const top = document.createElement("div");
  top.className = "card-top";

  const avatarWrap = document.createElement("div");
  avatarWrap.className = "avatar-wrap";

  const iconFile = player.tier ? RANK_ICON_NAMES[player.tier] : null;
  if (player.avatarUrl) {
    const avatarImg = document.createElement("img");
    avatarImg.className = "discord-avatar";
    avatarImg.src = player.avatarUrl;
    avatarImg.alt = player.displayName;
    avatarImg.onerror = () => {
      avatarImg.remove();
      const fallback = document.createElement("div");
      fallback.className = "rank-fallback";
      fallback.textContent = (player.displayName || "?").charAt(0).toUpperCase();
      avatarWrap.prepend(fallback);
    };
    avatarWrap.appendChild(avatarImg);
    if (iconFile) {
      const rankBadge = document.createElement("img");
      rankBadge.className = "rank-badge-mini";
      rankBadge.src = `/assets/ranks/${iconFile}`;
      rankBadge.alt = player.tier;
      avatarWrap.appendChild(rankBadge);
    }
  } else if (iconFile) {
    const img = document.createElement("img");
    img.className = "rank-icon";
    img.src = `/assets/ranks/${iconFile}`;
    img.alt = player.tier;
    avatarWrap.appendChild(img);
  } else {
    const fallback = document.createElement("div");
    fallback.className = "rank-fallback";
    fallback.textContent = (player.displayName || "?").charAt(0).toUpperCase();
    avatarWrap.appendChild(fallback);
  }
  top.appendChild(avatarWrap);

  const meta = document.createElement("div");
  meta.className = "player-meta";

  const name = document.createElement("div");
  name.className = "player-name";
  name.textContent = player.isCaptain ? `👑 ${player.displayName}` : player.displayName;
  meta.appendChild(name);

  const summoner = document.createElement("div");
  summoner.className = "player-summoner";
  summoner.textContent = player.summonerFullName;
  meta.appendChild(summoner);

  top.appendChild(meta);

  const scorePill = document.createElement("span");
  scorePill.className = "score-pill";
  scorePill.textContent = `${player.score ?? 0} pts`;
  top.appendChild(scorePill);

  card.appendChild(top);

  const bottom = document.createElement("div");
  bottom.className = "card-bottom";

  const rankText = document.createElement("span");
  const lpText = player.leaguePoints != null ? ` · ${player.leaguePoints} LP` : "";
  rankText.textContent = `${player.tierLabel}${lpText}`;
  bottom.appendChild(rankText);

  const role = document.createElement("span");
  role.className = "role-pill";
  role.textContent = player.role || "Fill";
  bottom.appendChild(role);

  card.appendChild(bottom);

  if (showPick) {
    const btn = document.createElement("button");
    btn.className = "pick-btn";
    btn.textContent = canPick ? "Pick Player" : "Waiting…";
    btn.disabled = !canPick;
    if (canPick) {
      btn.addEventListener("click", () => submitPick(player.userId, btn));
    }
    card.appendChild(btn);
  }

  return card;
}

function renderPickOrder(draft) {
  els.pickOrderStrip.innerHTML = "";
  const firstCaptain = draft.captainIds[0];
  draft.pickOrder.forEach((cid, idx) => {
    const chip = document.createElement("span");
    const isTeamOne = cid === firstCaptain;
    chip.className = `order-chip ${isTeamOne ? "team-one" : "team-two"}`;
    if (idx < draft.pickIndex) chip.classList.add("done");
    if (idx === draft.pickIndex) chip.classList.add("current");
    chip.textContent = `#${idx + 1} ${isTeamOne ? "Blue" : "Red"}`;
    els.pickOrderStrip.appendChild(chip);
  });
}

function renderState(state) {
  currentState = state;
  els.authScreen.classList.add("hidden");

  if (!state.active || !state.draft) {
    clearInterval(timerInterval);
    els.draftBoard.classList.add("hidden");
    els.turnBanner.classList.add("hidden");
    els.pickOrderBar.classList.add("hidden");
    els.emptyScreen.classList.remove("hidden");
    els.queuePill.textContent = `Queue: ${state.queueCount || 0}/10`;
    els.modePill.textContent = `Mode: ${state.teamMode || "—"}`;
    return;
  }

  els.emptyScreen.classList.add("hidden");
  els.draftBoard.classList.remove("hidden");
  els.turnBanner.classList.remove("hidden");
  els.pickOrderBar.classList.remove("hidden");

  const { draft, viewer } = state;
  const isYourTurn = Boolean(viewer && viewer.isYourTurn);
  const turnIsBlue = draft.turnCaptainId === draft.captainIds[0];
  els.turnBanner.classList.toggle("your-turn", isYourTurn);
  els.turnText.textContent = isYourTurn
    ? "YOUR TURN — Pick a player!"
    : draft.turnCaptainId
      ? `${turnIsBlue ? "Blue" : "Red"} Captain is picking…`
      : "Finishing draft…";

  startTimer(draft.remainingSeconds, draft.timeoutSeconds);

  els.teamOneList.innerHTML = "";
  draft.teamOne.forEach((p) => els.teamOneList.appendChild(buildPlayerCard(p)));
  els.blueScore.textContent = `${draft.teamOneScore} pts`;

  els.teamTwoList.innerHTML = "";
  draft.teamTwo.forEach((p) => els.teamTwoList.appendChild(buildPlayerCard(p)));
  els.redScore.textContent = `${draft.teamTwoScore} pts`;

  els.poolList.innerHTML = "";
  draft.remainingPlayers.forEach((p) => {
    els.poolList.appendChild(buildPlayerCard(p, { showPick: true, canPick: isYourTurn }));
  });
  els.poolCount.textContent = `${draft.remainingPlayers.length} left`;

  renderPickOrder(draft);
}

async function submitPick(playerId, btn) {
  btn.disabled = true;
  try {
    const resp = await fetch("/api/draft/pick", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${sessionToken}`,
      },
      body: JSON.stringify({ playerId }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showToast(data.error || "Pick failed.");
      if (currentState) renderState(currentState);
      return;
    }
    showToast(data.finished ? "Draft complete! Teams announced in Discord." : data.message);
    if (data.state) renderState(data.state);
  } catch (_err) {
    showToast("Network error submitting pick.");
    if (currentState) renderState(currentState);
  }
}

function connectStream() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource(`/api/draft/stream?token=${encodeURIComponent(sessionToken)}`);

  eventSource.onopen = () => setConnection(true, "Live");
  eventSource.addEventListener("draft", (evt) => {
    try {
      renderState(JSON.parse(evt.data));
    } catch (_err) {
      // ignore malformed event
    }
  });
  eventSource.onerror = () => {
    setConnection(false, "Reconnecting…");
  };
}

async function bootstrapDiscordActivity() {
  const configResp = await fetch("/api/config");
  const config = await configResp.json();
  if (!config.enabled || !config.clientId) {
    showAuthError(
      "Activity Not Configured",
      "Set DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET in the bot environment to enable Discord OAuth2."
    );
    return;
  }

  let DiscordSDK;
  try {
    ({ DiscordSDK } = await import("./vendor/discord-sdk.mjs?v=2"));
  } catch (err) {
    console.error("Failed to load local Discord SDK:", err);
    showAuthError(
      "Discord SDK Unavailable",
      `Could not load the Discord SDK (${err?.message || "unknown error"}).`
    );
    return;
  }

  const discordSdk = new DiscordSDK(config.clientId);
  await discordSdk.ready();

  const { code } = await discordSdk.commands.authorize({
    client_id: config.clientId,
    response_type: "code",
    state: "",
    prompt: "none",
    scope: ["identify"],
  });

  const tokenResp = await fetch("/api/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code, guild_id: discordSdk.guildId }),
  });
  const tokenData = await tokenResp.json();
  if (!tokenResp.ok) {
    showAuthError(
      "Access Denied",
      tokenData.error === "guild_not_authorized"
        ? "This private Activity is only available in servers where The Race bot is installed."
        : "Could not verify your Discord session for this server."
    );
    return;
  }

  await discordSdk.commands.authenticate({ access_token: tokenData.access_token });
  sessionToken = tokenData.session_token;
  connectStream();
}

bootstrapDiscordActivity().catch((err) => {
  showAuthError("Connection Failed", err?.message || "Unexpected error starting the draft board.");
});
