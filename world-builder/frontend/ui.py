"""What the pages share: calling the backend, the world and piece pickers, tags, checks and the render panel."""

import streamlit as st

import api

#: The list of a scene or shot -> the type of asset its names refer to.
TAGS = {"characters": "character", "locations": "location", "objects": "object"}


# --- actions and messages ------------------------------------------------------------------

def act(done: str, action: str, **arguments):
    """Run a backend action and leave a message for the next rerun: ``done``, or why it failed. Returns what the
    action returned (``True`` for nothing), or ``None`` if it failed. Made to be a widget's ``on_click``."""
    try:
        result = getattr(api, action)(**arguments)
    except api.ApiError as error:
        st.session_state.notice = ("error", str(error))
        return None
    if done:
        st.session_state.notice = ("success", done)
    return True if result is None else result


def show_notice() -> None:
    if notice := st.session_state.pop("notice", None):
        getattr(st, notice[0])(notice[1])


def generate(world: str, *targets: dict, piece: str | None = None, model: str | None = None) -> None:
    """Start renders. The render panel shows them, and reloads the page when one ends."""
    act("", "generate", world=world, targets=targets, piece=piece, image_model=model)


def save(view: dict, items: str, item_id: str, field: str, key: str) -> None:
    """Save one field of a clip, scene or shot (``items``) as picked in the widget ``key``."""
    act("", "edit_piece", world=view["world"], piece=view["piece"],
        **{items: [{"id": item_id, field: st.session_state[key]}]})


def save_setting(view: dict, field: str, key: str) -> None:
    act("", "edit_piece", world=view["world"], piece=view["piece"], **{field: st.session_state[key]})


def check(view: dict, item: dict, what: str) -> None:
    """Check a clip or a scene, then rerun."""
    with st.spinner(f"Checking {what}: tags, what the text leaves out, missing assets..."):
        failed = act(f"Checked {what}.", "check_piece", world=view["world"], piece=view["piece"], ids=[item["id"]])
    if failed and failed is not True:
        st.session_state.notice = ("warning", "Part of the check failed. " + "; ".join(failed))
    st.rerun()


# --- text ------------------------------------------------------------------------------------

def md(text: str) -> str:
    """``text`` shown as written: Markdown and LaTeX characters escaped."""
    return "".join("\\" + char if char in "\\`*_{}[]<>()#+-.!|$~" else char for char in text)


def money(usd: float) -> str:
    return "\\$" + (f"{usd:.2f}" if usd >= 0.1 or not usd else f"{usd:.3f}".removesuffix("0"))


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'s' * (count != 1)}"


def used(item: dict, unit: str, then: str) -> str:
    """Where an asset or variation is tagged and what a delete does to those tags, or nothing."""
    use = item["used_in"]
    return f"Tagged on {plural(use['count'], unit)} in {' and '.join(use['pieces'])}; {then}. " if use["count"] else ""


# --- layout -------------------------------------------------------------------------------------

def grid(items: list, columns: int = 3):
    """``items`` in rows, each inside its own column."""
    for start in range(0, len(items), columns):
        for column, item in zip(st.columns(columns), items[start:start + columns]):
            with column:
                yield item


def top_bar():
    """The row that stays on screen as the page scrolls (see style.css): the page's views and its main actions."""
    return st.container(key="top_bar")


def view_picker(views: dict[str, str], state: str) -> str:
    """Pick one of ``views`` (name -> icon), remembered in ``state`` while you visit other pages."""
    widget = f"{state}_pick"
    st.session_state.setdefault(widget, st.session_state.setdefault(state, next(iter(views))))

    def keep() -> None:  # a click on the picked one would unpick it
        st.session_state[state] = st.session_state[widget] = st.session_state[widget] or st.session_state[state]

    st.segmented_control("View", views, format_func=lambda name: f"{views[name]} {name}", key=widget, on_change=keep,
                         label_visibility="collapsed")
    return st.session_state[state]


def delete_button(warning: str, label: str, key: str, on_click=None) -> bool:
    """A trash button that asks first. Returns whether the delete was just confirmed."""
    with st.popover(":material/delete:", width="stretch", help="Delete"):
        st.warning(warning)
        return st.button(label, icon=":material/delete:", key=f"delete_{key}", on_click=on_click)


def delete_variation(world: str, asset: dict, variation: dict) -> None:
    """A trash button for one variation. The asset goes with its last one."""
    kind, name, label = asset["type"], asset["name"], variation["name"]
    unit = "scene" if kind == "location" else "shot"
    if len(asset["variations"]) == 1:
        warning = f"Removes **{name}** from the world. {used(asset, unit, 'the tags are removed too')}"
    else:
        warning = (f"Removes **{name} · {label}**. {used(variation, unit, 'they use the preferred image instead')}"
                   + "Another variation becomes the preferred one. " * (label == asset["preferred"])
                   + "What was drawn from it keeps its image as the design. " * any(
                       item["based_on"] == label for item in asset["variations"]))
    delete_button(f"{warning}The image file stays in the data folder.", "Delete", f"{kind}_{name}_{label}",
                  lambda: act(f"Deleted **{name} · {label}**.", "remove", world=world, kind=kind, name=name,
                              variation=label))


# --- the sidebar ----------------------------------------------------------------------------------

def open_world(world: str | None) -> None:
    st.session_state.current_world = world
    st.session_state.current_piece = st.session_state.current_asset = None


def pick(label: str, choices: list, current, on_pick, **options) -> None:
    """A selector in the sidebar that always shows ``current``. ``on_pick`` takes what was picked, and changes it.
    A long list is split in steps, the type first and then the name, each with its own selector."""
    key = f"pick_{label}"
    st.session_state[key] = current
    st.sidebar.selectbox(label, choices, key=key, on_change=lambda: on_pick(st.session_state[key]), **options)


def pick_world() -> str:
    """The world every page shows, with New world and World settings above it."""
    worlds = {world["name"]: world for world in api.list_worlds()}
    if st.session_state.current_world not in worlds:
        open_world(next(iter(worlds)))
    current = st.session_state.current_world
    with st.sidebar:
        with st.container(key="world_actions"):
            new, settings = st.columns([4, 1], gap="small")
            with new:
                _new_world()
            open_settings = settings.button("", icon=":material/settings:", help="World settings", width="stretch")
    pick("World", list(worlds), current, open_world)
    if open_settings:
        _world_settings(worlds[current])
    return current


def _new_world() -> None:
    def create() -> None:
        if name := act("Created the world.", "create_world", name=st.session_state.new_world,
                       style=styles.get(st.session_state.new_world_style, "")):
            open_world(name)
            st.session_state.new_world = ""

    styles = api.options()["styles"]
    with st.popover("New world", icon=":material/add:", width="stretch"):
        name = st.text_input("Name", placeholder="night_market", key="new_world",
                             help="Spaces and punctuation become underscores.")
        st.selectbox("Start the style from", ["Blank", *styles], key="new_world_style",
                     format_func=lambda style: style.replace("_", " ").capitalize())
        st.button("Create", type="primary", disabled=not name.strip(), on_click=create)


@st.dialog("World settings", width="large")
def _world_settings(world: dict) -> None:
    name, saved = world["name"], api.view_world(world=world["name"])
    new_name = st.text_input("Name", name)
    style = st.text_area("Style", saved["style"], height=200,
                         help="Every character, object, location and frame in this world is drawn in this style.")
    if not saved["style"]:
        st.caption("No style yet: generation is disabled until you write one.")
    context = st.text_area("Context", saved["context"], height=200,
                           help="Notes about this world: premise, cast, tone. Never sent to the image models.")
    save_column, delete_column = st.columns([5, 1])
    if save_column.button("Save", type="primary", width="stretch"):
        if renamed := act("Saved the world.", "edit_world", world=name, style=style, context=context,
                          new_name=new_name):
            open_world(renamed)
        st.rerun()

    with delete_column:
        confirmed = delete_button(f"Removes **{name}**, its {plural(world['asset_count'], 'asset')} and "
                                  f"{plural(world['piece_count'], 'piece')} from the app. Its folder is kept, hidden.",
                                  "Delete world", "world")
    if confirmed:  # not a callback: from a dialog, that would redraw only the dialog
        if act(f"Deleted **{name}**.", "remove", world=name):
            open_world(None)
        st.rerun()


def open_piece(piece: str) -> None:
    st.session_state.current_piece = piece


def pick_piece() -> dict:
    """The piece the story pages show, picked in the sidebar. Stops the page when there is none."""
    world = pick_world()
    pieces = {piece["name"]: piece for piece in api.view_world(world=world)["pieces"]}
    if not pieces:
        show_notice()
        st.info(f"No pieces in **{world}** yet. Create one from the Pieces view of the World page.")
        st.page_link("screens/world.py", label="Go to the World page")
        st.stop()
    if st.session_state.current_piece not in pieces:
        open_piece(next(iter(pieces)))
    current = st.session_state.current_piece
    of_type = {}
    for name, piece in pieces.items():
        of_type.setdefault(piece["type"], []).append(name)
    kind = pieces[current]["type"]
    if len(of_type) > 1:
        pick("Pieces", sorted(of_type, reverse=True), kind, lambda picked: open_piece(of_type[picked][0]),
             format_func={"video": "Videos", "still": "Stills"}.get)
    pick("Piece", of_type[kind], current, open_piece, format_func=lambda name: pieces[name]["title"])
    return api.view_piece(world=world, piece=current)


# --- parts of the story pages ------------------------------------------------------------------------

def needs_ids(view: dict) -> None:
    if view["needs_ids"]:
        text, button = st.columns([5, 1], vertical_alignment="center")
        text.info(f"{plural(view['needs_ids'], 'part')} of the script were added in another app and are not "
                  "linked to the app yet.", icon=":material/sync:")
        button.button("Reprocess file", width="stretch", on_click=act,
                      args=("Reprocessed the file.", "reprocess"),
                      kwargs={"world": view["world"], "piece": view["piece"]})


def tag_names(world: str) -> dict[str, dict[str, dict[str, str]]]:
    """For each list of tags, its assets: name -> the tags it can have (its preferred image first) -> how each reads."""
    names = {tags: {} for tags in TAGS}
    lists = {kind: tags for tags, kind in TAGS.items()}
    for asset in api.view_world(world=world)["assets"]:
        name, preferred = asset["name"], asset["preferred"]
        names[lists[asset["type"]]][name] = {name: f"{preferred} (preferred)"} | {
            f"{name}:{item['name']}": item["name"] for item in asset["variations"] if item["name"] != preferred}
    return names


def tag_picker(view: dict, items: str, item: dict, field: str, assets: dict[str, dict[str, str]]) -> None:
    """Pick the characters or objects of a shot, or the location of a scene: by name, then the variation of each that
    has several."""
    current = item[field]
    tagged = {}  # name -> its tags. A tag that is not in the world stays: a save never drops one silently
    for tag in current:
        tagged.setdefault(tag.split(":")[0], []).append(tag)
    choices = [*assets, *(name for name in tagged if name not in assets)]
    # The tags are in the key, so the picker shows them anew when a check adds some.
    key = f"{item['id']}_{field}_{'|'.join(current)}"

    def keep(tags: list[str]) -> None:
        act("", "edit_piece", world=view["world"], piece=view["piece"],
            **{items: [{"id": item["id"], field: list(dict.fromkeys(tags))}]})

    def pick_names() -> None:
        picked = st.session_state[key]
        names = picked if isinstance(picked, list) else [picked] if picked else []
        keep([tag for name in names for tag in tagged.get(name, [name])])

    def pick_variation(tag: str) -> None:
        keep([st.session_state[f"{key}_{tag}"] if one == tag else one for one in current])

    if field == "locations":
        st.selectbox("Location", choices, index=choices.index(next(iter(tagged))) if tagged else None,
                     placeholder="Pick the location", key=key, on_change=pick_names)
    else:
        st.multiselect(field.capitalize(), choices, default=list(tagged), key=key, on_change=pick_names)
    for tag in current:
        name = tag.split(":")[0]
        variations = {**assets.get(name, {})}
        variations.setdefault(tag, tag.partition(":")[2] or tag)
        if len(variations) > 1:
            st.selectbox("Variation" if field == "locations" else f"Variation of {name}", list(variations),
                         index=list(variations).index(tag), format_func=variations.get, key=f"{key}_{tag}",
                         on_change=pick_variation, args=(tag,))


def show_check(result: dict | None, questions: list[str], unit: str) -> None:
    """What the last check of the current text said. ``questions``: what it asked of a clip's text."""
    if result is None:
        st.caption(f":material/fact_check: Not checked, or the {unit} changed since its last check.")
        return
    if result.get("again"):
        st.markdown(f":orange[:material/replay: **Check it again:** {md(result['again'])}.]")
    if result["text_leaves_out"] is not None:
        st.markdown("  \n".join(f":red[:material/close:] {question}" if question in result["text_leaves_out"]
                                else f":green[:material/check:] :gray[{question}]" for question in questions))
    missing, elsewhere = result.get("missing_assets", []), result.get("build_elsewhere", [])
    if missing:
        st.markdown("**Missing assets**\n" + "\n".join(
            f"- :gray-badge[{item['type']}] **{md(item['name'])}**: {md(item['description'])}" for item in missing))
    if elsewhere:
        kinds = api.options()["build_elsewhere"]
        st.markdown("**Build elsewhere**\n" + "\n".join(
            f"- :blue-badge[{kinds[item['kind']]}] {md(item['what'])}" for item in elsewhere))
    if "missing_assets" in result and not missing and not elsewhere:
        st.caption("No missing assets, nothing to build elsewhere.")
    for warning in result["warnings"]:
        st.caption(f":material/warning: {md(warning)}")


def is_rendering(view: dict, kind: str, unit: str) -> bool:
    return any((job["kind"], job["unit"]) == (kind, unit) for job in view["rendering"])


@st.fragment(run_every=5)
def render_panel(view: dict) -> None:
    """What is rendering, and what failed, in the world or piece of ``view``. The page reloads when a render ends."""
    piece = view.get("piece")
    jobs = {state: [job for job in found if piece in (None, job["piece"])]
            for state, found in api.render_status(world=view["world"]).items()}
    if jobs["last_renders"][:1] != [] and jobs["last_renders"][0]["finished"] != max(
            (job["finished"] for job in view["last_renders"]), default=0):
        st.rerun(scope="app")
    hidden = st.session_state.setdefault("hidden_errors", set())
    if jobs["rendering"]:
        st.info("**Rendering now**  \n" + "  \n".join(
            f"{md(job['what'])} · " + ("waiting" if job["seconds"] is None else
                                       f"{job['seconds'] // 60} min {job['seconds'] % 60:02} s")
            for job in jobs["rendering"]), icon=":material/progress_activity:")
    for job in jobs["last_renders"]:
        if job["error"] and job["finished"] not in hidden:
            text, close = st.columns([12, 1], vertical_alignment="center")
            text.error(f"**{md(job['what'])}** failed: {md(job['error'])}")
            if close.button("", icon=":material/close:", key=f"hide_{job['finished']}", help="Hide"):
                hidden.add(job["finished"])
                st.rerun(scope="fragment")
