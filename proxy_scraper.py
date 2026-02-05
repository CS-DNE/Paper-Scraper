#!/usr/bin/env python3
import argparse
import csv
import json
import os
import re
import sys
from urllib.parse import quote, urlparse

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
from bs4 import BeautifulSoup
import trafilatura
import fitz


PROXY_BASE = "https://proxyiub.uits.iu.edu/login?url="


def ensure_dirs(papers_dir: str, tables_dir: str, text_dir: str) -> None:
    os.makedirs(papers_dir, exist_ok=True)
    os.makedirs(tables_dir, exist_ok=True)
    os.makedirs(text_dir, exist_ok=True)


def build_proxy_url(target_url: str) -> str:
    return f"{PROXY_BASE}{quote(target_url, safe=':/?&=#')}"


def sanitize_filename(name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9._-]", "_", name)
    return name[:200] if len(name) > 200 else name


def find_pdf_links(page) -> list:
    # Try multiple heuristics to find PDF links
    selectors = [
        "a[href$='.pdf']",
        "a[href*='/pdf']",
        "a[href*='application/pdf']",
        "a:has-text('PDF')",
        "a:has-text('Full Text PDF')",
        "a:has-text('Download PDF')",
    ]
    links = set()
    for sel in selectors:
        try:
            for el in page.locator(sel).all():
                href = el.get_attribute("href")
                if href:
                    links.add(href)
        except Exception:
            pass
    # Normalize to absolute URLs when possible
    abs_links = []
    base = page.url
    for href in links:
        try:
            abs_links.append(page.evaluate("(href) => new URL(href, window.location.href).href", href))
        except Exception:
            abs_links.append(href)
    return list(dict.fromkeys(abs_links))


def extract_metadata_from_page(page) -> dict:
    meta = {}
    try:
        html = page.content()
        soup = BeautifulSoup(html, "lxml")
        # Standard citation meta tags used by many publishers
        def get_meta(name):
            el = soup.find("meta", attrs={"name": name})
            return el["content"].strip() if el and el.has_attr("content") else ""

        meta["title"] = get_meta("citation_title") or (soup.title.string.strip() if soup.title else "")
        meta["doi"] = get_meta("citation_doi") or get_meta("dc.identifier")
        meta["journal"] = get_meta("citation_journal_title")
        meta["year"] = get_meta("citation_publication_date") or get_meta("citation_year")
        meta["abstract"] = get_meta("citation_abstract") or get_meta("dc.description")
        # Authors can have multiple meta tags
        authors = [m["content"].strip() for m in soup.find_all("meta", attrs={"name": "citation_author"}) if m.has_attr("content")]
        meta["authors"] = authors
        keywords = [m["content"].strip() for m in soup.find_all("meta", attrs={"name": "citation_keywords"}) if m.has_attr("content")]
        meta["keywords"] = keywords
    except Exception:
        pass
    return meta


def extract_fulltext_from_html(html: str) -> str:
    try:
        text = trafilatura.extract(html, include_comments=False, include_images=False)
        return text or ""
    except Exception:
        return ""


def extract_fulltext_from_pdf(pdf_path: str) -> str:
    try:
        doc = fitz.open(pdf_path)
        parts = []
        for page in doc:
            parts.append(page.get_text())
        doc.close()
        return "\n".join(parts)
    except Exception:
        return ""


def download_pdf_via_playwright(context, page, pdf_url: str, papers_dir: str) -> tuple:
    # Try direct download first
    filename = sanitize_filename(os.path.basename(urlparse(pdf_url).path) or "paper.pdf")
    dest_path = os.path.join(papers_dir, filename)
    try:
        with page.expect_download(timeout=15000) as dl_info:
            page.goto(pdf_url, wait_until="domcontentloaded")
        download = dl_info.value
        download.save_as(dest_path)
        return dest_path, "download"
    except PlaywrightTimeoutError:
        pass
    except Exception:
        pass

    # Try opening in popup then request API
    try:
        with page.expect_popup(timeout=15000) as pop_info:
            page.goto(pdf_url, wait_until="domcontentloaded")
        popup = pop_info.value
        final_pdf_url = popup.url
    except PlaywrightTimeoutError:
        final_pdf_url = pdf_url
    except Exception:
        final_pdf_url = pdf_url

    # Use Playwright's request context to fetch bytes
    try:
        resp = context.request.get(final_pdf_url, timeout=20000)
        if resp.ok:
            content = resp.body()
            if not filename.lower().endswith(".pdf"):
                filename += ".pdf"
            dest_path = os.path.join(papers_dir, filename)
            with open(dest_path, "wb") as f:
                f.write(content)
            return dest_path, "request"
    except Exception:
        pass

    return None, "failed"


def scrape_one(context, page, target_url: str, papers_dir: str, text_dir: str, download: bool, wait_seconds: int) -> dict:
    record = {
        "input_url": target_url,
        "proxy_url": build_proxy_url(target_url),
        "final_url": "",
        "title": "",
        "pdf_url": "",
        "pdf_path": "",
        "status": "start",
        "notes": "",
        # Extended fields
        "authors": [],
        "journal": "",
        "year": "",
        "doi": "",
        "abstract": "",
        "keywords": [],
        "text_method": "",
        "text_path": "",
    }

    try:
        page.goto(record["proxy_url"], wait_until="domcontentloaded", timeout=60000)
        if wait_seconds > 0:
            page.wait_for_timeout(wait_seconds * 1000)
    except PlaywrightTimeoutError:
        record["status"] = "timeout"
        record["notes"] = "Navigation timed out"
        return record
    except Exception as e:
        record["status"] = "error"
        record["notes"] = f"Navigation error: {e}"
        return record

    try:
        record["final_url"] = page.url
        record["title"] = page.title()
    except Exception:
        pass

    # Metadata from page
    try:
        meta = extract_metadata_from_page(page)
        for k in ["title", "doi", "journal", "year", "abstract", "authors", "keywords"]:
            v = meta.get(k)
            if v:
                record[k] = v
    except Exception:
        pass

    # Only handle PDFs when download is enabled
    if download:
        try:
            pdf_links = find_pdf_links(page)
            if pdf_links:
                record["pdf_url"] = pdf_links[0]
                path, how = download_pdf_via_playwright(context, page, record["pdf_url"], papers_dir)
                if path:
                    record["pdf_path"] = path
                    record["status"] = f"pdf_{how}"
                    # Extract text from downloaded PDF
                    text = extract_fulltext_from_pdf(path)
                    if text:
                        base = os.path.splitext(os.path.basename(path))[0]
                        tpath = os.path.join(text_dir, sanitize_filename(base) + ".txt")
                        with open(tpath, "w", encoding="utf-8") as tf:
                            tf.write(text)
                        record["text_method"] = "pdf"
                        record["text_path"] = tpath
                    else:
                        record["notes"] = (record["notes"] + " | " if record["notes"] else "") + "PDF text extraction failed"
                else:
                    record["status"] = "pdf_not_downloaded"
            else:
                record["status"] = "no_pdf"
        except Exception as e:
            record["status"] = "error_pdf"
            record["notes"] = f"PDF handling error: {e}"
    else:
        record["status"] = "html_only"

    # If no PDF text was obtained, try HTML full text extraction
    if not record.get("text_path"):
        try:
            html = page.content()
            text = extract_fulltext_from_html(html)
            if text:
                base = sanitize_filename(record.get("title") or urlparse(record.get("final_url") or record.get("input_url")).netloc)
                tpath = os.path.join(text_dir, base + ".txt")
                with open(tpath, "w", encoding="utf-8") as tf:
                    tf.write(text)
                record["text_method"] = "html"
                record["text_path"] = tpath
                if record["status"] in ["no_pdf", "html_only"]:
                    record["status"] = "html_text"
            else:
                record["notes"] = (record["notes"] + " | " if record["notes"] else "") + "HTML text extraction failed"
        except Exception as e:
            record["notes"] = (record["notes"] + " | " if record["notes"] else "") + f"HTML extraction error: {e}"

    return record


def write_csv(rows: list, csv_path: str) -> None:
    cols = ["input_url", "proxy_url", "final_url", "title", "pdf_url", "pdf_path", "status", "notes"]
    write_header = not os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        if write_header:
            w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in cols})


def write_jsonl(rows: list, jsonl_path: str) -> None:
    with open(jsonl_path, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def interactive_login(playwright, headless: bool, storage_state_path: str) -> None:
    browser = playwright.chromium.launch(headless=headless)
    context = browser.new_context()
    page = context.new_page()
    # Use a benign URL to initiate login; user will complete SSO/MFA manually
    login_url = build_proxy_url("https://www.example.com/")
    print("Opening login page. Please complete IU SSO/MFA in the browser window.")
    page.goto(login_url, wait_until="domcontentloaded")
    try:
        page.wait_for_timeout(5000)
    except Exception:
        pass
    input("Press Enter after login is fully completed and you can access a proxied page...")
    context.storage_state(path=storage_state_path)
    print(f"Saved authenticated storage state to: {storage_state_path}")
    browser.close()


def main():
    parser = argparse.ArgumentParser(description="Access and optionally download papers via IU proxy.")
    parser.add_argument("--url", help="Single target URL (DOI or publisher)")
    parser.add_argument("--urls-file", help="Path to a text file of URLs, one per line")
    parser.add_argument("--download", action="store_true", help="Download PDFs when found")
    parser.add_argument("--headless", action="store_true", help="Run browser headless (default true)")
    parser.add_argument("--no-headless", action="store_true", help="Run with visible browser (overrides --headless)")
    parser.add_argument("--storage", default=".auth_storage.json", help="Path to Playwright storage state JSON")
    parser.add_argument("--wait-seconds", type=int, default=0, help="Seconds to wait after page load for manual steps")
    parser.add_argument("--login", action="store_true", help="Open a browser to log in and save storage state")
    parser.add_argument("--papers-dir", default="papers", help="Directory to save PDFs")
    parser.add_argument("--tables-dir", default="tables", help="Directory to save CSV logs")
    parser.add_argument("--text-dir", default="papers/text", help="Directory to save extracted text files")
    parser.add_argument("--csv", default="tables/proxy_scrape_log.csv", help="Output CSV path")
    parser.add_argument("--jsonl", default="tables/proxy_scrape_details.jsonl", help="Output JSONL with full metadata and text info")

    args = parser.parse_args()

    if not args.url and not args.urls_file and not args.login:
        print("Provide --url or --urls-file, or run --login to initialize authentication.")
        sys.exit(1)

    papers_dir = args.papers_dir
    tables_dir = args.tables_dir
    text_dir = args.text_dir
    ensure_dirs(papers_dir, tables_dir, text_dir)

    headless = True
    if args.no_headless:
        headless = False
    elif args.headless:
        headless = True

    with sync_playwright() as p:
        if args.login:
            interactive_login(p, headless=False, storage_state_path=args.storage)

        browser = p.chromium.launch(headless=headless)
        # Load storage state if present
        context_kwargs = {}
        if os.path.exists(args.storage):
            context_kwargs["storage_state"] = args.storage
        context = browser.new_context(**context_kwargs)
        page = context.new_page()

        targets = []
        if args.url:
            targets.append(args.url.strip())
        if args.urls_file and os.path.exists(args.urls_file):
            with open(args.urls_file, "r", encoding="utf-8") as f:
                for line in f:
                    u = line.strip()
                    if u:
                        targets.append(u)

        rows = []
        for t in targets:
            r = scrape_one(context, page, t, papers_dir, text_dir, args.download, args.wait_seconds)
            rows.append(r)

        if rows:
            write_csv(rows, args.csv)
            write_jsonl(rows, args.jsonl)
            print(f"Wrote {len(rows)} rows to {args.csv} and {args.jsonl}")

        browser.close()


if __name__ == "__main__":
    main()
