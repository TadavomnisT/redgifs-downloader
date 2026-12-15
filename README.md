# redgifs-dl
A command line tool to download videos from `redgifs.com`.

![Redgifs-Downloader-Logo](./docs/img/redgifs-downloader-logo.png)

> **Sounds available!**
> * Refactored the code for current RG endpoint
> * Added media sound support
> * Added download live progress
> * Added proxy support (HTTP/HTTPS and SOCKS)
> * Cleaned the code
> 
> Version: 1.7.0

## What changed in 1.7.0 (proxy support)

You can now route every request the script makes — watch page, API calls and the media download — through a proxy:

* New `--proxy` flag (and `REDGIFS_PROXY` environment variable) accepts `http://`, `https://`, `socks4://`, `socks4a://`, `socks5://` and `socks5h://` proxy URLs.
* Credentials can be embedded in the proxy URL: `http://user:pass@host:port` or `socks5://user:pass@host:port` (both HTTP `Proxy-Authorization` and SOCKS username/password auth are supported). The password is masked in log output.
* SOCKS support needs the optional [PySocks](https://pypi.org/project/PySocks/) package (`pip install pysocks`); the script fails with a clear message if it is missing. `socks5h`/`socks4a` make the proxy resolve the target hostname ("remote DNS").
* All requests share one opener, so the temporary API token stays valid: the same proxy exit IP and User-Agent are used for the token request, the API call and the media download.
* The standard `HTTP_PROXY` / `HTTPS_PROXY` environment variables keep working (urllib picks them up by itself); `--proxy` / `REDGIFS_PROXY` take precedence over them.

## What changed in 1.6.0 (API fix)

RedGifs changed their API, which broke the downloader. This release fixes it:

* The temporary-auth endpoint `https://api.redgifs.com/v2/auth/temporary` now only answers `GET` (the old `POST` returns 404).
* The temporary token is bound to your IP address and User-Agent (JWT claims `valid_addr` / `valid_agent`). If either changes, the API answers `401 WrongSender` — the script now automatically fetches a fresh token and retries (up to 10 times).
* The gif info is now fetched via `GET /v2/gifs/{id}` first (it returns `hasAudio`, duration and the full `urls` map), so the **sound** variant (`hd`/`sd`) is preferred over the muted `-silent` variant the watch page embeds.
* Fixed a crash when combining `--file`, `--no-save` and `--wait` (they were wrongly declared mutually exclusive).

## Installation

```shell
git clone https://github.com/TadavomnisT/redgifs-downloader.git
cd redgifs
chmod +x redgifs.py
./redgifs
```
or simply:
```shell
wget https://raw.githubusercontent.com/TadavomnisT/redgifs-downloader/main/redgifs.py
python redgifs.py
```

## Usage:

```console
usage: redgifs.py [-h] [-f] [-q] [-w] [-ns] [-x PROXY] [url]

Download videos from redgifs.com
Version: 1.7.0

positional arguments:
  url                   The RedGifs watch URL.

options:
  -h, --help            show this help message and exit
  -f , --file           File path containing URLs.
  -q, --quiet           No verbose outputs.
  -w , --wait           Wait between URLs in -f mode.
  -ns, --no-save        Don't save the video, just print the MP4 URL.
  -x PROXY, --proxy PROXY
                        Proxy URL: http://host:port, https://host:port or
                        socks5://host:port (socks5h:// lets the proxy resolve
                        DNS). Credentials go in the URL:
                        http://user:pass@host:port. Can also be set via the
                        REDGIFS_PROXY / HTTP(S)_PROXY environment variables.
```

## Quick tutorial

To download a single video using its URL.
```console
$ ./redgifs.py [url]
```

Example:
```console
$ ./redgifs.py https://redgifs.com/TheFooBars
```

### `--file <file>`

To download multiple videos, the URLs should be added to a file.  

-----
- File: `urls.txt`
```
https://redgifs.com/TheFooBars
https://www.redgifs.com/PythonGoodJavaBad
...
```
-----

Then use the `--file` flag and specify the file.  

Example:
```console
$ ./redgifs.py --file urls.txt
```

### `--wait <seconds>`
By default, the script waits for 6.9 seconds between each request to the URLs when using `--file`. If you want to change this, use this flag.

Example:
```console
$ # to wait for 4.20 seconds between each requests
$ ./redgifs.py --file urls.txt --wait 4.20
```

### `--no-save`
When `--no-save` flag is used it returns the MP4 URL of the video/videos instead of downloading it.

### `--quiet`
Using this flag does not show verbose outputs.

### `--proxy <proxy-url>`
Routes **all** requests (watch page, API, media download) through the given proxy. Works for single URLs and `--file` mode.

```console
$ # HTTP proxy
$ ./redgifs.py https://redgifs.com/TheFooBars --proxy http://127.0.0.1:8080

$ # HTTP proxy with authentication
$ ./redgifs.py https://redgifs.com/TheFooBars --proxy http://user:pass@proxy.example.com:8080

$ # SOCKS5 proxy (needs: pip install pysocks)
$ ./redgifs.py https://redgifs.com/TheFooBars --proxy socks5://127.0.0.1:1080

$ # SOCKS5 with remote DNS resolution (the proxy resolves redgifs.com)
$ ./redgifs.py --file urls.txt --proxy socks5h://user:pass@127.0.0.1:1080
```

If the URL has no scheme, it is treated as an HTTP proxy (`127.0.0.1:8080` → `http://127.0.0.1:8080`). `socks5h://` (or `socks4a://`) is the right choice when you want the proxy — not your machine — to do the DNS lookup.

If PySocks is not installed and a SOCKS proxy is requested, the script exits with:

```console
[!] Error: SOCKS proxy needs the PySocks package (pip install pysocks or pip install requests[socks])
```

### Proxy environment variables
Instead of the flag you can set `REDGIFS_PROXY`:

```console
$ export REDGIFS_PROXY=socks5://127.0.0.1:1080
$ ./redgifs.py --file urls.txt
```

The standard `HTTP_PROXY` / `HTTPS_PROXY` variables also work (urllib honors them natively). Precedence: `--proxy` > `REDGIFS_PROXY` > `HTTP(S)_PROXY`. `no_proxy` from the environment is respected as usual.

### `REDGIFS_TOKEN` environment variable
If set, the script uses this token for the API instead of fetching a temporary one
(useful for debugging or providing a long-lived token yourself). Note that the
token is bound to the IP address it was issued for, so with a proxy the token
must have been issued through that same proxy.

## License
I forked the repo from https://github.com/clawknot/redgifs, but that code has changed alot. Matter of fact, I had to start from scrach, but I keep the project loyal to original MIT license.
