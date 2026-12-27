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

  function init(options) {
    QueueView.init({ ...options, host: true, manage: true, onUpdate: onPlayback });

    $("#transport").on("click", "[data-play]", (e) => {
      post("/" + e.currentTarget.dataset.play);
    });
    $("#volume").on("input", debounce((e) => post("/volume/" + e.target.value), 200));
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

  return { init };
})();
