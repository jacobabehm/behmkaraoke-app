/**
 * Draws a subtitle file over a video with SubtitlesOctopus. The lyrics of homemade songs
 * come as one too, for a "video" that is only sound and so has no size of its own.
 */
window.drawSubtitles = (video, subUrl, path) => {
  const font = (file) => path(`/static/fonts/${file}`);
  const layer = new SubtitlesOctopus({
    video,
    subUrl,
    fonts: [font("AdwaitaSans-Regular.ttf"), font("Saira-Bold.ttf"), font("LiberationSans-Regular.ttf"), font("DroidSansFallback.ttf")],
    workerUrl: path("/static/js/subtitles-octopus-worker.js"),
  });
  const place = layer.getVideoPosition;
  layer.getVideoPosition = () => {
    if (video.videoWidth) return place();
    const width = Math.min(video.offsetWidth, (video.offsetHeight * 16) / 9);
    const height = (width * 9) / 16;
    return { width, height, x: (video.offsetWidth - width) / 2, y: (video.offsetHeight - height) / 2 };
  };
  return layer;
};

/** Show the words of a homemade song over its preview, unless they are part of the picture. */
window.previewWords = async (video, song, path) => {
  const url = path(`/library/subtitles?song=${encodeURIComponent(song)}`);
  if (!(await fetch(url)).ok || !video.isConnected) return;
  const layer = drawSubtitles(video, url, path);
  const { src } = video;
  // The page and its dialogs can go away while the worker is still busy.
  const watch = setInterval(() => {
    if (video.isConnected && video.src === src) return;
    clearInterval(watch);
    layer.dispose();
  }, 500);
};
