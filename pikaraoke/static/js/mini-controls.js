/** The strip at the edge of the main window, for when the full controls are closed. */
window.MiniControls = (function () {
  const MAX_KEY = 12;
  let root = null, now = {}, waiting = null, lineup = "", nextKey = null, closing = null;
  const moved = {}; // when a slider was last moved here, so that nothing pulls it from the hand

  const find = (name) => root.querySelector(`[data-mini=${name}]`);
  const keyText = (key) => key ? `Key ${key > 0 ? "+" : "\u2212"}${Math.abs(key)}` : "Key";
  const post = (path, data) => $.post(withBasePath(path), data)
    .fail(() => flashNotification("That did not work. Open the controls and try there.", "is-danger"));

  /** At most one request per tenth of a second, and always the last value. */
  function whileMoving(name, send) {
    let timer = null;
    find(name).addEventListener("input", (e) => {
      moved[name] = Date.now();
      if (!timer) timer = setTimeout(() => { timer = null; send(e.target.value); }, 100);
    });
  }

  function follow(name, value) {
    if (Date.now() - (moved[name] || 0) > 1000) find(name).value = value;
  }

  function expand(on) {
    clearTimeout(closing);
    closing = null;
    root.classList.toggle("is-wide", on);
  }

  // Not at once, or the strip would slip away from a hand that strays for a moment.
  function collapseSoon() {
    if (!closing && root.classList.contains("is-wide")) closing = setTimeout(() => expand(false), 400);
  }

  function showKey() {
    if (now.now_playing_transpose === nextKey) nextKey = null;
    find("key").textContent = keyText(nextKey === null ? now.now_playing_transpose : nextKey);
  }

  /** Show a song, or that there is none. Called with every "now playing" the screen gets. */
  function update(np) {
    if (!root) return;
    if (np.now_playing_file !== now.now_playing_file) nextKey = null;
    now = np;
    const playing = Boolean(np.now_playing);
    root.classList.toggle("is-playing", playing);
    root.querySelectorAll("[data-when]").forEach((el) => {
      const when = { playing, idle: !playing, key: playing && np.can_shift_key, visual: playing && np.visual,
        guide: playing && typeof np.guide_level === "number", next: Boolean(np.up_next) }[el.dataset.when];
      el.hidden = !when;
    });
    root.querySelectorAll("[data-mini-do=pause]").forEach((button) => {
      button.setAttribute("aria-label", np.is_paused ? "Resume" : "Pause");
      button.querySelector("i").className = np.is_paused ? "icon-play" : "icon-pause";
    });
    find("singer").textContent = np.now_playing_user || "";
    find("song").innerHTML = escapeHtml(np.song) + homemadeMark(np.homemade);
    find("artist").textContent = np.artist || "";
    showLineup();
    follow("volume", np.volume);
    if (typeof np.guide_level === "number") follow("guide", np.guide_level);
    if (np.visual && document.activeElement !== find("visual")) find("visual").value = np.visual.choice;
    showKey();
    find("waiting").textContent = np.waiting > 1 ? ` (${np.waiting} waiting)` : "";
    if (waiting !== null && np.waiting > waiting) celebrate(np.waiting - waiting);
    waiting = np.waiting;
  }

  /** Everyone who waits. Asked for again whenever the lineup may have changed. */
  const showLineup = debounce(() => $.getJSON(withBasePath("/get_queue"), (queue) => {
    const rows = queue.map((item) => `<li><b>${escapeHtml(item.user)}</b><small>${escapeHtml(item.song)}${homemadeMark(item.homemade)}</small></li>`).join("");
    // Left alone if it is the same, so that it stays where it was scrolled to.
    if (rows !== lineup) find("lineup").innerHTML = lineup = rows;
  }), 100);

  /** Kept open, it lies over the picture just as it does under a mouse. */
  function fit() {
    if (!root) return;
    const { classList } = document.body;
    classList.toggle("strip-out", find("keep").checked && !root.classList.contains("is-off") && !classList.contains("panel-open"));
  }

  function celebrate(joined) {
    const plus = find("joined");
    plus.textContent = `+${joined}`;
    plus.classList.remove("is-shown");
    void plus.offsetWidth; // starts the animation over
    plus.classList.add("is-shown");
  }

  function position(seconds) {
    if (!root || !now.now_playing_duration) return;
    find("time").textContent = `${formatTime(seconds)} / ${formatTime(now.now_playing_duration)}`;
  }

  /** `open` shows the full controls, on a page of its own if it gets one. */
  function init(element, open) {
    root = element;
    root.addEventListener("click", (e) => {
      const action = e.target.closest("[data-mini-do]")?.dataset.miniDo;
      if (["restart", "pause", "skip"].includes(action)) post("/" + action);
      if (action === "open") { expand(false); open(); }
      if (action === "add") { expand(false); open("/browse"); }
    });
    root.querySelectorAll("[data-mini-key]").forEach((button) => button.addEventListener("click", () => {
      const key = (nextKey === null ? now.now_playing_transpose : nextKey) + Number(button.dataset.miniKey);
      if (Math.abs(key) > MAX_KEY) return;
      nextKey = key;
      showKey();
      sendKey();
    }));
    const sendKey = debounce(() => { if (nextKey !== null) post("/transpose/" + nextKey); }, 250);
    whileMoving("volume", (value) => post("/volume/" + value));
    whileMoving("guide", (value) => post("/guide_vocal/" + value));
    find("visual").addEventListener("change", (e) => { post("/visual", { choice: e.target.value }); e.target.blur(); });

    // A mouse opens it by coming near, a finger by a tap beside the buttons.
    find("rail").addEventListener("pointerup", (e) => {
      if (e.pointerType !== "mouse" && !e.target.closest("button")) expand(!root.classList.contains("is-wide"));
    });
    find("keep").checked = localStorage.getItem("keepStripOpen") === "yes";
    find("keep").addEventListener("change", (e) => {
      localStorage.setItem("keepStripOpen", e.target.checked ? "yes" : "no");
      fit();
    });

    // Followed all over the page: opening the list of visuals would count as leaving the strip,
    // and the strip sliding in under a still mouse as entering it.
    let last = "";
    document.addEventListener("pointermove", (e) => {
      const here = `${e.screenX},${e.screenY}`;
      if (e.pointerType !== "mouse" || here === last) return;
      last = here;
      if (root.contains(e.target)) expand(true);
      else collapseSoon();
    });
    document.documentElement.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "mouse" && document.activeElement !== find("visual")) collapseSoon();
    });
    document.addEventListener("pointerdown", (e) => { if (!root.contains(e.target)) expand(false); });
  }

  return { init, update, position, fit, showLineup: () => root && showLineup() };
})();
