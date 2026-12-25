"""Step 15 acceptance tests: Triana mark, embedded brand fonts, one icon set (SPEC section 19).

Static checks of the page file (as served by `app` at `/` and as written by `dashboard`) and of
the repository files. No browser. The page is read with the standard-library HTML parser; CSS
and script are read with regular expressions, which is as far as a static check can go.
"""

from __future__ import annotations

import base64
import re
import subprocess
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from conftest import cli, make_task, seed_tasks
from step12_support import App

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "triana_evals"
FONT_DIR = PACKAGE / "assets" / "fonts"
FAMILIES = ("Manrope", "Hanken Grotesk", "JetBrains Mono")
OLD_FIRST = ("DIN Alternate", "Avenir Next", "SF Mono")
ICON_VIEW_BOX = "0 0 256 256"
FONT_PREFIXES = ("data:font/woff2;base64,", "data:application/font-woff2;base64,")
GLYPHS = "←→›‹▸▾▴✕×↑↓⇄↻✓"
EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b50\u2b55\ufe0f\u200d]")
VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
    "source", "track", "wbr",
}  # fmt: skip


class Page(HTMLParser):
    """Static markup facts: svgs, links, style and script text, visible text, brand block."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[dict[str, Any]] = []
        self.svgs: list[dict[str, Any]] = []
        self.links: list[dict[str, str | None]] = []
        self.styles: list[str] = []
        self.scripts: list[str] = []
        self.inline_styles: list[str] = []
        self.attr_values: list[str] = []
        self.visible: list[str] = []
        self.brand: list[dict[str, Any]] = []
        self.mark_count = 0
        self._raw: list[str] | None = None
        self._raw_kind = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        found = {k: (v if v is not None else "") for k, v in attrs}
        self.inline_styles += [found["style"]] if "style" in found else []
        self.attr_values += list(found.values())
        if tag == "link":
            self.links.append(dict(found))
        if tag in ("style", "script") and found.get("type") != "application/json":
            self._raw, self._raw_kind = [], tag
        node: dict[str, Any] = {"tag": tag, "attrs": found, "text": [], "svg": None}
        if tag == "svg":
            inside_mark = any(n["attrs"].get("id") == "brand-mark" for n in self.stack)
            node["svg"] = {"attrs": found, "marks": [], "inside_mark": inside_mark}
            self.svgs.append(node["svg"])
            if found.get("id") == "brand-mark":
                self.mark_count += 1
        for open_node in self.stack:
            if open_node["svg"] is not None:
                open_node["svg"]["marks"] += list(found.values())
        if node["svg"] is not None:
            node["svg"]["marks"] += list(found.values())
        if found.get("id") == "brand-mark":
            self.brand.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        if self._raw is not None and tag == self._raw_kind:
            (self.styles if tag == "style" else self.scripts).append("".join(self._raw))
            self._raw = None
        for at in range(len(self.stack) - 1, -1, -1):
            if self.stack[at]["tag"] == tag:
                done = self.stack[at:]
                del self.stack[at:]
                del done
                return

    def handle_data(self, data: str) -> None:
        if self._raw is not None:
            self._raw.append(data)
            return
        self.visible.append(data)
        for node in self.stack:
            node["text"].append(data)


def parse(text: str) -> Page:
    page = Page()
    page.feed(text)
    page.close()
    return page


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    base = tmp_path_factory.mktemp("brand")
    suite = base / "suite"
    work = base / "work"
    suite.mkdir()
    work.mkdir()
    seed_tasks(suite, work, make_task("t1"))
    out = base / "page.html"
    r = cli("dashboard", "--set", f"zzagent/Brand={suite}", "--out", out)
    assert r.returncode == 0, r.stderr
    with App("--set", f"zzagent/Brand={suite}") as app:
        served = app.get("/").text
    return {"served": served, "file": out.read_text(encoding="utf-8")}


@pytest.fixture(scope="module", params=["served", "file"])
def page(request: pytest.FixtureRequest, built: dict[str, str]) -> tuple[str, Page]:
    text = built[request.param]
    return text, parse(text)


def css_of(page: tuple[str, Page]) -> str:
    """All CSS: style elements and inline style attributes."""
    return "\n".join([*page[1].styles, *page[1].inline_styles])


def script_of(page: tuple[str, Page]) -> str:
    return "\n".join(page[1].scripts)


def unescape_js(text: str) -> str:
    """Decode `\\uXXXX` and `\\u{X}` escapes so a glyph written as an escape is still seen."""
    text = re.sub(r"\\u\{([0-9a-fA-F]+)\}", lambda m: chr(int(m.group(1), 16)), text)
    return re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)


# ------------------------------------------------------------ 19.1 mark


def test_exactly_one_brand_mark_that_is_an_svg(page: tuple[str, Page]) -> None:
    text, parsed = page
    assert text.count('id="brand-mark"') == 1
    assert parsed.mark_count == 1
    assert [n["tag"] for n in parsed.brand] == ["svg"]


def test_the_brand_mark_takes_the_text_colour(page: tuple[str, Page]) -> None:
    mark = next(s for s in page[1].svgs if s["attrs"].get("id") == "brand-mark")
    assert any(v.strip().lower() == "currentcolor" for v in mark["marks"])


def test_the_brand_block_shows_triana_and_evals(page: tuple[str, Page]) -> None:
    """The visible text right after the mark holds the wordmark, then the smaller `Evals`."""
    text = page[0]
    start = text.index('id="brand-mark"')
    after = re.sub(r"<svg\b.*?</svg>", " ", text[start - 200 :], count=1, flags=re.DOTALL)
    window = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", after[:4000]))
    assert "Triana" in window
    assert "Evals" in window
    assert window.index("Triana") < window.index("Evals")


def test_the_page_icon_is_the_mark_as_an_svg_data_uri(page: tuple[str, Page]) -> None:
    icons = [link for link in page[1].links if "icon" in (link.get("rel") or "").lower().split()]
    assert len(icons) == 1
    href = icons[0].get("href") or ""
    assert href.startswith("data:image/svg+xml")


def test_the_icon_data_uri_decodes_to_a_real_svg_without_a_literal_url(
    page: tuple[str, Page],
) -> None:
    href = next(
        (link.get("href") or "") for link in page[1].links if "icon" in (link.get("rel") or "")
    )
    head, _, payload = href.partition(",")
    decoded = (
        base64.b64decode(payload).decode("utf-8") if head.endswith(";base64") else unquote(payload)
    )
    assert "<svg" in decoded
    assert re.search(r"""xmlns\s*=\s*["']http://www\.w3\.org/2000/svg["']""", decoded)
    assert "http://" not in href
    assert "https://" not in href


# ------------------------------------------------------------ 19.2 fonts


def font_faces(page: tuple[str, Page]) -> list[dict[str, str]]:
    faces = []
    for body in re.findall(r"@font-face\s*\{([^}]*)\}", css_of(page)):
        family = re.search(r"font-family\s*:\s*([^;]+);?", body)
        srcs = re.findall(r"url\(\s*[\"']?([^)\"']+)", body)
        faces.append(
            {
                "family": family.group(1).strip().strip("\"'") if family else "",
                "src": srcs[0] if srcs else "",
                "body": body,
            }
        )
    return faces


def test_font_faces_cover_exactly_the_three_brand_families(page: tuple[str, Page]) -> None:
    assert {f["family"] for f in font_faces(page)} == set(FAMILIES)


def test_every_font_face_is_an_embedded_woff2(page: tuple[str, Page]) -> None:
    faces = font_faces(page)
    assert faces
    for face in faces:
        assert face["src"].startswith(FONT_PREFIXES), face["family"]
        raw = base64.b64decode(face["src"].split(",", 1)[1], validate=True)
        assert raw[:4] == b"wOF2", face["family"]


def test_the_css_loads_nothing_but_data_uris(page: tuple[str, Page]) -> None:
    for target in re.findall(r"url\(\s*[\"']?([^)\"']*)", css_of(page)):
        assert target.startswith(("data:", "#")), target[:40]
    assert "@import" not in css_of(page)


def declared_stacks(page: tuple[str, Page]) -> list[tuple[str, str]]:
    """(where, family list) for every font-family declaration, font-family custom property,
    font shorthand and font-family attribute or script style, with `var()` resolved."""
    css = re.sub(r"@font-face\s*\{[^}]*\}", "", css_of(page))
    everything = "\n".join([css, script_of(page), "\n".join(page[1].attr_values)])
    custom = dict(re.findall(r"(--font-[\w-]+)\s*:\s*([^;}]+)", css))
    found: list[tuple[str, str]] = []
    for value in re.findall(r"(?<![\w-])font-family[\"']?\s*[:=]\s*[\"']?([^;}\"]+)", everything):
        found.append(("font-family", value.strip()))
    found += [(name, value.strip()) for name, value in custom.items()]
    for value in re.findall(r"(?<![\w-])font\s*:\s*([^;}]+)", css):
        sized = re.search(r"\d(?:px|rem|em|pt|%)(?:/[\d.]+(?:px|rem|em|%)?)?\s+(.+)$", value)
        if sized and "var(" not in sized.group(1):
            found.append(("font", sized.group(1).strip()))
        elif "var(" in value:
            found.append(("font", re.search(r"var\([^)]*\)", value).group(0)))  # type: ignore[union-attr]
    resolved: list[tuple[str, str]] = []
    for where, value in found:
        var = re.fullmatch(r"var\(\s*(--[\w-]+)\s*(?:,[^)]*)?\)", value)
        if var:
            assert var.group(1) in custom, f"{where}: {value} is not defined"
            value = custom[var.group(1)].strip()
        resolved.append((where, value))
    return resolved


def families_of(value: str) -> list[str]:
    return [p.strip().strip("\"'").strip() for p in re.split(r",(?![^(]*\))", value) if p.strip()]


def test_font_declarations_exist(page: tuple[str, Page]) -> None:
    assert len(declared_stacks(page)) >= 3


def test_every_font_stack_starts_with_a_brand_family_and_has_a_fallback(
    page: tuple[str, Page],
) -> None:
    for where, value in declared_stacks(page):
        names = families_of(value)
        if names == ["inherit"]:
            continue
        assert names[0] in FAMILIES, (where, value)
        assert len(names) >= 2, (where, value)


def test_the_previous_first_choice_families_lead_nowhere(page: tuple[str, Page]) -> None:
    for where, value in declared_stacks(page):
        assert families_of(value)[0] not in OLD_FIRST, (where, value)


def test_each_brand_family_is_used_as_a_first_choice_somewhere(page: tuple[str, Page]) -> None:
    firsts = {families_of(value)[0] for _, value in declared_stacks(page)}
    assert set(FAMILIES) <= firsts


def test_numbers_use_tabular_figures(page: tuple[str, Page]) -> None:
    assert "tabular-nums" in css_of(page)


def test_the_page_stays_under_one_megabyte(page: tuple[str, Page]) -> None:
    assert len(page[0].encode("utf-8")) < 1_000_000


# ------------------------------------------------------------ 19.3 icons


def icons(page: tuple[str, Page]) -> list[dict[str, Any]]:
    return [
        s for s in page[1].svgs if s["attrs"].get("id") != "brand-mark" and not s["inside_mark"]
    ]


def test_the_page_has_static_icons(page: tuple[str, Page]) -> None:
    assert len(icons(page)) >= 5


def test_every_static_icon_is_a_256_view_box_with_current_colour_fill(
    page: tuple[str, Page],
) -> None:
    for svg in icons(page):
        assert svg["attrs"].get("viewbox") == ICON_VIEW_BOX, svg["attrs"]
        assert svg["attrs"].get("fill") == "currentColor", svg["attrs"]


def test_every_whole_view_box_value_in_the_script_is_the_icon_one(page: tuple[str, Page]) -> None:
    """The rule (SPEC 19.6): a view box written in the script as a complete literal of four
    numbers must be `0 0 256 256`. A view box built from numbers at run time (the charts:
    `"0 0 " + W + " " + H`) is not a complete literal and is not caught."""
    script = unescape_js(script_of(page))
    four = r"-?[\d.]+(?:\s+-?[\d.]+){3}"
    literals = re.findall(rf"""viewBox[\"']?\s*[:,=]\s*\\?[\"']({four})\\?[\"']""", script)
    literals += re.findall(rf"""viewBox=\\?[\"']({four})""", script)
    for value in literals:
        assert value.strip() == ICON_VIEW_BOX, value


def test_every_view_box_in_the_file_is_the_mark_or_the_icon_one_or_built_at_run_time(
    page: tuple[str, Page],
) -> None:
    mark = next(s for s in page[1].svgs if s["attrs"].get("id") == "brand-mark")
    assert mark["attrs"].get("viewbox"), "the brand mark has no view box"
    allowed = {ICON_VIEW_BOX, mark["attrs"]["viewbox"]}
    for svg in page[1].svgs:
        assert svg["attrs"].get("viewbox") in allowed, svg["attrs"]


def test_the_view_box_lookup_catches_a_wrong_or_missing_view_box() -> None:
    """Self-check: the parser lowercases attribute names, so the lookup key is `viewbox`."""
    good = parse('<svg viewBox="0 0 256 256" fill="currentColor"></svg>')
    wrong = parse('<svg viewBox="0 0 16 16" fill="currentColor"></svg>')
    missing = parse('<svg fill="currentColor"></svg>')
    assert good.svgs[0]["attrs"].get("viewbox") == ICON_VIEW_BOX
    assert wrong.svgs[0]["attrs"].get("viewbox") != ICON_VIEW_BOX
    assert missing.svgs[0]["attrs"].get("viewbox") is None
    assert wrong.svgs[0]["attrs"].get("viewbox") not in {ICON_VIEW_BOX, "0 0 24 24"}


def test_no_arrow_or_symbol_glyph_stands_in_for_an_icon(page: tuple[str, Page]) -> None:
    where = {
        "visible text": "".join(page[1].visible),
        "script": unescape_js(script_of(page)),
        "css": unescape_js(css_of(page)),
        "attributes": "\n".join(page[1].attr_values),
    }
    for name, text in where.items():
        for glyph in GLYPHS:
            assert glyph not in text, (name, glyph)


def test_no_glyph_is_written_as_a_css_escape(page: tuple[str, Page]) -> None:
    codes = "2190|2192|203a|2039|25b8|25be|25b4|2715|d7|2191|2193|21c4|21bb|2713"
    assert not re.search(rf"\\0*(?:{codes})(?![0-9a-fA-F])", css_of(page), re.IGNORECASE)


def test_no_emoji(page: tuple[str, Page]) -> None:
    where = {
        "visible text": "".join(page[1].visible),
        "script": unescape_js(script_of(page)),
        "css": unescape_js(css_of(page)),
        "attributes": "\n".join(page[1].attr_values),
    }
    for name, text in where.items():
        assert not EMOJI.search(text), name


def test_an_icon_beside_a_label_is_hidden_from_assistive_technology(page: tuple[str, Page]) -> None:
    for svg in icons(page):
        attrs = svg["attrs"]
        hidden = attrs.get("aria-hidden") == "true"
        named = bool(attrs.get("aria-label")) or attrs.get("role") == "img"
        assert hidden or named, attrs


# ------------------------------------------------------------ 19.4 licences and files


def test_the_notices_file_names_the_families_licences_and_sources() -> None:
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for name in (*FAMILIES, "Phosphor", "MIT"):
        assert name in notices, name
    assert re.search(r"SIL Open Font Licen[cs]e", notices, re.IGNORECASE)
    assert "PREAMBLE" in notices
    assert "Permission is hereby granted" in notices
    assert notices.count("https://") >= 4


def normal(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def test_there_is_a_font_file_for_each_family() -> None:
    files = sorted(FONT_DIR.glob("*.woff2"))
    for family in FAMILIES:
        assert [f for f in files if normal(family) in normal(f.stem)], family


def test_a_note_or_script_says_how_the_data_uris_were_made() -> None:
    notes = [
        p
        for p in (PACKAGE / "assets").rglob("*")
        if p.is_file() and p.suffix.lower() in {".md", ".py", ".sh", ".txt"}
    ]
    assert notes


def test_each_embedded_font_is_byte_for_byte_one_of_the_files(page: tuple[str, Page]) -> None:
    files = {f: f.read_bytes() for f in FONT_DIR.glob("*.woff2")}
    assert files
    for face in font_faces(page):
        raw = base64.b64decode(face["src"].split(",", 1)[1])
        owners = [f for f, data in files.items() if data == raw]
        assert owners, face["family"]
        assert any(normal(face["family"]) in normal(f.stem) for f in owners), face["family"]


def test_the_wheel_ships_the_page_and_the_fonts(tmp_path: Path) -> None:
    done = subprocess.run(
        ["uv", "build", "--wheel", "--offline", "--out-dir", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    wheel = next(tmp_path.glob("*.whl"))
    names = zipfile.ZipFile(wheel).namelist()
    assert "triana_evals/dashboard.html" in names
    shipped = [
        n for n in names if n.startswith("triana_evals/assets/fonts/") and n.endswith(".woff2")
    ]
    for family in FAMILIES:
        assert [n for n in shipped if normal(family) in normal(Path(n).stem)], family


# ------------------------------------------------------------ 19.5 kept rules


def test_the_page_still_makes_no_network_reference(page: tuple[str, Page]) -> None:
    text = page[0]
    assert "http://" not in text
    assert "https://" not in text
    assert not re.search(r"<script[^>]*\bsrc\s*=", text, re.IGNORECASE)
    assert not [
        link for link in page[1].links if "icon" not in (link.get("rel") or "").lower().split()
    ]


def test_fetched_text_is_still_never_put_on_the_page_as_markup(page: tuple[str, Page]) -> None:
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in page[0], sink


def test_ids_are_still_present_exactly_once(page: tuple[str, Page]) -> None:
    ids = re.findall(
        r'\bid="([^"]+)"', "".join(re.split(r"<script\b.*?</script>", page[0], flags=re.DOTALL))
    )
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    assert not repeated
    for name in ("summary", "time", "run-page", "trial-detail", "run-tasks", "brand-mark"):
        assert name in ids, name


def test_the_wording_rule_still_holds_on_the_static_text(page: tuple[str, Page]) -> None:
    visible = "".join(page[1].visible).lower()
    for phrase in ("set version", "split"):
        assert phrase not in visible
    for phrase in ("suite", "eval run", "grader"):
        assert phrase in visible


def test_python_still_finds_the_page_resource() -> None:
    code = (
        "import importlib.resources as r;"
        "print(len(r.files('triana_evals').joinpath('dashboard.html').read_text('utf-8')))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and int(done.stdout) > 1000


# ------------------------------------------------------------ 19.7 palette

BRAND_COLOURS = {
    "canvas": "#f2f4e9", "card": "#fdfdfb", "secondary surface": "#f6f7f0",
    "ink": "#0b0c08", "ink 2": "#3a3b37", "ink 3": "#686965", "ink 4": "#92938f",
    "hairline 1": "#e1e2dc", "hairline 2": "#cfd0c9", "hairline 3": "#b7b8b0",
    "accent": "#d7f144", "accent strong": "#c3de00", "accent text": "#354b00",
    "pass": "#008039", "pass text": "#006b30", "pass tint": "#cbf4d5", "fail": "#c90f1a", "fail tint": "#ffdfd9",
    "warning": "#a66d00", "warning text": "#855700", "warning tint": "#ffecc9", "dark surface": "#080a05",
    "dark text": "#cdcec9",
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(BRAND_COLOURS))
def test_each_brand_colour_is_used_by_value(page: tuple[str, Page], name: str) -> None:
    assert BRAND_COLOURS[name] in css_of(page).lower(), name


def test_the_dot_grid_is_the_brands(page: tuple[str, Page]) -> None:
    css = css_of(page)
    assert re.search(r"164,\s*167,\s*147,\s*0?\.6", css)
    assert "26px" in css


def hex_channels(value: str) -> tuple[int, int, int]:
    h = value.lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) in (3, 4) else h
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def blue_colours(page: tuple[str, Page]) -> tuple[int, list[str]]:
    """(colours scanned, blue ones). `data:` payloads are left out. The rule (SPEC 19.6): hex and
    rgb()/rgba() are blue when the blue channel exceeds both red and green by more than 24;
    hsl() when the hue is 200 to 290 degrees with saturation of 20% or more; oklch() when the hue
    is 200 to 290 with chroma of 0.04 or more."""
    text = css_of(page) + "\n" + script_of(page)
    text = re.sub(r"data:[^\"')\s]+", "", text)
    scanned = 0
    blue: list[str] = []
    for value in re.findall(r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3,4}\b", text):
        scanned += 1
        r, g, b = hex_channels(value)
        if b - r > 24 and b - g > 24:
            blue.append(value)
    for r, g, b in re.findall(r"rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)", text):
        scanned += 1
        if int(b) - int(r) > 24 and int(b) - int(g) > 24:
            blue.append(f"rgb({r}, {g}, {b})")
    for hue, sat in re.findall(r"hsla?\(\s*([\d.]+)(?:deg)?[,\s]+([\d.]+)%", text):
        scanned += 1
        if 200 <= float(hue) <= 290 and float(sat) >= 20:
            blue.append(f"hsl({hue} {sat}%)")
    for chroma, hue in re.findall(r"oklch\(\s*[\d.%]+\s+([\d.]+)\s+([\d.]+)", text):
        scanned += 1
        if 200 <= float(hue) <= 290 and float(chroma) >= 0.04:
            blue.append(f"oklch({chroma} {hue})")
    return scanned, blue


def test_no_blue_or_indigo_anywhere(page: tuple[str, Page]) -> None:
    scanned, blue = blue_colours(page)
    assert scanned
    assert not blue, blue


def luminance(value: str) -> float:
    parts = [c / 255 for c in hex_channels(value)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(fg: str, bg: str) -> float:
    hi, lo = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


LIGHT_SURFACES = ("#f2f4e9", "#fdfdfb", "#f6f7f0")
CONTRAST_PAIRS = [
    *[(ink, bg) for ink in ("#0b0c08", "#3a3b37", "#686965") for bg in LIGHT_SURFACES],
    ("#006b30", "#cbf4d5"),
    ("#c90f1a", "#ffdfd9"),
    ("#855700", "#ffecc9"),
    ("#cdcec9", "#080a05"),
]


@pytest.mark.parametrize(("fg", "bg"), CONTRAST_PAIRS)
def test_the_brand_text_pairs_reach_4_5_to_1(fg: str, bg: str) -> None:
    """A guard on the spec's claim, on its fixed values (SPEC 19.7)."""
    assert contrast(fg, bg) >= 4.5, f"{fg} on {bg}: {contrast(fg, bg):.2f}"


FAINT = "#92938f"


def is_faint(value: str, custom: dict[str, list[str]], seen: frozenset[str] = frozenset()) -> bool:
    """True when the value is the faint ink, directly, as rgb(), or through custom properties."""
    value = value.strip().lower()
    if value == FAINT or re.fullmatch(r"rgba?\(\s*146[,\s]+147[,\s]+143\b.*\)", value):
        return True
    for name in re.findall(r"var\(\s*(--[\w-]+)", value):
        if name not in seen and any(
            is_faint(v, custom, seen | {name}) for v in custom.get(name, [])
        ):
            return True
    return False


def test_the_faint_ink_is_never_a_text_colour(page: tuple[str, Page]) -> None:
    """`#92938f` may be a border, background, stroke, fill or outline, but never the value of a
    `color` property, directly or through a custom property that is used as `color`."""
    css = re.sub(r"data:[^\"')\s]+", "", css_of(page))
    custom: dict[str, list[str]] = {}
    for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;}]+)", css):
        custom.setdefault(name, []).append(value)
    declared = re.findall(r"(?<![\w-])color\s*:\s*([^;}]+)", css)
    declared += re.findall(r"(?<![\w-])color[\"']?\s*:\s*[\"']([^\"';]+)", script_of(page))
    declared += re.findall(r"""(?<![\w-])color=["']([^"']+)""", "\n".join(page[1].attr_values))
    assert declared
    for value in declared:
        assert not is_faint(value, custom), f"color: {value}"


def test_no_gradient_but_the_dot_grid(page: tuple[str, Page]) -> None:
    css = css_of(page)
    assert not re.search(r"(?:linear|conic|repeating-[a-z]+)-gradient\(", css)
    for body in re.findall(r"radial-gradient\(([^;]*)", css):
        assert re.search(r"164,\s*167,\s*147", body), body[:60]


def test_no_glow_or_glass(page: tuple[str, Page]) -> None:
    css = css_of(page)
    for banned in ("backdrop-filter", "text-shadow", "drop-shadow", "blur("):
        assert banned not in css, banned
