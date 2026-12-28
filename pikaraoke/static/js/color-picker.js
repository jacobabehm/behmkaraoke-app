/** The color dialog in Settings. A choice is saved, and on the screens, right away. */
(function () {
  const SWATCHES = ["#ffffff", "#ffb73d", "#ffe14d", "#7dff6b", "#3ff0ff", "#5aa2ff", "#b58cff", "#ff6bd6", "#ff2e88", "#ff5a4d"];
  const dialog = document.getElementById("color-dialog");
  const slider = (part) => dialog.querySelector(`[data-part=${part}]`);
  let input, button;

  function toHsl(hex) {
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255);
    const max = Math.max(r, g, b), min = Math.min(r, g, b), d = max - min, l = (max + min) / 2;
    const h = !d ? 0 : max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
    return { h: h * 60, s: d ? (d / (1 - Math.abs(2 * l - 1))) * 100 : 0, l: l * 100 };
  }

  function toHex(h, s, l) {
    const a = (s / 100) * Math.min(l / 100, 1 - l / 100);
    return "#" + [0, 8, 4].map((n) => {
      const k = (n + h / 30) % 12;
      return Math.round((l / 100 - a * Math.max(-1, Math.min(k - 3, 9 - k, 1))) * 255).toString(16).padStart(2, "0");
    }).join("");
  }

  function show(hex) {
    document.getElementById("color-sample").style.color = hex;
    dialog.querySelectorAll("#color-swatches button").forEach((b) => b.setAttribute("aria-pressed", String(b.value === hex)));
    const { h, s, l } = toHsl(hex);
    slider("h").style.background = "linear-gradient(90deg, red, #ff0, lime, cyan, blue, magenta, red)";
    slider("s").style.background = `linear-gradient(90deg, ${toHex(h, 0, l)}, ${toHex(h, 100, l)})`;
    slider("l").style.background = `linear-gradient(90deg, #000, ${toHex(h, s, 50)}, #fff)`;
  }

  function setSliders(hex) {
    for (const [part, value] of Object.entries(toHsl(hex))) slider(part).value = value;
  }

  function save(hex) {
    button.style.background = hex;
    if (input.value !== hex) $(input).val(hex).trigger("change");
  }

  const fromSliders = () => toHex(...["h", "s", "l"].map((part) => Number(slider(part).value)));

  document.getElementById("color-swatches").append(...SWATCHES.map((hex) => {
    const swatch = Object.assign(document.createElement("button"), { type: "button", value: hex, title: hex });
    swatch.setAttribute("aria-label", hex);
    swatch.style.background = hex;
    swatch.addEventListener("click", () => { setSliders(hex); show(hex); save(hex); });
    return swatch;
  }));
  dialog.querySelectorAll("input").forEach((range) => {
    range.addEventListener("input", () => show(fromSliders()));
    range.addEventListener("change", () => save(fromSliders()));
  });
  document.querySelectorAll(".color-button").forEach((b) => b.addEventListener("click", () => {
    button = b;
    input = document.getElementById(b.dataset.colorFor);
    document.getElementById("color-name").textContent = b.dataset.name;
    setSliders(input.value);
    show(input.value);
    dialog.showModal();
  }));
})();
