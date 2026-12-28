/** The live page: the current song's controls and the queue. */
window.HostConsole = (function () {
  const { post } = QueueView;
  let noticeTimer = null;
  let noticesHtml = "";

  function onPlayback(np) {
    const playing = Boolean(np.now_playing);
    $("#transport button").prop("disabled", !playing);
    const paused = playing && np.is_paused;
    $("[data-play=pause]").attr("aria-label", paused ? "Resume" : "Pause")
      .find("i").attr("class", paused ? "icon-play" : "icon-pause");
    if (document.activeElement !== document.getElementById("volume")) $("#volume").val(np.volume);
    $("#visual").prop("hidden", !playing || !np.visual);
    if (np.visual && document.activeElement !== document.getElementById("visual-choice")) $("#visual-choice").val(np.visual.choice);
  }

  // A display, a cable or a network can come or go while this page stays open.
  function loadNotices() {
    if (!document.getElementById("notices")) return clearInterval(noticeTimer);
    $.get(window.pikaraokeConfig.basePath + "/console/notices").done((html) => {
      if (html === noticesHtml) return;
      noticesHtml = html;
      $("#notices").html(html);
    });
  }

  const answer = (path, data) => post(path, data).always(loadNotices);

  const sendVolume = debounce((e) => post("/volume/" + e.target.value), 200);

  function openPlayer() {
    const open = $("#player").toggleClass("is-open").hasClass("is-open");
    $("#player-more").attr({ "aria-expanded": open, "aria-label": open ? "Fewer controls" : "More controls" })
      .find("i").attr("class", open ? "icon-angle-up" : "icon-angle-down");
  }

  /** The player by itself. The slim one stays while pages change, so it may be bound already. */
  function initPlayer(options) {
    QueueView.init({ ...options, host: true, onUpdate: onPlayback });
    $("#transport").off(".player").on("click.player", "[data-play]", (e) => {
      post("/" + e.currentTarget.dataset.play);
    });
    $("#volume").off(".player").on("input.player", sendVolume);
    $("#visual-choice").off(".player").on("change.player", (e) => { post("/visual", { choice: e.target.value }); e.target.blur(); });
    $("#player").off(".player").on("click.player", "#player-more, .stage", (e) => {
      if (!e.target.closest(".favorite-btn")) openPlayer();
    });
  }

  function init(options) {
    initPlayer({ ...options, manage: true });
    $("#notices")
      .on("click", "[data-wifi]", (e) =>
        answer("/console/guest_wifi", { network: $("#wifi-ask").data("network"), show: e.currentTarget.dataset.wifi }))
      .on("click", "[data-display]", (e) => answer("/console/screens", { display: e.currentTarget.dataset.display }));
    noticesHtml = "";
    clearInterval(noticeTimer);
    noticeTimer = setInterval(loadNotices, 5000);
    $("#add-random").on("click", () => post("/queue/addrandom/3"));
    $("#clear-queue").on("click", () => {
      askFirst("Clear everyone from the lineup?", "This also stops the song that is playing.", "Clear lineup",
        () => post("/queue/edit?action=clear"));
    });
  }

  return { init, initPlayer };
})();
