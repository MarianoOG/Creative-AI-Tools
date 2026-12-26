"""Asset: a character, location or object, with the variations it is drawn in. No image file is ever removed."""

import base64

import streamlit as st

import api
import ui

SHAPES = {"location": "3:1 panorama", "character": "3:1 sheet with a face close-up", "object": "landscape"}


def details() -> None:
    new_name = st.text_input("Name", name, key=f"name_{key}", help="Scripts that use it are updated too.")
    # The saved text is in the key, so the box shows it anew when it changes in the chat or another tab.
    description = st.text_area("Description", asset["description"], height=110,
                               key=f"description_{key}_{asset['description']}")
    if st.button("Save", disabled=(new_name.strip(), description.strip()) == (name, asset["description"])):
        if saved := ui.act("Saved. Regenerate the variations to apply a new description.", "edit_asset", **target,
                           new_name=new_name, description=description):
            st.session_state.current_asset = (kind, saved)
        st.rerun()


def draw(*variations: dict) -> None:
    ui.generate(world, *({"kind": "asset", "id": name, "asset_type": kind, **variation} for variation in variations),
                model=model)


def variation_card(variation: dict) -> None:
    label, preferred = variation["name"], variation["name"] == asset["preferred"]
    if variation["media"]:
        st.image(api.file(variation["media"]), width="stretch")
    st.markdown(f"**{label}**" + "  ·  :material/star: preferred" * preferred)
    st.caption(" · ".join(filter(None, [variation["description"], variation["provider"]])))
    prefer, again, delete = st.columns(3)
    prefer.button(":material/star:", disabled=preferred, key=f"prefer_{key}_{label}", width="stretch",
                  help="Make preferred: scripts that name the asset without a variation use this image.",
                  on_click=ui.act, args=(f"**{label}** is now preferred.", "edit_asset"),
                  kwargs={**target, "preferred": label})
    again.button(":material/refresh:", key=f"again_{key}_{label}", width="stretch", on_click=draw,
                 args=({"variation": label},),
                 help=f"Regenerate from the current description, for about {price}. The old file stays on disk.")
    with delete:
        unit = "scene" if kind == "location" else "shot"
        tagged = ui.used(variation, unit, "they use the preferred image instead")
        ui.delete_button(f"Removes it from the asset. {tagged}The image file stays in the data folder.",
                         "Delete variation", f"{key}_{label}",
                         lambda: ui.act(f"Removed **{label}**.", "remove", **target, variation=label))


def checklist(change: str) -> None:
    """What the character's saved description, and the change of a new variation, still have to say."""
    text, state = (asset["description"], change), f"checked_{world}_{key}"
    if st.button("Check details", icon=":material/fact_check:", key=f"check_{key}",
                 help="Says what the saved description, and what is different, do not say yet. A few seconds, nearly "
                      "free."):
        with st.spinner("Checking the details..."):
            left_out = ui.act("", "check_character", world=world, name=name, change=change)
        if left_out is None:
            st.rerun()
        st.session_state[state] = text, {"text_leaves_out": left_out, "warnings": []}
    checked, result = st.session_state.get(state, (None, None))
    questions = options["character_checks"] + (options["variation_checks"] if change.strip() else [])
    ui.show_check(result if checked == text else None, questions, "text")


def new_variation() -> None:
    location, first = kind == "location", not asset["variations"]
    panorama = location and first
    st.subheader("Panorama" if panorama else "New variation")
    label = change = ""
    if panorama:
        st.caption("One wide panorama of the whole place, drawn from the description. New variations are drawn from "
                   "the preferred image, and frames crop whatever angle a shot needs.")
    else:
        st.caption("The first variation is drawn from the description, and becomes the preferred one." if first else
                   f"Drawn from the preferred image (**{asset['preferred']}**), changed as described.")
        label = st.text_input("Variation name", placeholder="night" if location else "older", key=f"new_{key}")
        change = st.text_area("What is different" + " (optional)" * (not location), key=f"change_{key}",
                              placeholder="After dusk, lanterns lit, puddles from the rain." if location else
                              "Twenty years older, 165 cm tall, grey fur, a walking stick.")
    uploads = st.file_uploader("Reference images (optional)", ["png", "jpg", "jpeg", "webp"], key=f"uploads_{key}",
                               accept_multiple_files=True,
                               help="Inspiration, never the art style. Kept, so a regenerate uses them again.")
    if kind == "character":
        checklist(change)
    ready = panorama or label.strip() and (change.strip() or not location)
    if st.button(f"Generate {'panorama' if panorama else 'variation'} · {price}", type="primary", disabled=not ready):
        files = [ui.act("", "add_reference", **target, image=base64.b64encode(upload.getvalue()).decode(), attach=False)
                 for upload in uploads]
        if all(files):
            draw({"variation": label or None, "change": change, "references": files})
        st.rerun()


if "name" in st.query_params:  # a link from the World page
    link = st.query_params.to_dict()
    ui.open_world(link["world"])
    st.session_state.current_asset = (link["type"], link["name"])
    st.query_params.clear()

world = ui.pick_world()
data = api.view_world(world=world)
if not data["assets"]:
    ui.show_notice()
    st.info(f"No assets in **{world}** yet. Create one from the World page.")
    st.stop()
assets = {(asset["type"], asset["name"]): asset for asset in data["assets"]}
current = st.session_state.current_asset if st.session_state.current_asset in assets else next(iter(assets))
kind, name = st.session_state.current_asset = st.sidebar.selectbox(
    "Asset", list(assets), index=list(assets).index(current),
    format_func=lambda choice: f"{choice[0].capitalize()} · {choice[1]}")
asset, key, target = assets[kind, name], f"{kind}_{name}", {"world": world, "kind": kind, "name": name}

st.title(name)
st.caption(f"{kind.capitalize()} in **{world}** · {SHAPES[kind]}, high quality")
ui.show_notice()
ui.render_panel(data)
details()
options = api.options()
models = options["image_models"]
st.session_state.setdefault("asset_model", options["default_model"])
model = st.session_state.asset_model = st.selectbox(
    "Model", list(models), index=list(models).index(st.session_state.asset_model), format_func=models.get,
    help="Draws every image generated or regenerated on this page.")
price = ui.money(data["image_prices"][model])
st.divider()
title, regenerate = st.columns([3, 1])
title.subheader("Variations")
if asset["variations"]:
    regenerate.button("Regenerate all", width="stretch", on_click=draw,
                      args=[{"variation": variation["name"]} for variation in asset["variations"]],
                      help=f"{len(asset['variations'])} images at about {price} each: the preferred one first, then "
                           "the rest from it.")
else:
    st.info("No images yet.")
for item in ui.grid(asset["variations"]):
    variation_card(item)
st.divider()
new_variation()
