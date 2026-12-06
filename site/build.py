"""Build the Stafett site into _site/.

Run from the repository root:

    uv run --no-project --with markdown==3.11.4 python site/build.py

Copies site/ (minus build.py and docs.html) and the quickstart and production
Compose files, renders docs/*.md through site/docs.html, and writes
sitemap.xml. Exits 1 on a broken docs anchor, a page without an h1, or a
page that loads anything from Google Fonts.
"""

import html
import posixpath
import re
import shutil
import sys
from pathlib import Path

import markdown

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
REPO = "https://github.com/janbjorge/stafett/blob/main/"
SITE = "https://stafett.dev/"
PAGES = {
    "getting-started": "Getting started",
    "deployment": "Deployment",
    "operations": "Operations",
    "reference": "Reference",
}
HEADING = re.compile(r"<h([1-6])>(.*?)</h\1>", re.S)
HREF = re.compile(r'href="([^"]*)"')


def slug(text: str) -> str:
    """GitHub's heading slug, without the repeat suffix."""
    return re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")


def add_ids(body: str) -> tuple[str, list[str], str]:
    """Give each heading a GitHub-style id; return html, ids, and the h1 text."""
    seen: dict[str, int] = {}
    ids: list[str] = []
    h1 = ""

    def put(m: re.Match[str]) -> str:
        nonlocal h1
        text = html.unescape(re.sub(r"<[^>]+>", "", m[2]))
        if m[1] == "1" and not h1:
            h1 = text
        base = slug(text)
        n = seen.get(base, 0)
        seen[base] = n + 1
        ident = base if n == 0 else f"{base}-{n}"
        ids.append(ident)
        return f'<h{m[1]} id="{ident}">{m[2]}</h{m[1]}>'

    return HEADING.sub(put, body), ids, h1


def rewrite(body: str, name: str, ids: dict[str, list[str]], errors: list[str]) -> str:
    """Point docs links at the built pages and other relative links at GitHub."""

    def link(m: re.Match[str]) -> str:
        href = html.unescape(m[1])
        if re.match(r"[a-z][a-z0-9+.-]*:", href):
            return m[0]
        path, _, frag = href.partition("#")
        page = path.removesuffix(".md")
        if path == "" or (path.endswith(".md") and page in PAGES):
            page = page or name
            if frag and frag not in ids[page]:
                errors.append(f"docs/{name}.md: broken link {href}")
            return f'href="{page}.html{"#" + frag if frag else ""}"'
        root_path = posixpath.normpath(posixpath.join("docs", path))
        return f'href="{REPO}{root_path}{"#" + frag if frag else ""}"'

    return HREF.sub(link, body)


def main() -> int:
    template = (ROOT / "site" / "docs.html").read_text()
    md = markdown.Markdown(extensions=["fenced_code", "tables"])
    bodies: dict[str, str] = {}
    titles: dict[str, str] = {}
    ids: dict[str, list[str]] = {}
    errors: list[str] = []
    for name in PAGES:
        md.reset()
        bodies[name], ids[name], titles[name] = add_ids(
            md.convert((ROOT / "docs" / f"{name}.md").read_text())
        )
        if not titles[name]:
            errors.append(f"docs/{name}.md: no h1")
    pages = {n: rewrite(bodies[n], n, ids, errors) for n in PAGES}

    if errors:
        print("\n".join(errors))
        return 1

    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(
        ROOT / "site", OUT, ignore=shutil.ignore_patterns("build.py", "docs.html", "__pycache__")
    )
    (OUT / "quickstart").mkdir()
    shutil.copyfile(
        ROOT / "examples" / "quickstart" / "compose.yaml", OUT / "quickstart" / "compose.yaml"
    )
    (OUT / "production").mkdir()
    shutil.copyfile(
        ROOT / "deploy" / "compose" / "compose.yaml", OUT / "production" / "compose.yaml"
    )
    shutil.copyfile(
        ROOT / "deploy" / "compose" / ".env.example", OUT / "production" / "env.example"
    )
    (OUT / "docs").mkdir()
    for name, content in pages.items():
        nav = "\n".join(
            f'<a href="{n}.html"{' aria-current="page"' if n == name else ""}>{label}</a>'
            for n, label in PAGES.items()
        )
        page = (
            template.replace("{{title}}", html.escape(titles[name]))
            .replace("{{nav}}", nav)
            .replace("{{content}}", content)
        )
        (OUT / "docs" / f"{name}.html").write_text(page)
    # /docs/ would 404 on GitHub Pages without an index.
    shutil.copyfile(OUT / "docs" / "getting-started.html", OUT / "docs" / "index.html")
    urls = [SITE, *(f"{SITE}docs/{n}.html" for n in PAGES)]
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{u}</loc></url>\n" for u in urls)
        + "</urlset>\n"
    )
    # Visitor IPs stay off third-party font origins.
    leaks = [p for p in OUT.rglob("*.html") if "fonts.g" in p.read_text()]
    if leaks:
        print("\n".join(f"{p.relative_to(ROOT)}: loads Google Fonts" for p in leaks))
        return 1
    for path in sorted(OUT.rglob("*")):
        if path.is_file():
            print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
