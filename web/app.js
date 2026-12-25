"use strict";
const $ = id => document.getElementById(id);
const sliders = {};
const directionButtons = Array.from(document.querySelectorAll(".dir-button"));
const joystick = $("joystick");
const knob = $("knob");
let connected = false, knownPosition = false, manualDirty = false;
let pending = {}, imageTimer, imageSending = false, dirty = new Set();
let motionBusy = false, activeControl = null, jogTimer, motionEpoch = 0;
const heldKeys = new Set();
let cameraReady = false, photoBusy = false, localPhotoBusy = false;
let caps = {autofocus: false, single_focus: false, lens: null, hdr: false, photo_size: null};

function slider(parent, key, label, min, max, step, value, image = true) {
  const row = document.createElement("div"); row.className = "slider";
  const text = document.createElement("label"); text.htmlFor = key; text.textContent = label;
  const output = document.createElement("output"); output.htmlFor = key;
  const input = document.createElement("input"); input.type = "range"; input.id = key;
  Object.assign(input, {min, max, step, value}); output.textContent = value;
  input.addEventListener("input", () => {
    output.textContent = input.value;
    if (image) queueImage(key, Number(input.value));
    else manualDirty = true;
  });
  row.append(text, output, input); $(parent).append(row); sliders[key] = {input, output};
}
[
  ["brightness", "Brightness", -1, 1, .05, 0], ["contrast", "Contrast", 0, 3, .05, 1],
  ["saturation", "Saturation", 0, 3, .05, 1], ["sharpness", "Sharpness", 0, 4, .05, 1],
  ["tint", "Green tint correction", .5, 2, .05, 1],
].forEach(args => slider("image-sliders", ...args));
slider("wb-sliders", "red", "Red gain", .1, 4, .05, 1.5);
slider("wb-sliders", "blue", "Blue gain", .1, 4, .05, 1.5);
slider("exposure-sliders", "exposure_ms", "Exposure (ms)", .1, 33, .1, 10);
slider("exposure-sliders", "gain", "Analogue gain", 1, 8, .1, 1);
slider("focus-slider", "lens_position", "Lens position (dioptres)", 0, 32, .1, 0);
slider("motion-sliders", "pan", "Pan (degrees)", -45, 45, 1, 0, false);
slider("motion-sliders", "tilt", "Tilt (degrees)", -45, 45, 1, 0, false);

function setSlider(key, value) {
  sliders[key].input.value = value;
  sliders[key].output.textContent = sliders[key].input.value;
}
function message(text) { $("message").textContent = text; }
async function post(path, data) {
  const response = await fetch(path, {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Camera-Control": "1"},
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Request failed");
  return result;
}

function enableManualImage() {
  for (const key of ["red", "blue"]) sliders[key].input.disabled = $("awb").value !== "Manual";
  for (const key of ["exposure_ms", "gain"]) sliders[key].input.disabled = $("auto_exposure").checked;
  sliders.lens_position.input.disabled = !cameraReady || !caps.lens || $("focus_mode").value !== "Manual" || photoBusy || localPhotoBusy;
  $("focus-now").disabled = !cameraReady || !caps.single_focus || $("focus_mode").value !== "Auto" || photoBusy || localPhotoBusy;
}
function cameraButtons() {
  const busy = photoBusy || localPhotoBusy;
  $("resolution").disabled = !cameraReady || busy;
  $("hdr").disabled = !cameraReady || !caps.hdr || busy;
  $("focus_mode").disabled = !cameraReady || !caps.autofocus || busy;
  $("photo-download").disabled = !cameraReady || !caps.photo_size || busy;
  $("photo-save").disabled = $("photo-download").disabled;
  enableManualImage();
}

function queueImage(key, value) {
  pending[key] = value; dirty.add(key); enableManualImage();
  clearTimeout(imageTimer); imageTimer = setTimeout(flushImage, 120);
}
async function flushImage() {
  if (imageSending || !Object.keys(pending).length) return;
  imageSending = true;
  const values = pending; pending = {};
  try { render(await post("/api/image", values), false); }
  catch (error) { message(error.message); $("mode-error").textContent = error.message; }
  finally {
    for (const key of Object.keys(values)) if (!(key in pending)) dirty.delete(key);
    imageSending = false;
    if (Object.keys(pending).length) flushImage();
  }
}
function updateMotionControls() {
  const usable = connected && knownPosition;
  joystick.setAttribute("aria-disabled", String(!usable));
  for (const button of directionButtons) button.disabled = !usable;
  for (const id of ["move", "center", "release"]) $(id).disabled = !connected || motionBusy || !!activeControl;
  $("controller-help").textContent = usable
    ? "Hold a direction or drag the joystick. Release to stop. Directions follow the preview."
    : "Center or move to a known angle first. Then use the joystick or direction buttons.";
}
function render(s, updateMotion = true) {
  connected = true;
  $("connection").textContent = s.ready ? "● Live" : "● Camera offline";
  $("connection").classList.toggle("live", s.ready);
  if ($("camera-status").textContent !== s.camera) $("camera-status").textContent = s.camera;
  if ($("control-error").textContent !== s.control_error) $("control-error").textContent = s.control_error;
  caps = s.capabilities || caps;
  cameraReady = s.ready;
  photoBusy = Boolean(s.photo_busy);
  $("camera-model").textContent = caps.model || "";
  $("mode-error").textContent = s.mode_error || "";
  for (const option of $("resolution").options) option.disabled = !(caps.resolutions || []).includes(option.value);
  for (const option of $("focus_mode").options) {
    option.disabled = option.value === "Auto" ? !caps.single_focus : option.value === "Manual" ? !caps.lens : !caps.autofocus;
  }
  if (caps.lens) {
    sliders.lens_position.input.min = caps.lens[0];
    sliders.lens_position.input.max = caps.lens[1];
  }
  for (const [key, value] of Object.entries(s.settings)) {
    if (dirty.has(key) || document.activeElement === sliders[key]?.input) continue;
    if (sliders[key]) setSlider(key, value);
    else if (["awb", "resolution", "focus_mode"].includes(key)) $(key).value = value;
    else if ($(key)) $(key).checked = value;
  }
  if (updateMotion) {
    knownPosition = Number.isInteger(s.pan) && Number.isInteger(s.tilt);
    $("position").textContent = "P " + (s.pan ?? "—") + "° · T " + (s.tilt ?? "—") + "°";
    $("servo-status").textContent = s.servo;
    for (const key of ["pan", "tilt"]) {
      sliders[key].input.min = -s.limit; sliders[key].input.max = s.limit;
      if (!manualDirty && Number.isInteger(s[key])) setSlider(key, s[key]);
    }
  }
  const m = s.metadata;
  const width = m.width || 640, height = m.height || 480;
  if (s.ready) document.querySelector(".video-frame").style.aspectRatio = width + " / " + height;
  $("metadata").textContent = s.ready ? [
    width + " × " + height, "Stream " + (m.stream_fps ?? "–") + " fps", "Sensor " + (m.fps ?? "–") + " fps",
    "Exposure " + (m.exposure_ms ?? "–") + " ms",
    "Gain " + (m.gain ?? "–"),
    "WB R " + (m.red ?? "–") + " / B " + (m.blue ?? "–"),
  ].join(" · ") : "Camera not ready";
  $("save").disabled = !s.ready;
  $("download").setAttribute("aria-disabled", String(!s.ready));
  const lens = m.lens_position;
  $("focus-status").textContent = caps.autofocus
    ? [m.focus_state ? "AF: " + m.focus_state : "Select a focus mode",
       lens == null ? "" : "Lens: " + lens + " D" + (lens === 0 ? " (infinity)" : " (~" + (1/lens).toFixed(2) + " m)")].filter(Boolean).join(" · ")
    : "Autofocus not available";
  $("hdr-info").textContent = caps.hdr
    ? (s.settings.hdr ? "Sensor HDR enabled (up to 3 MP stills)." : "HDR improves highlight and shadow detail; reduces maximum still resolution.")
    : "On-sensor HDR is not available.";
  $("photo-size").textContent = caps.photo_size
    ? caps.photo_size.join(" × ") + " (" + (caps.photo_size[0] * caps.photo_size[1] / 1e6).toFixed(1) + " MP)"
    : "Full-resolution capture unavailable";
  cameraButtons(); updateMotionControls();
}
async function poll() {
  const epoch = motionEpoch;
  try {
    const response = await fetch("/api/status", {cache: "no-store"});
    if (!response.ok) throw new Error("Status failed");
    render(await response.json(), epoch === motionEpoch && !motionBusy && !activeControl);
  } catch (error) {
    connected = false; cameraReady = false; cameraButtons(); stopController();
    $("connection").textContent = "● Disconnected";
    $("connection").classList.remove("live");
    updateMotionControls();
  } finally { setTimeout(poll, 1200); }
}
async function action(path, data = {}) {
  try {
    const result = await post(path, data);
    if (result.saved) message("Saved " + result.saved);
    else { render(result, false); message("Ready"); }
  } catch (error) { message(error.message); }
}
async function absoluteMove(path, data = {}) {
  if (motionBusy || activeControl || !connected) return;
  motionBusy = true; motionEpoch++; updateMotionControls();
  try {
    const result = await post(path, data);
    if (path !== "/api/release") manualDirty = false;
    render(result); message("Ready");
  } catch (error) { message(error.message); }
  finally { motionBusy = false; updateMotionControls(); }
}

function showJoystick(x, y) {
  // x, y are normalized direction/strength, with positive y pointing upward.
  knob.style.transform = "translate(" + (-50 + x * 65) + "%," + (-50 - y * 65) + "%)";
  joystick.classList.toggle("active", x !== 0 || y !== 0);
}
function setVector(x, y) {
  if (!activeControl) return;
  const magnitude = Math.hypot(x, y);
  if (magnitude > 1) { x /= magnitude; y /= magnitude; }
  activeControl.x = Math.abs(x) < .15 ? 0 : x;
  activeControl.y = Math.abs(y) < .15 ? 0 : y;
  showJoystick(activeControl.x, activeControl.y);
}
function beginController(source, x, y) {
  if (!connected || !knownPosition || motionBusy || activeControl) return false;
  activeControl = {source, x: 0, y: 0};
  setVector(x, y); updateMotionControls();
  jogTimer = setTimeout(jogTick, 0);
  return true;
}
function stopController(source) {
  if (!activeControl || (source !== undefined && activeControl.source !== source)) return;
  activeControl = null; clearTimeout(jogTimer); heldKeys.clear();
  showJoystick(0, 0);
  for (const button of directionButtons) button.classList.remove("active");
  updateMotionControls();
}
// A 180-degree rotation swaps both screen axes. Manual reversal is an
// independent override, so it is XORed with the selected video orientation.
function screenAxisReversed(axis) {
  return $("rotate").checked !== $("invert-" + axis).checked;
}
function stepFor(value, maxStep, reverse) {
  if (!value) return 0;
  return Math.sign(value) * Math.max(1, Math.round(Math.abs(value) * maxStep)) * (reverse ? -1 : 1);
}
async function jogRequest(x, y) {
  if (motionBusy || !connected || !knownPosition) return;
  const step = Number($("speed").value);
  const data = {
    pan: stepFor(x, step, screenAxisReversed("pan")),
    tilt: stepFor(y, step, screenAxisReversed("tilt")),
  };
  if (!data.pan && !data.tilt) return;
  motionBusy = true; motionEpoch++; updateMotionControls();
  try {
    const result = await post("/api/jog", data);
    manualDirty = false; render(result);
  } catch (error) { message(error.message); stopController(); }
  finally { motionBusy = false; updateMotionControls(); }
}
async function jogTick() {
  const control = activeControl;
  if (!control) return;
  const started = Date.now();
  await jogRequest(control.x, control.y);
  // Never queue a second move while one is in flight, or send one after release.
  if (activeControl === control) jogTimer = setTimeout(jogTick, Math.max(0, 100 - (Date.now() - started)));
}
function pointerVector(event) {
  const rect = joystick.getBoundingClientRect();
  const radius = rect.width * .34;
  return [(event.clientX - rect.left - rect.width / 2) / radius,
          (rect.top + rect.height / 2 - event.clientY) / radius];
}
joystick.addEventListener("pointerdown", event => {
  if (event.button !== 0 || !event.isPrimary) return;
  if (beginController(event.pointerId, ...pointerVector(event))) {
    event.preventDefault(); joystick.focus({preventScroll: true}); joystick.setPointerCapture(event.pointerId);
  }
});
joystick.addEventListener("pointermove", event => {
  if (activeControl?.source === event.pointerId) setVector(...pointerVector(event));
});
for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
  joystick.addEventListener(type, event => stopController(event.pointerId));
}
for (const button of directionButtons) {
  const x = Number(button.dataset.pan), y = Number(button.dataset.tilt);
  button.addEventListener("pointerdown", event => {
    if (event.button !== 0 || !event.isPrimary) return;
    if (beginController(event.pointerId, x, y)) {
      event.preventDefault(); button.setPointerCapture(event.pointerId); button.classList.add("active");
    }
  });
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    button.addEventListener(type, event => stopController(event.pointerId));
  }
  // Keyboard activation is a single incremental move, not a latched direction.
  button.addEventListener("click", event => { if (event.detail === 0 && !activeControl) jogRequest(x, y); });
}
const arrows = new Set(["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]);
function keyVector() {
  return [Number(heldKeys.has("ArrowRight")) - Number(heldKeys.has("ArrowLeft")),
          Number(heldKeys.has("ArrowUp")) - Number(heldKeys.has("ArrowDown"))];
}
joystick.addEventListener("keydown", event => {
  if (!arrows.has(event.key)) return;
  event.preventDefault();
  if (activeControl && activeControl.source !== "keyboard") return;
  heldKeys.add(event.key);
  if (!activeControl) {
    if (!beginController("keyboard", ...keyVector())) heldKeys.clear();
  } else setVector(...keyVector());
});
window.addEventListener("keyup", event => {
  if (event.key === "Escape") stopController();
  if (activeControl?.source !== "keyboard" || !arrows.has(event.key)) return;
  heldKeys.delete(event.key);
  if (!heldKeys.size) stopController("keyboard");
  else setVector(...keyVector());
});
joystick.addEventListener("blur", () => stopController("keyboard"));
window.addEventListener("blur", () => stopController());
document.addEventListener("visibilitychange", () => { if (document.hidden) stopController(); });
window.addEventListener("pagehide", () => stopController());

$("awb").onchange = () => queueImage("awb", $("awb").value);
for (const key of ["rotate", "auto_exposure", "hdr"]) $(key).onchange = () => queueImage(key, $(key).checked);
for (const key of ["resolution", "focus_mode"]) $(key).onchange = () => queueImage(key, $(key).value);
$("focus-now").onclick = async () => {
  try {
    // Apply a just-selected focus mode before starting a single AF cycle.
    clearTimeout(imageTimer);
    while (imageSending) await new Promise(resolve => setTimeout(resolve, 30));
    await flushImage();
    render(await post("/api/focus", {}), false);
    $("focus-status").textContent = "Autofocus requested…";
  } catch (error) { $("focus-status").textContent = error.message; }
};
async function capturePhoto(save) {
  if (localPhotoBusy || photoBusy || !cameraReady) return;
  localPhotoBusy = true; cameraButtons();
  $("photo-status").classList.remove("error");
  $("photo-status").textContent = "Capturing full-resolution photo…";
  try {
    const response = await fetch("/api/photo", {
      method: "POST", headers: {"Content-Type": "application/json", "X-Camera-Control": "1"},
      body: JSON.stringify({save}),
    });
    if (!response.ok) {
      const result = await response.json(); throw new Error(result.error || "Capture failed");
    }
    if (save) {
      const result = await response.json();
      $("photo-status").textContent = "Saved " + result.saved;
    } else {
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = (response.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "camera-full.jpg";
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      $("photo-status").textContent = "Photo captured and download started.";
    }
  } catch (error) {
    $("photo-status").classList.add("error");
    $("photo-status").textContent = error.message;
  } finally {
    localPhotoBusy = false; cameraButtons();
  }
}
$("photo-download").onclick = () => capturePhoto(false);
$("photo-save").onclick = () => capturePhoto(true);
$("move").onclick = () => absoluteMove("/api/move", {pan: Number(sliders.pan.input.value), tilt: Number(sliders.tilt.input.value)});
$("center").onclick = () => absoluteMove("/api/move", {pan: 0, tilt: 0});
$("release").onclick = () => absoluteMove("/api/release");
$("reset").onclick = async () => {
  clearTimeout(imageTimer); pending = {};
  while (imageSending) await new Promise(resolve => setTimeout(resolve, 50));
  dirty.clear(); await action("/api/reset");
};
$("save").onclick = () => action("/api/save");
$("reconnect").onclick = () => { $("feed").src = "/stream.mjpg?t=" + Date.now(); };
cameraButtons(); updateMotionControls(); poll();
