"""Package CityNav as a standalone offline HTML entry point."""
from base64 import b64encode
from pathlib import Path
import json
import mimetypes
import re

ROOT = Path(__file__).resolve().parent
IMPORT = re.compile(r"""((?:from\s+|import\()['"])\./([\w-]+)\.mjs(['"])""")


def data_url(path, media_type=None, contents=None):
    content = path.read_bytes() if contents is None else contents
    media_type = media_type or mimetypes.guess_type(path.name)[0]
    return f"data:{media_type};base64,{b64encode(content).decode()}"


def write_entry(name, html):
    for path in (name, f"dist/{name}"):
        output = ROOT / path
        output.parent.mkdir(exist_ok=True)
        output.write_text(html, encoding="utf-8")
        print(f"{path} ({output.stat().st_size:,} bytes)")


def bundle():
    modules = {}
    for source in sorted((ROOT / "src").glob("*.mjs")):
        code = IMPORT.sub(r"\1@citynav/\2\3", source.read_text(encoding="utf-8"))
        modules[f"@citynav/{source.stem}"] = data_url(source, "text/javascript", code.encode())
    html = (ROOT / "src" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "style.css").read_text(encoding="utf-8")
    html = html.replace('<body data-source>', '<body>')
    html = html.replace('<link rel="stylesheet" href="../style.css">', f"<style>\n{css}</style>")
    html = html.replace('import("./app.mjs")', 'import("@citynav/app")')
    # Keep source/derivative attribution and the social-force license with both
    # copies of the standalone HTML, including when users copy it out of this repo.
    notices = [(ROOT / "assets/visual/licenses" / name).read_text()
               for name in ("lightsfm-BSD-3-Clause.txt", "CARLA-MIT.txt")]
    notices.append("Native navigation data derived from CARLA 1.0 Town10HD_Opt. "
                   "CARLA Simulator, CVC/UAB. CARLA-specific assets: CC-BY. "
                   "https://github.com/carla-simulator/carla/blob/ue58-dev/README.md#licenses. "
                   "CityNav transforms coordinates and extracts navigation regions/routes.")
    html = html.replace("</html>", "<!-- Third-party notices\n" + "\n\n".join(notices) + "\n-->\n</html>")

    def linked_html(page, imports):
        return page.replace(
            "<!-- MODULE_IMPORT_MAP -->",
            '<script type="importmap">' + json.dumps({"imports": imports}) + '</script>',
        )

    def embed(page, marker, element_id, assets):
        return page.replace(
            marker,
            f'<script type="application/json" id="{element_id}">' + json.dumps(assets) + '</script>',
        )

    textures = {
        name: data_url(ROOT / "assets" / name)
        for name in ("surfaces.webp", "surface-relief.webp", "leaves.webp", "sky.jpg")
    }
    city = embed(html, "<!-- CITY_TEXTURES -->", "city-textures", textures)
    write_entry("index.html", linked_html(city, modules))

if __name__ == "__main__":
    bundle()
