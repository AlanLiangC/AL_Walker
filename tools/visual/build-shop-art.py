"""Typeset the original street signs and back-wall elevations in the Eden browser.

Each atlas cell maps to one storefront. All shelves, trim and lights in front
of the back wall are separate geometry. No external fonts or network requests.
"""

from pathlib import Path
import random

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2] / "assets/visual/urban-kit"
SHOPS = (
    ("MARINA", "COFFEE ROASTERS", "12383b", "f5dfa2"),
    ("CITY BOOKS", "ART  +  DESIGN", "182c45", "f5ebd0"),
    ("ORCHARD", "FRESH MARKET", "364523", "ffe3a4"),
    ("PORTO", "PANE  •  PASTA", "872f1e", "ffe4b6"),
    ("WAVE", "SURF  &  SUPPLY", "0c4e62", "fff1c7"),
    ("EAST SIDE", "RECORDS", "302638", "f9bc68"),
    ("CAMELLIA", "FLOWER STUDIO", "1a4641", "ffd8b3"),
    ("SOL", "BAKERY", "a55527", "fff1b8"),
    ("LOOP", "BICYCLE WORKS", "1c3039", "e4f7f1"),
    ("ATELIER", "PRINT  •  PAPER", "dcbf92", "30261f"),
    (" JUNIPER ", "TEA HOUSE", "274a32", "f3debf"),
    ("LANE 8", "NOODLE BAR", "731b1b", "ffdea1"),
    ("NORTH", "OUTDOOR GOODS", "142c39", "e5bd75"),
    ("FIELD", "ARCHITECTS", "e6e0ce", "151f23"),
    ("PANTRY", "GROCER  •  DELI", "543128", "ffdfc4"),
    ("LANTERN", "NIGHT KITCHEN", "832314", "ffcf91"),
)


PUBLIC = (
    ("UNION", "CENTRAL STATION", "1c4a54", "fff6d3"),
    ("STUDIO 9", "OFFICES", "182a38", "e3d7bd"),
    ("HEALTH", "MEDICAL CENTRE", "136567", "ebfffd"),
    ("SCIENCE", "COLLEGE", "703329", "ffdfac"),
    ("LIBRARY", "READING ROOM", "394930", "f8e5ba"),
    ("DOCK 5", "RECEIVING", "c77724", "27201a"),
    ("DEPOT", "LOGISTICS", "394454", "ffffff"),
    ("ACADEMY", "MAIN HALL", "233c54", "f8eed2"),
)


def rect(x, y, w, h, color, r=0):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="#{color}"/>'


def text(x, y, message, color, size, weight=700, serif=False, gap=2):
    face = "DejaVu Serif" if serif else "DejaVu Sans"
    return (
        f'<text x="{x}" y="{y}" font-family="{face}" font-size="{size}" font-weight="{weight}" '
        f'fill="#{color}" text-anchor="middle" letter-spacing="{gap}">{message.replace("&", "&amp;")}</text>'
    )


def fascia(i, title, sub, bg, fg):
    art = rect(0, 0, 768, 160, bg)
    art += "".join(rect(24, y, 720, 2, fg) for y in (14, 144))
    art += text(384, 93, title, fg, 76 if len(title) < 8 else 63, 700, i % 3 == 0, 6)
    art += text(384, 128, sub, fg, 21, 500, False, 6)
    for x in (78, 690):
        art += f'<g transform="translate({x},80)" stroke="#{fg}" fill="none" stroke-width="4">'
        if i % 4 == 0:
            art += "".join(
                f'<path d="M-32 {y}q8 -12 16 0t16 0t16 0t16 0"/>' for y in (-14, 0, 14)
            )
        elif i % 4 == 1:
            art += '<path d="M0 22L-30 10V-24L0 -12L30 -24V10Z M0 -12V22"/>'
        else:
            art += "".join(
                f'<ellipse cy="-13" rx="7" ry="14" transform="rotate({j * 360 / (6 + i % 3)})"/>'
                for j in range(6 + i % 3)
            )
        art += "</g>"
    return art


def elevation(i, title, sub, bg, fg):
    rng = random.Random(i)
    art = rect(0, 0, 512, 512, "261914")
    palette = [
        "84533d",
        "c99d61",
        "b88754",
        "583b25",
        "613224",
        "925336",
        "846044",
        "3d2f24",
    ]
    for x in range(0, 512, 16):
        art += rect(x, 0, 15, 512, rng.choice(["66402d", "6c4730", "79533a", "60402c"]))
    for col in range(3):
        x = 12 + col * 166
        art += rect(x, 24, 156, 482, "281a14")
        if col == 1 and i % 4 != 1:
            art += rect(x + 5, 30, 146, 248, bg)
            art += text(x + 78, 72, title.strip(), fg, 16)
            art += text(x + 78, 91, sub, fg, 8, 500, gap=1)
            for y in range(112, 250, 19):
                art += rect(x + 20, y, rng.randrange(53, 98), 2, fg)
                art += rect(x + 122, y, 13, 2, fg)
        for y in range(98, 499, 82):
            if col == 1 and y < 300 and i % 4 != 1:
                continue
            t = x + 7
            while t < x + 139:
                w = rng.randint(5, 14) if i % 4 == 1 else rng.randint(12, 23)
                h = rng.randrange(33, 66)
                if t + w > x + 152:
                    break
                tone = rng.choice(palette + [bg, fg, "263633", "694038", "3d4b44"])
                if i % 4 == 1:
                    art += rect(t, y - h, w, h, tone) + rect(
                        t + 1, y - h + 5, w - 2, 2, "cca76e"
                    )
                else:
                    art += rect(t + w * 0.33, y - h, w * 0.34, 22, tone, 1)
                    art += rect(t, y - h + 14, w, h - 14, tone, 4)
                    art += rect(
                        t + 1,
                        y - h + 19,
                        w - 2,
                        h * 0.40,
                        rng.choice(["c7ad7a", "5f3621", "a87843"]),
                    )
                    art += rect(t + 2, y - h + 15, 2, h - 20, "b59d6e")
                t += w + 2
            art += rect(x, y, 156, 7, "865336") + rect(x + 3, y + 7, 150, 2, "ffd698")
    art += rect(0, 0, 512, 512, "000000").replace("/>", ' style="fill:url(#shade)"/>')
    return art


def build():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page()
        for name, draw, w, h in [
            ("marquees", fascia, 768, 160),
            ("backwalls", elevation, 512, 512),
        ]:
            items = SHOPS + PUBLIC if draw is fascia else SHOPS
            rows = len(items) // 4
            data = "".join(
                f'<g transform="translate({i % 4 * w},{i // 4 * h})">{draw(i, *args)}</g>'
                for i, args in enumerate(items)
            )
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{w * 4}" height="{h * rows}">'
                '<defs><radialGradient id="shade"><stop offset="0" stop-opacity="0"/>'
                '<stop offset="1" stop-opacity=".5"/></radialGradient></defs>'
                + data
                + "</svg>"
            )
            page.set_viewport_size({"width": w * 4, "height": h * rows})
            page.set_content("<style>body{margin:0}svg{display:block}</style>" + svg)
            page.screenshot(path=ROOT / f"{name}.png")
        browser.close()


if __name__ == "__main__":
    build()
