"""Translate the staff-position reader's pitches to the target clef."""


def sounding_tokens(tokens, clef):
    if clef == "treble":
        return tokens
    offsets = {"bass": -12, "alto": -6, "tenor": -8}
    if clef not in offsets:
        raise ValueError("Choose a supported clef before reading the notes.")
    result = []
    for token in tokens:
        if token == "|" or token.startswith("R:"):
            result.append(token)
            continue
        pitch, duration = token.split(":")
        # The bottom staff line reads E4 in treble, G2 in bass, F3 in alto,
        # and D3 in tenor. Printed accidentals stay with their staff position.
        letters = "CDEFGAB"
        step = 7 * int(pitch[-1]) + letters.index(pitch[0]) + offsets[clef]
        octave, letter = divmod(step, 7)
        result.append(f"{letters[letter]}{pitch[1:-1]}{octave}:{duration}")
    return result


def melody_image(image, marks):
    """Repair confident accessory glyph boxes on the melody input only."""
    from PIL import Image
    import numpy as np
    # The familiar treble clef is part of the CTC backbone's training domain.
    boxes = [mark["box"] for mark in marks if mark["confidence"] >= .80
             and not (mark["kind"] == "clef" and mark["value"] == "treble")]
    if not boxes:
        return image
    pixels = np.array(image.convert("L"), copy=True)
    height, width = pixels.shape
    for box in boxes:
        left, top, right, bottom = (round(value * extent) for value, extent in
                                    zip(box, (width, height, width, height)))
        if left >= right or top >= bottom:
            continue
        # The neighboring strips supply the local paper shade and horizontal
        # staff lines. Preserve the source crop unchanged for review and training.
        sides = np.concatenate((pixels[top:bottom, max(0, left-14):left],
                                pixels[top:bottom, right:min(width,right+14)]), axis=1)
        if sides.shape[1]:
            pixels[top:bottom, left:right] = np.percentile(sides,65,axis=1)[:,None]
    return Image.fromarray(pixels)


def exclude_header_ink(tokens, centers, marks):
    """The melody head can call an unfamiliar time signature a note. Both heads see the same pixels."""
    if len(centers) != len(tokens):
        return tokens, centers
    # A clef or meter occupies the staff itself. A chord or fermata belongs
    # above/below a real event at the same x and must never suppress that event.
    intervals = [(m["box"][0], m["box"][2]) for m in marks if
                 m["kind"] in ("clef", "meter") and m["confidence"] >= 0.80 and m["x"] < 0.35]
    kept = [(token,x) for token,x in zip(tokens,centers) if not any(a <= x <= b for a,b in intervals)]
    return [t for t,_ in kept], [x for _,x in kept]


def prefer_marked_melody(marks):
    """Route a bundled reader using visual evidence available before melody recognition."""
    # Use the same confidence boundary as accessory-ink repair. The original CTC has
    # already seen the common meters below; a plain treble header need not switch models.
    familiar_meters = {"2/4", "3/4", "4/4", "3/8", "6/8"}
    return any(mark["confidence"] >= .80 and (
        mark["kind"] in {"chord", "fermata"} or
        (mark["kind"] == "clef" and mark["value"] != "treble") or
        (mark["kind"] == "meter" and mark["value"] not in familiar_meters))
        for mark in marks)
