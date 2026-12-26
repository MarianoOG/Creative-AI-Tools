"""Video: a video piece's clips, each checked and then rendered from its text, its reference images and its length."""

import streamlit as st

import api
import export
import ui

BADGES = {"character": ":blue-badge[character]", "location": ":green-badge[location]",
          "object": ":gray-badge[object]", "keyframe": ":violet-badge[key frame]"}


def generate(clip_id: str) -> None:
    ui.generate(world, {"kind": "clip", "id": clip_id}, piece=piece)


def send_keyframe(shot_id: str, send: bool) -> None:
    ui.act("", "edit_piece", world=world, piece=piece, shots=[{"id": shot_id, "keyframe": send}])


def main_action() -> tuple | None:
    """The page's one accented button: the first clip that needs a check, or a render."""
    for clip in clips:
        if clip["shots"] and not ui.is_rendering(view, "clip", clip["id"]):
            if not clip["check"] or clip["check"]["again"]:
                return clip["id"], "check"
            if clip["video"] != "current" and len(clip["references"]) <= video["max_references"]:
                return clip["id"], "generate"
    return None


def references(clip: dict) -> None:
    """The images sent with the clip, in the order they are sent, and the key frames left out."""
    sent, limit = clip["references"], video["max_references"]
    count = f"{len(sent)} of {limit}"
    st.markdown(f"**References** · {f':red[{count}: too many]' if len(sent) > limit else count}")
    for reference in ui.grid(sent, 5):
        st.image(api.file(reference), width="stretch")
        st.caption(f"{BADGES[reference['kind']]} {ui.md(reference['label'])}")
        if reference["kind"] == "keyframe":
            st.button("Leave out", key=f"drop_{reference['name']}", icon=":material/remove:", width="stretch",
                      on_click=send_keyframe, args=(reference["name"], False))
    if not sent:
        st.caption("No images to send yet: tag the shots and scenes (on the Storyboard, or with Check), and give each "
                   "tagged asset an image.")
    if clip["without_image"]:
        st.caption(":material/image_not_supported: Tagged but with no image, so not sent: "
                   + ui.md(", ".join(clip["without_image"])))
    mine = [shots[shot_id] for shot_id in clip["shots"]]
    for shot in ui.grid([shot for shot in mine if shot["media"] and not shot["keyframe"]], 5):
        st.button(f"Send key frame {shot['number']}", key=f"send_{shot['id']}", icon=":material/add:", width="stretch",
                  on_click=send_keyframe, args=(shot["id"], True))


def buttons(clip: dict) -> None:
    accent = {action: "primary" if lead == (clip["id"], action) else "secondary" for action in ("check", "generate")}
    if st.button("Check again" if clip["check"] else "Check", icon=":material/fact_check:", key=f"check_{clip['id']}",
                 type=accent["check"], width="stretch", disabled=not clip["shots"],
                 help="Adds the tags it finds, says what the text does not say yet, and lists missing assets and what "
                      "to build elsewhere. A few seconds, nearly free."):
        ui.check(view, clip, f"clip {clip['number']}")
    if ui.is_rendering(view, "clip", clip["id"]):
        st.info("Rendering this clip.", icon=":material/progress_activity:")
        return
    too_many = len(clip["references"]) > video["max_references"]
    st.button(f"{'Regenerate' if clip['media'] else 'Generate'} · {ui.money(clip['price_usd'])}",
              icon=":material/auto_awesome:", key=f"generate_{clip['id']}", type=accent["generate"], width="stretch",
              disabled=not clip["check"] or too_many or not clip["shots"], on_click=generate, args=(clip["id"],),
              help="Check the clip first." if not clip["check"] else
              f"At most {video['max_references']} references." if too_many else
              f"{clip['seconds']} s at {ui.money(video['usd_per_second'])} per second.")


def clip_card(clip: dict) -> None:
    with st.container(border=True):
        title, length = st.columns([4, 1], vertical_alignment="bottom")
        title.markdown(f"### {clip['number']}. {ui.md(clip['title'])}")
        title.caption(ui.plural(len(clip["shots"]), "shot")
                      + (f" · its lines take ~{clip['spoken_seconds']:g} s to say" if clip["spoken_seconds"] else ""))
        lengths, key = range(video["min_seconds"], video["max_seconds"] + 1), f"seconds_{clip['id']}_{clip['seconds']}"
        length.selectbox("Length", lengths, index=lengths.index(clip["seconds"]), key=key, on_change=ui.save,
                         format_func=lambda seconds: f"{seconds} s", args=(view, "clips", clip["id"], "seconds", key))
        text, player = st.columns([3, 2], gap="medium")
        text.code(clip["text"] or "(empty)", language=None, wrap_lines=True,
                  height=min(360, 82 + 22 * clip["text"].count("\n")))
        with player:
            if clip["media"]:
                st.video(api.file(clip["media"]))
            else:
                st.info("No video yet.", icon=":material/pending:")
            if clip["video"] == "out of date":
                st.warning("Its text, length, aspect ratio or references changed after this video.",
                           icon=":material/sync_problem:")
        references(clip)
        actions, results = st.columns([1, 3], gap="medium")
        with actions:
            buttons(clip)
        with results:
            ui.show_check(clip["check"], api.options()["clip_checks"], "clip")
        st.markdown("**Next:** " + " ".join(f"{number}\\. {ui.md(step)}"
                                            for number, step in enumerate(clip["next_steps"], 1)))


view = ui.pick_piece()
if view["type"] != "video":
    st.info("This is a still piece: its pictures are made on the Storyboard. Switch its type to Video on the Script "
            "page to make clips.")
    st.stop()
world, piece, clips = view["world"], view["piece"], view["clips"]
video = api.options()["video"]
shots = {shot["id"]: shot for scene in view["scenes"] for shot in scene["shots"]}
st.sidebar.caption(
    f"**{video['name']}** at {video['resolution']} · **{ui.money(video['usd_per_second'])} per second** (list price; "
    f"the billed figure is logged) · {video['min_seconds']} to {video['max_seconds']} s per clip · at most "
    f"{video['max_references']} reference images · no voices.")
export.clips_button(view, api.options()["build_elsewhere"])
with ui.top_bar():
    st.caption(f"{sum(clip['video'] == 'current' for clip in clips)} of {ui.plural(len(clips), 'clip')} up to date · "
               f"{sum(clip['seconds'] for clip in clips)} s in all · "
               f"{ui.money(sum(clip['price_usd'] for clip in clips))} to render them all once")
ui.show_notice()
ui.render_panel(view)
ui.needs_ids(view)
if not shots:
    st.info("This piece has no shots yet. Write them on the Script page; each section (`# Title`) is a clip.")
    st.stop()
lead = main_action()
for one_clip in clips:
    clip_card(one_clip)
