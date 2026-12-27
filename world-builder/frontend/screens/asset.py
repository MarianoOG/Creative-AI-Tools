"""Asset: one image of a character, location or object. A new asset, a new variation and a saved one are the same page:
a variation starts with the name and the description of another one, and is drawn from its image."""

import base64

import streamlit as st

import api
import ui

SHAPES = {"location": "3:1 panorama", "character": "3:1 sheet with a face close-up", "object": "landscape"}


def open_asset(*chosen) -> None:
    st.session_state.current_asset = chosen


def picture() -> None:
    if not saved["media"]:
        st.info("No image yet.")
        return
    st.image(api.file(saved["media"]), width="stretch")
    st.caption(" · ".join(filter(None, [":material/star: preferred" * (label == asset["preferred"]),
                                        saved["provider"]])))


def references() -> list:
    """The images it is drawn from: the design to keep, then uploads. Returns the uploads not saved yet."""
    st.markdown("**Reference images**")
    kept = [] if new else saved["references"]
    for item in ui.grid([item for item in (base, design) if item] + kept, columns=5):
        if item["media"]:
            st.image(api.file(item["media"]), width="stretch")
        if item is base:
            st.caption(f"{name} · {base['name']}: the design to keep")
            continue
        if item is design:
            st.caption("From a deleted variation: the design to keep")
        st.button("Remove", icon=":material/close:", key=f"unreference_{key}_{item['name']}", on_click=ui.act,
                  args=("Removed the reference.", "remove_reference"),
                  kwargs={**target, "variation": label, "reference": item["name"]})
    limit = options["max_uploads"] - bool(base or design) - len(kept)
    # The saved ones are in the key, so the box is empty again once its files are saved.
    uploads = st.file_uploader(
        "Add reference images (optional)", ["png", "jpg", "jpeg", "webp"], accept_multiple_files=True,
        key=f"uploads_{key}_{'|'.join(item['name'] for item in kept)}", disabled=limit < 1,
        help=f"Inspiration, never the art style. {ui.plural(max(limit, 0), 'more image')} at most.")
    if len(uploads) > limit:
        st.warning(f"Too many images: remove {len(uploads) - limit}.")
    return uploads


def checklist() -> None:
    """What the description, as it is in the box, still has to say."""
    state = f"checked_{key}"
    if st.button("Check details", icon=":material/fact_check:", key=f"check_{key}", disabled=not description.strip(),
                 help="Says what the description does not say yet. A few seconds, nearly free."):
        with st.spinner("Checking the details..."):
            left_out = ui.act("", "check_character", description=description)
        if left_out is None:
            st.rerun()
        st.session_state[state] = description, {"text_leaves_out": left_out, "warnings": []}
    checked, result = st.session_state.get(state, (None, None))
    ui.show_check(result if checked == description else None, options["character_checks"], "text")


def save() -> tuple | None:
    """Save the page: a new asset or variation, or what changed in a saved one. Returns its name and variation, or
    ``None`` when something was refused."""
    if new:
        created = ui.act("Saved.", "create_asset", **target | {"name": new_name}, description=description,
                         variation=new_label, based_on=label or None)
        if not created:
            return None
        now = created["name"], created["variation"]
    else:
        renamed = ui.act("Saved.", "edit_asset", **target, variation=label, description=description, new_name=new_name)
        if not renamed:
            return None
        now = renamed, label
    open_asset(kind, *now, False)
    for upload in uploads:
        if not ui.act("Saved.", "add_reference", **target | {"name": now[0]}, variation=now[1],
                      image=base64.b64encode(upload.getvalue()).decode()):
            return None
    return now


def variations() -> None:
    """The other variations of the asset, and the way to a new one."""
    title, start = st.columns([3, 1], vertical_alignment="bottom")
    title.subheader(f"Variations of {name}")
    start.button("New variation", icon=":material/add:", width="stretch", disabled=not saved["media"],
                 on_click=open_asset, args=(kind, name, label, True),
                 help="Opens this page with the same name and description, to be drawn from this image."
                 if saved["media"] else "Generate this image first: a variation is drawn from it.")
    for item in ui.grid(asset["variations"]):
        if item["media"]:
            st.image(api.file(item["media"]), width="stretch")
        else:
            st.info("No image yet.")
        st.markdown(f"**{item['name']}**" + " :material/star:" * (item["name"] == asset["preferred"]))
        st.caption(f"Drawn from {item['based_on'] or ('a deleted variation' if item['design'] else 'its description')}")
        st.button("Open", key=f"open_{key}_{item['name']}", width="stretch", disabled=item is saved,
                  on_click=open_asset, args=(kind, name, item["name"], False))


if "name" in st.query_params:  # a link from the World page. Without a variation, it opens the preferred one
    link = st.query_params.to_dict()
    ui.open_world(link["world"])
    open_asset(link["type"], link["name"], link.get("variation", ""), False)
    st.query_params.clear()

world = ui.pick_world()
data = api.view_world(world=world)
assets = {(asset["type"], asset["name"]): asset for asset in data["assets"]}


def found(kind: str, name: str = "") -> tuple:
    """That asset, or the first of its type, at its preferred variation. A new one if the world has none."""
    names = [called for of_kind, called in assets if of_kind == kind]
    if not names:
        return kind, "", "", True
    name = name if name in names else names[0]
    return kind, name, assets[kind, name]["preferred"], False


def pick_asset() -> None:
    """Its type, then its name, then the variation when there are several."""
    ui.pick("Type", list(ui.TAGS.values()), kind, lambda picked: open_asset(*found(picked)), format_func=str.capitalize)
    blank = [""] if new else []  # what is being created, next to what is saved
    names = [called for of_kind, called in assets if of_kind == kind]
    ui.pick(kind.capitalize(), names if name else blank + names, name, lambda picked: open_asset(*found(kind, picked)),
            format_func=lambda called: called or f"New {kind}")
    if name and (new or len(assets[kind, name]["variations"]) > 1):
        ui.pick("Variation", blank + [item["name"] for item in assets[kind, name]["variations"]], "" if new else label,
                lambda picked: open_asset(kind, name, picked, False),
                format_func=lambda called: called + " (preferred)" * (called == assets[kind, name]["preferred"])
                or "New variation")


#: ``new``: not saved yet; ``name`` and ``label`` are then of the variation it starts from, or empty.
kind, name, label, new = st.session_state.current_asset or found(next(iter(assets), ("character", ""))[0])
saved_labels = [item["name"] for item in assets[kind, name]["variations"]] if (kind, name) in assets else []
if label not in saved_labels and (name or not new):
    kind, name, label, new = found(kind, name)  # it was deleted, or is of another world
open_asset(kind, name, label, new)
pick_asset()
asset = assets.get((kind, name))
saved = next((item for item in asset["variations"] if item["name"] == label), None) if asset else None
based_on = label if new else saved["based_on"]
base = next((item for item in asset["variations"] if item["name"] == based_on), None) if asset else None
design = None if new else saved["design"]  # the image of the one it was drawn from, which was deleted
key, target = f"{world}_{kind}_{name}_{label}_{new}", {"world": world, "kind": kind, "name": name}
options = api.options()

st.title(f"{name} · {label}" if not new else f"New variation of {name}" if name else f"New {kind}")
st.caption(f"{kind.capitalize()} in **{world}** · {SHAPES[kind]}, high quality")
ui.show_notice()
ui.render_panel(data)
if not new:
    picture()

name_column, label_column = st.columns(2)
new_name = name_column.text_input(
    "Name", name, key=f"name_{key}", placeholder=f"{kind}_name", disabled=new and bool(name),
    help="Used in scripts, which follow a new name. Every variation shares it.")
new_label = label_column.text_input(
    "Variation", ("" if name else "original") if new else label, key=f"label_{key}", disabled=not new,
    placeholder="night" if kind == "location" else "older",
    help=f"Tells the versions of one {kind} apart. It cannot be changed later.")
# The saved text is in the key, so the box shows it anew when it changes in the chat or another tab.
written = saved["description"] if saved else ""
description = st.text_area("Description", written, height=140, key=f"description_{key}_{written}",
                           help="Everything it looks like. The art style comes from the world.")
if new and base:
    st.caption(f"Copied from **{name} · {label}**. Change what is different: the rest stays as in its image.")
if kind == "character":
    checklist()
uploads = references()

models = options["image_models"]
st.session_state.setdefault("asset_model", options["default_model"])
model = st.session_state.asset_model = st.selectbox(
    "Model", list(models), index=list(models).index(st.session_state.asset_model), format_func=models.get)
ready = new_name.strip() and new_label.strip() and description.strip() and len(uploads) <= max(
    0, options["max_uploads"] - bool(base or design) - (0 if new else len(saved["references"])))
changed = new or uploads or (new_name.strip(), description.strip()) != (name, written)
generate, only_save, prefer, delete = st.columns([3, 2, 2, 1])
verb = "Regenerate" if not new and saved["media"] else "Generate"
if generate.button(f"{verb} · {ui.money(data['image_prices'][model])}", type="primary", disabled=not ready,
                   width="stretch", help="Saves the page, then draws it. An older image stays on disk."):
    if done := save() if changed else (name, label):
        st.session_state.pop("notice", None)  # the render panel says what is happening
        ui.generate(world, {"kind": "asset", "id": done[0], "asset_type": kind, "variation": done[1]}, model=model)
    st.rerun()
if only_save.button("Save", disabled=not (ready and changed), width="stretch", help="Without generating."):
    save()
    st.rerun()
if not new:
    prefer.button("Make preferred", icon=":material/star:", disabled=label == asset["preferred"], width="stretch",
                  help="Scripts that name the asset without a variation use this image.", on_click=ui.act,
                  args=(f"**{label}** is now preferred.", "edit_asset"), kwargs={**target, "preferred": label})
    with delete:
        ui.delete_variation(world, asset, saved)
    st.divider()
    variations()
