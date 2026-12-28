/**
 * The current song and the queue, as shown on the queue page and in the console.
 * SPA navigation re-runs each page's init(), so every binding is replaced, not added.
 */
window.QueueView = (function () {
  const base = window.pikaraokeConfig.basePath;
  const MAX_KEY = 12;  // constants.py: MAX_SEMITONES
  let options = {};
  let queue = [];
  let now = {};
  let saved = [];  // files among this device's favorites
  let keyTarget = null;
  let keyValue = 0;
  let sortable = null;

  const formatTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const keyLabel = (n) => (n > 0 ? `+${n}` : n < 0 ? `\u2212${-n}` : "Original");
  const isMine = (item) => item.user.toLowerCase() === (getUserCookie() || "").toLowerCase();

  const post = (path, data) =>
    $.post(base + path, data).fail((xhr) => {
      let message = "That did not work. Try again.";
      try { message = JSON.parse(xhr.responseText).error || message; } catch (e) { /* not JSON */ }
      showNotification(message, "is-danger");
    });

  // Each singer keeps one color all night, so the lineup can be read from across a room.
  const COLORS = ["#ff2e88", "#3ff0ff", "#ffd23f", "#9b6bff", "#4dffa6", "#ff8a3d"];
  const colorOf = (name) =>
    COLORS[[...name.toLowerCase()].reduce((sum, c) => (sum * 31 + c.codePointAt(0)) >>> 0, 7) % COLORS.length];
  const avatar = (name) =>
    `<span class="avatar" style="--who:${colorOf(name)}">${escapeHtml([...name][0] || "?").toUpperCase()}</span>`;

  // Tapped through bindFavoriteButtons in base.html, like the hearts in Songs.
  const heart = (file, title) =>
    `<button class="favorite-btn" data-song="${encodeURIComponent(file)}" aria-pressed="${saved.includes(file)}" aria-label="Favorite ${escapeHtml(title)}">&#9829;</button>`;

  function renderStage() {
    const stage = $("#stage");
    const deck = stage.closest(".deck");
    deck.toggleClass("is-live", Boolean(now.now_playing)).toggleClass("is-paused", Boolean(now.is_paused));
    if (!now.now_playing) {
      $("#stage-time").text("");
      stage.html(`
        <p class="stage-singer">The stage is open</p>
        <p class="stage-song">Pick a song and it starts right away.</p>`);
      return;
    }
    const key = now.now_playing_transpose
      ? `<span class="key-chip">Key ${keyLabel(now.now_playing_transpose)}</span>` : "";
    stage.html(`
      <p class="stage-label"><span class="bars"><i></i><i></i><i></i><i></i></span>${now.is_paused ? "Paused" : "On stage"}</p>
      <p class="stage-singer">${escapeHtml(now.now_playing_user)}</p>
      <div class="stage-line"><p class="stage-song"><b>${escapeHtml(now.song)}</b>${homemadeMark(now.homemade)}${now.artist ? ` <span>${escapeHtml(now.artist)}</span>` : ""} ${key}</p>${heart(now.now_playing_file, now.song)}</div>
      <div class="stage-progress"><span></span></div>`);
    renderPosition(now.now_playing_position);
  }

  function renderPosition(position) {
    const total = now.now_playing_duration;
    if (!total) return;
    $("#stage .stage-progress span").css("width", `${Math.min(100, (100 * (position || 0)) / total)}%`);
    $("#stage-time").text(`${formatTime(position || 0)} / ${formatTime(total)}`);
  }

  // The key being stepped to on stage, until the server confirms it.
  let nextKey = null;

  const mayAdjust = () => Boolean(now.now_playing) && (options.host || isMine({ user: now.now_playing_user }));

  // Sent while it moves, so the song and the other devices follow along.
  let guideTimer = null;
  let guideMoved = 0;
  let guideNext = 0;
  function moveGuide(level) {
    guideMoved = Date.now();
    showGuide(level);
    guideNext = level;
    if (guideTimer) return;
    guideTimer = setTimeout(() => { guideTimer = null; post("/guide_vocal/" + guideNext); }, 100);
  }
  const showGuide = (level) => $("#guide-value").text(level > 0 ? `${level}%` : "Off");

  function renderGuide() {
    $("#guide-vocal").prop("hidden", !mayAdjust() || typeof now.guide_level !== "number");
    followGuide(now.guide_level);
  }

  /** Show a level set elsewhere, but not from under the finger that is moving it. */
  function followGuide(level) {
    if (Date.now() - guideMoved < 800) return;
    $("#guide-level").val(level);
    showGuide(level);
  }

  function renderStageKey() {
    const allowed = mayAdjust();
    $("#key-live").prop("hidden", !allowed || !now.can_shift_key);
    $("#live-key").prop("hidden", !allowed || now.can_shift_key);
    if (!now.now_playing || now.now_playing_transpose === nextKey) nextKey = null;
    const key = nextKey === null ? now.now_playing_transpose : nextKey;
    $("#live-key-value").text(key ? `Key ${keyLabel(key)}` : "Key");
  }

  const sendKey = debounce(() => { if (nextKey !== null) post("/transpose/" + nextKey); }, 250);

  function stepStageKey(e) {
    const to = (nextKey === null ? now.now_playing_transpose : nextKey) + Number(e.currentTarget.dataset.keyStep);
    if (Math.abs(to) > MAX_KEY) return;
    nextKey = to;
    renderStageKey();
    sendKey();
  }

  // Which song's extra buttons are showing; kept by file, because rows are redrawn.
  let openFile = null;

  function rowHtml(item, index) {
    const last = index === queue.length - 1;
    const canEditKey = options.canTranspose && (options.host || isMine(item));
    const label = item.semitones ? `Key ${keyLabel(item.semitones)}` : "Key";
    const set = item.semitones ? " is-set" : "";
    const key = canEditKey
      ? `<button class="key-pill${set}" data-act="key">${label}</button>`
      : item.semitones ? `<span class="key-pill is-set">${label}</span>` : "";
    const open = options.manage && item.file === openFile;
    const more = options.manage
      ? `<button class="row-more" data-act="more" aria-expanded="${open}" aria-label="More for ${escapeHtml(item.user)}">&#8943;</button>` : "";
    const manage = open ? `<div class="queue-actions">
      <button class="button is-small is-primary" data-act="top" ${index ? "" : "disabled"}>Sing next</button>
      <button class="button is-small" data-act="up" aria-label="Move up" ${index ? "" : "disabled"}><i class="icon-angle-up"></i></button>
      <button class="button is-small" data-act="down" aria-label="Move down" ${last ? "disabled" : ""}><i class="icon-angle-down"></i></button>
      <button class="button is-small" data-act="delete"><i class="icon-trash-empty"></i>&nbsp;Remove</button></div>` : "";
    return `<li data-index="${index}" class="${isMine(item) ? "is-mine" : ""}${index ? "" : " is-next"}">
      <span class="${options.manage ? "drag-handle" : ""}" ${options.manage ? 'title="Drag to reorder"' : ""}>${avatar(item.user)}</span>
      <div class="queue-text">${index ? "" : "<em>Next up</em>"}<b>${escapeHtml(item.user)}</b><span>${escapeHtml(item.song)}${homemadeMark(item.homemade)}${item.artist ? ` &middot; ${escapeHtml(item.artist)}` : ""}</span></div>
      ${key}${heart(item.file, item.song)}${more}${manage}</li>`;
  }

  function renderQueue() {
    const list = $("#queue-list");
    list.html(queue.length ? queue.map(rowHtml).join("")
      : '<li class="empty-note">Nobody is waiting. The next song you add goes straight up.</li>');
    if (sortable) sortable.destroy();
    sortable = null;
    if (options.manage && queue.length && window.Sortable) {
      sortable = Sortable.create(list[0], {
        handle: ".drag-handle",
        animation: 150,
        onEnd: (e) => {
          if (e.oldIndex !== e.newIndex) {
            post("/queue/reorder", { old_index: e.oldIndex, new_index: e.newIndex }).always(refresh);
          }
        },
      });
    }
  }

  function refresh() {
    const list = document.getElementById("queue-list");
    if (!list && !document.getElementById("stage")) return;
    $.when(list ? $.get(base + "/get_queue") : ["[]"], $.get(base + "/now_playing"), $.get(base + "/favorites/saved")).done((q, np, mine) => {
      saved = mine[0];
      queue = JSON.parse(q[0]);
      now = JSON.parse(np[0]);
      renderStage();
      renderStageKey();
      renderGuide();
      if (list) renderQueue();
      if (options.onUpdate) options.onUpdate(now, queue);
    });
  }

  function setKey(value) {
    keyValue = Math.max(-MAX_KEY, Math.min(MAX_KEY, value));
    $("#key-value").text(keyLabel(keyValue));
  }

  /** Open the key dialog; `save` receives the chosen number of semitones. */
  function openKeyDialog(title, current, save) {
    keyTarget = save;
    $("#key-title").text(title);
    setKey(current);
    const dialog = document.getElementById("key-dialog");
    $(dialog).off("click.key")
      .on("click.key", "[data-step]", (e) => setKey(keyValue + Number(e.currentTarget.dataset.step)))
      .on("click.key", "[data-key-reset]", () => setKey(0))
      .on("click.key", "[data-key-cancel]", () => dialog.close())
      .on("click.key", "[data-key-save]", () => { keyTarget(keyValue); dialog.close(); });
    dialog.showModal();
  }

  function onAction(e) {
    const item = queue[$(e.currentTarget).closest("li").data("index")];
    const action = e.currentTarget.dataset.act;
    if (action === "more") {
      openFile = openFile === item.file ? null : item.file;
      renderQueue();
      return;
    }
    if (action === "key") {
      openKeyDialog(item.title, item.semitones, (semitones) =>
        post("/queue/transpose", { song: item.file, semitones }).done(({ saved }) => {
          if (saved) showNotification(`Key saved with ${item.user}'s favorite`, "is-success");
        }));
      return;
    }
    $.ajax({
      url: `${base}/queue/edit?action=${action}&song=${encodeURIComponent(encodeURIComponent(item.file))}`,
      method: "POST",
      headers: { "X-Requested-With": "XMLHttpRequest" },
    }).always(refresh);
  }

  function init(opts) {
    options = opts;
    $("#queue-list").on("click", "[data-act]", onAction);
    // The slim player outlives the page, so it is bound anew, not twice.
    $("#key-live").off(".stage").on("click.stage", "[data-key-step]", stepStageKey);
    $("#guide-level").off(".stage").on("input.stage", (e) => moveGuide(Number(e.target.value)));
    $("#live-key").off(".stage").on("click.stage", () =>
      openKeyDialog(`${now.song} (restarts the song)`, now.now_playing_transpose,
        (n) => { if (n !== now.now_playing_transpose) post("/transpose/" + n); }));
    $(function () {
      window.socket.off("queue_update").on("queue_update", refresh);
      // Named, so the ribbon's own now_playing handler survives.
      window.socket.off("now_playing", refresh).on("now_playing", refresh);
      window.socket.off("guide_level").on("guide_level", followGuide);
      window.socket.off("playback_position", renderPosition).on("playback_position", renderPosition);
      refresh();
    });
    // A phone drops its socket while locked.
    $(document).off("visibilitychange.queue").on("visibilitychange.queue", () => {
      if (document.visibilityState === "visible") refresh();
    });
  }

  return { init, openKeyDialog, post, keyLabel };
})();
