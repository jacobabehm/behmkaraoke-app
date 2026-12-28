/** The page that makes a karaoke version from a studio recording. */
window.KaraokeMaker = (function () {
  const base = window.pikaraokeConfig.basePath;
  let timer = null;

  const post = (path, data) =>
    $.post(base + path, data).fail((xhr) =>
      showNotification((xhr.responseJSON || {}).error || "That did not work. Try again.", "is-danger"));

  function renderMaker(maker) {
    if (!maker.installed) {
      $("#maker-form button").prop("disabled", true);
      $("#maker-note").text(`Not installed. Run ${maker.installer} on this computer first.`);
      return;
    }
    const job = maker.job;
    $("#maker-job").prop("hidden", !job);
    if (!job) return;
    const working = job.state === "working";
    $("#maker-name").text(job.name);
    $("#maker-bar").css("width", job.progress + "%");
    $("#maker-step").text(working ? `${job.step} (${job.progress}%)` : job.error || job.step);
    $("#maker-cancel").prop("hidden", !working);
    $("#maker-choices button").prop("disabled", working);
  }

  function findRecordings(form) {
    const song = { artist: form.artist.value.trim(), title: form.title.value.trim() };
    const button = $(form).find("button").prop("disabled", true);
    $("#maker-choices").empty();
    $("#maker-note").text("Looking for the lyrics and the studio recording...");
    $.getJSON(base + "/console/maker/find", song).done(({ choices }) => {
      $("#maker-note").text("Pick the recording to use:");
      $("#maker-choices").append(choices.map((c) => $("<li>").append(
        $("<div>").append($("<div>").text(c.title), $('<span class="muted">').text(`${c.channel}, ${c.duration} `),
          $('<a target="_blank" rel="noopener">Listen</a>').attr("href", "https://www.youtube.com/watch?v=" + c.video_id)),
        $('<button class="button is-small">Make it</button>').on("click", () =>
          post("/console/maker", { ...song, video_id: c.video_id, lyrics_id: c.lyrics_id, replaces: form.dataset.replaces || "" }).done(() => {
            $("#maker-choices, #maker-replaces").empty().filter("p").remove();
            $("#maker-note").text("");
            delete form.dataset.replaces;
            poll();
          })))));
    }).fail((xhr) => $("#maker-note").text((xhr.responseJSON || {}).error || "That did not work. Try again."))
      .always(() => button.prop("disabled", false));
  }

  const render = (state) => renderMaker(state.maker);

  function poll() {
    clearTimeout(timer);
    if (!document.querySelector("#maker")) return;
    $.getJSON(base + "/console/state").done(render).always(() => { timer = setTimeout(poll, 3000); });
  }

  function init() {
    $("#maker-form").on("submit", (e) => {
      e.preventDefault();
      findRecordings(e.target);
    });
    $("#maker-cancel").on("click", () => {
      askFirst("Stop making this song?", "", "Stop", () => post("/console/maker/cancel").always(poll));
    });
    poll();
  }

  return { init };
})();
