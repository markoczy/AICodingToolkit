"""
The web board's optional branding: images in the `brand/` folder next to board.json, used only when they exist.

    mark.svg | mark.png | mark.webp          the image before the title in the header (24 x 24)
    favicon.ico, favicon.svg, favicon.png    the browser tab's icons, every one that exists (default: the mark)
    background.webp | background.jpg | background.jpeg | background.png
                                             art fixed behind every page; next to a background.webp, a
                                             background.jpg (or .jpeg, .png) is the fallback for browsers without WebP

Nothing is configured: the folder is read on every page, so a file dropped in shows on the next reload. Without
the folder, or with other file names in it, the board keeps its plain look. Only these names are ever served
(at /brand/<name>).
"""
import os

from markupsafe import Markup

from ..config import BOARD_DIR

BRAND_DIR = os.path.join(BOARD_DIR, "brand")

IMAGE_TYPES = {".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg",
               ".jpeg": "image/jpeg", ".ico": "image/x-icon"}
MARKS = ("mark.svg", "mark.png", "mark.webp")
FAVICONS = ("favicon.ico", "favicon.svg", "favicon.png")
BACKGROUNDS = ("background.webp", "background.jpg", "background.jpeg", "background.png")
NAMES = frozenset(MARKS + FAVICONS + BACKGROUNDS)


def mimetype(name: str) -> str:
    return IMAGE_TYPES[os.path.splitext(name)[1]]


def find_brand(folder: str = BRAND_DIR) -> dict:
    """
    The brand images that exist in `folder`: {"mark": name | None, "favicons": [names], "background": name | None,
    "background_fallback": name | None, "versions": {name: mtime}}. A name is one of NAMES, as written there
    (lower case).
    """
    try:
        present = {name for name in os.listdir(folder) if name in NAMES and os.path.isfile(os.path.join(folder, name))}
    except OSError:
        present = set()

    def first(names):
        return next((name for name in names if name in present), None)

    mark = first(MARKS)
    background = first(BACKGROUNDS)
    fallback = first(BACKGROUNDS[1:]) if background == "background.webp" else None
    favicons = [name for name in FAVICONS if name in present] or ([mark] if mark else [])
    used = [name for name in [mark, background, fallback, *favicons] if name]
    versions = {}
    for name in used:
        try:
            versions[name] = int(os.path.getmtime(os.path.join(folder, name)))
        except OSError:
            versions[name] = 0
    return {"mark": mark, "favicons": favicons, "background": background, "background_fallback": fallback,
            "versions": versions}


def art_css(background: str | None, fallback: str | None = None, fallback_type: str = "image/jpeg") -> Markup:
    """
    The inline style that puts the background art on body.tb-art, from the URLs of this board's own /brand/
    files: the fallback first, then the WebP for browsers that take it.
    """
    if not background:
        return Markup("")
    rules = [f'.tb-art::before {{ background-image: url("{fallback or background}"); }}']
    if fallback:
        rules.append(f'.tb-art::before {{ background-image: image-set(url("{background}") type("image/webp"), '
                     f'url("{fallback}") type("{fallback_type}")); }}')
    return Markup("\n".join(rules))
