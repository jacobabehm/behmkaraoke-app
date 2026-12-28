const withBasePath = (path) => `${window.pikaraokeConfig.basePath}${path}`;
let socket = io({ path: window.pikaraokeConfig.socketioPath });
let mouseTimer = null;
let cursorVisible = false;
let nowPlaying = {};
let octopusInstance = null;
let autoplayConfirmed = false;
let volume = 0.85;
const playbackStartTimeout = 10000;
const bgMediaResumeDelay = 2000;
const hasBgVideo = PikaraokeConfig.hasBgVideo;
let currentVideoUrl = null;
let hlsInstance = null;
let bg_playlist = [];
let bgMediaResumeTimeout = null;
let isMaster = false;
let uiScale = null;
let clockIntervalId = null;

// Browser detection
const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);
const isMobileSafari = isSafari && (/iPhone|iPad|iPod/i.test(navigator.userAgent) || navigator.maxTouchPoints > 1);
const isChrome = /chrome/i.test(navigator.userAgent) && !/edg/i.test(navigator.userAgent);
const isFirefox = /firefox/i.test(navigator.userAgent);
const isEdge = /edg/i.test(navigator.userAgent);
const isSupportedBrowser = isSafari || isChrome || isFirefox || isEdge;

const isMediaPlaying = (media) =>
  !!(
    media.currentTime > 0 &&
    !media.paused &&
    !media.ended &&
    media.readyState > 2
  );

const formatTime = (seconds) => {
  if (isNaN(seconds)) {
    return "00:00";
  }
  const totalSeconds = Math.floor(seconds);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;
  const formattedMinutes = String(minutes).padStart(2, "0");
  const formattedSeconds = String(secs).padStart(2, "0");
  return `${formattedMinutes}:${formattedSeconds}`;
}

const testAutoplayCapability = async () => {
  // Test if autoplay with audio is allowed using a real video file
  try {
    const testVideo = document.createElement('video');
    testVideo.playsInline = true;
    testVideo.muted = true;  // Start muted (always allowed)
    testVideo.src = withBasePath("/static/test_autoplay.mp4");

    // Wait for video to be ready
    await new Promise((resolve, reject) => {
      testVideo.onloadeddata = resolve;
      testVideo.onerror = reject;
    });

    await testVideo.play();
    // Now try to unmute - this is the real test
    testVideo.muted = false;
    testVideo.volume = 0.01;

    // Brief delay to let browser enforce policy
    await new Promise(resolve => setTimeout(resolve, 500));

    // Check if browser paused or muted the video
    if (testVideo.muted || testVideo.paused) {
      testVideo.pause();
      $('#permissions-modal').addClass('is-active');
    } else {
      testVideo.pause();
      handleConfirmation();
    }
  } catch (e) {
    // Autoplay blocked
    console.log("Autoplay error thrown", e);
    $('#permissions-modal').addClass('is-active');
  }
};

const handleConfirmation = () => {
  $('#permissions-modal').removeClass('is-active');
  autoplayConfirmed = true;
  updateBackgroundMediaState(true);
  loadNowPlaying();
};

const hideVideo = () => {
  $("#video-container").hide();
}

const endSong = (reason = null) => {
  const endedUrl = currentVideoUrl;
  currentVideoUrl = null;
  if (hlsInstance) {
    hlsInstance.destroy();
    hlsInstance = null;
  }
  const video = getVideoPlayer();
  video.pause();
  $("#video-source").attr("src", "");
  video.load();
  hideVideo();
  if (isMaster) {
    socket.emit("end_song", reason, endedUrl);
  } else {
    console.log("Slave active (read-only): skipping end_song emission");
  }
}

const getBackgroundMusicPlayer = () => document.getElementById('background-music');
const getBackgroundVideoPlayer = () => document.getElementById('bg-video');
const getVideoPlayer = () => $("#video")[0]

const getNextBgMusicSong = () => {
  let currentSong = getBackgroundMusicPlayer().getAttribute('src');
  let nextSong = bg_playlist[0];
  if (currentSong) {
    let currentIndex = bg_playlist.indexOf(currentSong);
    if (currentIndex >= 0 && currentIndex < bg_playlist.length - 1) {
      nextSong = bg_playlist[currentIndex + 1];
    }
  }
  return nextSong;
}

const playBGMusic = async (play) => {
  const audio = getBackgroundMusicPlayer();
  if (play) {
    if (PikaraokeConfig.disableBgMusic) return;
    if (!autoplayConfirmed) return;
    if (bg_playlist.length === 0) return;

    if (!audio.getAttribute('src')) audio.setAttribute('src', getNextBgMusicSong());

    if (isMediaPlaying(audio)) return;
    audio.volume = 0;
    if (audio.readyState <= 2) await audio.load();
    await audio.play().catch(e => console.log("Autoplay blocked (music)"));
    $(audio).animate({ volume: PikaraokeConfig.bgMusicVolume }, 2000);
  } else {
    if (audio) {
      $(audio).animate({ volume: 0 }, 2000, () => audio.pause());
    }
  }
}

const playBGVideo = async (play) => {
  const bgVideo = getBackgroundVideoPlayer();
  const bgVideoContainer = $('#bg-video-container');

  if (play) {
    if (!autoplayConfirmed) return;
    if (PikaraokeConfig.logoVisuals) {
      if (await Visuals.idle(true)) return void bgVideoContainer.fadeIn(2000);
      if (!shouldBackgroundMediaPlay()) return; // a song began meanwhile
    }
    if (PikaraokeConfig.disableBgVideo) return;

    if (isMediaPlaying(bgVideo)) return;
    $("#bg-video").attr("src", withBasePath(`/stream/bg_video?v=${Date.now()}`));
    if (bgVideo.readyState <= 2) await bgVideo.load();
    bgVideo.play().catch(() => console.log("Autoplay blocked (video)"));
    bgVideoContainer.fadeIn(2000);
  } else {
    if (Visuals.isIdle()) bgVideoContainer.fadeOut(2000, () => { if (!logoVisualsWanted()) Visuals.idle(false); });
    if (bgVideo && isMediaPlaying(bgVideo)) {
      bgVideo.pause();
      bgVideoContainer.fadeOut(2000);
    }
  }
}

const logoVisualsWanted = () => shouldBackgroundMediaPlay() && PikaraokeConfig.logoVisuals;

const shouldBackgroundMediaPlay = () => {
  return autoplayConfirmed &&
    !nowPlaying.now_playing &&
    !nowPlaying.up_next;
};

const updateBackgroundMediaState = (immediate = false) => {
  // Clear any pending resume
  if (bgMediaResumeTimeout) {
    clearTimeout(bgMediaResumeTimeout);
    bgMediaResumeTimeout = null;
  }

  if (shouldBackgroundMediaPlay()) {
    if (immediate) {
      playBGMusic(true);
      if (hasBgVideo) playBGVideo(true);
    } else {
      bgMediaResumeTimeout = setTimeout(() => {
        bgMediaResumeTimeout = null;
        if (shouldBackgroundMediaPlay()) {
          playBGMusic(true);
          if (hasBgVideo) playBGVideo(true);
        }
      }, bgMediaResumeDelay);
    }
  } else {
    playBGMusic(false);
    playBGVideo(false);
  }
};

let notificationTimer;

// One quiet line between the QR boxes. A newer message takes over from an older one.
const flashNotification = (message, categoryClass) => {
  const problem = categoryClass === "is-danger" || categoryClass === "is-warning";
  clearTimeout(notificationTimer);
  const line = $("#splash-notification").text(message).toggleClass("is-problem", problem).addClass("is-shown");
  notificationTimer = setTimeout(() => line.removeClass("is-shown"), problem ? 5000 : 2500);
};

// Server-rendered once at page load, then kept current from now_playing updates
// because the splash screen is a long-lived display that never reloads.
let sessionName = null;

const renderSessionName = () => {
  $("#session-name")
    .text(sessionName || "")
    .toggle(Boolean(sessionName) && !PikaraokeConfig.hideSessionName);
};

const renderGuestWifi = () => {
  $("#guest-wifi").toggle(PikaraokeConfig.guestWifiVisible);
  $("#bottom-container").toggleClass("with-wifi", PikaraokeConfig.guestWifiVisible);
};

const applyGuestWifiUpdate = ({ visible }) => {
  PikaraokeConfig.guestWifiVisible = visible;
  // Fetched rather than sent, because this event reaches every connected phone.
  $("#guest-wifi").load(withBasePath("/splash") + " #guest-wifi > *", () => {
    // The address is unchanged, so only a new query string refetches the image.
    $("#guest-wifi img").attr("src", withBasePath(`/wifi_qrcode?v=${Date.now()}`));
    renderGuestWifi();
  });
};

// One screen makes the sound. The rest only show, or they would echo.
const applySound = () => {
  // Visuals need to hear the song, also on a silent screen.
  LiveKey.setAudible(isMaster);
  getVideoPlayer().muted = !isMaster && !LiveKey.isConnected();
  getBackgroundMusicPlayer().muted = !isMaster;
  if (isMaster) getVideoPlayer().playbackRate = 1;
};

let canShiftKey = null;
const reportLiveKey = () => {
  if (isMaster && canShiftKey !== null) socket.emit("can_shift_key", canShiftKey);
};

/** Keep a silent screen in step with the one that makes the sound. */
const followPosition = (position) => {
  const video = getVideoPlayer();
  if (isMaster || !isMediaPlaying(video)) return;
  const behind = position - video.currentTime;
  if (Math.abs(behind) > 1) {
    video.currentTime = position;
    video.playbackRate = 1;
  } else {
    // Nobody hears this screen, so a small change of speed goes unnoticed.
    video.playbackRate = Math.abs(behind) < 0.02 ? 1 : 1 + Math.max(-0.15, Math.min(0.15, behind * 0.7));
  }
};

let announceTimer = null;
/** Between songs, name whoever is next across the whole screen. */
// The QR boxes are small during a song and full size otherwise, the announcement
// included. It is told their height so that its text stays above them.
const sizeCards = () => {
  const cards = document.querySelector("#bottom-container");
  const announcing = document.body.classList.contains("announcing");
  cards.classList.toggle("singing", Boolean(nowPlaying.now_playing) && !announcing);
  const height = cards.querySelector(".join-card:not([style*='none'])") ? cards.offsetHeight : 0;
  document.body.style.setProperty("--cards", `${height}px`);
};

/** How much of the picture shows through the full controls. Their Settings page calls it too. */
function setDrawerClear(percent) {
  const panel = document.getElementById("panel");
  if (!panel) return;
  for (const el of [panel, panel.querySelector("iframe").contentDocument?.documentElement]) {
    el?.style.setProperty("--clear", Number(percent));
    el?.classList.toggle("is-clear", Number(percent) > 0);
  }
}

// The video begins where the bar with the singers ends.
const sizeBar = () => {
  const bar = document.querySelector("#top-container").getBoundingClientRect();
  document.body.style.setProperty("--bar", `${Math.ceil(bar.height)}px`);
  document.body.style.setProperty("--bar-width", `${Math.ceil(bar.width)}px`);
};

const showAnnouncement = (on) => {
  document.body.classList.toggle("announcing", on);
  sizeCards();
};

const announce = (np) => {
  clearTimeout(announceTimer);
  if (np.now_playing && !getVideoPlayer().paused && getVideoPlayer().currentTime > 0) return showAnnouncement(false);
  if (np.now_playing || !np.up_next) {
    // Being prepared: the name stays until the picture moves, or this gives up on it.
    announceTimer = setTimeout(() => showAnnouncement(false), 12000);
    return;
  }
  $("#announce-singer").text(np.next_user).toggleClass("is-long", np.next_user.length > 11);
  $("#announce-song").text(np.next_song);
  $("#announce-artist").text(np.next_artist);
  showAnnouncement(true);
};

let shownSubtitles = null;

/** Draw a subtitle file over the video. The lyrics of homemade songs come as one too. */
const showSubtitles = (url, video) => {
  url = url || null;
  if (url === shownSubtitles) return;
  shownSubtitles = url;
  if (octopusInstance) {
    octopusInstance.dispose();
    octopusInstance = null;
  }
  if (!url) return;
  try {
    octopusInstance = drawSubtitles(video, url, withBasePath);
    // Find the canvas created by SubtitlesOctopus (sibling of the video)
    const canvas = video.parentNode.querySelector("canvas:not(#visuals)");
    if (uiScale && canvas) {
      canvas.style.transform = `scale(${uiScale})`;
      canvas.style.transformOrigin = "bottom center";
    }
  } catch (e) { console.error(e); }
};

const handleNowPlayingUpdate = (np) => {
  nowPlaying = np;
  MiniControls.update(np);
  renderGuestWifi();
  sizeCards();
  if (np.session_name !== sessionName) {
    sessionName = np.session_name;
    renderSessionName();
  }
  document.body.classList.toggle("is-singing", Boolean(np.now_playing));
  if (np.now_playing) {
    const key = np.now_playing_transpose;
    $("#now-playing-song").text(np.song);
    $("#now-playing-artist").text(np.artist);
    $("#now-playing-key").text(key ? `Key ${key > 0 ? "+" : "\u2212"}${Math.abs(key)}` : "").toggle(Boolean(key));
    $("#now-playing-singer").text(np.now_playing_user);
  }
  $("#now-playing").toggle(Boolean(np.now_playing));
  if (np.up_next) {
    $("#up-next-song").text(np.next_song);
    $("#up-next-artist").text(np.next_artist);
    $("#up-next-singer").text(np.next_user);
  }
  $("#up-next").toggle(Boolean(np.up_next && np.now_playing));
  sizeBar();
  announce(np);
  updateBackgroundMediaState();

  const video = getVideoPlayer();

  showSubtitles(np.now_playing_url && np.now_playing_subtitle_url, video);
  $("#video-container").toggleClass("has-live-lyrics", Boolean(np.now_playing_url && np.has_live_lyrics));

  if (np.now_playing_url) {
    LiveKey.set(video, np.now_playing_transpose - np.stream_transpose, np.now_playing_url !== currentVideoUrl, np.guide_level);
    applySound();
  }
  Visuals.show(np.now_playing_url && np.visual && np.visual.style, np.now_playing_url && np.now_playing_url.match(/(\d+)[^/]*$/)?.[1]);

  if (np.now_playing_url && np.now_playing_url !== currentVideoUrl) {
    currentVideoUrl = np.now_playing_url;
    $("#current").text(formatTime(0));
    $("#song-progress").css("width", 0);
    const streamUrl = np.now_playing_url;
    $("#video-source").attr("src", "");
    video.load();
    $("#video-source").attr("src", streamUrl);

    if (streamUrl.endsWith('.m3u8')) {
      const useNativeHLS = video.canPlayType('application/vnd.apple.mpegurl') && !isChrome && !isEdge && !isMobileSafari;
      if (useNativeHLS) {
        video.src = streamUrl;
      } else {
        if (hlsInstance) { hlsInstance.destroy(); hlsInstance = null; }
        hlsInstance = new Hls({ startPosition: 0 });
        hlsInstance.loadSource(streamUrl);
        hlsInstance.attachMedia(video);
      }
    }

    video.load();
    if (volume !== np.volume) {
      volume = np.volume;
      video.volume = volume;
    }

    const duration = $("#duration");
    if (np.now_playing_duration) {
      duration.text(` / ${formatTime(np.now_playing_duration)}`);
      duration.show();
    } else {
      duration.hide();
    }

    $("#video-container").show();

    video.play().then(() => {
      // A screen opened during a pause joins it.
      if (!isMaster && nowPlaying.is_paused) {
        video.currentTime = nowPlaying.now_playing_position || 0;
        video.pause();
      }
    }).catch(err => {
      console.error('Play failed:', err);
      // Retry once if it was an autoplay block
      setTimeout(() => video.play(), 1000);
    });

    if (np.now_playing_position && isMediaPlaying(video)) {
      if (Math.abs(video.currentTime - np.now_playing_position) > 2) {
        console.log("Syncing to server position:", np.now_playing_position);
        video.currentTime = np.now_playing_position;
      }
    }

    setTimeout(() => {
      if (!isMediaPlaying(video) && !video.paused) {
        endSong("failed to start");
      }
    }, playbackStartTimeout);
  }
}

async function loadNowPlaying() {
  const data = await $.get(withBasePath("/now_playing"));
  handleNowPlayingUpdate(JSON.parse(data));
}

const setupOverlayMenus = () => {
  if (PikaraokeConfig.hideOverlay) {
    $('#bottom-container').hide();
    $('#top-container').hide();
  }
  const triggerInactivity = () => {
    mouseTimer = null;
    document.body.style.cursor = 'none';
    cursorVisible = false;
    document.body.classList.remove("pointer-active");
    if (PikaraokeConfig.showSplashClock) {
      setTimeout(() => {
        if (!cursorVisible) $("#clock").fadeIn();
      }, 1000);
    }
  };

  document.onmousemove = function () {
    if (mouseTimer) window.clearTimeout(mouseTimer);
    if (!cursorVisible) {
      document.body.style.cursor = 'default';
      cursorVisible = true;
    }
    document.body.classList.add("pointer-active");
    $("#clock").hide();
    mouseTimer = window.setTimeout(triggerInactivity, 5000);
  };

  // Set initial state to hidden
  triggerInactivity();
}

/** Lets the host pull the controls to any width, kept as a share of the window. */
const setupPanelEdge = () => {
  const edge = document.getElementById("panel-edge");
  const resize = (share) => document.body.style.setProperty(
    "--drawer", `clamp(min(360px, 100vw - 44px), ${share * 100}vw, min(85vw, 100vw - 44px))`);
  let share = Number(localStorage.getItem("drawerShare"));
  if (share) resize(share);
  edge.addEventListener("pointerdown", (e) => {
    // Captured, or the page inside the controls would swallow the pointer.
    edge.setPointerCapture(e.pointerId);
    edge.classList.add("is-dragged");
  });
  // Or the browser may start dragging selected text instead, and end the pull.
  edge.addEventListener("mousedown", (e) => e.preventDefault());
  edge.addEventListener("pointermove", (e) => {
    if (!edge.hasPointerCapture(e.pointerId)) return;
    share = 1 - e.clientX / innerWidth;
    resize(share);
  });
  edge.addEventListener("lostpointercapture", () => {
    edge.classList.remove("is-dragged");
    if (share) localStorage.setItem("drawerShare", share);
  });
}

const FORGET_PAGE_AFTER = 60 * 1000;

/** The host's controls, which slide in from the side of the main window. */
const setupPanel = () => {
  const panel = document.getElementById("panel");
  if (!panel) return;
  const frame = panel.querySelector("iframe");
  const live = frame.getAttribute("src");
  let closedAt = 0;
  /** Without a page, they are where they were left, or on Live after a while. */
  const show = (open, page) => {
    const wasOpen = document.body.classList.contains("panel-open");
    if (open && !wasOpen) {
      const forgotten = closedAt && Date.now() - closedAt > FORGET_PAGE_AFTER;
      const to = page || (forgotten && frame.contentWindow.location.pathname !== live ? live : "");
      if (to) frame.contentWindow.location.href = to;
    }
    if (!open && wasOpen) closedAt = Date.now();
    document.body.classList.toggle("panel-open", open);
    MiniControls.fit();
    if (!open) window.focus();
  };
  const toggle = () => show(!document.body.classList.contains("panel-open"));
  const onKey = (e) => {
    // Escape closes a dialog inside the controls first.
    if (e.key === "Escape" && !frame.contentDocument.querySelector("dialog[open]")) toggle();
  };
  $("#panel-tab").on("click", toggle);
  document.addEventListener("keydown", onKey);
  // Each page the controls load has its own document to listen on.
  frame.addEventListener("load", () => frame.contentWindow.addEventListener("keydown", onKey));
  if (frame.contentDocument.readyState === "complete") frame.contentWindow.addEventListener("keydown", onKey);
  document.addEventListener("click", (e) => { if (!panel.contains(e.target)) show(false); });
  setupPanelEdge();
  MiniControls.init(document.getElementById("mini"), (page) => show(true, page && withBasePath(page)));
  show(true);
}

const setupVideoPlayer = () => {
  $('#video-container').hide();
  const video = getVideoPlayer();
  video.addEventListener("play", () => {
    $("#video-container").show();
    if (isMaster) {
      const startedUrl = currentVideoUrl;
      setTimeout(() => { socket.emit("start_song", startedUrl) }, 1200);
    }
  });

  // Master reports playback position to server
  setInterval(() => {
    if (isMaster && isMediaPlaying(video)) {
      socket.emit("playback_position", Math.max(0, video.currentTime - LiveKey.delay()));
    }
  }, 1000);

  video.addEventListener("ended", () => { endSong("complete"); });
  video.addEventListener("playing", () => {
    clearTimeout(announceTimer);
    showAnnouncement(false);
  });
  video.addEventListener("timeupdate", (e) => { 
    $("#current").text(formatTime(video.currentTime));
    MiniControls.position(video.currentTime);
    const total = nowPlaying.now_playing_duration;
    if (total) $("#song-progress").css("width", `${Math.min(100, (100 * video.currentTime) / total)}%`);
  });
  $("#video source")[0].addEventListener("error", (e) => {
    if (isMediaPlaying(video)) {
      endSong("error while playing");
    }
  });
  window.addEventListener(
    'beforeunload',
    function (event) {
      if (isMediaPlaying(video)) {
        endSong("splash screen closed");
      }
    },
    true
  );
}

const loadBgPlaylist = () => $.get(withBasePath("/bg_playlist"), (data) => { bg_playlist = data; });

const applyIdleScreenUpdate = ({ music, background }) => {
  Visuals.idle(false);
  PikaraokeConfig.disableBgMusic = !music;
  PikaraokeConfig.disableBgVideo = !background;
  const audio = getBackgroundMusicPlayer();
  $(audio).stop(true);
  audio.pause();
  audio.removeAttribute("src");
  $("#bg-video-container").stop(true).hide().css("opacity", "");
  getBackgroundVideoPlayer().pause();
  loadBgPlaylist().then(() => updateBackgroundMediaState(true));
};

const setupBackgroundMusicPlayer = () => {
  loadBgPlaylist();
  const bgMusic = getBackgroundMusicPlayer();
  bgMusic.addEventListener("ended", async () => {
    bgMusic.setAttribute('src', getNextBgMusicSong());
    await bgMusic.load();
    await bgMusic.play();
  });
}

const handleUnsupportedBrowser = () => {
  if (!isSupportedBrowser) {
    let modalContents = document.getElementById("permissions-modal-content");
    let warningMessage = document.createElement("p");
    warningMessage.classList.add("notification", "is-warning");
    warningMessage.innerHTML =
      PikaraokeConfig.translations.unsupportedBrowser;
    modalContents.prepend(warningMessage);
  }
}

const startClock = () => {
  if (clockIntervalId) return;
  const update = () => {
    const el = document.getElementById('clock');
    if (el) el.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: true });
  };
  update();
  clockIntervalId = setInterval(update, 1000);
}

const stopClock = () => {
  if (!clockIntervalId) return;
  clearInterval(clockIntervalId);
  clockIntervalId = null;
}

const toggleBGMedia = (configKey, playFn, disabled) => {
  PikaraokeConfig[configKey] = disabled;
  disabled ? playFn(false) : shouldBackgroundMediaPlay() && playFn(true);
};

const PREFERENCE_EFFECTS = {
  disable_bg_video:    (v) => toggleBGMedia("disableBgVideo", playBGVideo, v),
  disable_bg_music:    (v) => toggleBGMedia("disableBgMusic", playBGMusic, v),
  show_splash_clock:   (v) => {
    PikaraokeConfig.showSplashClock = v;
    v ? startClock() : (stopClock(), $("#clock").hide());
  },
  logo_visuals:        (v) => {
    PikaraokeConfig.logoVisuals = v;
    Visuals.idle(false);
    $("#bg-video-container").stop(true).hide().css("opacity", "");
    getBackgroundVideoPlayer().pause();
    if (shouldBackgroundMediaPlay()) playBGVideo(true);
  },
  drawer_clear:        (v) => setDrawerClear(v),
  quick_controls_clear: (v) => document.getElementById("mini")?.style.setProperty("--clear", Number(v)),
  quick_controls:      (v) => { $("#mini").toggleClass("is-off", !v); MiniControls.fit(); },
  hide_overlay:        (v) => {
    PikaraokeConfig.hideOverlay = v;
    $("#bottom-container, #top-container").toggle(!v);
  },
  hide_url:            (v) => { $("#qr-code").toggle(!v); },
  hide_logo:           (v) => { $("#logo-container img.logo").toggle(!v); },
  hide_session_name:   (v) => {
    PikaraokeConfig.hideSessionName = v;
    renderSessionName();
  },
  bg_music_volume:     (v) => {
    PikaraokeConfig.bgMusicVolume = v;
    const player = getBackgroundMusicPlayer();
    if (isMediaPlaying(player)) $(player).animate({ volume: v }, 1000);
  },
};

const parsePreferenceValue = (value) => {
  if (typeof value !== "string") return value;
  if (value === "True") return true;
  if (value === "False") return false;
  const num = Number(value);
  return !isNaN(num) && value.trim() !== "" ? num : value;
};

const applyPreferenceUpdate = (data) => {
  const effect = PREFERENCE_EFFECTS[data.key];
  if (effect) effect(parsePreferenceValue(data.value));
};

const applyPreferencesReset = (defaults) => {
  Object.entries(defaults).forEach(([key, value]) => applyPreferenceUpdate({ key, value }));
};

const setupSocketEvents = () => {
  socket.on('connect', () => {
    console.log('Socket connected');
    socket.emit("register_splash", PikaraokeConfig.window);
  });
  socket.on('splash_role', (role) => {
    isMaster = (role === "master");
    applySound();
    reportLiveKey();
    console.log("Splash role assigned:", role, isMaster ? "(Master active)" : "(Slave active - read-only)");
  });
  socket.on('connect_error', (error) => {
    console.error('Connection error:', error);
    flashNotification(PikaraokeConfig.translations.socketConnectionLost, "is-danger");
  });
  socket.on('disconnect', (reason) => {
    console.warn('Socket disconnected:', reason);
    flashNotification(PikaraokeConfig.translations.socketConnectionLost, "is-danger");
  });
  socket.on('pause', () => {
    const video = getVideoPlayer();
    const currVolume = video.volume;
    if (!video.paused) {
      $(video).animate({ volume: 0 }, 1000, () => {
        video.pause();
        video.volume = currVolume;
      });
    }
  });
  socket.on('play', () => {
    const video = getVideoPlayer();
    const currVolume = video.volume;
    if (video.paused) {
      video.play();
      video.volume = 0;
      $(video).animate({ volume: currVolume }, 1000);
    }
  });
  socket.on('skip', (reason) => {
    const video = getVideoPlayer();
    const currVolume = video.volume;
    if (isMediaPlaying(video)) {
      $(video).animate({ volume: 0 }, 1000, () => {
        video.pause();
        video.volume = currVolume;
        hideVideo();
      });
    } else {
      video.pause();
      hideVideo();
    }
  });
  socket.on('volume', (val) => {
    const video = getVideoPlayer();
    if (val === "up") {
      video.volume = Math.min(1, video.volume + 0.1);
    } else if (val === "down") {
      video.volume = Math.max(0, video.volume - 0.1);
    } else {
      video.volume = val;
    }
  });
  socket.on('restart', () => {
    const video = getVideoPlayer();
    video.currentTime = 0;
    if (video.paused) video.play();
  });
  socket.on("notification", (data) => {
    const notification = data.split("::");
    const message = notification[0];
    const categoryClass = notification.length > 1 ? notification[1] : "is-primary";
    flashNotification(message, categoryClass);
    if (isMaster) {
      socket.emit("clear_notification");
    }
  });
  socket.on("now_playing", handleNowPlayingUpdate);
  socket.on("queue_update", MiniControls.showLineup);
  socket.on("guide_level", (level) => { nowPlaying.guide_level = level; LiveKey.setGuide(level); });
  socket.on("preferences_update", applyPreferenceUpdate);
  socket.on("idle_screen_update", applyIdleScreenUpdate);
  socket.on("guest_wifi_update", applyGuestWifiUpdate);
  socket.on("url_update", (url) => {
    $(".join-url").text(url.replace(/^https?:\/\//, ""));
    $(".join-qr").attr("src", withBasePath(`/qrcode?v=${Date.now()}`));
  });
  socket.on("preferences_reset", applyPreferencesReset);

  socket.on("playback_position", followPosition);
}

const handleSocketRecovery = () => {
  // A socket may disconnect if the tab is backgrounded for a while
  // Reconnect and configure event listeners when tab becomes visible again
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === 'visible') {
      autoplayConfirmed && loadNowPlaying();
      if (!socket.connected) {
        socket = io({ path: window.pikaraokeConfig.socketioPath });
        setupSocketEvents();
      }
    }
  });
}

const setupUIScaling = () => {
  const urlParams = new URLSearchParams(window.location.search);
  const rawScale = urlParams.get('scale');
  if (!rawScale) return;
  uiScale = parseFloat(rawScale) || 1;

  const scaleTargets = [
    { selector: '#logo-container img.logo', origin: null },
    { selector: '#session-name', origin: null },
    { selector: '#top-container', origin: 'top left' },
    { selector: '#ap-container', origin: 'top left' },
    { selector: '#guest-wifi', origin: 'bottom left' },
    { selector: '#bottom-right', origin: 'bottom right' },
    { selector: '#splash-notification', origin: 'bottom center' },
    { selector: '#clock', origin: 'top left' },
  ];

  scaleTargets.forEach(({ selector, origin }) => {
    const el = document.querySelector(selector);
    if (el) {
      el.style.transform = `scale(${uiScale})`;
      if (origin) el.style.transformOrigin = origin;
    }
  });
}

// Document ready procedures

$(function () {
  // Setup various features and listeners
  LiveKey.prepare().then((able) => { canShiftKey = able; reportLiveKey(); });
  setupUIScaling();
  if (PikaraokeConfig.showSplashClock) startClock();
  setupOverlayMenus();
  setupPanel();
  setupVideoPlayer();
  new ResizeObserver(sizeCards).observe(document.querySelector("#bottom-container"));
  new ResizeObserver(sizeBar).observe(document.querySelector("#top-container"));
  setupBackgroundMusicPlayer();

  // Handle browser compatibility
  handleUnsupportedBrowser();
  testAutoplayCapability();
});


// Setup sockets and recovery outside of document ready to prevent race conditions
setupSocketEvents();
handleSocketRecovery();

// Fallback: if socket connected before listeners were attached, register now
if (socket.connected) {
  console.log('Socket already connected, registering splash...');
  socket.emit("register_splash", PikaraokeConfig.window);
}
