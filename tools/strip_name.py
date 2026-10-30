"""Remove a separate team-name text block (under the emblem) from a logo PNG, keeping only the emblem.
Usage: python3 tools/strip_name.py logo.png [more.png ...]     (edits in place; a *.orig.png backup is NOT made - use git)
It looks for a clear empty band between the top part and a lower block; the lower block is dropped only if it is
shorter than 40% of the image. Logos whose text is part of the emblem (no empty band) are left alone.
Also shrinks the image to at most 800px and trims transparent margins.
"""
import sys
import numpy as np
from PIL import Image


def strip(path: str) -> str:
    im = Image.open(path).convert("RGBA")
    a = np.asarray(im)[..., 3] > 40
    rows = a.any(1)
    runs, st = [], None
    for y, v in enumerate(rows):
        if v and st is None:
            st = y
        if not v and st is not None:
            runs.append((st, y)); st = None
    if st is not None:
        runs.append((st, len(rows)))
    note = "kept"
    if len(runs) > 1:
        total = runs[-1][1] - runs[0][0]
        top = runs[0]
        rest = runs[-1][1] - runs[1][0]
        gap = runs[1][0] - top[1]
        if rest < 0.4 * total and gap >= 0.02 * total:
            im = im.crop((0, top[0], im.width, top[1]))
            note = "name removed"
    bb = Image.fromarray((np.asarray(im)[..., 3] > 10).astype("uint8") * 255).getbbox()
    if bb:
        im = im.crop(bb)
    im.thumbnail((800, 800), Image.LANCZOS)
    im.save(path)
    return note


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, strip(p))
