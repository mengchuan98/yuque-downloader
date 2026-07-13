"""
语雀知识库 / 文档下载核心模块
- 用 Playwright 无头浏览器真实渲染页面（保真格式）
- 支持知识库密码
- 支持整库批量下载（每篇一个文件，文件名=语雀原标题）
- 图片本地化，CSS 内联，离线可看
"""
from __future__ import annotations

import asyncio
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlparse, unquote

from playwright.async_api import async_playwright, Browser, Page, Response

ILLEGAL = re.compile(r'[\\/:*?"<>|\r\n\t]')


def safe_name(name: str, max_len: int = 100) -> str:
    """把语雀标题转成安全的文件名，尽量保持原名。"""
    name = (name or "").strip()
    name = unquote(name)
    name = ILLEGAL.sub("_", name)
    name = name.strip(". ").strip()
    if not name:
        name = "untitled"
    name = re.sub(r"\s+", " ", name)
    return name[:max_len]


def parse_yuque_url(url: str):
    """返回 (user, repo, slug, base)。slug 为 None 表示整库地址。"""
    p = urlparse(url)
    host = p.netloc or "www.yuque.com"
    parts = [x for x in p.path.split("/") if x]
    user = repo = slug = None
    if len(parts) >= 1:
        user = parts[0]
    if len(parts) >= 2:
        repo = parts[1]
    if len(parts) >= 3:
        slug = parts[2]
    base = f"https://{host}"
    return user, repo, slug, base


def _norm_url(u: str) -> str:
    if not u:
        return u
    if u.startswith("//"):
        return "https:" + u
    return u


def _slug_from_href(href: str, user: str, repo: str):
    p = urlparse(href)
    parts = [x for x in p.path.split("/") if x]
    if len(parts) >= 3 and parts[0] == user and parts[1] == repo:
        return parts[2]
    return None


async def _scroll_to_load(page: Page):
    """滚动页面以触发懒加载图片。"""
    try:
        height = await page.evaluate("document.body.scrollHeight")
        step = 700
        for y in range(0, max(int(height), 1), step):
            await page.evaluate(f"window.scrollTo(0, {y})")
            await asyncio.sleep(0.12)
        await page.evaluate("window.scrollTo(0, 0)")
    except Exception:
        pass


async def _wait_article(page: Page, timeout: int = 20000):
    try:
        await page.wait_for_selector(
            "#doc .ne-viewer, .ne-viewer, #doc .doc-reader", timeout=timeout)
        return True
    except Exception:
        return False


async def _handle_password(page: Page, password: str, log):
    # 语雀密码框可能是 type=password，也可能是 type=text(ant-input)
    sel_inp = 'input[type="password"], input.ant-input, input.index-module_input_dXPo8'
    inp = await page.query_selector(sel_inp)
    if not inp:
        return False
    if not password:
        raise RuntimeError("该语雀内容需要密码，请在密码框中填写访问密码。")
    await inp.fill(password)
    await asyncio.sleep(0.3)
    clicked = False
    for sel in [
        'button:has-text("确定")', 'button:has-text("进入")',
        'button:has-text("提交")', 'button:has-text("验证")',
        'button:has-text("确认")',
        '.ant-modal button[type="submit"]', 'button.ant-btn-primary',
        '[role="button"]:has-text("确定")',
    ]:
        try:
            btn = page.locator(sel).first
            if await btn.count() and await btn.is_visible():
                await btn.click(timeout=3000)
                clicked = True
                break
        except Exception:
            continue
    if not clicked:
        # 重新取句柄，避免 React 重渲染导致旧句柄失效；回车加超时容错
        inp2 = await page.query_selector(sel_inp)
        if inp2:
            try:
                await inp2.press("Enter", timeout=5000)
            except Exception:
                pass
    log("已提交密码，等待解锁…")
    try:
        await page.wait_for_selector('input.ant-input, input[type="password"]',
                                      state="detached", timeout=15000)
    except Exception:
        pass
    return True


async def _collect_css(page: Page, ctx) -> str:
    """收集页面样式表并内联，保持语雀排版（只调用一次即可）。"""
    try:
        hrefs = await page.eval_on_selector_all(
            'link[rel="stylesheet"]', "els => els.map(e => e.href)")
    except Exception:
        hrefs = []
    parts = []
    for href in hrefs:
        try:
            r = await ctx.request.get(_norm_url(href), timeout=20000)
            if r.status == 200:
                parts.append(await r.text())
        except Exception:
            continue
    return "\n".join(parts)


async def _download_images(page: Page, ctx, html: str, img_dir: Path, log) -> tuple[str, int]:
    img_dir.mkdir(parents=True, exist_ok=True)
    srcs = set(re.findall(r'<img[^>]+src="([^"]+)"', html))
    datasrcs = set(re.findall(r'<img[^>]+data-src="([^"]+)"', html))
    bgs = set(re.findall(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)', html))
    bgs = {u for u in bgs if not u.startswith("data:")}
    all_urls = set()
    for u in list(srcs) + list(datasrcs) + list(bgs):
        u = _norm_url(u)
        if u and u.startswith("http"):
            all_urls.add(u)

    mapping = {}
    count = 0
    for u in all_urls:
        try:
            r = await ctx.request.get(
                u, headers={"Referer": "https://www.yuque.com/"},
                timeout=30000)
            if r.status != 200:
                log(f"  图片跳过(HTTP {r.status}): {u[:80]}")
                continue
            data = await r.body()
            fname = unquote(urlparse(u).path.split("/")[-1]) or f"img_{count}"
            fname = re.sub(r"[\\/:*?\"<>|]", "_", fname)
            if "." not in fname:
                fname += ".png"
            base, ext = os.path.splitext(fname)
            cand = fname
            i = 1
            while (img_dir / cand).exists():
                cand = f"{base}_{i}{ext}"
                i += 1
            (img_dir / cand).write_bytes(data)
            mapping[u] = f"images/{cand}"
            count += 1
        except Exception as e:
            log(f"  图片下载失败: {u[:90]} ({e})")
            continue
    for orig, local in mapping.items():
        html = html.replace(f'src="{orig}"', f'src="{local}"')
        html = html.replace(f'data-src="{orig}"', f'data-src="{local}"')
        html = html.replace(f'"{orig}"', f'"{local}"')
    log(f"  已下载 {count} 张图片")
    return html, count


async def _extract_article(page: Page):
    await _scroll_to_load(page)
    await asyncio.sleep(0.3)
    doc_title = await page.title()
    for sel in ["#doc .doc-title", ".ne-viewer-title", "#doc h1", ".ne-viewer h1"]:
        try:
            el = await page.query_selector(sel)
            if el:
                t = (await el.inner_text()).strip()
                if t:
                    doc_title = t
                    break
        except Exception:
            continue
    node = None
    for sel in [".ne-viewer", "#doc .ne-viewer", "#doc .doc-reader", "#doc"]:
        try:
            el = await page.query_selector(sel)
            if el:
                node = el
                break
        except Exception:
            continue
    if node is None:
        raise RuntimeError("未能定位到文档正文内容。")
    article_html = await node.inner_html()
    return doc_title, article_html


def _parse_catalog_json(data, user: str, repo: str):
    out = []
    nodes = None
    if isinstance(data, dict):
        nodes = data.get("data")
        if nodes is None and isinstance(data.get("nodes"), list):
            nodes = data["nodes"]
    if isinstance(data, list):
        nodes = data
    if not isinstance(nodes, list):
        return out

    CONTAINER = {"group", "Group", "dir", "column", "toc", "Toc"}

    def walk(ns):
        for n in ns:
            if not isinstance(n, dict):
                continue
            t = n.get("type")
            doc = n.get("doc") or {}
            children = n.get("child_nodes") or n.get("children") or []
            if isinstance(children, list) and children:
                walk(children)
                continue
            slug = doc.get("slug") or n.get("slug") or n.get("url")
            title = doc.get("title") or n.get("title") or "未命名"
            is_doc = bool(doc) or (t in ("Doc", "doc")) or (
                slug and t not in CONTAINER)
            if slug and is_doc:
                s = _slug_from_href(slug, user, repo) if "/" in str(slug) else slug
                if s:
                    out.append({
                        "title": title,
                        "slug": s,
                        "url": f"https://www.yuque.com/{user}/{repo}/{s}",
                    })

    walk(nodes)
    return out


async def run(config: dict, log=print):
    url = config["url"].strip()
    password = config.get("password", "") or ""
    out_dir = Path(config["out_dir"]).expanduser().absolute()
    formats = config.get("formats") or ["html"]
    download_images = config.get("download_images", True)
    whole_book = config.get("whole_book", False)

    out_dir.mkdir(parents=True, exist_ok=True)
    user, repo, slug, base = parse_yuque_url(url)
    if not (user and repo):
        raise ValueError("无法解析语雀链接，请检查 URL。")

    results = {"docs": [], "errors": []}
    cached_css = None

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(
            headless=True, args=["--no-sandbox"])
        ctx = await browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0 Safari/537.36"),
            locale="zh-CN")
        page = await ctx.new_page()

        captured = []

        def on_response(resp: Response):
            u = resp.url
            if "/api/catalog_nodes" in u or "/api/docs?book_id" in u:
                captured.append(resp)

        page.on("response", on_response)

        if whole_book or slug is None:
            start_url = f"{base}/{user}/{repo}"
        else:
            start_url = f"{base}/{user}/{repo}/{slug}"

        log(f"打开：{start_url}")
        try:
            await page.goto(start_url, wait_until="load", timeout=30000)
        except Exception as e:
            log(f"页面打开提示：{e}")
        await _handle_password(page, password, log)

        doc_list = []
        if whole_book or slug is None:
            log("正在读取知识库目录…")
            await asyncio.sleep(2.5)
            for resp in captured:
                try:
                    j = await resp.json()
                except Exception:
                    continue
                doc_list += _parse_catalog_json(j, user, repo)
            # 去重
            seen, uniq = set(), []
            for d in doc_list:
                if d["slug"] not in seen:
                    seen.add(d["slug"])
                    uniq.append(d)
            doc_list = uniq
            if not doc_list:
                log("接口未捕获到目录，尝试从侧边栏抓取…")
                doc_list = await _enumerate_via_sidebar(page, user, repo, log)
            # 单篇链接但要求整库时，确保当前篇在列表
            if slug and not any(d["slug"] == slug for d in doc_list):
                doc_list.insert(0, {
                    "title": "当前文档",
                    "slug": slug,
                    "url": f"{base}/{user}/{repo}/{slug}",
                })
        else:
            doc_list = [{
                "title": "当前文档",
                "slug": slug,
                "url": f"{base}/{user}/{repo}/{slug}",
            }]

        log(f"共发现 {len(doc_list)} 篇文档")
        total = len(doc_list)

        for idx, d in enumerate(doc_list, 1):
            log(f"[{idx}/{total}] 下载：{d['title']}")
            try:
                await page.goto(d["url"], wait_until="load", timeout=30000)
                await _handle_password(page, password, log)
                ok = await _wait_article(page, timeout=20000)
                if not ok:
                    raise RuntimeError("未渲染出正文（可能需要密码或页面异常）。")
                title, article_html = await _extract_article(page)

                if download_images:
                    img_dir = out_dir / "images"
                    article_html, nimg = await _download_images(
                        page, ctx, article_html, img_dir, log)
                else:
                    nimg = 0

                # 仅首次收集 CSS，之后复用
                if "html" in formats and cached_css is None:
                    cached_css = await _collect_css(page, ctx) if download_images else ""

                fname = safe_name(title)
                saved = []
                if "html" in formats:
                    html_doc = _build_html(title, article_html, cached_css or "")
                    f = _uniq_path(out_dir / f"{fname}.html")
                    f.write_text(html_doc, encoding="utf-8")
                    saved.append(str(f))
                if "markdown" in formats:
                    md = _html_to_markdown(article_html)
                    f = _uniq_path(out_dir / f"{fname}.md")
                    f.write_text(f"# {title}\n\n{md}", encoding="utf-8")
                    saved.append(str(f))

                results["docs"].append({
                    "title": title, "file": saved, "images": nimg})
                log(f"    已保存：{', '.join(saved)}")
            except Exception as e:
                err = f"{d.get('title','?')}: {e}"
                results["errors"].append(err)
                log(f"    失败：{err}")

        await browser.close()

    log(f"完成。成功 {len(results['docs'])} 篇，失败 {len(results['errors'])} 篇。")
    return results


async def _enumerate_via_sidebar(page: Page, user: str, repo: str, log):
    try:
        await page.goto(f"https://www.yuque.com/{user}/{repo}",
                        wait_until="load", timeout=30000)
    except Exception:
        pass
    await asyncio.sleep(1.5)
    try:
        items = await page.eval_on_selector_all(
            f'a[href*="/{user}/{repo}/"]',
            "els => els.map(e => ({href: e.href, text: (e.innerText||'').trim()}))")
    except Exception:
        items = []
    docs = []
    seen = set()
    for it in items:
        s = _slug_from_href(it["href"], user, repo)
        if s and s not in seen:
            seen.add(s)
            docs.append({"title": it["text"] or "未命名",
                         "slug": s, "url": it["href"]})
    return docs


def _uniq_path(path: Path) -> Path:
    if not path.exists():
        return path
    base, ext = path.stem, path.suffix
    i = 1
    while True:
        cand = path.parent / f"{base}_{i}{ext}"
        if not cand.exists():
            return cand
        i += 1


def _build_html(title: str, article_html: str, css: str) -> str:
    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">\n"
        f"<title>{title}</title>\n"
        f"<style>\n{css}\n</style>\n"
        "</head>\n<body>\n"
        f"<article class=\"ne-viewer\">{article_html}</article>\n"
        "</body>\n</html>\n"
    )


def _html_to_markdown(html: str) -> str:
    try:
        from markdownify import markdownify as md
        return md(html, heading_style="ATX", bullets="-")
    except Exception:
        return html


# ---------------- CLI 直接调用 ----------------
if __name__ == "__main__":
    import sys
    import json as _json

    def _clog(msg):
        print(msg, flush=True)

    cfg = {
        "url": sys.argv[1] if len(sys.argv) > 1 else "",
        "password": sys.argv[2] if len(sys.argv) > 2 else "",
        "out_dir": sys.argv[3] if len(sys.argv) > 3 else "./yuque_output",
        "formats": ["html", "markdown"],
        "download_images": True,
        "whole_book": True,
    }
    if not cfg["url"]:
        print("用法: python core.py <语雀URL> [密码] [输出目录]")
        sys.exit(1)
    res = asyncio.run(run(cfg, _clog))
    print(_json.dumps(res, ensure_ascii=False, indent=2))
