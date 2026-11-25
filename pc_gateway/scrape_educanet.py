"""Scrape the public EDUCAnet Brno website into the RAG knowledge base.

Reads the WordPress sitemaps (pages, posts, categories, teachers), respects robots.txt,
saves each page's main content as Markdown into documents/Educanet/web/ and downloads
linked PDFs (same site) into documents/Educanet/pdfs/ when not present yet.

    pc_gateway/.venv/bin/python -B pc_gateway/scrape_educanet.py

The next gateway start re-indexes automatically (content-versioned RAG snapshot).
"""
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify

BASE = "https://brno.educanet.cz/"
SITEMAPS = ["page-sitemap.xml", "post-sitemap.xml", "category-sitemap.xml", "teachers-sitemap.xml"]
SKIP_PATHS = {"/cookies/", "/popup-okno/", "/podminky-pouziti/"}
DOCS = Path(__file__).resolve().parent / "documents" / "Educanet"
WEB_DIR, PDF_DIR = DOCS / "web", DOCS / "pdfs"
DELAY = 0.7  # seconds between requests
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; school-voice-assistant-docs/1.0)"}
# Theme chrome to drop: menus, pre-footer, footer, cookie bars, popups.
NOISE = re.compile(r"menu|navmenu|prefoot|foot|cookie|popup|breadcrumb|social|search", re.I)

session = requests.Session()
session.headers.update(HEADERS)
robots = RobotFileParser(urljoin(BASE, "robots.txt"))
robots.read()


def get(url):
    time.sleep(DELAY)
    response = session.get(url, timeout=30)
    response.raise_for_status()
    return response


def sitemap_urls():
    urls = []
    for name in SITEMAPS:
        xml = get(urljoin(BASE, name)).text
        urls += re.findall(r"<loc>([^<]+)</loc>", xml)
    seen, result = set(), []
    for url in urls:
        if url not in seen and urlparse(url).path not in SKIP_PATHS and robots.can_fetch("*", url):
            seen.add(url)
            result.append(url)
    return result


def slug(url):
    path = urlparse(url).path.strip("/")
    return re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_") or "uvod"


def extract(html, url):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else url
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "form", "header", "footer", "nav"]):
        tag.decompose()
    for tag in soup.find_all(class_=NOISE):
        if tag.parent is not None:
            tag.decompose()
    sections = soup.select(".content-section") or [soup.body or soup]
    html_main = "\n".join(str(section) for section in sections)
    text = markdownify(html_main, heading_style="ATX", strip=["img", "a"])
    text = re.sub(r"[ \t]+\n", "\n", text)
    # Responsive layouts repeat blocks (desktop/mobile copies): keep the first of each.
    blocks, seen = [], set()
    for block in re.split(r"\n{2,}", text):
        key = block.strip()
        if len(key) > 25 and key in seen:
            continue
        seen.add(key)
        blocks.append(block.strip())
    text = "\n\n".join(b for b in blocks if b)
    pdfs = {urljoin(url, a["href"]) for a in BeautifulSoup(html, "html.parser").find_all("a", href=True)
            if a["href"].lower().split("?")[0].endswith(".pdf")}
    return title, text, pdfs


def main():
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    urls = sitemap_urls()
    print(f"{len(urls)} pages from sitemaps")
    all_pdfs, saved = set(), 0
    for url in urls:
        try:
            title, text, pdfs = extract(get(url).text, url)
        except requests.RequestException as exc:
            print(f"  ! {url}: {exc}")
            continue
        all_pdfs |= pdfs
        if len(text) < 80:
            print(f"  - {url}: almost no content, skipped")
            continue
        (WEB_DIR / f"{slug(url)}.md").write_text(f"# {title}\n\nZdroj: {url}\n\n{text}\n", encoding="utf-8")
        saved += 1
        print(f"  + {slug(url)}.md ({len(text)} chars)")
    existing = {p.name.lower() for p in PDF_DIR.glob("*.pdf")}
    new_pdfs = 0
    for pdf_url in sorted(all_pdfs):
        if urlparse(pdf_url).netloc != urlparse(BASE).netloc or not robots.can_fetch("*", pdf_url):
            continue
        name = Path(urlparse(pdf_url).path).name
        if name.lower() in existing:
            continue
        try:
            (PDF_DIR / name).write_bytes(get(pdf_url).content)
            new_pdfs += 1
            print(f"  + pdfs/{name}")
        except requests.RequestException as exc:
            print(f"  ! {pdf_url}: {exc}")
    print(f"Saved {saved} pages to {WEB_DIR}, {new_pdfs} new PDFs ({len(all_pdfs)} linked).")


if __name__ == "__main__":
    main()
