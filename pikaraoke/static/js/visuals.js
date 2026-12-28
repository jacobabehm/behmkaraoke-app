/**
 * Draws visuals that move to the music under the lyrics of a homemade song.
 * The words lie on top. Songs from when they were part of the video have a nearly black
 * background, so blended with "screen" only the words remain. Butterchurn, a Milkdrop for browsers, does the drawing.
 */
const Visuals = (() => {
  const WIDTH = 1280, HEIGHT = 720;
  // Two screens may share one laptop, and nobody misses the other thirty.
  const FRAME_MS = 1000 / 30;
  // How much a beat enlarges and brightens the picture, and how fast that fades.
  const SWELL = 0.04, GLOW = 0.3, FADE = 0.22;
  // How bright a picture may be on average, so that white and gold words stand out.
  const BRIGHTNESS = 0.11, MOST = 0.5;

  // While nobody sings: calmer, brighter, and another picture every so often.
  const IDLE_MS = 45000, IDLE_BRIGHTNESS = 0.2, IDLE_MOST = 1.6;

  let engine = null;
  let isIdle = false;
  let changed = 0;
  const wave = new Uint8Array(1024);
  let styles = null;
  let loading = null;
  let heard = null;
  let current = null;
  let timer = null;
  let level = MOST;
  let frames = 0;
  let beats = [];
  let next = 0;
  let beatsOf = null;
  const small = Object.assign(document.createElement("canvas"), { width: 32, height: 18 });
  const pixels = small.getContext("2d", { willReadFrequently: true });

  const canvas = () => document.getElementById("visuals");

  const script = (src) => new Promise((resolve, reject) =>
    document.head.append(Object.assign(document.createElement("script"), { src, onload: resolve, onerror: reject })));

  const load = () => loading ??= (async () => {
    const [found] = await Promise.all([
      fetch(withBasePath("/static/js/visual-styles.json")).then((r) => r.json()),
      script(withBasePath("/static/js/butterchurn-2.6.7.min.js")),
    ]);
    styles = found;
  })();

  /** The engine listens to one audio context for good, so it is made once there is sound. */
  const start = () => {
    if (engine) return;
    const { context } = LiveKey.nodes();
    const maker = butterchurn.default || butterchurn;
    engine = maker.createVisualizer(context || new AudioContext(), canvas(), { width: WIDTH, height: HEIGHT, pixelRatio: 1 });
  };

  const listen = () => {
    const { mix } = LiveKey.nodes();
    if (!mix || heard === mix) return;
    heard = mix;
    engine.connectAudio(mix);
  };

  /** How fresh the last beat is, from 1 down to 0. The song's file says when they fall. */
  const pulse = () => {
    const now = getVideoPlayer().currentTime;
    if (now < (beats[next - 1] ?? 0)) next = 0; // started over
    while (beats[next] <= now) next++;
    return next ? Math.exp((beats[next - 1] - now) / FADE) : 0;
  };

  /** Dim bright pictures, slowly enough that it does not show. */
  const dim = (brightness = BRIGHTNESS, most = MOST) => {
    pixels.drawImage(canvas(), 0, 0, 32, 18);
    const { data } = pixels.getImageData(0, 0, 32, 18);
    let sum = 0;
    for (let i = 0; i < data.length; i += 4) sum += 0.3 * data[i] + 0.59 * data[i + 1] + 0.11 * data[i + 2];
    const average = sum / (data.length / 4) / 255;
    level += (Math.min(most, brightness / Math.max(average, 0.01)) - level) * 0.25;
  };

  /** A slow tune that nobody hears, for the pictures move only to sound. */
  const hum = (now) => {
    const bass = 46 * Math.exp(-(now % 1.6) * 2.2), middle = 14 + 9 * Math.sin(now * 0.7), high = 5 + 4 * Math.sin(now * 1.9);
    for (let i = 0; i < wave.length; i++) {
      const turn = i / wave.length * 2 * Math.PI;
      wave[i] = 128 + bass * Math.sin(3 * turn + now) + middle * Math.sin(41 * turn + now * 3) + high * Math.sin(170 * turn + now * 7);
    }
    return { timeByteArray: wave, timeByteArrayL: wave, timeByteArrayR: wave };
  };

  const another = (blend) => {
    const others = Object.keys(styles).filter((style) => style !== current);
    current = others[Math.floor(Math.random() * others.length)];
    changed = performance.now();
    engine.loadPreset(styles[current].preset, blend);
  };

  const drawIdle = () => {
    // Fewer pictures a second than during a song: this may be on all evening.
    if (frames++ % 3 === 2) return;
    if (performance.now() - changed > IDLE_MS) another(4);
    engine.render({ audioLevels: hum(performance.now() / 1000) });
    if (frames % 6 === 0) dim(IDLE_BRIGHTNESS, IDLE_MOST);
    canvas().style.filter = `brightness(${level.toFixed(3)})`;
  };

  const draw = () => {
    if (isIdle) {
      try { drawIdle(); } catch (e) { console.error("The visuals stopped:", e); idle(false); }
      return;
    }
    if (getVideoPlayer().paused) return;
    try {
      listen();
      engine.render();
      if (frames++ % 6 === 0) dim();
      const beat = pulse();
      canvas().style.filter = `brightness(${(level * (1 + GLOW * beat)).toFixed(3)})`;
      canvas().style.transform = `scale(${(1 + SWELL * beat).toFixed(4)})`;
    } catch (e) {
      console.error("The visuals stopped:", e);
      hide();
    }
  };

  const hide = () => {
    clearInterval(timer);
    timer = null;
    canvas().parentNode.classList.remove("has-visuals");
  };

  /** One engine draws for songs and for the time between them, so its canvas moves. */
  const place = (id) => {
    const home = document.getElementById(id);
    if (canvas().parentNode === home) return;
    canvas().parentNode.classList.remove("has-visuals");
    home.prepend(canvas());
    canvas().style.transform = "";
  };

  /** Draw behind the logo, or stop that. Resolves to whether it is drawing. */
  const idle = async (on) => {
    if (!on) {
      if (isIdle) { isIdle = false; current = null; hide(); }
      return false;
    }
    if (isIdle) return true;
    if (current) return false; // a song has them
    isIdle = true;
    try {
      await load();
      if (!isIdle) return false;
      start();
      place("bg-video-container");
      another(0);
      canvas().parentNode.classList.add("has-visuals");
      timer ??= setInterval(draw, FRAME_MS);
      return true;
    } catch (e) {
      console.error("This screen cannot draw visuals:", e);
      idle(false);
      return false;
    }
  };

  const learnBeats = async (song) => {
    if (song === beatsOf) return;
    beatsOf = song;
    beats = [];
    next = 0;
    const found = await fetch(withBasePath(`/beats/${song}`)).then((r) => r.json()).catch(() => []);
    if (song === beatsOf) beats = found;
  };

  /** Show a style, or with "off" or nothing the video as it is. `song` is its stream's id. */
  const show = async (style, song) => {
    if (style && style !== "off") learnBeats(song);
    style = style && style !== "off" ? style : null;
    if (isIdle) {
      if (!style) return; // it stops when its picture has faded
      idle(false);
    }
    if (style === current) return;
    const isSwitch = Boolean(current && timer);
    current = style;
    if (!style) return hide();
    try {
      await load();
      if (current !== style) return; // changed while loading
      start();
      place("video-container");
      engine.loadPreset(styles[style].preset, isSwitch ? 1.5 : 0);
      document.getElementById("video-container").classList.add("has-visuals");
      timer ??= setInterval(draw, FRAME_MS);
    } catch (e) {
      console.error("This screen cannot draw visuals:", e);
      hide();
    }
  };

  return { show, idle, isIdle: () => isIdle, isOn: () => Boolean(timer) && !isIdle };
})();
