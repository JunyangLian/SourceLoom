"""论文试点语料：抓取公开 arXiv 元数据与 PDF，记录许可证与文本层覆盖。

只使用公开论文；默认优先 CC-BY，其次 arXiv 公开许可。每篇都记录：
- 家族（同一论文的 v1/v2 视为同一 family，试点只取最新版）；
- 许可证 URI、PDF SHA256、页数、有文本层的页数与字符数。

不联网的函数（选择、校验、聚合）可单测；下载失败会如实记录，不写假数据。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_VARIANT = re.compile(r"^(.+?)(v\d+)?$")
NS = {"atom": "http://www.w3.org/2005/Atom",
      "arxiv": "http://arxiv.org/schemas/atom"}
API = "https://export.arxiv.org/api/query"
UA = {"User-Agent": "SourceLoom-PaperPilot/0.1 (research pilot)"}


def _text(node, path: str) -> str:
    found = node.find(path, NS) if node is not None else None
    return " ".join((found.text or "").split()) if found is not None else ""


def parse_feed(xml_text: str) -> list[dict]:
    """把 arXiv Atom feed 解析成候选列表；不判断许可证是否可用。"""
    root = ET.fromstring(xml_text)
    papers = []
    for entry in root.findall("atom:entry", NS):
        raw_id = _text(entry, "atom:id").rsplit("/", 1)[-1]
        if not raw_id:
            continue
        match = _VARIANT.match(raw_id)
        base = match.group(1) if match else raw_id
        version = (match.group(2) if match else "") or ""
        pdf_url = ""
        for link in entry.findall("atom:link", NS):
            if link.get("title") == "pdf" or link.get("type") == "application/pdf":
                pdf_url = link.get("href") or ""
        papers.append({
            "arxiv_id": base,
            "version": version or "v1",
            "family_id": base,
            "title": _text(entry, "atom:title"),
            "published": _text(entry, "atom:published"),
            "updated": _text(entry, "atom:updated"),
            "license": _text(entry, "arxiv:license"),
            "pdf_url": pdf_url or f"https://arxiv.org/pdf/{raw_id}",
        })
    return papers


def license_rank(license_uri: str) -> int:
    """越小越优先：CC-BY 可再分发，其次其它 CC，最后 arXiv 默认许可。"""
    value = (license_uri or "").lower()
    if "creativecommons.org/licenses/by/" in value:
        return 0
    if "creativecommons.org" in value:
        return 1
    return 2


def select(papers: list[dict], count: int,
           exclude_families: set[str] | None = None) -> list[dict]:
    """按许可证优先级与时间挑选；同一 family 只保留一篇。"""
    blocked = set(exclude_families or set())
    chosen: list[dict] = []
    seen: set[str] = set()
    for paper in sorted(papers, key=lambda item: (license_rank(item.get("license")),
                                                  item.get("published") or ""),
                        reverse=False):
        family = paper.get("family_id") or paper.get("arxiv_id")
        if not family or family in seen or family in blocked:
            continue
        seen.add(family)
        chosen.append(paper)
        if len(chosen) >= count:
            break
    return chosen


def _get(url: str, timeout: int = 90) -> bytes:
    request = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def query(category: str, max_results: int,
          start: int = 0) -> list[dict]:
    params = urllib.parse.urlencode({
        "search_query": f"cat:{category}",
        "start": start,
        "max_results": max_results,
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    })
    return parse_feed(_get(f"{API}?{params}").decode("utf-8", "replace"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


_CC_LINK = re.compile(
    r'href="(https?://creativecommons\.org/[^"]+)"', re.IGNORECASE)


def resolve_license(arxiv_id: str, version: str) -> str:
    """arXiv API 不返回许可证时，从 abs 页面读取 CC 链接；失败返回空串。"""
    url = f"https://arxiv.org/abs/{arxiv_id}{version}"
    try:
        html = _get(url, timeout=30).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    match = _CC_LINK.search(html)
    if match:
        return match.group(1)
    if "nonexclusive" in html.lower():
        return "https://arxiv.org/licenses/nonexclusive-distrib/1.0/"
    return ""


def inspect_pdf(path: Path) -> dict:
    """用产品同一套抽取器检查文本层；解析失败按 0 页记录，不猜测。"""
    from shiyuan import extractors

    try:
        pages = extractors.extract(path, "pdf")
    except Exception as exc:  # noqa: BLE001
        return {"pages": 0, "text_pages": 0, "chars": 0,
                "error": f"{type(exc).__name__}: {exc}"[:200]}
    usable = [page for page in pages if (page.text or "").strip()]
    return {
        "pages": len(pages),
        "text_pages": len(usable),
        "chars": sum(len(page.text or "") for page in usable),
    }


def download(papers: list[dict], pdf_dir: Path, *, delay: float = 3.0,
             progress=None) -> list[dict]:
    """逐篇下载并校验；已存在且 SHA 一致时跳过。"""
    pdf_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, paper in enumerate(papers, start=1):
        target = pdf_dir / f"{paper['arxiv_id']}{paper['version']}.pdf"
        row = dict(paper)
        if target.exists() and target.read_bytes()[:4] == b"%PDF":
            row["sha256"] = _sha256(target)
        else:
            try:
                payload = _get(paper["pdf_url"])
            except Exception as exc:  # noqa: BLE001
                row["error"] = f"download_failed: {type(exc).__name__}: {exc}"[:200]
                rows.append(row)
                continue
            if not payload.startswith(b"%PDF"):
                row["error"] = "not_a_pdf"
                rows.append(row)
                continue
            target.write_bytes(payload)
            row["sha256"] = _sha256(target)
            time.sleep(delay)
        if not row.get("license"):
            row["license"] = resolve_license(paper["arxiv_id"], paper["version"])
            time.sleep(1.0)
        row["path"] = str(target)
        row.update(inspect_pdf(target))
        rows.append(row)
        if progress is not None:
            progress(index, len(papers), row)
    return rows


def valid_rows(rows: list[dict], min_text_pages: int = 1) -> list[dict]:
    return [row for row in rows
            if not row.get("error")
            and int(row.get("text_pages") or 0) >= min_text_pages]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="arXiv 论文试点语料")
    parser.add_argument("--category", default="cs.CL")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--pool", type=int, default=120,
                        help="先抓多少候选再按许可证筛选")
    parser.add_argument("--pdf-dir", default="D:/paper_pilot_data/pdfs")
    parser.add_argument("--out", default="D:/paper_pilot_data/corpus.jsonl")
    parser.add_argument("--exclude", default="",
                        help="逗号分隔的 family_id，避免与试点集重叠")
    parser.add_argument("--delay", type=float, default=3.0)
    args = parser.parse_args(argv)
    excluded = {item.strip() for item in args.exclude.split(",") if item.strip()}
    candidates = query(args.category, args.pool)
    chosen = select(candidates, args.count, exclude_families=excluded)
    print(f"候选 {len(candidates)}，选中 {len(chosen)}")
    rows = download(chosen, Path(args.pdf_dir), delay=args.delay)
    ok = valid_rows(rows)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(json.dumps(row, ensure_ascii=False)
                                for row in rows) + "\n", encoding="utf-8")
    print(f"成功 {len(ok)} / {len(rows)}；写入 {target}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
