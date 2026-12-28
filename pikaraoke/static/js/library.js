/** The host's Library page, and the page for the lyrics of a homemade song. */
window.LibraryPage = (function () {
  const base = window.pikaraokeConfig.basePath;
  // One line of the filter panel each: what it asks, and the answers as value, text, the kind
  // of input that goes with it, its unit and the test. `n` is what was typed there.
  const DAY = 86400;
  const daysAgo = (days) => Date.now() / 1000 - days * DAY;
  const monthsAgo = (months) => { const day = new Date(); day.setMonth(day.getMonth() - months); return day.toISOString().slice(0, 19).replace("T", " "); };
  const startOf = (day) => new Date(`${day}T00:00`).getTime() / 1000;
  const RULES = {
    name: ["Name", [["unknown", "Not recognized", (s) => !s.recognized], ["known", "Recognized", (s) => s.recognized]]],
    made: ["Version", [["homemade", "BehmKaraoke version", (s) => s.homemade], ["downloaded", "Downloaded", (s) => !s.homemade], ["copies", "Duplicates", (s) => copies.some((group) => group.includes(s))]]],
    artist: ["Artist", [["is", "By", (s, n) => plain(s.artist).includes(plain(n)), "text", ""], ["none", "No artist", (s) => !s.artist]]],
    sung: ["Sung", [["never", "Never sung", (s) => !s.sung], ["least", "Sung at least", (s, n) => s.sung >= n, "number", "times"],
      ["most", "Sung at most", (s, n) => s.sung <= n, "number", "times"], ["not", "Not sung in the last", (s, n) => s.last_sung < monthsAgo(n), "number", "months"],
      ["within", "Sung in the last", (s, n) => s.last_sung >= monthsAgo(n), "number", "months"]]],
    added: ["Added", [["last", "Added in the last", (s, n) => s.added >= daysAgo(n), "number", "days"],
      ["after", "Added on or after", (s, n) => s.added >= startOf(n), "date", ""], ["before", "Added before", (s, n) => s.added < startOf(n), "date", ""]]],
    size: ["Size", [["over", "Bigger than", (s, n) => s.size > n * 1e6, "number", "MB"], ["under", "Smaller than", (s, n) => s.size < n * 1e6, "number", "MB"]]],
    loved: ["Favorite", [["any", "Anybody's favorite", (s) => s.favorites], ["none", "Nobody's favorite", (s) => !s.favorites], ["of", "Favorite of", (s, n) => s.favorite_of.includes(n), "singer", ""]]],
  };
  // What to sort by, the words for either direction, and whether it starts with the second.
  const SORTS = {
    title: ["Title", (a, b) => a.order - b.order, "A to Z", "Z to A"],
    artist: ["Artist", (a, b) => (!a.artist - !b.artist) || plain(a.artist).localeCompare(plain(b.artist)), "A to Z", "Z to A"],
    added: ["Date added", (a, b) => a.added - b.added, "Oldest first", "Newest first", true],
    size: ["Size", (a, b) => a.size - b.size, "Smallest first", "Biggest first", true],
    sung: ["Times sung", (a, b) => a.sung - b.sung, "Least first", "Most first", true],
    last: ["Last sung", (a, b) => a.last_sung.localeCompare(b.last_sung), "Longest ago first", "Latest first"],
    loved: ["Favorites", (a, b) => a.favorites - b.favorites, "Fewest first", "Most first", true],
  };
  let songs = [], copies = [], picked = new Set(), rules = {}, sorts = [["title", false]], search = "", saving = false;
  let limit = 0, expendable = []; // GB, and the paths that may go, longest unused first
  let request = 0;
  // A menu left open would stay behind while its row moves away.
  addEventListener("scroll", () => document.querySelector("#library-menu:popover-open")?.hidePopover(), { passive: true });

  const plain = (text) => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/^\W+/, "").replace(/^the /, "");
  const size = (bytes) => bytes >= 1e9 ? (bytes / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(bytes / 1e6)) + " MB";
  const date = (seconds) => new Date(seconds * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  const count = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
  const file = (song) => `${base}/library/play?song=${encodeURIComponent(song.path)}`;
  const label = (song) => song.artist ? `${song.title} by ${song.artist}` : song.title;

  const failed = (xhr) => showNotification((xhr.responseJSON || {}).error || "That did not work. Try again.", "is-danger");
  const post = (path, data) => $.ajax({ url: base + path, method: "POST", contentType: "application/json", data: JSON.stringify(data) }).fail(failed);

  // -- The list --

  function load() {
    const mine = ++request;
    return $.getJSON(base + "/library/songs").done((data) => {
      if (mine !== request || !document.querySelector("#library")) return;
      const byPath = new Map(data.songs.map((song) => [song.path, song]));
      songs = data.songs;
      songs.forEach((song, i) => { song.order = i; });
      copies = data.copies.map((group) => group.map((path) => byPath.get(path)).filter(Boolean)).filter((group) => group.length > 1);
      limit = data.limit_gb;
      expendable = data.expendable;
      if (saving && over() <= 0) { saving = false; picked.clear(); }
      picked = new Set([...picked].filter((path) => byPath.has(path)));
      $("#library-artists").empty().append(data.artists.map((name) => $("<option>").val(name)));
      render();
    }).fail(() => $("#library-list").html($('<p class="empty-note">').text("Could not load the library. Reload the page.")));
  }

  const matches = (song) => {
    const text = plain(`${song.title} ${song.artist}`);
    return plain(search).split(/\s+/).every((word) => text.includes(word));
  };

  const answer = (key) => RULES[key][1].find(([how]) => how === rules[key]?.how);
  // A line that still waits for its number or name filters nothing yet.
  const active = () => Object.keys(RULES).filter((key) => { const found = answer(key); return found && (!found[3] || rules[key].what !== ""); });
  const grouped = () => !saving && rules.made?.how === "copies";

  const fits = (song) => matches(song) && active().every((key) => answer(key)[2](song, rules[key].what));

  function visible() {
    if (saving) return songs.filter((song) => expendable.includes(song.path) && matches(song)).sort((a, b) => expendable.indexOf(a.path) - expendable.indexOf(b.path));
    return songs.filter(fits).sort((a, b) => {
      for (const [key, down] of sorts) {
        const first = SORTS[key][1](a, b);
        // Songs without an artist stay last either way.
        if (first) return down && !(key === "artist" && !a.artist !== !b.artist) ? -first : first;
      }
      return a.order - b.order;
    });
  }

  function render() {
    const found = visible(), list = $("#library-list").empty();
    renderSpace(found);
    renderTags();
    renderSorts();
    // On a phone only the fact that the list goes by is shown.
    const fact = { last: "sung", loved: "sung" }[sorts[0][0]] || sorts[0][0];
    document.getElementById("library").dataset.fact = saving ? "size" : ["size", "added", "sung"].includes(fact) ? fact : "";
    $(".library-head").prop("hidden", grouped());
    $("#library-filter").prop("disabled", saving);
    $(".library-sort").prop("hidden", grouped() || saving);
    if (grouped()) renderCopies(list);
    else {
      if (!found.length) list.append($('<p class="empty-note">').text(songs.length ? "Nothing matches that." : "Nothing here."));
      list.append(found.map(row));
    }
    renderPicked();
  }

  // -- Filtering and sorting --

  /** Songs ticked before may be out of sight now, and must not be deleted unseen. */
  function changed() {
    picked.clear();
    remember();
    render();
  }

  const options = (list, chosen) => list.map(([value, text]) => $("<option>").val(value).text(text).prop("selected", value === chosen));

  /** What the tag of a rule says. */
  function told(key) {
    const [, text, , kind, unit] = answer(key), what = rules[key].what;
    return [text, kind === "date" ? date(startOf(what)) : kind ? what : "", unit].filter(Boolean).join(" ");
  }

  function renderTags() {
    const tag = (text, drop) => $('<button type="button">').text(text).append(" <b aria-hidden='true'>\u00d7</b>").attr("title", "Remove this filter").on("click", drop);
    const on = active();
    const tags = saving ? [tag("To save space", () => { saving = false; changed(); })] : on.map((key) => tag(told(key), () => { delete rules[key]; renderPanel(); changed(); }));
    if (tags.length > 1) tags.push($('<button type="button" class="is-plain">').text("Clear all").on("click", () => { rules = {}; renderPanel(); changed(); }));
    $("#library-tags").prop("hidden", !tags.length).empty().append(tags);
    $("#library-filter").text(on.length && !saving ? `Filter (${on.length})` : "Filter").toggleClass("is-primary", on.length > 0 && !saving);
  }

  function renderSorts() {
    const [key, down] = sorts[0];
    $("#library-sort").empty().append(options(Object.entries(SORTS).map(([value, [text]]) => [value, text]), key));
    $("#library-direction").text(SORTS[key][down ? 3 : 2]).attr("title", "Turn the order around");
  }

  function renderPanel() {
    const panel = $("#library-panel").empty();
    for (const [key, [name, answers]] of Object.entries(RULES)) {
      const select = $("<select>").attr("aria-label", name).append(options([["", "Any"], ...answers], rules[key]?.how || "")).on("change", function () {
        this.value ? rules[key] = { how: this.value, what: "" } : delete rules[key];
        const kind = answer(key)?.[3];
        if (kind === "singer") rules[key].what = singers()[0] || "";
        renderPanel();
        if (kind) $(`#library-panel [data-rule="${key}"]`).trigger("focus");
        changed();
      });
      const line = $("<div>").append($("<span>").text(name), select), [, , , kind, unit] = answer(key) || [];
      if (kind) {
        const input = kind === "singer" ? $("<select>").append(options(singers().map((who) => [who, who]), rules[key].what))
          : $('<input class="input" autocomplete="off">').attr({ type: kind, min: kind === "number" ? 0 : null, list: kind === "text" ? "library-artists" : null, inputmode: kind === "number" ? "decimal" : null }).val(rules[key].what);
        const take = function () { const what = this.type === "number" ? (this.value === "" ? "" : Math.max(0, Number(this.value))) : this.value.trim(); if (what === rules[key].what) return; rules[key].what = what; changed(); };
        line.append(input.attr({ "data-rule": key, "aria-label": `${name}: ${answer(key)[1]}` }).on("input", debounce(function () { if (this.isConnected) take.call(this); }, 250)), unit ? $("<small>").text(unit) : "");
      }
      panel.append(line);
    }
    const then = sorts[1] || ["", false];
    panel.append($("<div>").append($("<span>").text("Then sort by"), $("<select id='library-then' aria-label='Then sort by'>").append(options([["", "Title"], ...Object.entries(SORTS).filter(([key]) => key !== "title" && key !== sorts[0][0]).map(([key, [text]]) => [key, text])], then[0]))
      .on("change", function () { sorts = this.value ? [sorts[0], [this.value, !!SORTS[this.value][4]]] : [sorts[0]]; renderPanel(); remember(); render(); }),
      then[0] ? $('<button type="button" class="button is-small">').text(SORTS[then[0]][then[1] ? 3 : 2]).on("click", () => { sorts[1][1] = !sorts[1][1]; renderPanel(); remember(); render(); }) : ""));
  }

  const singers = () => [...new Set(songs.flatMap((song) => song.favorite_of))].sort((a, b) => a.localeCompare(b));

  function row(song) {
    const pick = $('<input type="checkbox">').attr("aria-label", `Select ${song.title}`).prop("checked", picked.has(song.path))
      .on("change", function () { this.checked ? picked.add(song.path) : picked.delete(song.path); renderPicked(); });
    const field = (name, hint) => $('<input class="library-name" autocomplete="off">').attr({ "aria-label": hint, placeholder: hint, list: name === "artist" ? "library-artists" : null })
      .val(song[name]).attr("title", song[name]).on("change", function () { rename(song, name, this); })
      .on("keydown", function (e) { if (e.key === "Enter") this.blur(); if (e.key === "Escape") { this.value = song[name]; this.blur(); } });
    const loved = song.favorites ? $("<span class='library-loved'>").text(`\u2665 ${song.favorites}`).attr("title", count(song.favorites, "person has", "people have") + " this as a favorite") : "";
    return $('<div class="library-row">').append(
      $("<span>").append(pick),
      $("<span class='library-title'>").append(field("title", "Title"), homemadeMark(song.homemade), song.being_replaced ? waiting(song) : ""),
      $("<span>").append(field("artist", "Artist")),
      $("<span class='library-facts'>").append(
        $("<span class='library-fact is-sung'>").append(song.sung ? `Sung ${song.sung}\u00d7` : "Never sung", " ", loved),
        $("<span class='library-fact is-size'>").text(size(song.size)),
        $("<span class='library-fact is-added'>").text(date(song.added))),
      $("<span class='library-actions'>").append(actions(song), more(song)));
  }

  /** Everything but the plus, by name, for where there is no room for the icons. Shows all the facts too. */
  function more(song) {
    const button = icon("dots", "More", () => {
      const menu = document.getElementById("library-menu");
      const { top, bottom, right } = button[0].getBoundingClientRect();
      const up = bottom > innerHeight * 0.6;
      Object.assign(menu.style, { right: `${innerWidth - right}px`, top: up ? "auto" : `${bottom + 4}px`, bottom: up ? `${innerHeight - top + 4}px` : "auto" });
      $(menu).empty().append(
        $("<p>").text([song.sung ? `Sung ${song.sung}\u00d7` : "Never sung", song.favorites ? `\u2665 ${song.favorites}` : "", size(song.size), date(song.added)].filter(Boolean).join(" \u00b7 ")),
        actions(song).slice(1).filter(Boolean).map((action) => action.append($("<span>").text(action.attr("title"))).removeAttr("title").on("click", () => menu.hidePopover())));
    }).addClass("library-more");
    button.find("i").replaceWith("<b aria-hidden='true'>\u22ef</b>");
    button[0].popoverTargetElement = document.getElementById("library-menu");
    return button;
  }

  const icon = (name, hint, action) => $(`<button type="button" class="library-icon"><i class="icon-${name}"></i></button>`).attr({ title: hint, "aria-label": hint }).on("click", action);

  function actions(song) {
    return [
      // Handled by bindAddSongLinks in base.html, like the plus in the song list.
      $('<a class="library-icon add-song-link" href="#"><i class="icon-plus"></i></a>').attr({ title: "Add to the lineup", "aria-label": `Add ${song.title} to the lineup`, "data-song": encodeURIComponent(song.path) }),
      song.homemade ? icon("edit", "Edit lyrics", () => go(`${base}/library/lyrics?song=${encodeURIComponent(song.path)}`)) : "",
      icon("play", "Preview", () => preview(song.title, file(song), song)),
      icon("search-1", "Look the name up", () => go(`${base}/files/edit?song=${encodeURIComponent(song.path)}&referrer=${encodeURIComponent(location.pathname + location.search)}`)),
      icon("exchange", "Replace this version", () => openReplace(song)),
      icon("trash-empty", "Delete", () => remove([song])),
    ];
  }

  const waiting = (song) => $("<span class='library-waiting'>").text("Being replaced ").append(
    $("<button type='button'>").text("Keep it").on("click", () => post("/library/replace/cancel", { song: song.path }).done(load)));

  // A plain link, so that the page switches without loading everything again.
  function go(url) {
    const link = $("<a>").attr("href", url).appendTo("#library");
    link[0].click();
    link.remove();
  }

  function rename(song, name, input) {
    const value = input.value.trim();
    if (value === song[name]) return;
    if (name === "title" && !value) { input.value = song.title; return; }
    const names = { title: song.title, artist: song.artist, [name]: value };
    post("/library/name", { song: song.path, ...names }).done(() => {
      Object.assign(song, names, { recognized: true });
      $(input).addClass("is-saved");
      setTimeout(() => $(input).removeClass("is-saved"), 1200);
    }).fail(() => { input.value = song[name]; });
  }

  // -- The space limit --

  const total = (list) => list.reduce((sum, song) => sum + song.size, 0);
  const over = () => limit ? total(songs) - limit * 1e9 : 0;

  function renderSpace(found) {
    const form = $("#library-space").prop("hidden", false), much = over(), some = found.length < songs.length;
    form.toggleClass("is-over", much > 0).find("span").text(`${some ? `${found.length} of ` : ""}${count(songs.length, "song")}, ${size(total(found))}` + (much > 0 ? `. That is ${size(much)} over the limit.` : ""));
    form.find("input").not(":focus").val(limit || "");
    form.find("button").prop("hidden", much <= 0 || (saving && picked.size > 0));
  }

  /** List what may go, with just enough of it ticked. The host has the last word. */
  function saveSpace() {
    saving = true;
    $("#library-panel").prop("hidden", true);
    $("#library-filter").attr("aria-expanded", "false");
    search = "";
    $("#library-search").val("");
    picked.clear();
    let left = over();
    for (const song of visible()) {
      if (left <= 0) break;
      picked.add(song.path);
      left -= song.size;
    }
    if (left > 0) showNotification("Favorites and BehmKaraoke versions are never deleted, and the rest is not enough to get under the limit.", "is-warning");
    remember();
    render();
  }

  function setLimit(input) {
    const gb = input.value.trim() === "" && !input.validity.badInput ? 0 : Number(input.value);
    if (!input.checkValidity() || input.validity.badInput) { input.value = limit || ""; return; }
    if (gb === limit) return;
    if (saving) { saving = false; picked.clear(); }
    post("/library/limit", { gb }).done(load).fail(() => { input.value = limit || ""; });
  }

  // -- Selecting and deleting --

  function renderPicked() {
    const chosen = songs.filter((song) => picked.has(song.path));
    $("#library-picked").prop("hidden", !chosen.length || grouped()).find("span")
      .text(`${count(chosen.length, "song")}, ${size(total(chosen))}` + (saving ? `. ${size(over())} needed.` : ""));
    if (grouped()) return;
    const shown = visible(), on = shown.filter((song) => picked.has(song.path)).length;
    $("#library-all").prop({ checked: on > 0 && on === shown.length, indeterminate: on > 0 && on < shown.length });
  }

  function remove(chosen) {
    const loved = chosen.filter((song) => song.favorites).length, homemade = chosen.filter((song) => song.homemade).length;
    const warnings = [
      loved && (chosen.length === 1 ? "Somebody has it as a favorite." : `${loved} of them ${loved === 1 ? "is a favorite" : "are favorites"}.`),
      homemade && (chosen.length === 1 ? "It is a BehmKaraoke version, so it can't be downloaded again." : `${homemade} of them ${homemade === 1 ? "is a BehmKaraoke version" : "are BehmKaraoke versions"} and can't be downloaded again.`),
    ].filter(Boolean).join(" ");
    askFirst(chosen.length === 1 ? `Delete ${label(chosen[0])}?` : `Delete ${chosen.length} songs?`, warnings, "Delete", () =>
      post("/library/delete", { songs: chosen.map((song) => song.path), to_save_space: saving }).done((data) => {
        const left = (data.in_use ? ` ${count(data.in_use, "song")} stayed: playing or in the lineup.` : "") +
          (data.spared ? ` ${count(data.spared, "song")} stayed: needed after all.` : "");
        showNotification(`Deleted ${count(data.deleted, "song")}.${left}`, left ? "is-warning" : "");
        load();
      }));
  }

  // -- Duplicates --

  function renderCopies(list) {
    const groups = copies.filter((group) => group.some(fits));
    if (!groups.length) list.append($('<p class="empty-note">').text(copies.length ? "Nothing matches that." : "No duplicates."));
    for (const group of groups) {
      const paths = group.map((song) => song.path);
      list.append($('<section class="panel-card library-copies">').append(
        $("<h2>").text(group[0].title),
        $('<div class="library-side">').append(group.map((song) => copy(song, paths))),
        $('<button type="button" class="button is-small">').text(group.length > 2 ? "Keep all of them" : "Keep both")
          .on("click", () => post("/library/copies/keep-all", { songs: paths }).done(load))));
    }
  }

  function copy(song, paths) {
    const facts = $("<small>").text([size(song.size), song.sung ? `sung ${song.sung}\u00d7` : "never sung",
      song.favorites ? count(song.favorites, "favorite") : "", song.homemade ? "BehmKaraoke version" : ""].filter(Boolean).join(", "));
    const picture = $("<small>");
    // Quality is easier to see than to read, but the numbers settle a tie.
    const video = $('<video controls playsinline preload="metadata">').attr("src", file(song)).on("loadedmetadata", function () {
      const seconds = Math.round(this.duration);
      picture.text(`${this.videoHeight ? `${this.videoHeight}p, ` : ""}${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`);
    }).on("play", function () { $(".library-side video").not(this).each(function () { this.pause(); }); });
    return $("<div>").append(video, $("<b>").text(song.title).append(homemadeMark(song.homemade)), $("<span class='muted'>").text(song.artist), picture, facts,
      $('<button type="button" class="button is-small is-primary">Keep this one</button>').on("click", () =>
        askFirst("Keep only this version?", `${count(paths.length - 1, "other copy is", "other copies are")} deleted. Favorites, saved keys and history move to this one.`, "Keep this one", () =>
          post("/library/copies/keep-one", { songs: paths, keep: song.path }).done((data) => {
            if (data.in_use) showNotification("A copy that is playing or in the lineup stayed.", "is-warning");
            load();
          }))));
  }

  // -- Preview --

  function preview(title, url, song) {
    const dialog = $("#library-preview"), video = dialog.find("video"), frame = dialog.find("iframe"), note = dialog.find("p");
    const watch = (source) => { video.prop("hidden", false).attr("src", source); video[0].play().catch(() => {}); };
    video.prop("hidden", true);
    frame.prop("hidden", true);
    note.text("");
    video.off("error").on("error", () => { if (video.attr("src")) note.text("This browser can't play that file."); });
    dialog.off("close").on("close", () => { video[0].pause(); video.removeAttr("src")[0].load(); frame.removeAttr("src"); });
    dialog.attr("aria-label", `Preview of ${title}`)[0].showModal();
    if (!url.includes("youtube.com")) {
      watch(url);
      if (song.homemade) previewWords(video[0], song.path, (p) => base + p);
      return;
    }
    note.text("Loading...");
    $.getJSON(base + "/preview", { url }).done((data) => {
      if (!dialog[0].open) return;
      note.text("");
      data.embed_url ? frame.prop("hidden", false).attr("src", data.embed_url) : watch(data.stream_url);
    }).fail(() => note.text("Could not load the preview."));
  }

  // -- Replacing --

  function openReplace(song) {
    const dialog = document.getElementById("library-replace"), input = $("#library-versions-form input");
    $("#library-replace-title").text(`Replace ${label(song)}`);
    $("#library-versions").empty();
    input.val(`${song.artist} ${song.title}`.trim());
    $("#library-versions-form").off("submit").on("submit", (e) => { e.preventDefault(); findVersions(song, input.val().trim()); });
    $("#library-own").prop("hidden", song.homemade).find("button").off("click").on("click", () => {
      dialog.close();
      go(`${base}/make?` + new URLSearchParams({ artist: song.artist, song: song.title, replaces: song.path }));
    });
    dialog.showModal();
    findVersions(song, input.val());
  }

  function findVersions(song, q) {
    const note = $("#library-versions-note").text("Searching YouTube..."), list = $("#library-versions").empty();
    const button = $("#library-versions-form button").prop("disabled", true);
    $.getJSON(base + "/library/versions", { q }).done(({ versions }) => {
      const others = versions.filter((v) => v.ours !== song.path);
      note.text(others.length ? "" : "Nothing else on YouTube matched that.");
      list.append(others.map((v) => $("<li>").append(
        $('<img alt="">').attr("src", `https://img.youtube.com/vi/${v.video_id}/mqdefault.jpg`),
        $("<div>").append($("<b>").text(v.title), $("<small>").text([v.channel, v.duration, v.ours && "already in the library"].filter(Boolean).join(", ")),
          v.doubt ? $("<small class='library-doubt'>").text(v.doubt) : ""),
        $("<div class='library-version-actions'>").append(
          $('<button type="button" class="button is-small">Preview</button>').on("click", () => preview(v.title, "https://www.youtube.com/watch?v=" + v.video_id)),
          $('<button type="button" class="button is-small is-primary">Use this</button>').on("click", () => replace(song, v))))));
    }).fail((xhr) => note.text((xhr.responseJSON || {}).error || "YouTube is not responding. Try again in a minute."))
      .always(() => button.prop("disabled", false));
  }

  function replace(song, version) {
    post("/library/replace", { song: song.path, video_id: version.video_id, title: label(song) }).done((data) => {
      document.getElementById("library-replace").close();
      showNotification(data.done ? "Replaced" : "It will be replaced when the new video is here.", "");
      load();
    });
  }

  // -- The page --

  /** Keep the view in the address, for coming back from another page. */
  function remember() {
    const params = new URLSearchParams();
    for (const key of active()) params.set(key, [rules[key].how, rules[key].what].filter((part) => part !== "").join(":"));
    const order = sorts.map(([key, down]) => (down ? "-" : "") + key).join(",");
    if (order !== "title") params.set("sort", order);
    if (search) params.set("q", search);
    const url = location.pathname + (params.size ? "?" + params : "");
    history.replaceState({ path: url }, "", url);
    if (window.spaNavigation) window.spaNavigation.setCurrentPath(url);
  }

  function init() {
    const params = new URLSearchParams(location.search);
    picked.clear();
    saving = false;
    rules = {};
    for (const key of Object.keys(RULES)) {
      const [how, ...what] = (params.get(key) || "").split(":"), found = RULES[key][1].find(([value]) => value === how);
      if (found) rules[key] = { how, what: found[3] === "number" ? Number(what[0]) || 0 : what.join(":") };
    }
    sorts = (params.get("sort") || "").split(",").map((part) => [part.replace("-", ""), part.startsWith("-")]).filter(([key]) => key in SORTS).slice(0, 2);
    if (!sorts.length) sorts = [["title", false]];
    search = params.get("q") || "";
    $("#library-search").val(search).on("input", debounce(function () { search = $("#library-search").val().trim(); remember(); render(); }, 150));
    $("#library-sort").on("change", function () { sorts = [[this.value, !!SORTS[this.value][4]], ...sorts.slice(1).filter(([key]) => key !== this.value)]; renderPanel(); remember(); render(); });
    $("#library-direction").on("click", () => { sorts[0][1] = !sorts[0][1]; remember(); render(); });
    $("#library-filter").on("click", function () {
      const panel = document.getElementById("library-panel");
      panel.hidden = !panel.hidden;
      this.setAttribute("aria-expanded", String(!panel.hidden));
      if (!panel.hidden) renderPanel();
    });
    $("#library-panel").on("submit", (e) => e.preventDefault());
    $("#library-all").on("change", function () { for (const song of visible()) this.checked ? picked.add(song.path) : picked.delete(song.path); render(); });
    $("#library-clear").on("click", () => { picked.clear(); render(); });
    $("#library-delete").on("click", () => remove(songs.filter((song) => picked.has(song.path))));
    $("#library-space").on("submit", (e) => { e.preventDefault(); $("#library-space input").trigger("blur"); });
    $("#library-space input").on("change", function () { setLimit(this); });
    $("#library-space button").on("click", saveSpace);
    // Once per window: the script stays loaded when the page is switched.
    window.removeEventListener("library-changed", refresh);
    window.addEventListener("library-changed", refresh);
    load();
  }

  function refresh() {
    // Not under somebody's typing. They get it with their next change.
    if (document.querySelector("#library") && !document.activeElement.matches(".library-name")) load();
  }

  function initLyrics(progressPage) {
    previewWords(document.querySelector(".lyrics-editor video"), $(".lyrics-editor video").data("song"), (p) => base + p);
    $("#lyrics-form").on("submit", function (e) {
      e.preventDefault();
      const button = $(this).find("button").prop("disabled", true);
      post("/library/lyrics", { song: this.dataset.song, lyrics: $("#lyrics-text").val() })
        .done(() => { window.location.href = progressPage; })
        .fail(() => button.prop("disabled", false));
    });
  }

  return { init, initLyrics };
})();
