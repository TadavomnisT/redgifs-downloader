# redgifs-dl
A command line tool to download videos from `redgifs.com`.

![Redgifs-Downloader-Logo](./docs/img/redgifs-downloader-logo.png)

> **Sounds available!**
> * Refactored the code for current RG endpoint
> * Added media sound support
> * Added download live progress
> * Cleaned the code
> 
> Version: 1.6.0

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
usage: redgifs.py [-h] [-f] [-q] [-w] [-ns]
                  [url]

Download videos from redgifs.com
Version: 1.6.0

positional arguments:
  url             The gif URL. If you want
                  to use [--file] flag then
                  this is can be omitted.

optional arguments:
  -h, --help      show this help message and
                  exit
  -f , --file     File path of the URLs to
                  download. A file need to
                  be passed when using this
                  flag.
  -q, --quiet     No verbose outputs.
  -w, --wait      Wait for some seconds
                  between each request
                  (while using -f). Default:
                  6.9
  -ns, --no-save  Don't save the video, just
                  return the MP4 URL.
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

### `REDGIFS_TOKEN` environment variable
If set, the script uses this token for the API instead of fetching a temporary one
(useful for debugging or providing a long-lived token yourself).

## License
I forked the repo from https://github.com/clawknot/redgifs, but that code has changed alot. Matter of fact, I had to start from scrach, but I keep the project loyal to original MIT license.
