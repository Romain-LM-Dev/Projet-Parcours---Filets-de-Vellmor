"""Réunit les diagrammes UML (docs/uml/*.md) en un seul PDF : docs/uml/FILETS-diagrammes-UML.pdf.

Le sommaire vient de la section « Documentation et diagrammes UML » du README. Les diagrammes sont dessinés par mermaid-cli
(en SVG), le texte mis en page par marked, le PDF imprimé par le Chrome que mermaid-cli installe (puppeteer).
Il faut Node.js (npx). Depuis la racine du dépôt :  python docs/uml/build_pdf.py
Un autre document (Markdown et schémas Mermaid) : python docs/uml/build_pdf.py docs/recapitulatif.md (PDF à côté de lui).
"""
from __future__ import annotations

import datetime as dt
import glob
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

UML = Path(__file__).resolve().parent
REPO = UML.parent.parent
OUT = UML / "FILETS-diagrammes-UML.pdf"
ORDER = ["cas-utilisation", "sequences", "communication", "classes-monde", "classes-decisions", "classes-infrastructure",
         "classes-godot", "dictionnaire"]
SECTION = "## Documentation et diagrammes UML"
CSS = """@page { size: A4; margin: 18mm 16mm; }
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.45; color: #1b2530; }
h1, h2, h3 { font-family: Georgia, "Times New Roman", serif; color: #10202c; line-height: 1.2; }
h1 { font-size: 22pt; margin: 0 0 6mm; padding-bottom: 2mm; border-bottom: 2px solid #2c6e8a; break-before: page; }
h2 { font-size: 14pt; margin: 8mm 0 3mm; break-after: avoid; }
h3 { font-size: 11.5pt; margin: 5mm 0 2mm; break-after: avoid; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9pt; background: #eef2f3; padding: 0 3px; border-radius: 3px; }
pre { background: #eef2f3; padding: 3mm; border-radius: 2mm; white-space: pre-wrap; font-size: 8.5pt; }
table { border-collapse: collapse; width: 100%; font-size: 9pt; margin: 3mm 0; }
th, td { border: 1px solid #cdd3cf; padding: 1.5mm 2mm; text-align: left; vertical-align: top; }
th { background: #e6eef1; } tr { break-inside: avoid; }
img { display: block; max-width: 100%; max-height: 245mm; margin: 4mm auto; break-inside: avoid; }
.cover { height: 250mm; display: flex; flex-direction: column; justify-content: center; }
.cover .kicker { text-transform: uppercase; letter-spacing: .12em; color: #5a6672; font-size: 10pt; }
.cover .title { font-size: 54pt; border: none; margin: 4mm 0 0; break-before: auto; }
.cover .sub { font-family: Georgia, serif; font-style: italic; font-size: 16pt; color: #2c6e8a; }
.cover .what { font-size: 12pt; max-width: 140mm; margin-top: 14mm; }
.cover .date { color: #5a6672; margin-top: 4mm; }
@page wide { size: A4 landscape; margin: 14mm 12mm; }
.wide { page: wide; }
.fig { margin: 4mm 0; }
.fig img { max-width: none; max-height: none; margin: 0 auto; }
.slice { overflow: hidden; margin: 0 auto 3mm; break-inside: avoid; }"""


def run(cmd: str) -> None:
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        sys.exit(f"échec : {cmd[:120]}\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")


def chrome() -> str:
    found = sorted(glob.glob(os.path.expanduser("~/.cache/puppeteer/chrome/*/chrome-*/chrome*")))
    found = [f for f in found if Path(f).name in ("chrome.exe", "chrome")]
    if not found:
        sys.exit("Chrome de puppeteer introuvable : lance d'abord une fois `npx -y @mermaid-js/mermaid-cli@11.4.2 --version`.")
    return found[-1]


def index() -> str:
    """La section UML du README, en titre de premier niveau, sans ses liens vers les fichiers (tout est dans ce PDF)."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    start = text.index(SECTION)
    end = text.find("\n## ", start + len(SECTION))
    part = text[start:end if end > 0 else None].replace(SECTION, "# Diagrammes UML de FILETS", 1)
    return re.sub(r"\[([^\]]+)\]\((?!http)[^)]*\)", r"\1", part)


CLASS_TEXT = '%%{init: {"htmlLabels": false}}%%\n'   # classes en texte SVG : une signature longue passe à la ligne sans chevaucher
PX_MM = 25.4 / 96                                      # un pixel CSS en millimètres
PORTRAIT, LANDSCAPE = (178.0, 240.0), (273.0, 160.0)   # place d'un schéma sur une page A4 (largeur, hauteur), en mm, un peu
                                                       # moins que la page pour garder le titre et le texte avec le schéma
OVERLAP = 5.0                                          # mm repris d'une tranche à la suivante
FIG = re.compile(r"!\[[^\]]*\]\(\./([^)]+\.svg)\)")


def figures(md: str, work: Path) -> str:
    """Chaque schéma à une taille lisible, jamais agrandi au-delà de sa taille naturelle. Une section (d'un titre au suivant)
    qui contient un schéma large (séquences) passe en entier sur des pages en paysage, texte compris, pour ne pas laisser
    de pages presque vides ; un schéma bien plus haut qu'une page est découpé en tranches égales au lieu d'être réduit."""
    def size(src: str) -> tuple[float, float] | None:
        vb = re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+) ([\d.]+)"',
                       (work / src).read_text(encoding="utf-8", errors="replace")[:3000])
        return (float(vb.group(1)), float(vb.group(2))) if vb else None

    def is_wide(src: str) -> bool:
        s = size(src)
        return s is not None and s[0] / s[1] > 1.25 and s[0] * PX_MM > PORTRAIT[0] * 1.6   # réduit de plus de 40 %

    def figure(m: re.Match, wide: bool) -> str:
        src, s = m.group(1), size(m.group(1))
        if s is None:
            return m.group(0)
        cw, ch = LANDSCAPE if wide else PORTRAIT
        dw = min(cw, s[0] * PX_MM)
        dh = dw * s[1] / s[0]
        n = max(1, round(dh / ch + 0.2))           # un peu trop haut : réduit ; bien plus haut : tranches égales
        room = ch if n == 1 else ch - OVERLAP
        if dh / n > room:
            dw, dh = dw * room * n / dh, room * n
        if n == 1:
            return f'\n\n<div class="fig"><img src="{src}" style="width:{dw:.1f}mm"></div>\n\n'
        step = dh / n                              # chaque tranche reprend le bas de la précédente : aucune ligne coupée
        return "\n\n<div class=\"fig\">" + "".join(
            f'<div class="slice" style="width:{dw:.1f}mm;height:{step + (OVERLAP if k else 0):.1f}mm">'
            f'<img src="{src}" style="width:{dw:.1f}mm;margin-top:-{max(0.0, k * step - OVERLAP):.1f}mm"></div>'
            for k in range(n)) + "</div>\n\n"

    sections, fence = [[]], False
    for line in md.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and re.match(r"#{1,6} ", line):
            sections.append([])
        sections[-1].append(line)
    out = []
    for lines in sections:
        text = "\n".join(lines)
        wide = any(is_wide(src) for src in FIG.findall(text))
        text = FIG.sub(lambda m: figure(m, wide), text)
        out.append(f'<div class="wide">\n\n{text}\n\n</div>' if wide else text)
    return "\n\n".join(out) + "\n"   # ligne vide : le bloc HTML d'une section se ferme avant le titre suivant


def render(md_text: str, out: Path, title: str, what: str) -> None:
    """Markdown (avec ses schémas Mermaid) → PDF : mermaid-cli dessine les schémas, marked met en page, Chrome imprime."""
    work = Path(tempfile.mkdtemp(prefix="filets-pdf-"))
    md_text = re.sub(r"(```mermaid[ \t]*\n)([ \t]*classDiagram)", lambda m: m.group(1) + CLASS_TEXT + m.group(2), md_text)
    (work / "all.md").write_text(md_text, encoding="utf-8")
    run(f'npx -y @mermaid-js/mermaid-cli@11.4.2 -i "{work / "all.md"}" -o "{work / "rendered.md"}" -e svg -b white')
    rendered = work / "rendered.md"
    rendered.write_text(figures(rendered.read_text(encoding="utf-8"), work), encoding="utf-8")
    run(f'npx -y marked@14.1.0 --gfm -i "{rendered}" -o "{work / "body.html"}"')
    today = dt.date.today().strftime("%d/%m/%Y")
    cover = ('<section class="cover"><p class="kicker">Projet Parcours 2 · EIGSI</p><h1 class="title">FILETS</h1>'
             f'<p class="what">{what}</p><p class="date">{today}</p></section>')
    html = (f'<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>{title}</title>'
            f'<style>{CSS}</style></head><body>{cover}{(work / "body.html").read_text(encoding="utf-8")}</body></html>')
    (work / "doc.html").write_text(html, encoding="utf-8")
    subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--generate-pdf-document-outline", f"--print-to-pdf={out}",
                    (work / "doc.html").as_uri()], check=True, capture_output=True)
    print(f"{out} ({out.stat().st_size // 1024} Ko, {len(re.findall(rb'/Type\s*/Page[^s]', out.read_bytes()))} pages)")


def main() -> None:
    parts = [index()] + [re.sub(r"\[([^\]]+)\]\((?!http)[^)]*\.md[^)]*\)", r"\1", (UML / f"{n}.md").read_text(encoding="utf-8"))
                         for n in ORDER]
    render("\n\n".join(parts), OUT, "FILETS · Diagrammes UML",
           "Diagrammes UML : cas d'utilisation, séquences, communication et classes de chaque partie du projet ; dictionnaire "
           "des variables et des paramètres")


def single(md: Path) -> None:
    """Un document seul, PDF à côté de lui (liens vers les autres fichiers réduits à leur texte) :
    python docs/uml/build_pdf.py docs/recapitulatif.md"""
    text = md.read_text(encoding="utf-8")
    title = re.search(r"^# (.+)$", text, re.M).group(1)
    render(re.sub(r"\[([^\]]+)\]\((?!http)[^)]*\)", r"\1", text), md.with_suffix(".pdf"), title, title)


if __name__ == "__main__":
    single(Path(sys.argv[1]).resolve()) if len(sys.argv) > 1 else main()
