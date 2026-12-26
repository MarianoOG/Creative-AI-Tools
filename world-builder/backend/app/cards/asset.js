// Asset: one image of a character, a location or an object. Its action: generate that image.
let view = null;    // the last result of show_asset
let shown = {};     // the picture on screen: {path, src, failed}
let error = "";     // why the last thing done here failed
let busy = false;
let latest = 0;     // an answer to anything but the last question is dropped

const type = h("select", { onchange: () => pick(type.value, view.assets.find((item) => item.type === type.value).name) });
const asset = h("select", { onchange: () => pick(view.asset.type, asset.value) });
const variation = h("select", { onchange: () => pick(view.asset.type, view.asset.name, variation.value) });
const variationLabel = h("label", {}, "Variation", variation);
const image = h("img", { alt: "" });
const state = h("span", { role: "status", textContent: "Loading…" });
const picture = h("div", { className: "picture" }, image, state);
const description = h("p", { className: "clamp" });
const problem = h("p", { className: "bad", role: "alert" });
const detail = h("p", { className: "muted" });
const button = h("button", { onclick: generate });
main.append(h("div", { className: "selectors" }, h("label", {}, "Type", type), h("label", {}, "Name", asset), variationLabel), picture, description,
  problem, h("div", { className: "row" }, detail, button));
paint();

const chosen = () => ({ world: view.world, asset_type: view.asset.type, name: view.asset.name,
  variation: view.asset.variation });

async function load(args) {
  const mine = ++latest;
  try {
    const next = (await call("show_asset", args)).structuredContent;
    if (mine === latest) show(next);
    return mine === latest;
  } catch (failure) {
    if (mine !== latest) return false;
    error = failure.message;
    busy = false;
    paint();
    if (view?.rendering) later(() => load(chosen()));
    return false;
  }
}

async function pick(asset_type, name, picked) {
  later(null);
  error = "";
  busy = true;
  paint({ keep: true });
  if (await load({ world: view.world, asset_type, name, ...(picked ? { variation: picked } : {}) })) {
    const { asset: now } = view;
    looking(`In the Asset card the person is looking at ${now.type} ${now.name}`
      + `${now.variation ? ` (${now.variation})` : ""} of the world ${view.world}.`);
  }
}

async function generate() {
  const { asset: target } = view;
  error = "";
  busy = true;
  paint();
  try {
    await call("generate", { world: view.world, budget_usd: Math.ceil(view.price_usd * 1000) / 1000,
      image_model: view.image_model, targets: [{ kind: "asset", id: target.name, asset_type: target.type,
        variation: target.variation }] });
  } catch (failure) {
    error = failure.message;
  }
  await load(chosen());
}

function show(next) {
  if (!next?.asset) return;
  view = next;
  busy = false;
  if (view.rendering) error = "";
  loadPicture(view.asset.media?.path);
  paint();
  later(view.rendering ? () => load(chosen()) : null);
}

async function loadPicture(path) {
  if (shown.path === path && !shown.failed) return;
  shown = { path };
  if (!path) return;
  try {
    const src = "data:image/jpeg;base64," + (await call("get_media", { path, side: 1280 })).structuredContent.data;
    if (shown.path === path) shown = { path, src };
  } catch {
    if (shown.path === path) shown = { path, failed: true };
  }
  paint({ keep: busy });
}

/** ``keep``: leave the selectors as the person just set them. */
function paint({ keep = false } = {}) {
  const item = view?.asset, rendering = view?.rendering;
  if (item && !keep) {
    fill(type, [...new Set(view.assets.map((each) => each.type))].map((each) => [each, each[0].toUpperCase() + each.slice(1)]), item.type);
    fill(asset, view.assets.filter((each) => each.type === item.type).map(({ name }) => [name, words(name)]), item.name);
    fill(variation, item.variations.map((name) => [name, words(name) + (name === item.preferred ? " (preferred)" : "")]), item.variation);
  }
  variationLabel.hidden = !(item?.variations.length > 1);
  type.disabled = asset.disabled = variation.disabled = !item;
  picture.style.setProperty("--ratio", item?.type === "object" && item.media ? "16 / 9" : "3 / 1");
  picture.classList.toggle("old", busy || Boolean(rendering));
  image.hidden = !shown.src;
  if (shown.src && image.src !== shown.src) image.src = shown.src;
  image.alt = item ? words(item.name) : "";
  state.textContent = !item || busy ? "Loading…" : rendering
    ? (rendering.seconds === null ? "Waiting its turn…" : `Rendering… ${rendering.seconds} s`)
    : !item.media ? "No image yet" : shown.failed ? "The image could not be loaded" : shown.src ? "" : "Loading…";
  state.hidden = !state.textContent;
  description.textContent = item?.description ?? "";
  problem.textContent = error || (item && !rendering && view.error ? `The last render failed: ${view.error}` : "");
  problem.hidden = !problem.textContent;
  detail.textContent = item ? view.model_label : "";
  button.disabled = !item || busy || Boolean(rendering);
  button.textContent = rendering ? "Rendering…" : item ? `${item.media ? "Regenerate" : "Generate"} · ${money(view.price_usd)}` : "Generate";
}
