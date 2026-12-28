/** The parts of Settings that follow live state: second display, sound, idle screen, hold music, guest Wi-Fi. */
window.HostSetup = (function () {
  const base = window.pikaraokeConfig.basePath;
  let timer = null;
  let holdFormFilled = false;
  let youtubeFormFilled = false;
  let lastIdle = "";
  let shuffle = "";

  const post = (path, data) =>
    $.post(base + path, data).fail((xhr) =>
      showNotification((xhr.responseJSON || {}).error || "That did not work. Try again.", "is-danger"));

  /** Fill a <select>, but only on change: rebuilding closes it under the host's finger. */
  function fillSelect(selector, options, value) {
    const select = $(selector);
    const signature = JSON.stringify([options, value]);
    if (select.data("signature") === signature) return;
    select.data("signature", signature).empty().append(options.map(([id, label]) => new Option(label, id)));
    select.val(value);
  }

  function renderSecondDisplay(displays, [second]) {
    if (!second) {
      $("#second-note").text("Only available when BehmKaraoke runs on the Hyprland desktop.");
      $("#second-display").prop("disabled", true);
      return;
    }
    const choice = second.assignment || "off";
    const options = [["off", "Off"], ...displays.map((d) => [d.id, d.label])];
    const connected = options.some(([id]) => id === choice);
    if (!connected) options.push([choice, "Not connected"]);
    fillSelect("#second-display", options, choice);
    $("#second-note").text(
      !connected ? "It comes back when you plug that display in."
      : choice !== "off" ? (second.open ? "Showing now, without the controls." : "Not showing.")
      : displays.length ? "This window stays as it is." : "Plug in a projector or TV to choose it here.");
    $("#second-reopen").prop("hidden", choice === "off" || !connected || second.open);
  }

  function renderSound({ outputs, current, missing }) {
    $("#sound-output, #sound-test").prop("disabled", !outputs.length);
    fillSelect("#sound-output", outputs.map((o) => [o.id, o.label]), current);
    $("#sound-note").text(missing ? `${missing} isn't connected. It takes over again when it is.`
      : "For this whole computer, so Spotify follows it too.");
  }

  function renderHoldMusic(hold) {
    const form = document.getElementById("hold-form");
    if (!holdFormFilled) {
      form.link.value = hold.uri;
      form.enabled.checked = hold.enabled;
      holdFormFilled = true;
    }
    $("#hold-track").text(hold.error || (hold.track ? `${hold.playing ? "Playing" : "Paused"}: ${hold.track}`
      : hold.running ? "Spotify is open." : "Spotify is closed. It opens when hold music starts."));
    $("#hold-controls button").prop("disabled", !hold.running);
  }

  function renderYouTube({ link, checking, note, failed }) {
    if (!youtubeFormFilled) {
      document.getElementById("youtube-form").link.value = link;
      youtubeFormFilled = true;
    }
    $("#youtube-check").prop({ hidden: !link, disabled: checking });
    $("#youtube-note").text(checking ? "Checking the playlist..." : note).toggleClass("is-problem", failed && !checking);
  }

  function renderIdleScreen(idle, holdMusicOn) {
    const signature = JSON.stringify([idle, holdMusicOn]);
    if (signature === lastIdle) return;
    lastIdle = signature;
    Object.entries(idle).forEach(([kind, { choice, options }]) => {
      const select = $(`[data-idle=${kind}]`).empty();
      select.append(new Option(kind === "music" ? "No music" : "Plain black", "off"));
      options.forEach((o) => select.append(new Option(o.own ? `${o.label} (yours)` : o.label, o.name)));
      if (kind === "music") select.append(new Option("Shuffle them all", shuffle));
      select.val(choice);
    });
    const track = idle.music.choice;
    const single = track !== "off" && track !== shuffle;
    $("#idle-listen").prop("hidden", !single);
    if (single) $("#idle-listen").attr("src", `${base}/bg_music/${encodeURIComponent(track)}`);
    $("#idle-remove").empty().append(Object.entries(idle).flatMap(([kind, { choice, options }]) =>
      options.filter((o) => o.own && o.name === choice).map((o) =>
        $('<button class="button is-small">').text(`Delete ${o.label}`).on("click", () => {
          askFirst(`Delete ${o.label}?`, "The file is removed from this computer.", "Delete",
            () => post("/console/idle_screen/files/delete", { kind, name: o.name }).always(poll));
        }))));
    $("#idle-note").text(holdMusicOn ? "Spotify hold music is on, so it plays instead of this music." : "");
  }

  function addIdleFile(input) {
    const data = new FormData();
    data.append("file", input.files[0]);
    $("#idle-note").text("Adding...");
    $.ajax({ url: base + "/console/idle_screen/files", method: "POST", data, processData: false, contentType: false })
      .done(() => { $("#idle-note").text(""); showNotification("Added, and in use now", "is-success"); poll(); })
      .fail((xhr) => $("#idle-note").text((xhr.responseJSON || {}).error || "That did not work. Try again."))
      .always(() => { input.value = ""; });
  }

  function renderUpdate({ version, newest, notes, blocked, installing, error }) {
    const canInstall = Boolean(newest) && !blocked && !installing;
    $("#update-note").toggleClass("is-problem", Boolean(error) && !installing).text(
      installing ? "Downloading. BehmKaraoke closes and opens again by itself."
      : error || (newest ? `Version ${newest} is ready. You have ${version}.`
      : `You have version ${version}. ` + (blocked || "That's the newest.")));
    $("#update-news").text(notes).prop("hidden", !canInstall || !notes);
    $("#update-install").prop("hidden", !canInstall);
    if (installing) setTimeout(checkUpdate, 2000);
  }

  function checkUpdate() {
    $.getJSON(base + "/console/update").done(renderUpdate);
  }

  function restoreBackup(input) {
    const data = new FormData();
    data.append("file", input.files[0]);
    input.value = "";
    askFirst("Restore this backup?", "It's added to what is here. Songs that are missing are downloaded from YouTube.", "Restore", () => {
      const note = $("#backup-note").text("Restoring...").removeClass("is-problem");
      $.ajax({ url: base + "/console/backup", method: "POST", data, processData: false, contentType: false })
        .done(({ singers, favorites, downloads }) => note.text(
          `Restored ${favorites} favorites of ${singers} singers.` +
          (downloads ? ` Downloading ${downloads} songs. Favorites appear as their songs arrive.` : "")))
        .fail((xhr) => note.text((xhr.responseJSON || {}).error || "That did not work. Try again.").addClass("is-problem"));
    });
  }

  function render(state) {
    if (document.getElementById("second-display")) renderSecondDisplay(state.displays, state.screens);
    if (document.getElementById("sound-output")) renderSound(state.sound); // Windows has its own
    if (document.getElementById("youtube-form")) renderYouTube(state.youtube);
    if (document.getElementById("hold-form")) renderHoldMusic(state.hold_music);
    if (document.getElementById("idle-file")) {
      renderIdleScreen(state.idle_screen, state.hold_music.enabled);
    }
  }

  function poll() {
    clearTimeout(timer);
    if (!document.querySelector("#second-display, #sound-output, #idle-file, #youtube-form")) return;
    $.getJSON(base + "/console/state").done(render).always(() => { timer = setTimeout(poll, 3000); });
  }

  function init(options) {
    holdFormFilled = false;
    youtubeFormFilled = false;
    lastIdle = "";
    shuffle = options.shuffle;

    const save = (path, data) => post(path, data).always(poll);
    $("#second-display").on("change", (e) => save("/console/screens", { display: e.target.value }));
    $("#second-reopen").on("click", () => save("/console/screens", { display: $("#second-display").val() }));
    $("#sound-output").on("change", (e) => save("/console/sound", { output: e.target.value }));
    $("#sound-test").on("click", () => post("/console/sound/test"));

    $("#youtube-form").on("submit", (e) => {
      e.preventDefault();
      post("/console/youtube", { link: e.target.link.value }).done(() => {
        youtubeFormFilled = false;
        poll();
      });
    });
    $("#youtube-check").on("click", () => save("/console/youtube/check"));
    $("#hold-form").on("submit", (e) => {
      e.preventDefault();
      const form = e.target;
      post("/console/hold_music", { link: form.link.value, enabled: form.enabled.checked }).done(() => {
        showNotification("Hold music saved", "is-success");
        poll();
      });
    });
    $("#hold-controls").on("click", "[data-hold]", (e) =>
      post("/console/hold_music/" + e.currentTarget.dataset.hold).always(() => setTimeout(poll, 500)));

    $("#idle-form").on("change", "[data-idle]", (e) =>
      post("/console/idle_screen", { kind: e.target.dataset.idle, name: e.target.value })
        .always(() => { lastIdle = ""; poll(); }));
    $("#idle-volume").on("change", (e) =>
      post("/change_preferences", { pref: "bg_music_volume", val: e.target.value }));
    $("#idle-file").on("change", (e) => { if (e.target.files.length) addIdleFile(e.target); });

    if (document.getElementById("update-card")) checkUpdate();
    $("#update-install").on("click", function () {
      askFirst("Update BehmKaraoke?", this.dataset.detail, "Update", () => post("/console/update").always(checkUpdate));
    });
    $("#backup-file").on("change", function () { if (this.files.length) restoreBackup(this); });
    $("#wifi-show").on("change", "input", () => {
      const code = $("#wifi-show [name=code]")[0];
      const password = $("#wifi-show [name=password]")[0];
      const show = !code.checked ? "off" : password.checked ? "password" : "code";
      password.disabled = !code.checked;
      post("/console/guest_wifi", { network: $("#wifi-show").data("network"), show })
        .done(() => showNotification("Performer screen updated", "is-success"));
    });
    poll();
  }

  return { init };
})();
