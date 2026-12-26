"""Storyboard: a piece's frames, scene by scene, with the tags each is drawn from.

In a still piece a frame is the finished picture. In a video piece it is an optional key frame, sent with its clip.
"""

import streamlit as st

import api
import export
import ui

SHOWN_CHECKS = {True: ":red[:material/close:] {}", False: ":green[:material/check:] :gray[{}]"}


def generate(*shot_ids: str) -> None:
    ui.generate(world, *({"kind": "frame", "id": shot_id} for shot_id in shot_ids), piece=piece)


def scene_header(scene: dict) -> None:
    st.subheader(f"{scene['number']}. {ui.md(scene['heading'])}")
    if scene["summary"]:
        st.caption(ui.md(scene["summary"]))
    location, check = st.columns([1, 2], gap="medium")
    with location:
        ui.tag_picker(view, "scenes", scene, "locations", names["locations"])
    if still:
        with check:
            if st.button("Check again" if scene["check"] else "Check scene", icon=":material/fact_check:",
                         key=f"check_{scene['id']}", help="Before drawing: adds the tags it finds, says what each shot "
                         "leaves out, and lists missing assets and what to make elsewhere."):
                ui.check(view, scene, f"scene {scene['number']}")
            ui.show_check(scene["check"] and {**scene["check"], "text_leaves_out": None}, [], "scene")


def shot_card(shot: dict) -> None:
    if shot["media"]:
        st.image(api.file(shot["media"]), width="stretch")
    else:
        st.info(f"Shot {shot['number']}: no frame yet.")
    action = shot["action"]
    st.caption(f"**{shot['number']}** · {ui.md(action[:140])}{'…' * (len(action) > 140)}")
    # Decided once, so it does not fold after the first pick.
    unfolded = st.session_state.setdefault(f"tags_{shot['id']}", not (shot["characters"] or shot["objects"]))
    with st.expander("Tags", expanded=unfolded):
        for field in ("characters", "objects"):
            ui.tag_picker(view, "shots", shot, field, names[field])
    if still and shot["text_leaves_out"] is not None:
        st.markdown(" · ".join(SHOWN_CHECKS[question in shot["text_leaves_out"]].format(question)
                               for question in api.options()["frame_checks"]
                               if question != "Emotion" or shot["characters"] or shot["dialogue"]))
    if not still and shot["media"]:
        key = f"keyframe_{shot['id']}_{shot['keyframe']}"
        st.checkbox("Send as a key frame with its clip", shot["keyframe"], key=key, on_change=ui.save,
                    disabled=shot["frame"] != "current", args=(view, "shots", shot["id"], "keyframe", key),
                    help="An out-of-date frame is never sent.")
    warning, button = st.columns(2, vertical_alignment="center")
    if shot["frame"] == "out of date":
        warning.warning("The shot changed after this frame.", icon=":material/sync_problem:")
    if ui.is_rendering(view, "frame", shot["id"]):
        button.info("Rendering this frame.", icon=":material/progress_activity:")
    else:
        button.button(f"{'Regenerate' if shot['media'] else 'Generate'} · {ui.money(price)}", key=f"draw_{shot['id']}",
                      width="stretch", on_click=generate, args=(shot["id"],))


def remove_tags(*tags: dict) -> None:
    """Take unknown tags off their scenes and shots."""
    kept = {"scenes": {}, "shots": {}}
    for scene in view["scenes"]:
        for items, unit in [("scenes", scene), *(("shots", shot) for shot in scene["shots"])]:
            for tag in tags:
                if tag["id"] == unit["id"]:
                    edit = kept[items].setdefault(unit["id"], {"id": unit["id"]})
                    edit[tag["list"]] = [name for name in edit.get(tag["list"], unit[tag["list"]])
                                         if name != tag["name"]]
    ui.act("", "edit_piece", world=world, piece=piece, **{items: list(edits.values()) for items, edits in kept.items()})


def unknown_tags() -> None:
    tags = [tag for tag in view["unknown_tags"] if tag["id"]]
    if not tags:
        return
    with st.container(border=True):
        text, button = st.columns([4, 1], vertical_alignment="center")
        text.markdown(f":red[:material/label_off:] **{ui.plural(len(tags), 'tag')} not in this world.** Create the "
                      "asset on the World page, or remove the tag.")
        button.button("Remove all", width="stretch", on_click=remove_tags, args=tags)
        for index, tag in enumerate(tags):
            text, button = st.columns([4, 1], vertical_alignment="center")
            text.markdown(f"{tag['label'].capitalize()} · {ui.TAGS[tag['list']]} **{ui.md(tag['name'])}**")
            button.button("Remove", key=f"untag_{index}", width="stretch", on_click=remove_tags, args=(tag,))


view = ui.pick_piece()
world, piece, still = view["world"], view["piece"], view["type"] == "still"
models = api.options()["image_models"]
model_key = f"image_model_{world}_{piece}_{view['image_model']}"  # shown anew when it changes in the chat
st.sidebar.selectbox("Model", list(models), index=list(models).index(view["image_model"]), format_func=models.get,
                     key=model_key, help="Renders every frame generated from here.", on_change=ui.save_setting,
                     args=(view, "image_model", model_key))
export.frames_button(view)

scenes = [scene for scene in view["scenes"] if scene["id"] and any(shot["id"] for shot in scene["shots"])]
shots = [shot for scene in scenes for shot in scene["shots"] if shot["id"]]
missing = [shot["id"] for shot in shots if not shot["media"] and not ui.is_rendering(view, "frame", shot["id"])]
stale = sum(shot["frame"] == "out of date" for shot in shots)
price = view["frame_prices"][view["image_model"]]
with ui.top_bar():
    status, button = st.columns([3, 1.4], vertical_alignment="center")
    done, noun = sum(bool(shot["media"]) for shot in shots), "picture" if still else "key frame"
    status.caption(f"{done} of {ui.plural(len(shots), noun)} done"
                   + f" · {stale} made before their shot changed: regenerate them one at a time below" * bool(stale))
    button.button(f"Generate {ui.plural(len(missing), 'frame')} · {ui.money(price * len(missing))}" if missing else
                  "No frames to generate", type="primary", width="stretch", disabled=not missing,
                  icon=":material/auto_awesome:", on_click=generate, args=missing)
ui.show_notice()
ui.render_panel(view)
ui.needs_ids(view)
if not shots:
    st.info("This piece has no shots yet. Write them on the Script page.")
    st.stop()
if not still:
    st.caption("Key frames are optional: a clip can be made from its tagged assets alone. A frame you make here is "
               "sent with its clip to keep it consistent.")
names = ui.tag_names(world)
unknown_tags()
for one_scene in scenes:
    scene_header(one_scene)
    for one_shot in ui.grid([shot for shot in one_scene["shots"] if shot["id"]], 2):
        shot_card(one_shot)
