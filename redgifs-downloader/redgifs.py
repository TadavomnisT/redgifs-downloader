#!/usr/bin/env python3

import argparse
import json
import os
import re
import sys
import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

__version__ = "1.6.0"

parser = argparse.ArgumentParser(
    formatter_class=argparse.RawDescriptionHelpFormatter,
    description=f"Download videos from redgifs.com\nVersion: {__version__}",
)
parser.add_argument("url", nargs="?", help="The RedGifs watch URL.")
parser.add_argument("-f", "--file", metavar="", help="File path containing URLs.")
parser.add_argument("-q", "--quiet", action="store_true", help="No verbose outputs.")
parser.add_argument("-w", "--wait", type=float, default=6.9, metavar="", help="Wait between URLs in -f mode.")
parser.add_argument("-ns", "--no-save", action="store_true", help="Don't save the video, just print the MP4 URL.")
args = parser.parse_args()

vprint = print if not args.quiet else lambda *a, **k: None

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

API_ROOT = "https://api.redgifs.com"
TOKEN_URL = API_ROOT + "/v2/auth/temporary"
MAX_AUTH_TRIES = 10

COMMON_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Referer": "https://www.redgifs.com/",
    "Origin": "https://www.redgifs.com",
}


def check_url(url):
    o = urlparse(url)
    if o.scheme not in ("http", "https"):
        raise ValueError("URL must be HTTP or HTTPS")
    if "redgifs.com" not in o.netloc:
        raise ValueError(f"Invalid URL: {url}")
    if not re.search(r"/(watch|ifr)/[^/?#]+", o.path):
        raise ValueError(f"Invalid RedGifs watch URL: {url}")
    return o.geturl()


def request_text(url, headers=None, method="GET", timeout=30):
    h = dict(COMMON_HEADERS)
    if headers:
        h.update(headers)
    req = Request(url, headers=h, method=method)
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def request_json(url, headers=None, method="GET", timeout=30):
    return json.loads(request_text(url, headers=headers, method=method, timeout=timeout))


def get_gif_id(url):
    return urlparse(url).path.rstrip("/").split("/")[-1]


def get_temp_token():
    # The v2 auth endpoint answers GET now; POST returns 404.
    # Try GET first and keep POST as a fallback in case it comes back.
    last_err = None
    for method in ("GET", "POST"):
        try:
            data = request_json(TOKEN_URL, headers=api_headers(None), method=method, timeout=20)
            token = data.get("token") or data.get("accessToken") or data.get("access_token")
            if not token:
                raise RuntimeError(f"Could not get temporary token: {data}")
            return token
        except HTTPError as e:
            last_err = e
            if e.code not in (404, 405):
                raise
    raise RuntimeError(f"Could not get temporary token: {last_err}")


def api_headers(token=None):
    h = dict(COMMON_HEADERS)
    h["Accept"] = "application/json"
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def api_request(path, tries=MAX_AUTH_TRIES):
    # The temporary token is bound to the requester's IP address and User-Agent
    # (claims 'valid_addr'/'valid_agent'). If either changes the API answers
    # 401 WrongSender, so on 401/403 we simply fetch a fresh token and retry.
    token = os.environ.get("REDGIFS_TOKEN")
    last_err = None
    for _ in range(tries):
        if not token:
            try:
                token = get_temp_token()
            except (HTTPError, URLError) as e:
                last_err = e
                time.sleep(1.0)
                continue
        try:
            return request_json(API_ROOT + path, headers=api_headers(token), timeout=30)
        except HTTPError as e:
            last_err = e
            if e.code in (401, 403):
                token = None
                time.sleep(0.8)
                continue
            raise RuntimeError(f"API error {e.code} for {path}")
    raise RuntimeError(f"API request failed after {tries} attempts: {last_err}")


def fetch_gif(gif_id):
    data = api_request(f"/v2/gifs/{gif_id.lower()}")
    gif = data.get("gif") or data.get("gifs") or data
    if not isinstance(gif, dict) or not gif:
        raise RuntimeError("Unexpected gif response")
    return gif


def pick_best_url(obj):
    found = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                kl = k.lower()
                if isinstance(v, str) and v.startswith("http"):
                    if any(t in kl for t in ("mp4", "url", "video", "hd", "sd")):
                        found.append(v)
                else:
                    walk(v)
        elif isinstance(x, list):
            for item in x:
                walk(item)

    walk(obj)

    mp4s = [u for u in found if ".mp4" in u]
    if mp4s:
        mp4s.sort(key=lambda u: (("hd" not in u.lower()), ("sd" in u.lower()), len(u)))
        return mp4s[0]
    return None


def urls_from_gif(gif):
    # Prefer the sound variants (hd/sd) over the muted (-silent) one.
    urls = gif.get("urls") or {}
    primary = None
    for key in ("hd", "sd"):
        u = urls.get(key)
        if isinstance(u, str) and u.startswith("http"):
            primary = u
            break
    silent = urls.get("silent") if isinstance(urls.get("silent"), str) else None
    if not primary:
        primary = pick_best_url(gif)
    return primary, silent


def extract_from_html(html):
    patterns = [
        r'https://api\.redgifs\.com/v2/gifs/[^"\']+/files/[^"\']+\.mp4[^"\']*',
        r'https://[^"\']+\.mp4[^"\']*',
    ]
    for pat in patterns:
        m = re.search(pat, html)
        if m:
            return m.group(0)
    return None


def download_with_progress(url, filename, headers=None, chunk_size=1024 * 256):
    h = {"User-Agent": UA, "Referer": "https://www.redgifs.com/"}
    if headers:
        h.update(headers)

    req = Request(url, headers=h)
    with urlopen(req, timeout=60) as resp:
        total = resp.headers.get("Content-Length")
        total = int(total) if total and total.isdigit() else None

        downloaded = 0
        last_pct = -1

        with open(filename, "wb") as f:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)

                if total:
                    pct = int(downloaded * 100 / total)
                    if pct != last_pct:
                        last_pct = pct
                        mb_done = downloaded / (1024 * 1024)
                        mb_total = total / (1024 * 1024)
                        vprint(f"\r[v] Downloading... {pct}% ({mb_done:.2f}/{mb_total:.2f} MB)", end="", flush=True)
                else:
                    mb_done = downloaded / (1024 * 1024)
                    vprint(f"\r[v] Downloading... {mb_done:.2f} MB", end="", flush=True)

        vprint()


def get_content(url, no_save):
    url = check_url(url)
    gif_id = get_gif_id(url)

    mp4_url = None
    fallback_url = None

    vprint("\n[v] Fetching gif info via API")
    try:
        gif = fetch_gif(gif_id)
        mp4_url, fallback_url = urls_from_gif(gif)
        if mp4_url:
            vprint(f"[v] hasAudio: {gif.get('hasAudio')}, duration: {gif.get('duration')}s")
    except (HTTPError, URLError, RuntimeError, json.JSONDecodeError) as e:
        vprint(f"[!] API failed: {e}")

    if not mp4_url:
        vprint("[v] Falling back to watch page HTML")
        html = request_text(url, timeout=30)
        mp4_url = extract_from_html(html)
        if not mp4_url:
            raise RuntimeError("Could not locate an MP4 URL")
        mp4_url = mp4_url.replace("-silent", "")

    vprint("[v] Found MP4:", mp4_url)

    if no_save:
        return mp4_url

    filename = mp4_url.split("/")[-1].split("?")[0]
    if not filename.endswith(".mp4"):
        filename += ".mp4"

    vprint("[v] Downloading file...")
    try:
        download_with_progress(mp4_url, filename)
    except HTTPError as e:
        if fallback_url and fallback_url != mp4_url:
            vprint(f"\n[!] Download failed ({e.code}), retrying with silent variant")
            download_with_progress(fallback_url, filename)
        else:
            raise

    vprint(f"[*] Downloaded: {filename}")
    return mp4_url


def get_from_file(file, wait, no_save):
    with open(file, encoding="utf-8") as f:
        urls = [line.strip() for line in f if line.strip()]

    out = []
    for i, url in enumerate(urls):
        out.append(get_content(url, no_save))
        if i != len(urls) - 1:
            time.sleep(wait)
    return out


if __name__ == "__main__":
    try:
        if args.url:
            mp4 = get_content(args.url, args.no_save)
            if args.no_save:
                print(mp4)
        elif args.file:
            mp4s = get_from_file(args.file, args.wait, args.no_save)
            if args.no_save:
                print("\n" + "\n".join(mp4s))
            else:
                print("\nDownload complete.")
        else:
            parser.print_help(sys.stderr)
            sys.exit(1)

    except KeyboardInterrupt:
        print("\n[!] Keyboard Interrupt\n")
    except (HTTPError, URLError, ValueError, RuntimeError, json.JSONDecodeError) as e:
        print(f"[!] Error: {e}")
        sys.exit(1)
