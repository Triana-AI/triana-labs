"""Write the page's @font-face rules from the WOFF2 files in this folder.

The dashboard page makes no network request, so its three brand families are embedded as
`data:` URIs. This script is how those URIs were made, and how to remake them after a font file
changes:

    python src/triana_evals/assets/fonts/embed_fonts.py

It base64-encodes each file below, byte for byte, and replaces the text between the
`/* fonts:begin */` and `/* fonts:end */` markers in `dashboard.html`. Nothing else in the page
is touched.

Source of the files (SIL Open Font Licence 1.1, see THIRD_PARTY_NOTICES.md): the Latin subset,
variable weight axis, of the Fontsource npm packages, copied unchanged and renamed:

- Manrope-latin-wght.woff2        @fontsource-variable/manrope 5.3.2
                                  files/manrope-latin-wght-normal.woff2
- HankenGrotesk-latin-wght.woff2  @fontsource-variable/hanken-grotesk 5.3.1
                                  files/hanken-grotesk-latin-wght-normal.woff2
- JetBrainsMono-latin-wght.woff2  @fontsource-variable/jetbrains-mono 5.3.1
                                  files/jetbrains-mono-latin-wght-normal.woff2
"""

from __future__ import annotations

import base64
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGE = HERE.parent.parent / "dashboard.html"
BEGIN = "/* fonts:begin */"
END = "/* fonts:end */"
# (family, file, weight range of the variable axis)
FACES = (
    ("Manrope", "Manrope-latin-wght.woff2", "200 800"),
    ("Hanken Grotesk", "HankenGrotesk-latin-wght.woff2", "100 900"),
    ("JetBrains Mono", "JetBrainsMono-latin-wght.woff2", "100 800"),
)


def font_css() -> str:
    rules = []
    for family, name, weights in FACES:
        data = base64.b64encode((HERE / name).read_bytes()).decode("ascii")
        rules.append(
            f'@font-face {{ font-family: "{family}"; font-style: normal; font-weight: {weights}; '
            f'font-display: swap; src: url(data:font/woff2;base64,{data}) format("woff2"); }}'
        )
    return "\n".join(rules)


def main() -> None:
    page = PAGE.read_text(encoding="utf-8")
    start = page.index(BEGIN) + len(BEGIN)
    end = page.index(END)
    PAGE.write_text(page[:start] + "\n" + font_css() + "\n" + page[end:], encoding="utf-8")


if __name__ == "__main__":
    main()
