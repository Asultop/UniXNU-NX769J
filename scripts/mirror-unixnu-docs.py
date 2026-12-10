#!/usr/bin/env python3
"""Mirror the Chinese UniXNU documentation site into docs/refers.

The site is a VitePress build with no sitemap. Its locale index embeds
``window.__VP_HASH_MAP__``, which lists every page; the ``zh_`` keys are the
Chinese pages. This script fetches each page, extracts ``<main>``, converts it
to GitHub-flavoured Markdown with pandoc, rewrites site links to the mirrored
files, downloads body images, and writes a manifest and a README.

Examples:
    python scripts/mirror-unixnu-docs.py --limit 10 --out out/refers-smoke
    python scripts/mirror-unixnu-docs.py
    python scripts/mirror-unixnu-docs.py --check
    python scripts/mirror-unixnu-docs.py --update
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import posixpath
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = "UniXNU-NX769J-docs-mirror/1.0 (+https://github.com/Asultop/UniXNU-NX769J)"
HASH_MAP_RE = re.compile(r"window\.__VP_HASH_MAP__=JSON\.parse\((\"(?:[^\"\\]|\\.)*\")\)")
TITLE_SUFFIX = " | UniXNU"
ASSET_PREFIX = "__asset__/"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".bmp"}
ASSET_LIMIT = 10 * 1024 * 1024
ASSET_TOTAL_LIMIT = 300 * 1024 * 1024

# Cloudflare rewrites plain addresses into per-response tokens. Decode them so
# the mirror keeps the address and the page hash stays stable between fetches.
CF_EMAIL_SPAN = re.compile(r'<span[^>]*class="__cf_email__"[^>]*data-cfemail="([0-9a-fA-F]+)"[^>]*>.*?</span>', re.S)
CF_EMAIL_LINK = re.compile(r'<a[^>]*href="/cdn-cgi/l/email-protection#[0-9a-fA-F]+"[^>]*>(.*?)</a>', re.S)
CF_EMAIL_ATTR = re.compile(r'\sdata-cfemail="[0-9a-fA-F]+"')
CF_EMAIL_HREF = re.compile(r'\shref="/cdn-cgi/l/email-protection#[0-9a-fA-F]+"')


def decode_cf_email(value: str) -> str:
    data = bytes.fromhex(value)
    if not data:
        return ""
    key = data[0]
    return "".join(chr(byte ^ key) for byte in data[1:])


def normalize_html(data: bytes) -> bytes:
    text = data.decode("utf-8", errors="replace")
    text = CF_EMAIL_LINK.sub(lambda match: match.group(1), text)
    text = CF_EMAIL_SPAN.sub(lambda match: decode_cf_email(match.group(1)), text)
    text = CF_EMAIL_HREF.sub("", text)
    text = CF_EMAIL_ATTR.sub("", text)
    return text.encode("utf-8")

_local = threading.local()
_asset_lock = threading.Lock()


def session() -> requests.Session:
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = UA
        s.headers["Accept"] = "text/html,application/xhtml+xml"
        _local.session = s
    return s


@dataclass
class Page:
    route: str
    url: str
    file: str
    html_path: Path
    html: bytes = b""
    title: str = ""
    status: int = 0
    error: str = ""
    images: int = 0
    md_bytes: int = 0
    html_bytes: int = 0


def log(message: str) -> None:
    print(message, flush=True)


class Mirror:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.base = args.base.rstrip("/")
        self.out = args.out
        self.cache = args.cache
        self.pages: list[Page] = []
        self.assets: dict[str, str] = {}
        self.asset_bytes = 0
        self.failures: list[dict] = []
        self.changed: list[str] = []

    # -- discovery ---------------------------------------------------------
    def discover(self) -> list[str]:
        index_url = f"{self.base}/{self.args.locale}/"
        log(f"discovering: {index_url}")
        body = self.fetch_text(index_url)
        match = HASH_MAP_RE.search(body)
        if not match:
            raise SystemExit("no __VP_HASH_MAP__ in the locale index; the site layout changed")
        encoded = json.loads(match.group(1))
        mapping = json.loads(encoded)
        keys = sorted(k for k in mapping if k.startswith(f"{self.args.locale}_"))
        if not keys:
            raise SystemExit(f"no {self.args.locale}_ keys in the page map")
        routes = []
        for key in keys:
            route = self.route_from_key(key)
            if route:
                routes.append(route)
        log(f"page map: {len(mapping)} keys, {len(keys)} {self.args.locale} pages")
        return sorted(routes)

    def route_from_key(self, key: str) -> str:
        name = key[len(self.args.locale) + 1:]
        if not name.endswith(".md"):
            return ""
        path = name[:-3].replace("_", "/")
        if path == "index":
            path = ""
        elif path.endswith("/index"):
            path = path[: -len("index")]
        route = f"/{self.args.locale}/{path}".rstrip("/") + ("/" if path.endswith("/") else "")
        if not route.startswith(f"/{self.args.locale}"):
            return ""
        return route

    # -- fetch -------------------------------------------------------------
    def fetch_text(self, url: str) -> str:
        status, body, error = self.fetch(url)
        if status != 200:
            raise SystemExit(f"cannot fetch {url}: status {status} {error}")
        return body.decode("utf-8", errors="replace")

    def fetch(self, url: str) -> tuple[int, bytes, str]:
        last_error = ""
        for attempt in range(self.args.retries + 1):
            try:
                response = session().get(url, timeout=self.args.timeout)
                if response.status_code == 200:
                    return 200, response.content, ""
                if response.status_code in (429, 500, 502, 503, 504):
                    retry_after = response.headers.get("Retry-After")
                    delay = float(retry_after) if (retry_after or "").isdigit() else 2 ** attempt
                    time.sleep(delay + random.random())
                    last_error = f"status {response.status_code}"
                    continue
                return response.status_code, response.content, f"status {response.status_code}"
            except requests.RequestException as exc:
                last_error = str(exc)
                time.sleep(2 ** attempt + random.random())
        return 0, b"", last_error

    # -- page conversion ---------------------------------------------------
    def page_file(self, route: str) -> str:
        path = route[len(f"/{self.args.locale}"):].strip("/")
        if not path:
            return f"{self.args.locale}/index.md"
        if route.endswith("/"):
            return f"{self.args.locale}/{path}/index.md"
        return f"{self.args.locale}/{path}.md"

    def normalize_route(self, route: str) -> str:
        return route.rstrip("/") or f"/{self.args.locale}"

    def fetch_page(self, route: str) -> Page:
        key = hashlib.sha256(route.encode()).hexdigest()[:24]
        cache_path = self.cache / f"{key}.html"
        page = Page(route=route, url=self.base + (route + "/" if route == f"/{self.args.locale}" else route),
                    file=self.page_file(route), html_path=cache_path)
        if self.args.offline:
            if not cache_path.is_file():
                page.error = "offline cache miss"
                return page
            page.html = cache_path.read_bytes()
            page.status = 200
        else:
            status, body, error = self.fetch(page.url)
            page.status = status
            page.error = error
            if status == 200:
                page.html = normalize_html(body)
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_bytes(page.html)
            return page
        return page

    def convert_page(self, page: Page) -> None:
        html = page.html
        page.html_bytes = len(html)
        soup = BeautifulSoup(html, "html.parser")
        title_tag = soup.find("title")
        title = (title_tag.get_text(strip=True) if title_tag else "").removesuffix(TITLE_SUFFIX).strip()
        page.title = title
        head = html[:4000].decode("utf-8", errors="replace")
        if 'lang="zh-CN"' not in head and "lang='zh-CN'" not in head:
            raise ValueError("page is not zh-CN")
        container = soup.find("main") or soup.select_one("#VPContent")
        if container is None:
            raise ValueError("page has no <main> or #VPContent")
        root = self.clean_main(container, soup)
        self.rewrite_assets(root, page)
        h1 = root.find("h1")
        heading = h1.get_text(" ", strip=True) if h1 else title
        body = root.decode_contents() if hasattr(root, "decode_contents") else str(root)
        md = self.pandoc(body)
        md = self.postprocess(md, page)
        # Published command examples can contain a real handset's chip ID.
        md = re.sub(r'(--unique-chip-id\s+)(?:0x)?[0-9a-fA-F]{6,16}\b',
                    r'\g<1>$NX769J_CHIP_ID', md)
        if h1 is None and heading:
            md = f"# {heading}\n\n{md}"
        header = (
            "---\n"
            f'source: "{page.url}"\n'
            f'title: {json.dumps(page.title, ensure_ascii=False)}\n'
            f'fetched: "{datetime.now().astimezone().strftime("%Y-%m-%d")}"\n'
            f'html_sha256: "{hashlib.sha256(html).hexdigest()}"\n'
            "---\n\n"
        )
        page.md_bytes = len(md.encode("utf-8"))
        if self.args.check:
            return
        target = self.out / page.file
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(header + md, encoding="utf-8", newline="\n")
        os.replace(tmp, target)

    def clean_main(self, main: BeautifulSoup, soup: BeautifulSoup) -> BeautifulSoup:
        root = main.select_one("div.vp-doc") if main.name == "main" else main
        root = root or main
        for selector in ("a.header-anchor", "button", "script", "style", ".copy", ".lang",
                         ".line-numbers-wrapper", ".vp-icon", ".visually-hidden",
                         ".external-link-icon"):
            for node in root.select(selector):
                node.decompose()
        for node in root.select("[aria-hidden='true']"):
            node.decompose()
        for anchor in root.find_all("a", href=True):
            if "/edit/" in anchor["href"]:
                anchor.decompose()

        # VitePress callouts become blockquotes so they survive Markdown.
        for block in list(root.select("div.custom-block")):
            title_tag = block.select_one(".custom-block-title")
            title = title_tag.get_text(" ", strip=True) if title_tag else ""
            if title_tag is not None:
                title_tag.decompose()
            quote = soup.new_tag("blockquote")
            if title:
                paragraph = soup.new_tag("p")
                strong = soup.new_tag("strong")
                strong.string = title
                paragraph.append(strong)
                quote.append(paragraph)
            for child in list(block.children):
                quote.append(child.extract())
            block.replace_with(quote)

        # Code containers keep only <pre><code class="language-x"> for pandoc.
        for block in list(root.select('div[class*="language-"]')):
            pre = block.find("pre")
            if pre is None:
                continue
            language = ""
            for name in block.get("class", []):
                if name.startswith("language-"):
                    language = name[len("language-"):]
            code = pre.find("code")
            if code is not None:
                lines = code.select("span.line")
                if lines:
                    text = "\n".join(line.get_text().rstrip("\n") for line in lines)
                else:
                    text = code.get_text()
                code.clear()
                code.append(text)
                if language:
                    code["class"] = [f"language-{language}"]
            pre.attrs = {}
            for span in pre.find_all("span"):
                span.unwrap()
            block.replace_with(pre)

        # Hero action buttons are divs; make them paragraphs so links do not
        # run together when the containers are unwrapped.
        for action in list(root.select("div.action")):
            action.name = "p"

        for tag in list(root.find_all("div")):
            tag.unwrap()
        for tag in list(root.find_all("span")):
            tag.unwrap()

        # drop paragraphs left empty by the removals
        for node in root.find_all(["p", "li"]):
            if not node.get_text(strip=True) and not node.find(["img", "table", "pre", "code"]):
                node.decompose()

        # Keep only attributes that carry meaning outside the site.
        allow = {
            "a": {"href", "title"},
            "img": {"src", "alt", "title"},
            "code": {"class"},
            "th": {"align"},
            "td": {"align"},
            "video": {"src", "poster", "controls"},
            "iframe": {"src", "width", "height", "title", "allowfullscreen"},
        }
        for tag in root.find_all(True):
            keep = allow.get(tag.name, set())
            for name in list(tag.attrs):
                if name not in keep:
                    del tag[name]
        return root

    def rewrite_assets(self, main: BeautifulSoup, page: Page) -> None:
        if self.args.no_assets:
            return
        for img in main.find_all("img"):
            src = img.get("src", "")
            if not src or src.startswith("data:"):
                continue
            replaced = self.asset(src, page.url)
            img["src"] = replaced or urljoin(page.url, src)
            if replaced:
                page.images += 1
        for source in main.find_all("source"):
            if source.get("src"):
                replaced = self.asset(source["src"], page.url)
                source["src"] = replaced or urljoin(page.url, source["src"])
                if replaced:
                    page.images += 1
            if source.get("srcset"):
                parts = []
                for item in source["srcset"].split(","):
                    bits = item.strip().split()
                    if not bits:
                        continue
                    replaced = self.asset(bits[0], page.url)
                    bits[0] = replaced or urljoin(page.url, bits[0])
                    if replaced:
                        page.images += 1
                    parts.append(" ".join(bits))
                source["srcset"] = ", ".join(parts)
        for media in main.find_all(["video", "iframe"]):
            for attr in ("src", "poster"):
                if media.get(attr):
                    media[attr] = urljoin(page.url, media[attr])

    def asset(self, url: str, page_url: str) -> str:
        absolute = urljoin(page_url, url)
        parsed = urlparse(absolute)
        ext = posixpath.splitext(parsed.path)[1].lower()
        if parsed.scheme not in ("http", "https") or ext not in IMAGE_EXTS:
            return ""
        with _asset_lock:
            cached = self.assets.get(absolute)
            if cached:
                return ASSET_PREFIX + cached
            if self.asset_bytes > ASSET_TOTAL_LIMIT:
                return ""
        status, body, error = self.fetch_binary(absolute)
        if status != 200 or not body or len(body) > ASSET_LIMIT:
            log(f"  asset skipped: {absolute} ({status} {error or len(body)} bytes)")
            return ""
        name = hashlib.sha256(absolute.encode()).hexdigest()[:16] + ext
        with _asset_lock:
            if absolute not in self.assets:
                self.assets[absolute] = name
                self.asset_bytes += len(body)
                target = self.out / "assets" / name
                if not self.args.check:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(body)
        return ASSET_PREFIX + name

    def fetch_binary(self, url: str) -> tuple[int, bytes, str]:
        for attempt in range(self.args.retries + 1):
            try:
                with session().get(url, timeout=self.args.timeout, stream=True) as response:
                    if response.status_code != 200:
                        if response.status_code in (429, 500, 502, 503, 504):
                            time.sleep(2 ** attempt + random.random())
                            continue
                        return response.status_code, b"", f"status {response.status_code}"
                    chunks, size = [], 0
                    for chunk in response.iter_content(64 * 1024):
                        size += len(chunk)
                        if size > ASSET_LIMIT:
                            return 200, b"", "too large"
                        chunks.append(chunk)
                    return 200, b"".join(chunks), ""
            except requests.RequestException as exc:
                time.sleep(2 ** attempt + random.random())
                last = str(exc)
        return 0, b"", locals().get("last", "failed")

    def pandoc(self, html: str) -> str:
        result = subprocess.run(
            [self.args.pandoc, "-f", "html", "-t", "gfm", "--wrap=none", "--no-highlight"],
            input=html.encode("utf-8"), capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
        return result.stdout.decode("utf-8", errors="replace")

    def postprocess(self, md: str, page: Page) -> str:
        md = md.replace("\u200b", "").replace("\ufeff", "")
        md = re.sub(r"<!--.*?-->", "", md, flags=re.S)
        route_map = {self.normalize_route(p.route): p.file for p in self.pages}
        route_map[self.normalize_route(f"/{self.args.locale}/")] = f"{self.args.locale}/index.md"

        def replace_asset(match: re.Match) -> str:
            name = match.group(1)
            rel = posixpath.relpath(f"assets/{name}", posixpath.dirname(page.file))
            return f"]({rel})"

        md = re.sub(r"\]\(" + re.escape(ASSET_PREFIX) + r"([^)]+)\)", replace_asset, md)
        md = re.sub(r'src="' + re.escape(ASSET_PREFIX) + r'([^"]+)"',
                    lambda m: 'src="' + posixpath.relpath(f"assets/{m.group(1)}",
                                                           posixpath.dirname(page.file)) + '"', md)

        def replace_link(match: re.Match) -> str:
            target, anchor = match.group(1), match.group(2) or ""
            key = self.normalize_route(target)
            file = route_map.get(key)
            if file:
                rel = posixpath.relpath(file, posixpath.dirname(page.file))
                return f"]({rel}{anchor})"
            return f"]({self.base}{target}{anchor})"

        def outside_fences(text: str, transform) -> str:
            lines = []
            fence = False
            for line in text.splitlines():
                if line.lstrip().startswith("```"):
                    fence = not fence
                    lines.append(line)
                    continue
                lines.append(line if fence else transform(line))
            return "\n".join(lines)

        md = outside_fences(md, lambda line: re.sub(r"\]\((/[^)\s#]*)(#[^)]*)?\)", replace_link, line))

        # Relative links the source itself leaves dangling (for example a bare
        # ``入口`` target) become plain text so the mirror has no broken links.
        known = set(route_map.values())

        def strip_broken(match: re.Match) -> str:
            label, target = match.group(1), match.group(2)
            if target.startswith(("http://", "https://", "mailto:", "tel:", "#")):
                return match.group(0)
            clean = target.split("#", 1)[0]
            if not clean:
                return match.group(0)
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(page.file), clean))
            if resolved in known or resolved.startswith("assets/"):
                return match.group(0)
            return label

        md = outside_fences(md, lambda line: re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", strip_broken, line))
        md = re.sub(r"\n{3,}", "\n\n", md).strip() + "\n"
        return md

    # -- manifest and README ----------------------------------------------
    def manifest(self) -> dict:
        pages = []
        for page in sorted(self.pages, key=lambda p: p.route):
            entry = {
                "route": page.route,
                "url": page.url,
                "file": page.file,
                "title": page.title,
                "status": "ok" if page.status == 200 and not page.error and page.md_bytes else "failed",
                "http_status": page.status,
                "html_bytes": page.html_bytes,
                "html_sha256": hashlib.sha256(page.html).hexdigest() if page.html else "",
                "md_bytes": page.md_bytes,
                "images": page.images,
            }
            if page.error:
                entry["error"] = page.error
            pages.append(entry)
        ok = [p for p in pages if p["status"] == "ok"]
        assets_dir = self.out / "assets"
        asset_files = [p for p in assets_dir.iterdir() if p.is_file()] if assets_dir.is_dir() else []
        return {
            "schema_version": 1,
            "source": self.base + f"/{self.args.locale}/",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "page_count": len(pages),
            "ok_count": len(ok),
            "failed_count": len(pages) - len(ok),
            "html_bytes": sum(p["html_bytes"] for p in pages),
            "markdown_bytes": sum(p["md_bytes"] for p in pages),
            "assets": {"count": len(asset_files), "bytes": sum(p.stat().st_size for p in asset_files)},
            "pages": pages,
        }

    def write_manifest(self, data: dict) -> None:
        if self.args.check:
            return
        self.out.mkdir(parents=True, exist_ok=True)
        target = self.out / "manifest.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, target)

    def write_readme(self, data: dict) -> None:
        if self.args.check:
            return
        sections: dict[str, int] = {}
        for entry in data["pages"]:
            parts = entry["route"].strip("/").split("/")
            section = parts[1] if len(parts) > 1 else "index"
            sections[section] = sections.get(section, 0) + 1
        lines = [
            "# UniXNU documentation mirror (Chinese)",
            "",
            f"Snapshot of <{data['source']}> taken {data['generated_at']}.",
            "",
            "| | |",
            "| --- | --- |",
            f"| Pages | {data['page_count']} ({data['ok_count']} ok, {data['failed_count']} failed) |",
            f"| Source HTML | {data['html_bytes'] / 1e6:.1f} MB |",
            f"| Markdown | {data['markdown_bytes'] / 1e6:.1f} MB |",
            f"| Images | {data['assets']['count']} files, {data['assets']['bytes'] / 1e6:.1f} MB |",
            "",
            "Sections: " + ", ".join(f"`{name}` {count}" for name, count in sorted(sections.items())),
            "",
            "Every page is converted from the rendered site: `<main>` only, VitePress",
            "navigation removed, site links rewritten to the mirrored files, and body",
            "images stored under `assets/`. Each file carries a front matter block with",
            "its source URL, title, fetch date and source-HTML hash; `manifest.json`",
            "records the same per page and is the coverage authority.",
            "",
            "## Regenerate",
            "",
            "```sh",
            "python scripts/mirror-unixnu-docs.py            # full refresh",
            "python scripts/mirror-unixnu-docs.py --update   # only pages whose HTML changed",
            "python scripts/mirror-unixnu-docs.py --check    # report drift, write nothing",
            "```",
            "",
            "Options: `--jobs N`, `--limit N`, `--no-assets`, `--offline`, `--pandoc PATH`.",
            "",
            "## Notes",
            "",
            "- The page list comes from the `__VP_HASH_MAP__` embedded in the locale",
            "  index; the site has no sitemap. Device pages are generated from device",
            "  records and are mirrored as rendered.",
            "- In-page anchor links keep the site slugs, which differ from GitHub's",
            "  heading slugs in Chinese text.",
            "- Content and its license belong to UniXNU: BSD-2-Clause-Patent,",
            "  <https://unixnu.com/zh/>.",
            "",
        ]
        target = self.out / "README.md"
        target.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def load_manifest(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="https://unixnu.com")
    parser.add_argument("--locale", default="zh")
    parser.add_argument("--out", type=Path, default=Path("docs/refers"))
    parser.add_argument("--cache", type=Path, default=Path(".cache/docs-mirror"))
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--no-assets", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--pandoc", default=shutil.which("pandoc") or "pandoc")
    args = parser.parse_args()
    if not shutil.which(args.pandoc) and not Path(args.pandoc).is_file():
        raise SystemExit(f"pandoc not found: {args.pandoc}")

    mirror = Mirror(args)
    routes = mirror.discover()
    if args.limit:
        routes = routes[: args.limit]
    log(f"pages to mirror: {len(routes)}")

    # Phase 1: fetch into the cache.
    fetched: list[Page] = []
    started = time.time()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = {pool.submit(mirror.fetch_page, route): route for route in routes}
        for done, future in enumerate(as_completed(futures), 1):
            page = future.result()
            fetched.append(page)
            if done % 25 == 0 or done == len(futures):
                log(f"  fetched {done}/{len(futures)} ({time.time() - started:.0f}s)")
    mirror.pages = sorted(fetched, key=lambda p: p.route)

    # Phase 2: convert and write.
    def work(page: Page) -> Page:
        if page.status != 200 or not page.html:
            page.error = page.error or f"http {page.status}"
            return page
        try:
            mirror.convert_page(page)
        except Exception as exc:  # keep the run going; the manifest records it
            page.error = f"{type(exc).__name__}: {exc}"
        return page

    previous = load_manifest(args.out / "manifest.json") if (args.update or args.check) else {}
    previous_pages = {p["route"]: p for p in previous.get("pages", [])}
    to_convert = []
    for page in mirror.pages:
        if page.status != 200 or not page.html:
            continue
        digest = hashlib.sha256(page.html).hexdigest()
        if args.check or args.update:
            old = previous_pages.get(page.route)
            if old and old.get("html_sha256") == digest and (args.out / page.file).is_file():
                if args.check:
                    continue
                mirror.pages  # unchanged page: skip conversion, keep counts from manifest
                page.title = old.get("title", "")
                page.md_bytes = old.get("md_bytes", 0)
                page.images = old.get("images", 0)
                page.html_bytes = old.get("html_bytes", page.html_bytes)
                continue
            if args.check:
                mirror.changed.append(page.route)
                continue
        to_convert.append(page)

    if args.check:
        missing = [p.route for p in mirror.pages if p.status != 200 or not (args.out / p.file).is_file()]
        changed = len(mirror.changed)
        failed = len([p for p in mirror.pages if p.status != 200 or p.error])
        log(f"check: {len(mirror.pages)} pages, {changed} changed, {len(missing)} missing, {failed} failed")
        return 1 if (changed or missing or failed) else 0

    log(f"converting {len(to_convert)} pages")
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(work, page) for page in to_convert]
        for done, future in enumerate(as_completed(futures), 1):
            page = future.result()
            if page.error:
                mirror.failures.append({"route": page.route, "error": page.error})
                log(f"  failed: {page.route}: {page.error}")
            if done % 50 == 0 or done == len(futures):
                log(f"  converted {done}/{len(futures)}")

    data = mirror.manifest()
    mirror.write_manifest(data)
    mirror.write_readme(data)
    log(f"manifest: {data['ok_count']}/{data['page_count']} ok, "
        f"{data['markdown_bytes'] / 1e6:.1f} MB markdown, "
        f"{data['assets']['count']} assets ({data['assets']['bytes'] / 1e6:.1f} MB)")
    return 0 if data["failed_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
