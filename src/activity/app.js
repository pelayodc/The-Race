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
let activityChannelId = null;
let dismissedMatchFinishedAt = null;
let currentView = "menu";
let leaderboardData = null;
let eventSource = null;
let currentState = null;
let timerInterval = null;
let remainingSeconds = 0;
let timeoutSeconds = 90;

const els = {
  brandHome: document.getElementById("brand-home"),
  topbarSubtitle: document.getElementById("topbar-subtitle"),
  mainNav: document.getElementById("main-nav"),
  navMenu: document.getElementById("nav-menu"),
  navLeaderboard: document.getElementById("nav-leaderboard"),
  navMatchmaking: document.getElementById("nav-matchmaking"),
  authScreen: document.getElementById("auth-screen"),
  authTitle: document.getElementById("auth-title"),
  authMessage: document.getElementById("auth-message"),
  menuScreen: document.getElementById("menu-screen"),
  cardLeaderboard: document.getElementById("card-leaderboard"),
  cardMatchmaking: document.getElementById("card-matchmaking"),
  menuLbBadge: document.getElementById("menu-lb-badge"),
  menuMmBadge: document.getElementById("menu-mm-badge"),
  leaderboardScreen: document.getElementById("leaderboard-screen"),
  lbSubtitle: document.getElementById("lb-subtitle"),
  lbIncludeSecondaries: document.getElementById("lb-include-secondaries"),
  btnLbRefresh: document.getElementById("btn-lb-refresh"),
  lbLoading: document.getElementById("lb-loading"),
  lbEmpty: document.getElementById("lb-empty"),
  lbTable: document.getElementById("lb-table"),
  lbTbody: document.getElementById("lb-tbody"),
  emptyScreen: document.getElementById("empty-screen"),
  queuePill: document.getElementById("queue-pill"),
  modePill: document.getElementById("mode-pill"),
  btnJoin: document.getElementById("btn-join"),
  btnLeave: document.getElementById("btn-leave"),
  btnStart: document.getElementById("btn-start"),
  btnAddVoice: document.getElementById("btn-add-voice"),
  lobbyHint: document.getElementById("lobby-hint"),
  lobbyCount: document.getElementById("lobby-count"),
  lobbyPlayerList: document.getElementById("lobby-player-list"),
  lobbyEmptyPlayers: document.getElementById("lobby-empty-players"),
  selectMyRole: document.getElementById("select-my-role"),
  selectTeamMode: document.getElementById("select-team-mode"),
  selectRoleMode: document.getElementById("select-role-mode"),
  selectRoleSource: document.getElementById("select-role-source"),
  selectVoiceMode: document.getElementById("select-voice-mode"),
  selectOddPolicy: document.getElementById("select-odd-policy"),
  settingsLockNote: document.getElementById("settings-lock-note"),
  draftBoard: document.getElementById("draft-board"),
  resultScreen: document.getElementById("result-screen"),
  resultSubtitle: document.getElementById("result-subtitle"),
  btnBackLobby: document.getElementById("btn-back-lobby"),
  resultBlueScore: document.getElementById("result-blue-score"),
  resultRedScore: document.getElementById("result-red-score"),
  resultTeamOneList: document.getElementById("result-team-one-list"),
  resultTeamTwoList: document.getElementById("result-team-two-list"),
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
  els.mainNav.classList.add("hidden");
  els.menuScreen.classList.add("hidden");
  els.leaderboardScreen.classList.add("hidden");
  els.emptyScreen.classList.add("hidden");
  els.draftBoard.classList.add("hidden");
  els.resultScreen.classList.add("hidden");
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

function populateSelect(selectEl, options, selectedValue, placeholderLabel = null) {
  if (!selectEl) return;
  const sig = JSON.stringify(options || []);
  if (selectEl.dataset.optionsSig !== sig) {
    selectEl.innerHTML = "";
    if (placeholderLabel) {
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = placeholderLabel;
      placeholder.disabled = true;
      selectEl.appendChild(placeholder);
    }
    (options || []).forEach((opt) => {
      const el = document.createElement("option");
      el.value = opt.value;
      el.textContent = opt.label;
      selectEl.appendChild(el);
    });
    selectEl.dataset.optionsSig = sig;
  }
  selectEl.value = selectedValue || "";
}

function renderLobby(state) {
  const queue = state.queue || [];
  const viewer = state.viewer || {};
  const settings = state.settings || {};
  const opts = settings.options || {};
  const inQueue = Boolean(viewer.inQueue);
  const count = state.queueCount ?? queue.length;

  els.queuePill.textContent = `Queue: ${count}/10`;
  const teamModeOpt = (opts.teamModes || []).find((o) => o.value === settings.teamMode);
  els.modePill.textContent = `Mode: ${teamModeOpt ? teamModeOpt.label : (state.teamMode || "—")}`;

  els.btnJoin.classList.toggle("hidden", inQueue);
  els.btnLeave.classList.toggle("hidden", !inQueue);
  els.btnStart.disabled = !inQueue || !state.canStart;
  els.btnAddVoice.classList.toggle("hidden", !viewer.isAdmin);

  if (!inQueue) {
    els.lobbyHint.textContent = "Join the queue to change settings or start the match.";
    els.lobbyHint.classList.remove("hidden");
  } else if (count < 2) {
    els.lobbyHint.textContent = "Need at least 2 players in queue to start.";
    els.lobbyHint.classList.remove("hidden");
  } else {
    els.lobbyHint.classList.add("hidden");
  }

  els.lobbyCount.textContent = `${count} ${count === 1 ? "player" : "players"}`;
  els.lobbyPlayerList.innerHTML = "";
  queue.forEach((p) => els.lobbyPlayerList.appendChild(buildPlayerCard(p)));
  els.lobbyEmptyPlayers.classList.toggle("hidden", queue.length > 0);

  populateSelect(els.selectMyRole, opts.roles, viewer.myRole || "", "Select role…");
  populateSelect(els.selectTeamMode, opts.teamModes, settings.teamMode || state.teamMode);
  populateSelect(els.selectRoleMode, opts.roleModes, settings.roleMode || state.roleMode);
  populateSelect(els.selectRoleSource, opts.roleSources, settings.roleSource || state.roleSource);
  populateSelect(els.selectOddPolicy, opts.oddPolicies, settings.oddPlayersPolicy);
  els.selectVoiceMode.value = settings.separateChannels ? "separate" : "same";

  const teamLocked = Boolean(settings.teamModeForced);
  const voiceLocked = settings.separateChannelsForced !== null && settings.separateChannelsForced !== undefined;

  els.selectMyRole.disabled = !inQueue;
  els.selectTeamMode.disabled = !inQueue || teamLocked;
  els.selectRoleMode.disabled = !inQueue;
  els.selectRoleSource.disabled = !inQueue;
  els.selectVoiceMode.disabled = !inQueue || voiceLocked;
  els.selectOddPolicy.disabled = !inQueue;

  const lockNotes = [];
  if (teamLocked) lockNotes.push("Team mode is locked by an admin.");
  if (voiceLocked) lockNotes.push("Voice channel mode is locked by an admin.");
  if (lockNotes.length > 0) {
    els.settingsLockNote.textContent = lockNotes.join(" ");
    els.settingsLockNote.classList.remove("hidden");
  } else {
    els.settingsLockNote.classList.add("hidden");
  }
}

function renderLastMatch(lastMatch) {
  els.resultSubtitle.textContent = lastMatch.note
    ? `${lastMatch.modeLabel || lastMatch.mode} — ${lastMatch.note}`
    : `${lastMatch.modeLabel || lastMatch.mode} — Teams have been announced in Discord.`;
  els.resultBlueScore.textContent = `${lastMatch.teamOneScore ?? 0} pts`;
  els.resultRedScore.textContent = `${lastMatch.teamTwoScore ?? 0} pts`;

  els.resultTeamOneList.innerHTML = "";
  (lastMatch.teamOne || []).forEach((p) => els.resultTeamOneList.appendChild(buildPlayerCard(p)));

  els.resultTeamTwoList.innerHTML = "";
  (lastMatch.teamTwo || []).forEach((p) => els.resultTeamTwoList.appendChild(buildPlayerCard(p)));
}

function updateMenuBadges(state) {
  if (!state) return;
  if (state.active && state.draft) {
    els.menuMmBadge.textContent = "Draft in progress";
  } else {
    els.menuMmBadge.textContent = `Queue: ${state.queueCount || 0}/10`;
  }
}

function hideMainScreens() {
  els.menuScreen.classList.add("hidden");
  els.leaderboardScreen.classList.add("hidden");
  els.emptyScreen.classList.add("hidden");
  els.draftBoard.classList.add("hidden");
  els.resultScreen.classList.add("hidden");
  els.turnBanner.classList.add("hidden");
  els.pickOrderBar.classList.add("hidden");
}

function navigateTo(view) {
  currentView = view;
  els.authScreen.classList.add("hidden");
  els.mainNav.classList.remove("hidden");
  els.navMenu.classList.toggle("active", view === "menu");
  els.navLeaderboard.classList.toggle("active", view === "leaderboard");
  els.navMatchmaking.classList.toggle("active", view === "matchmaking");

  hideMainScreens();
  if (view === "menu") {
    els.topbarSubtitle.textContent = "Main Menu";
    els.menuScreen.classList.remove("hidden");
    if (currentState) updateMenuBadges(currentState);
    return;
  }

  if (view === "leaderboard") {
    els.topbarSubtitle.textContent = "Leaderboard";
    els.leaderboardScreen.classList.remove("hidden");
    fetchLeaderboard();
    return;
  }

  els.topbarSubtitle.textContent = "Matchmaking";
  if (currentState) renderState(currentState);
}

function renderLeaderboard(data) {
  leaderboardData = data;
  const entries = data?.entries || [];
  els.lbLoading.classList.add("hidden");

  if (entries.length === 0) {
    els.lbTable.classList.add("hidden");
    els.lbEmpty.classList.remove("hidden");
    els.lbSubtitle.textContent = "No ranked players cached yet.";
    return;
  }

  els.lbEmpty.classList.add("hidden");
  els.lbTable.classList.remove("hidden");
  const updatedText = data.updatedAt ? ` · Updated ${new Date(data.updatedAt).toLocaleString()}` : "";
  els.lbSubtitle.textContent = `${entries.length} ${entries.length === 1 ? "player" : "players"}${updatedText}`;
  els.menuLbBadge.textContent = `${entries.length} ranked`;

  els.lbTbody.innerHTML = "";
  entries.forEach((entry) => {
    const tr = document.createElement("tr");

    const tdPos = document.createElement("td");
    tdPos.className = `lb-pos ${entry.position <= 3 ? `lb-pos-${entry.position}` : ""}`;
    tdPos.textContent = `#${entry.position}`;
    tr.appendChild(tdPos);

    const tdPlayer = document.createElement("td");
    const cell = document.createElement("div");
    cell.className = "lb-player-cell";

    const avatarWrap = document.createElement("div");
    avatarWrap.className = "avatar-wrap";
    if (entry.avatarUrl) {
      const img = document.createElement("img");
      img.className = "discord-avatar";
      img.src = entry.avatarUrl;
      img.alt = entry.displayName;
      img.onerror = () => {
        img.remove();
        const fb = document.createElement("div");
        fb.className = "rank-fallback";
        fb.textContent = (entry.displayName || "?").charAt(0).toUpperCase();
        avatarWrap.appendChild(fb);
      };
      avatarWrap.appendChild(img);
    } else {
      const fb = document.createElement("div");
      fb.className = "rank-fallback";
      fb.textContent = (entry.displayName || "?").charAt(0).toUpperCase();
      avatarWrap.appendChild(fb);
    }
    cell.appendChild(avatarWrap);

    const info = document.createElement("div");
    info.className = "lb-player-info";
    const nameRow = document.createElement("div");
    nameRow.className = "lb-player-name";
    nameRow.textContent = entry.displayName;
    if (entry.inSoloQueue) {
      const live = document.createElement("span");
      live.className = "lb-live-badge";
      live.textContent = "LIVE";
      nameRow.appendChild(live);
    }
    info.appendChild(nameRow);

    const sub = document.createElement("div");
    sub.className = "lb-player-sub";
    sub.textContent = entry.fullName;
    info.appendChild(sub);
    cell.appendChild(info);
    tdPlayer.appendChild(cell);
    tr.appendChild(tdPlayer);

    const tdRank = document.createElement("td");
    const rankWrap = document.createElement("div");
    rankWrap.className = "lb-rank-cell";
    const iconFile = entry.tier ? RANK_ICON_NAMES[entry.tier] : null;
    if (iconFile) {
      const icon = document.createElement("img");
      icon.className = "lb-rank-icon";
      icon.src = `/assets/ranks/${iconFile}`;
      icon.alt = entry.tier;
      rankWrap.appendChild(icon);
    }
    const rankText = document.createElement("span");
    rankText.textContent = entry.tierLabel;
    rankWrap.appendChild(rankText);
    tdRank.appendChild(rankWrap);
    tr.appendChild(tdRank);

    const tdLp = document.createElement("td");
    tdLp.textContent = `${entry.leaguePoints ?? 0} LP`;
    tr.appendChild(tdLp);

    const tdScore = document.createElement("td");
    const scorePill = document.createElement("span");
    scorePill.className = "score-pill";
    scorePill.textContent = `${entry.score ?? 0} pts`;
    tdScore.appendChild(scorePill);
    tr.appendChild(tdScore);

    const tdLast5 = document.createElement("td");
    const last5Wrap = document.createElement("div");
    last5Wrap.className = "lb-last5";
    (entry.last5 || []).forEach((res) => {
      const dot = document.createElement("span");
      dot.className = `lb-dot lb-dot-${res}`;
      dot.textContent = res === "win" ? "W" : res === "loss" ? "L" : res === "remake" ? "R" : "";
      last5Wrap.appendChild(dot);
    });
    tdLast5.appendChild(last5Wrap);
    tr.appendChild(tdLast5);

    els.lbTbody.appendChild(tr);
  });
}

async function fetchLeaderboard(forceRefresh = false) {
  if (!sessionToken) return;
  els.lbEmpty.classList.add("hidden");
  if (!leaderboardData) {
    els.lbTable.classList.add("hidden");
    els.lbLoading.classList.remove("hidden");
  }
  const includeSecondaries = Boolean(els.lbIncludeSecondaries.checked);
  const query = `includeSecondaries=${includeSecondaries ? "true" : "false"}${forceRefresh ? "&refresh=true" : ""}`;
  try {
    const resp = await fetch(`/api/leaderboard?${query}`, {
      headers: { Authorization: `Bearer ${sessionToken}` },
    });
    const data = await resp.json();
    if (!resp.ok) {
      els.lbLoading.classList.add("hidden");
      showToast(data.error || "Could not load leaderboard.");
      return;
    }
    renderLeaderboard(data);
  } catch (_err) {
    els.lbLoading.classList.add("hidden");
    showToast("Network error loading leaderboard.");
  }
}

function renderState(state) {
  currentState = state;
  els.authScreen.classList.add("hidden");
  els.mainNav.classList.remove("hidden");
  updateMenuBadges(state);

  if (currentView !== "matchmaking") {
    return;
  }

  els.menuScreen.classList.add("hidden");
  els.leaderboardScreen.classList.add("hidden");

  if (!state.active || !state.draft) {
    clearInterval(timerInterval);
    els.draftBoard.classList.add("hidden");
    els.turnBanner.classList.add("hidden");
    els.pickOrderBar.classList.add("hidden");

    const showResult = Boolean(
      state.lastMatch &&
      (state.queueCount || 0) === 0 &&
      state.lastMatch.finishedAt !== dismissedMatchFinishedAt
    );
    if (showResult) {
      els.emptyScreen.classList.add("hidden");
      els.resultScreen.classList.remove("hidden");
      renderLastMatch(state.lastMatch);
      return;
    }

    els.resultScreen.classList.add("hidden");
    els.emptyScreen.classList.remove("hidden");
    renderLobby(state);
    return;
  }

  els.emptyScreen.classList.add("hidden");
  els.resultScreen.classList.add("hidden");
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

async function postAction(url, body = {}, fallbackError = "Action failed.") {
  try {
    const resp = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${sessionToken}`,
      },
      body: JSON.stringify(body),
    });
    const data = await resp.json();
    if (!resp.ok) {
      showToast(data.error || fallbackError);
      if (currentState) renderState(currentState);
      return null;
    }
    if (data.message) showToast(data.message);
    if (data.state) renderState(data.state);
    return data;
  } catch (_err) {
    showToast("Network error communicating with server.");
    if (currentState) renderState(currentState);
    return null;
  }
}

function bindLobbyEvents() {
  els.brandHome.addEventListener("click", () => {
    if (sessionToken) navigateTo("menu");
  });
  els.brandHome.addEventListener("keydown", (evt) => {
    if (sessionToken && (evt.key === "Enter" || evt.key === " ")) {
      evt.preventDefault();
      navigateTo("menu");
    }
  });
  els.navMenu.addEventListener("click", () => navigateTo("menu"));
  els.navLeaderboard.addEventListener("click", () => navigateTo("leaderboard"));
  els.navMatchmaking.addEventListener("click", () => navigateTo("matchmaking"));
  els.cardLeaderboard.addEventListener("click", () => navigateTo("leaderboard"));
  els.cardMatchmaking.addEventListener("click", () => navigateTo("matchmaking"));

  els.lbIncludeSecondaries.addEventListener("change", () => fetchLeaderboard());
  els.btnLbRefresh.addEventListener("click", async () => {
    els.btnLbRefresh.disabled = true;
    await fetchLeaderboard(true);
    els.btnLbRefresh.disabled = false;
  });

  els.btnJoin.addEventListener("click", async () => {
    els.btnJoin.disabled = true;
    await postAction("/api/queue/join", { channelId: activityChannelId }, "Could not join queue.");
    els.btnJoin.disabled = false;
  });

  els.btnLeave.addEventListener("click", async () => {
    els.btnLeave.disabled = true;
    await postAction("/api/queue/leave", {}, "Could not leave queue.");
    els.btnLeave.disabled = false;
  });

  els.btnStart.addEventListener("click", async () => {
    els.btnStart.disabled = true;
    await postAction("/api/match/start", {}, "Could not start match.");
  });

  els.btnAddVoice.addEventListener("click", async () => {
    els.btnAddVoice.disabled = true;
    await postAction("/api/queue/add-voice", { channelId: activityChannelId }, "Could not add voice channel users.");
    els.btnAddVoice.disabled = false;
  });

  els.btnBackLobby.addEventListener("click", () => {
    if (currentState && currentState.lastMatch) {
      dismissedMatchFinishedAt = currentState.lastMatch.finishedAt || "dismissed";
    }
    if (currentState) renderState(currentState);
  });

  els.selectMyRole.addEventListener("change", (evt) => {
    if (!evt.target.value) return;
    postAction("/api/settings/role", { role: evt.target.value }, "Could not save role.");
  });

  els.selectTeamMode.addEventListener("change", (evt) => {
    postAction("/api/settings", { teamMode: evt.target.value }, "Could not update team mode.");
  });

  els.selectRoleMode.addEventListener("change", (evt) => {
    postAction("/api/settings", { roleMode: evt.target.value }, "Could not update role matching.");
  });

  els.selectRoleSource.addEventListener("change", (evt) => {
    postAction("/api/settings", { roleSource: evt.target.value }, "Could not update role source.");
  });

  els.selectVoiceMode.addEventListener("change", (evt) => {
    postAction("/api/settings", { separateChannels: evt.target.value === "separate" }, "Could not update voice mode.");
  });

  els.selectOddPolicy.addEventListener("change", (evt) => {
    postAction("/api/settings", { oddPlayersPolicy: evt.target.value }, "Could not update odd player policy.");
  });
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
  bindLobbyEvents();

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
  activityChannelId = discordSdk.channelId || null;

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
  navigateTo("menu");
  connectStream();
}

bootstrapDiscordActivity().catch((err) => {
  showAuthError("Connection Failed", err?.message || "Unexpected error starting the draft board.");
});
