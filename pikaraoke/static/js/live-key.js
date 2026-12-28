/**
 * Changes the key of the song while it plays, by shifting the pitch in the browser,
 * and mixes in the guide vocal of songs that have one: their channels 3 and 4.
 * The sound only takes this route once either is needed, so other songs are untouched.
 */
const LiveKey = (() => {
  let context = null;
  let stretch = null;
  let direct = null;
  let shifted = null;
  let source = null;
  let whole = null;
  let backing = null;
  let voice = null;
  let mix = null;
  let output = null;
  let audible = false;
  let latency = 0;
  let isShifted = false;

  /** Load the pitch shifter. Resolves to whether this screen can use it. */
  const prepare = async () => {
    // Browsers only offer audio worklets on localhost or HTTPS.
    if (!window.isSecureContext || !window.AudioWorkletNode) return false;
    try {
      context = new AudioContext({ latencyHint: "interactive" });
      stretch = await SignalsmithStretch(context);
      latency = await stretch.latency();
      await stretch.schedule({ active: true, semitones: 0 });
      // A context the browser refuses to start would silence the song.
      await Promise.race([context.resume(), new Promise((resolve) => setTimeout(resolve, 2000))]);
      const usable = context.state === "running";
      await context.suspend();
      return usable;
    } catch (e) {
      console.error("Live key changes are unavailable:", e);
      return false;
    }
  };

  const connect = (video) => {
    direct = new GainNode(context, { gain: 1 });
    shifted = new GainNode(context, { gain: 0 });
    output = new GainNode(context, { gain: audible ? 1 : 0 });
    source = context.createMediaElementSource(video);
    // A plain song goes straight through. One with a guide vocal is taken apart first.
    mix = new GainNode(context, { channelCount: 2, channelCountMode: "explicit" });
    whole = new GainNode(context);
    backing = new GainNode(context, { gain: 0 });
    voice = new GainNode(context, { gain: 0 });
    const split = new ChannelSplitterNode(context, { numberOfOutputs: 4 });
    const music = new ChannelMergerNode(context, { numberOfInputs: 2 });
    const singer = new ChannelMergerNode(context, { numberOfInputs: 2 });
    source.connect(whole).connect(mix);
    source.connect(split);
    [0, 1].forEach((side) => {
      split.connect(music, side, side);
      split.connect(singer, side + 2, side);
    });
    music.connect(backing).connect(mix);
    singer.connect(voice).connect(mix);
    mix.connect(direct).connect(output);
    mix.connect(stretch).connect(shifted).connect(output);
    output.connect(context.destination);
    context.resume();
  };

  const fade = (gain, value) => gain.gain.setTargetAtTime(value, context.currentTime, 0.02);

  /** Squared, so the quiet end of the slider has room: halfway is 12 dB down. */
  const setGuide = (level) => { if (voice) fade(voice, (level / 100) ** 2); };

  /**
   * Shift the playing song. A new song starts unprocessed unless it needs a shift.
   * `guide` is the guide vocal's level, 0 to 100, or null for a song without one.
   */
  const set = (video, semitones, isNewSong, guide) => {
    const hasGuide = typeof guide === "number";
    if (!stretch || (!source && !semitones && !hasGuide)) return;
    if (!source) connect(video);
    if (isNewSong) {
      whole.gain.value = hasGuide ? 0 : 1;
      backing.gain.value = hasGuide ? 1 : 0;
    }
    setGuide(hasGuide ? guide : 0);
    stretch.schedule({ active: true, semitones });
    // Back at the original key mid-song it stays on this route: switching would
    // skip by the length of the shifter's delay.
    if (semitones || isNewSong) {
      isShifted = Boolean(semitones);
      fade(shifted, isShifted ? 1 : 0);
      fade(direct, isShifted ? 0 : 1);
    }
  };

  /** Whether this screen is heard. A silent one still takes the sound in, for its visuals. */
  const setAudible = (value) => {
    audible = value;
    if (output) output.gain.value = value ? 1 : 0;
  };

  /** Whether the sound runs through here, instead of straight from the video. */
  const isConnected = () => Boolean(source) && context.state === "running";

  /** Seconds the sound runs behind the picture. */
  const delay = () => (isShifted ? latency : 0);

  return { prepare, set, setGuide, setAudible, isConnected, delay, nodes: () => ({ context, stretch, direct, shifted, whole, backing, voice, mix, output }) };
})();
