#!/usr/bin/env python3

import argparse
import http.client
import json
import os
import re
import socket
import sys
import time
import urllib.request
from urllib.parse import unquote, urlparse
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import HTTPError, URLError

__version__ = "1.7.0"

parser = argparse.ArgumentParser(
    formatter_class=argparse.RawDescriptionHelpFormatter,
    description=f"Download videos from redgifs.com\nVersion: {__version__}",
)
parser.add_argument("url", nargs="?", help="The RedGifs watch URL.")
parser.add_argument("-f", "--file", metavar="", help="File path containing URLs.")
parser.add_argument("-q", "--quiet", action="store_true", help="No verbose outputs.")
parser.add_argument("-w", "--wait", type=float, default=6.9, metavar="", help="Wait between URLs in -f mode.")
parser.add_argument("-ns", "--no-save", action="store_true", help="Don't save the video, just print the MP4 URL.")
parser.add_argument("-x", "--proxy", metavar="PROXY", help="Proxy URL: http://host:port, https://host:port or socks5://host:port (socks5h:// lets the proxy resolve DNS). Credentials go in the URL: http://user:pass@host:port. Can also be set via the REDGIFS_PROXY / HTTP(S)_PROXY environment variables.")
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


# ---------------------------------------------------------------------------
# Proxy support
#
# The proxy comes from (in order of precedence):
#   1. the --proxy flag
#   2. the REDGIFS_PROXY environment variable
#   3. HTTPS_PROXY / HTTP_PROXY (urllib picks these up by itself)
#
# HTTP/HTTPS proxies ride on urllib's own ProxyHandler; https traffic
# goes through a CONNECT tunnel, so the TLS connection still ends at
# redgifs.com (the temporary token stays valid: same proxy exit IP and
# same User-Agent for every request). SOCKS proxies (socks4/4a/5/5h)
# need the optional PySocks package; socks5h/socks4a make the proxy
# resolve the target hostname ("remote DNS"), which is usually what you
# want. Every request the script makes (page fetch, API calls, media
# download) goes through the same opener.
# ---------------------------------------------------------------------------

SOCKS_SCHEMES = ("socks4", "socks4a", "socks5", "socks5h")


def get_proxy():
    """Return the configured proxy URL, or None when no proxy is set."""
    return args.proxy or os.environ.get("REDGIFS_PROXY") or None


def normalize_proxy(proxy):
    """Validate a proxy URL and make its scheme explicit.

    urllib needs a scheme on proxy URLs, so a bare host:port is
    treated as http://. Raises ValueError for anything unusable.
    """
    if "://" not in proxy:
        proxy = "http://" + proxy
    o = urlparse(proxy)
    if o.scheme not in ("http", "https") + SOCKS_SCHEMES:
        raise ValueError(
            f"Unsupported proxy scheme: {o.scheme}:// "
            "(use http, https, socks4, socks4a, socks5 or socks5h)"
        )
    if not o.hostname:
        raise ValueError(f"Proxy URL has no host: {proxy}")
    return o.geturl()


def mask_proxy_password(proxy):
    """Return the proxy URL with the password replaced by *** (for logs)."""
    o = urlparse(proxy)
    if o.username or o.password:
        creds = o.username or ""
        netloc = f"{creds}:***@{o.hostname or ''}"
        if o.port:
            netloc += f":{o.port}"
        o = o._replace(netloc=netloc)
    return o.geturl()


class SocksHTTPConnection(http.client.HTTPConnection):
    """http.client connection whose socket is a SOCKS tunnel.

    The SOCKS handshake happens in connect(), before any HTTP bytes are
    written, so HTTPS conversations (SocksHTTPSConnection below) still
    get a real end-to-end TLS session with the target host.
    """

    proxy_cfg = None  # filled in by SocksProxyHandler per connection

    def connect(self):
        import socks  # PySocks, optional dependency

        cfg = self.proxy_cfg
        family = self._socks_family(cfg["host"], cfg["port"])
        s = socks.socksocket(family, socket.SOCK_STREAM)
        # The socket timeout must never be "unset"; fall back to 30s.
        s.settimeout(self.timeout if self.timeout else 30)
        # rdns=True asks the proxy to resolve self.host ("remote DNS").
        s.set_proxy(
            cfg["type"], cfg["host"], cfg["port"],
            rdns=cfg["rdns"], username=cfg["username"], password=cfg["password"],
        )
        s.connect((self.host, self.port))
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass  # TCP_NODELAY is an optimization, not a requirement
        self.sock = s

    @staticmethod
    def _socks_family(host, port):
        # The proxy address itself is always resolved locally; just pick
        # a socket family that matches it (IPv4 unless the proxy is IPv6).
        try:
            infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
            return infos[0][0]
        except OSError:
            return socket.AF_INET


class SocksHTTPSConnection(SocksHTTPConnection, http.client.HTTPSConnection):
    """Same tunnel, then TLS with the real target host (not the proxy)."""

    def connect(self):
        SocksHTTPConnection.connect(self)
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


class SocksProxyHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    """urllib handler that opens both http and https URLs via a SOCKS proxy.

    Subclassing HTTPHandler and HTTPSHandler makes build_opener() drop its
    own default handlers for those two schemes, so every connection goes
    through the SOCKS tunnel. do_open() (inherited) keeps handling the
    headers, redirects and response wrapping exactly as urllib would.
    """

    def __init__(self, proxy_url):
        import socks

        urllib.request.HTTPSHandler.__init__(self)
        o = urlparse(proxy_url)
        type_map = {
            "socks4": (socks.SOCKS4, False),
            "socks4a": (socks.SOCKS4, True),
            "socks5": (socks.SOCKS5, False),
            "socks5h": (socks.SOCKS5, True),
        }
        socks_type, rdns = type_map[o.scheme]
        self.proxy_cfg = {
            "type": socks_type,
            "host": o.hostname,
            "port": o.port or 1080,
            "rdns": rdns,
            "username": unquote(o.username) if o.username else None,
            "password": unquote(o.password) if o.password else None,
        }

    def http_open(self, req):
        def conn(host, **kw):
            c = SocksHTTPConnection(host, **kw)
            c.proxy_cfg = self.proxy_cfg
            return c

        return self.do_open(conn, req)

    def https_open(self, req):
        def conn(host, **kw):
            c = SocksHTTPSConnection(host, **kw)
            c.proxy_cfg = self.proxy_cfg
            return c

        return self.do_open(conn, req, context=self._context)


def build_opener_with_proxy():
    """Create the urllib opener every request in this script goes through.

    No proxy → the plain default opener (which still honors the
    HTTP(S)_PROXY environment variables).
    HTTP/HTTPS proxy → urllib's ProxyHandler for both schemes (creds
    embedded in the proxy URL become a Proxy-Authorization header).
    SOCKS proxy → the SocksProxyHandler above (needs PySocks).
    """
    proxy = get_proxy()
    if not proxy:
        return build_opener()

    proxy = normalize_proxy(proxy)
    vprint(f"[v] Using proxy: {mask_proxy_password(proxy)}")

    if urlparse(proxy).scheme in SOCKS_SCHEMES:
        try:
            import socks  # noqa: F401 -- fail early with a clear message
        except ImportError:
            raise RuntimeError(
                "SOCKS proxy needs the PySocks package "
                "(pip install pysocks or pip install requests[socks])"
            )
        # The empty ProxyHandler suppresses any HTTP(S)_PROXY from the
        # environment so the explicitly requested SOCKS proxy always wins.
        return build_opener(ProxyHandler({}), SocksProxyHandler(proxy))

    return build_opener(ProxyHandler({"http": proxy, "https": proxy}))


_opener = None
_opener_error = None


def get_opener():
    """Build the opener lazily so a bad --proxy value is reported as a
    clean one-line error by the CLI instead of an import-time traceback."""
    global _opener, _opener_error
    if _opener is None and _opener_error is None:
        try:
            _opener = build_opener_with_proxy()
        except (ValueError, RuntimeError) as e:
            _opener_error = e
    if _opener_error is not None:
        raise _opener_error
    return _opener


def request_text(url, headers=None, method="GET", timeout=30):
    h = dict(COMMON_HEADERS)
    if headers:
        h.update(headers)
    req = Request(url, headers=h, method=method)
    with get_opener().open(req, timeout=timeout) as resp:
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
    with get_opener().open(req, timeout=60) as resp:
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
