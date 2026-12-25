"""The words sent to the image and video models: what to draw, the world's style, then how to lay it out.

The layout comes after the style, so it has the last word. Character and object images are reference sheets; a location
is one empty panorama that shots are framed from.
"""

#: Styles a world can start from. Long on purpose: one word ("anime") tells a model too little.
STYLES = {
    "flat_2d": (
        "Modern flat 2D vector animation style: clean uniform-weight outlines, large areas of flat unshaded colour, "
        "simple geometric shape language, a limited bright palette of six to eight hues, no gradients and no "
        "texture."),
    "anime_cel": (
        "Japanese cel-animation style: crisp dark ink outlines of varying weight, two-tone cel shading with "
        "hard-edged shadow shapes, saturated but naturalistic colour, expressive large eyes, subtle rim light on the "
        "silhouette."),
    "pixar_3d": (
        "Polished 3D CG animated-feature style: soft rounded appealing forms, subsurface-scattering skin, physically "
        "based materials, warm cinematic three-point lighting with soft shadows, shallow depth of field, high render "
        "fidelity."),
    "stop_motion_clay": (
        "Handmade stop-motion claymation style: visible fingerprints and tool marks in the plasticine, slightly "
        "lumpy hand-sculpted forms, matte clay surface, practical soft studio lighting with real contact shadows, "
        "tangible miniature-set feel."),
    "watercolor_storybook": (
        "Hand-painted watercolour storybook style: soft wet-on-wet colour washes with visible pigment blooms and "
        "paper grain, loose graphite underdrawing showing through, muted earthy palette, gentle diffuse light, edges "
        "that fade rather than stop."),
    "comic_ink": (
        "Bold inked comic-book style: heavy brush-inked contours, dense cross-hatching and spotted blacks for "
        "shadow, halftone dot texture in the midtones, punchy high-contrast primary colours, dramatic directional "
        "lighting."),
    "retro_cartoon_1930s": (
        "1930s rubber-hose cartoon style: bendy limbs without visible joints, pie-cut eyes and white gloves, thick "
        "tapering ink lines, sepia and cream limited palette with soft film grain and subtle vignetting, vintage "
        "animation-cel look."),
    "pixel_art": (
        "Hand-crafted pixel art style: low resolution grid with large crisp square pixels and no anti-aliasing, "
        "deliberate dithering for gradients, a tight indexed palette of about sixteen colours, strong readable "
        "silhouettes, 16-bit era game-sprite look."),
    "low_poly_3d": (
        "Stylised low-poly 3D style: faceted geometry with visible flat triangular planes, hard flat-shaded facets "
        "and no smoothing, untextured solid colour materials, clean studio lighting, crisp geometric silhouette."),
    "paper_cutout": (
        "Layered paper cutout animation style: shapes cut from textured coloured card with visible fibrous torn and "
        "scissor-cut edges, distinct stacked depth layers casting small soft drop shadows onto the layer beneath, "
        "matte paper surface."),
    "ligne_claire_color": (
        "Ligne claire children's book illustration style in the Tintin and Hergé tradition: bold uniform-weight "
        "black outlines around every object and shape, flat solid fills with no gradients, no soft shading, no "
        "painterly texture and no photorealistic lighting. Real locations and objects stay clearly recognisable in "
        "their proportions and layout but are rendered as clean illustration, with simplified textures — wood grain "
        "as a few clean lines, foliage as solid rounded masses, ground as one flat tone with minimal detail. Warm "
        "inviting palette, high contrast, evenly lit with no dramatic shadow work. Print-ready flat illustration, "
        "not a render."),
    "ligne_claire_lineart": (
        "Pure ligne claire line art: black outlines only on a white background, with nothing filled in, no shading, "
        "no crosshatching and no gradients. Uniform line weight throughout. Every shape is defined entirely by clean "
        "confident black contour lines, so objects and locations stay clearly recognisable by silhouette and "
        "structure alone. Ready for print or colouring-book use."),
    "storyboard_marker": (
        "Rough storyboard sketch style, drawn fast with a black marker and grey marker tones on pale paper: bold, "
        "loose, quick and dirty strokes, big solid black shadow masses and bare paper for the lit areas, hard "
        "contrast between light and shadow."),
}

_CHARACTER = (
    "Render this as a character turnaround reference sheet in a wide 3:1 panoramic layout. Pure solid white seamless "
    "background. On the far left, always draw a height dimension line, like the ones in a CAD drawing: one thick black "
    "vertical line with a short horizontal cap at each end, the bottom cap exactly level with the character's soles "
    "and the top cap exactly level with the top of the character. The line is broken in the middle by its label in "
    "large bold black letters, always two lines of text: the word \"Height\", and under it the total height in "
    "centimetres, such as \"180 cm\". No other marks, ticks or numbers. To the right of it, show exactly four panels "
    "of the same character in a single image, arranged in one horizontal row, left to right: a full-body front view, a "
    "full-body three-quarter view (turned about 45 degrees), a full-body back view, and on the far right a close-up "
    "detail of the face. The three full-body views show the character head to feet, standing upright in a neutral "
    "relaxed A-pose with the arms held slightly away from the torso and the legs straight; they share the same scale, "
    "the same height and the same eye line. The label gives the character's described height (the variation's own "
    "height, if it gives one); if no height is described, use a plausible one. No side profile view. The face close-up "
    "shows the head and the top of the shoulders, seen from the front with a neutral expression, drawn large enough to "
    "read the eyes, nose, mouth, skin, hair and any facial markings clearly, filling the full height of the image, and "
    "matches the face of the full-body views exactly. Leave clear white space between the four panels so none overlaps "
    "another. Even flat lighting with no cast shadow on the backdrop. No props, no accessories beyond the described "
    "costume, no scenery, no text or labels other than the height label, no borders or panel frames.")

_OBJECT = (
    "Render this as an object turnaround reference sheet. Pure solid white seamless background. Show exactly two "
    "views of the same object in a single image, arranged in one horizontal row, left to right: a front isometric "
    "view (seen from the front, slightly above and to one side, so the front, one side and the top read at once, "
    "with parallel edges and no vanishing point), and a flat side view along the X axis. Exactly two views and no "
    "others — no separate top view, no back view. Both views share the same object design, scale and lighting. The "
    "object is isolated and centred in each view. Even flat lighting, no cast shadow on the backdrop, no ground "
    "plane. No characters, no people, no hands holding the object, no text, no labels, no dimension lines, no "
    "borders.")

_LOCATION = (
    "Render this as an empty background plate for animation. The environment is completely unoccupied: no "
    "characters, no people, no figures, no crowds, no animals, and no foreground subject of any kind anywhere in the "
    "frame.")

#: A location's first image shows the whole place; its variations are drawn from that image.
_PANORAMA = (
    "Wide panoramic view of the whole place at eye level, in a 3:1 aspect ratio, with one continuous horizon across "
    "the full width. Spread the place's landmarks and details across the whole width with balanced elements on the "
    "left, in the centre and on the right, so any part of it can be cropped into a shot of its own.")
_SAME_PANORAMA = (
    "Keep the same wide 3:1 panoramic composition and layout as the first reference image, across its full width.")
_LOCATION_LIGHT = (
    "Light the environment as a usable backdrop, readable across the whole frame with nothing blown out and nothing "
    "crushed to black.")
_LOCATION_END = "No text, no signage lettering, no watermarks, no borders."

_FRAME = (
    "Render this as a finished, high-fidelity frame of the story: a single film frame depicting the situation "
    "described above, fully rendered in the style above with complete detail, texture and finish. Compose it like a "
    "film frame, with layered depth and a clear focal point. Every character and object mentioned has a readable "
    "place in the frame and keeps its design exactly, so it is easy to tell who and what is in it.")
_FRAME_LIGHT = (
    "Light it cinematically, with light and shadow leading the eye to the focal subject.")
_FRAME_END = (
    "Exactly one single frame filling the whole image: no panels, no grid, no comic strip, no vignettes, no inset "
    "images and no frames within the frame. No text, no captions, no speech bubbles, no borders.")

#: Instead of the light, for the line-only preset, which has none.
_LINES_ONLY = (
    "Describe the whole frame with black contour lines alone: depth and separation come from overlap, scale and "
    "line, never from tone, fill or shadow.")

#: How the heights written on the character sheets are used where characters meet.
_HEIGHTS = (
    "The dimension line on a character's sheet gives its total height, from the soles to the top: size the characters "
    "relative to each other by it, and never draw the line or its label.")

#: What the attached images are for: inspiration for a new asset, the design to keep for everything else.
_REFERENCES = {
    "character": (
        "Reference images are provided as inspiration, not as something to copy. Do not adopt the art style, "
        "rendering, linework or medium of the reference images — the style is defined by the style description above "
        "and overrides anything seen in the references. If a reference shows another character, do not reproduce or "
        "clone that character: take only cues such as the world it belongs to, its palette, its costume language and "
        "its level of stylisation, so the new character plausibly lives alongside it. If a reference shows an object "
        "or a place instead, read the colours, materials, era and mood from it and design a character who would "
        "inhabit that world and use those objects. The described character above is always the subject; the "
        "references only inform it."),
    "object": (
        "Reference images are provided as inspiration, not as something to copy. Do not adopt the art style, "
        "rendering, linework or medium of the reference images — the style is defined by the style description above "
        "and overrides anything seen in the references. If a reference shows another object, take only cues such as "
        "its materials, wear, construction language and palette so the new object reads as belonging to the same "
        "world and the same maker, without duplicating it. If a reference shows a character or a place instead, "
        "extract the palette, mood, era and material vocabulary and design an object that would belong in that world "
        "or be carried and used by that character, scaled and shaped to suit them. The described object above is "
        "always the subject; the references only inform it."),
    "location": (
        "Use the reference images as the source of the world: carry across their palette, mood, era, architecture, "
        "materials and recurring design elements. Build the described location as a spin-off of that world — a "
        "neighbouring, adjacent or related place, not a reproduction of any place shown. If a reference shows "
        "characters or objects, do not include them in the frame; instead treat them as the inhabitants this plate "
        "must suit, and build a background they could plausibly stand in or that those objects would be found in, "
        "matched to their scale and their world. The style is defined by the style description above and overrides "
        "the rendering of the references."),
    "variation": (
        "The first reference image is the established design of this subject, and it is fact, not inspiration: keep "
        "its identity, face, proportions, silhouette, materials and colour palette exactly, and change only what the "
        "variation above describes. A viewer must recognise it as the same subject. Any further reference images are "
        "inspiration for that change only; do not adopt their art style. The style is defined by the style "
        "description above."),
    "location_variation": (
        "The first reference image is the established design of this exact location, and it is fact, not "
        "inspiration: keep its layout, architecture, materials and colour palette, and change only what the "
        "variation above describes (a time of day, weather or state of the place). Do not invent a different or "
        "neighbouring place, and keep it empty of figures. Any further reference images are inspiration for that "
        "change only; do not adopt their art style. The style is defined by the style description above."),
    "frame": (
        "The reference images are listed above in the order they are attached. They are the established designs of "
        "the characters, locations and objects in the scene, and they are fact, not inspiration: reproduce their "
        "identity, proportions, costume, materials and colour palette exactly. Character and object references are "
        "turnaround sheets on white: draw each subject once, inside the scene, never as a sheet of views. "
        f"{_HEIGHTS} Location "
        "references are empty background plates of the place where the frame happens; a wide panoramic plate shows "
        "the whole place, so frame the shot on whichever part of it suits the action, as a camera standing in that "
        "place would see it, and never squeeze the whole panorama into the frame. The style is defined by the style "
        "description above."),
}

_VIDEO = (
    "Make one continuous video of the shots above, in their order, cutting from one shot to the next as the text "
    "goes. The reference images are fact, not inspiration: keep every character's, object's and place's design, "
    "costumes and colours exactly as they show them, and keep the art style consistent in every frame. "
    f"{_HEIGHTS} A key frame shows how its shot looks; match it. Move the camera only as the text says; "
    "if it says nothing about the camera, keep it still. Sound: no dialogue, no voices, no narration, no singing and "
    "no lip-sync; ambient sound and effects only.")

#: What a frame is for, by type of piece.
_PURPOSE = {
    "still": "Draw this shot as one finished picture.",
    "video": "Draw the one moment that shows this shot best: it is a key frame that guides a video.",
}


def _need(style: str, description: str) -> None:
    if not style.strip():
        raise ValueError("This world has no style yet: write one in World settings.")
    if not description.strip():
        raise ValueError("There is nothing to draw yet: describe it first.")


def _image(description: str, style: str, layout: list[str], references: str | None) -> str:
    _need(style, description)
    parts = [description.strip(), style.strip(), " ".join(layout)]
    return "\n\n".join(parts + ([_REFERENCES[references]] if references else []))


def _light(style: str, light: str) -> str:
    return _LINES_ONLY if style.strip() == STYLES["ligne_claire_lineart"] else light


def asset_prompt(kind: str, asset: dict, variation: str, change: str, style: str, *, anchored: bool,
                 references: bool) -> str:
    """One variation of an asset. ``anchored``: its first reference is the asset's preferred image, the design to keep;
    otherwise it is drawn from the description, and references only inspire it."""
    subject = asset["description"].strip() or asset["name"].replace("_", " ")
    if anchored:
        description = f'{subject}\n\nVariation "{variation}": {change.strip() or variation.replace("_", " ")}'
        clause = "location_variation" if kind == "location" else "variation"
    else:
        description, clause = f"{subject}\n\n{change}", kind if references else None
    layout = {"character": [_CHARACTER], "object": [_OBJECT], "location": [
        _LOCATION, _SAME_PANORAMA if anchored else _PANORAMA, _light(style, _LOCATION_LIGHT), _LOCATION_END]}[kind]
    return _image(description, style, layout, clause)


def frame_prompt(scene: dict, shot: dict, cast: list[str], labels: list[str], piece_type: str, style: str) -> str:
    """One shot's frame: its scene's heading, its action, who and what is in it (``cast``) and what each reference
    image shows. The scene's summary is left out: it would pull the picture away from this shot."""
    lines = [scene["heading"], shot["action"], _PURPOSE[piece_type]]
    if cast:
        lines += ["In this shot:", *(f"- {line}" for line in cast)]
    if labels:
        lines += ["\nReference images, in order:", *(f"{n}. {label}" for n, label in enumerate(labels, 1))]
    return _image("\n".join(line for line in lines if line.strip()), style,
                  [_FRAME, _light(style, _FRAME_LIGHT), _FRAME_END], "frame" if labels else None)


def clip_prompt(text: str, labels: list[str], style: str) -> str:
    """One clip's video: which reference image is which, what happens (``text``), the style, how to film it."""
    _need(style, text)
    images = ["Reference images, in order:\n" + "\n".join(f"Image {n}: {label}" for n, label in enumerate(labels, 1))]
    return "\n\n".join((images if labels else []) + [text.strip(), f"Style: {style.strip()}", _VIDEO])
