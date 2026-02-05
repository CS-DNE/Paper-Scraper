# IU Proxy Paper Scraper

This script helps you access many paper URLs through Indiana University's proxy (`https://proxyiub.uits.iu.edu/login?url=`), handle authentication via a browser, and optionally download PDFs for personal use. It logs results to a CSV.

Important: Respect copyright and IU usage policies. Use this for personal, licensed access only; do not redistribute downloaded content.

## Quick Start

```zsh
cd /Users/clorissmw/Desktop/dataextraction
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install

# First-time: login to IU proxy and save session
python proxy_scraper.py --login --storage .auth_storage.json --no-headless

# Run the pipeline on the provided URLs file
python proxy_scraper.py --urls-file urls.txt --download --headless --storage .auth_storage.json
```

## Setup

```zsh
cd /Users/clorissmw/Desktop/dataextraction
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install
```

## First-time Login

The IU proxy uses SSO/MFA. Automating login is not reliable via plain HTTP; instead, use a browser once to save cookies (storage state).

```zsh
python proxy_scraper.py --login --storage .auth_storage.json --no-headless
```

This opens a browser; complete IU login. After success, press Enter in the terminal to save the storage state.

## Usage

- Single URL through proxy, metadata only:
```zsh
python proxy_scraper.py --url "https://doi.org/10.1234/example" --headless
```

- Multiple URLs from a file and download PDFs when found:
```zsh
python proxy_scraper.py --urls-file urls.txt --download --headless
```

Outputs:
- PDFs saved under `papers/`
- Extracted full text as `.txt` under `papers/text/` (from PDF or HTML)
- CSV log at `tables/proxy_scrape_log.csv` (`input_url, proxy_url, final_url, title, pdf_url, pdf_path, status, notes`)
- JSONL at `tables/proxy_scrape_details.jsonl` including metadata fields (`authors, journal, year, doi, abstract, keywords, text_method, text_path`)

## Notes
- The proxy base is `https://proxyiub.uits.iu.edu/login?url=`; the script constructs proxied URLs automatically.
- Some publishers embed PDFs in viewers or use popups; the script tries multiple strategies to locate and download the PDF.
- If your session expires, re-run `--login` to refresh the storage state.
- For complex sites (e.g., Elsevier, Wiley), results vary; the CSV helps you triage.
 - Full-text is extracted from PDFs using PyMuPDF and from HTML using Trafilatura; quality depends on the source.

## Troubleshooting
- If PDFs aren't downloaded, run without `--headless` to observe the site behavior.
- Ensure the storage file exists and is recent: `--storage .auth_storage.json`.
- Some links require clicking a "Full Text" button before a PDF link appears; you can adapt selectors in `proxy_scraper.py` if needed.
 - If text extraction is empty, the publisher may use heavy scripting or canvas rendering; prefer the PDF route.

## Sample URLs File
Create `urls.txt` with one URL per line (DOIs or publisher pages):
```
https://doi.org/10.1038/s41586-020-2649-2
https://ieeexplore.ieee.org/document/1234567
https://link.springer.com/article/10.1007/s00158-019-02361-7
```
