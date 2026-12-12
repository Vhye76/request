import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import VERSION, match

log = logging.getLogger("tmdb")

USER_AGENT = "request/%s" % VERSION
API = "https://api.themoviedb.org/3"
HOST = "api.themoviedb.org"
IMAGE = "https://image.tmdb.org/t/p/w342/"
LANGUAGE = "en-US"
API_KEY_V3 = re.compile(r"^[0-9a-f]{32}$", re.I)
#----- the poster name is joined onto the image host's path and the cache directory, so nothing but this shape may reach either.
POSTER_FILE = re.compile(r"^[A-Za-z0-9]+\.(jpg|png)$")
POSTER_TYPES = {"jpg": "image/jpeg", "png": "image/png"}
KINDS = ("movie", "tv")
THROTTLE_SECONDS = 0.1
TIMEOUT = 20
CACHE_SECONDS = 86400
QUERY_MAX = 100
SEARCH_LIMIT = 20


class ProviderError(RuntimeError):
    pass


class NotFound(ProviderError):
    pass


class RateLimited(ProviderError):
    pass


#----- a 32-hex v3 key travels as a query parameter;  anything else is a v4 token sent as a bearer.
def _authorized(url, key):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if key and urllib.parse.urlsplit(url).netloc == HOST:
        if API_KEY_V3.match(key):
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"api_key": key})
        else:
            headers["Authorization"] = "Bearer %s" % key
    return urllib.request.Request(url, headers=headers)


def check_key(key, timeout=TIMEOUT):
    key = str(key or "").strip()
    if not key:
        return None
    try:
        with urllib.request.urlopen(_authorized(API + "/authentication", key), timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return "TMDb rejected the key"
        return "TMDb answered HTTP %d" % exc.code
    except urllib.error.URLError as exc:
        return "TMDb could not be reached: %s" % exc.reason
    except (OSError, ValueError) as exc:
        return "TMDb could not be reached: %s" % exc
    if not body.get("success"):
        return "TMDb rejected the key"
    return None


def poster_file(poster_path):
    name = str(poster_path or "").lstrip("/")
    return name if POSTER_FILE.match(name) else None


def _year(value):
    m = re.match(r"^(\d{4})", str(value or ""))
    return int(m.group(1)) if m else None


#----- The HTTP client, throttled and cached
class Client:
    def __init__(self, cache_dir, poster_dir, settings):
        self.cache_dir = str(cache_dir)
        self.poster_dir = str(poster_dir)
        self.settings = settings
        self._last = 0.0
        self._throttle = threading.Lock()
        os.makedirs(self.cache_dir, exist_ok=True)
        os.makedirs(self.poster_dir, exist_ok=True)

    def _cache_path(self, url):
        return os.path.join(self.cache_dir, hashlib.sha256(url.encode()).hexdigest() + ".json")

    def _cache_get(self, url):
        path = self._cache_path(url)
        try:
            if time.time() - os.path.getmtime(path) > CACHE_SECONDS:
                return None
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return None

    def _cache_put(self, url, body):
        path = self._cache_path(url)
        #----- one part file per thread, so two requests for the same URL never write into one file.
        part = "%s.%d.part" % (path, threading.get_ident())
        try:
            with open(part, "w", encoding="utf-8") as fh:
                json.dump(body, fh)
            os.replace(part, path)
        except OSError as exc:
            log.debug("could not cache %s: %s", url, exc)

    def _wait(self):
        with self._throttle:
            elapsed = time.time() - self._last
            if elapsed < THROTTLE_SECONDS:
                time.sleep(THROTTLE_SECONDS - elapsed)
            self._last = time.time()

    def _get(self, path, params):
        query = dict(params)
        query["language"] = LANGUAGE
        url = "%s%s?%s" % (API, path, urllib.parse.urlencode(sorted(query.items())))
        cached = self._cache_get(url)
        if cached is not None:
            log.debug("cache hit for %s", url)
            return cached
        self._wait()
        log.debug("GET %s", url)
        request = _authorized(url, str(self.settings.get("tmdb_api_key") or "").strip())
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                body = json.loads(response.read().decode("utf-8", "replace") or "{}")
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise ProviderError("TMDb rejected the API key")
            if exc.code == 404:
                raise NotFound("TMDb has no entry at %s" % path)
            if exc.code == 429:
                raise RateLimited("TMDb rate limited the request")
            raise ProviderError("TMDb answered HTTP %d for %s" % (exc.code, path))
        except urllib.error.URLError as exc:
            raise ProviderError("TMDb could not be reached: %s" % exc.reason)
        except (OSError, ValueError) as exc:
            raise ProviderError("TMDb could not be reached: %s" % exc)
        self._cache_put(url, body)
        return body

    #----- Lookups
    def search(self, query):
        query = str(query or "").strip()
        if not query or len(query) > QUERY_MAX:
            raise ValueError("the search must be 1 to %d characters" % QUERY_MAX)
        found = {}
        for rank, variant in enumerate(match.variants(query)):
            body = self._get("/search/multi", {"query": variant, "include_adult": "false", "page": "1"})
            for position, item in enumerate(body.get("results") or []):
                kind = item.get("media_type")
                if kind not in KINDS or not item.get("id"):
                    continue
                key = (kind, int(item["id"]))
                if key in found:
                    continue
                title = item.get("title") if kind == "movie" else item.get("name")
                original = item.get("original_title") if kind == "movie" else item.get("original_name")
                found[key] = {
                    "kind": kind,
                    "tmdb_id": key[1],
                    "title": title,
                    "year": _year(item.get("release_date") if kind == "movie" else item.get("first_air_date")),
                    "poster": poster_file(item.get("poster_path")),
                    "_score": match.score(query, title, original),
                    "_order": (rank, position),
                }
        #----- equal scores keep TMDb's order, the as-typed query's results first.
        ranked = sorted(found.values(), key=lambda r: (-round(r["_score"], 2), r["_order"]))[:SEARCH_LIMIT]
        for row in ranked:
            del row["_score"], row["_order"]
        log.debug("search %r found %d title(s)", query, len(ranked))
        return ranked

    def details(self, kind, tmdb_id):
        if kind not in KINDS:
            raise ValueError("kind must be movie or tv")
        tmdb_id = int(tmdb_id)
        if tmdb_id <= 0:
            raise ValueError("the TMDb id must be a positive number")
        body = self._get("/%s/%d" % (kind, tmdb_id), {"append_to_response": "external_ids"})
        card = {
            "kind": kind,
            "tmdb_id": tmdb_id,
            "title": body.get("title") if kind == "movie" else body.get("name"),
            "year": _year(body.get("release_date") if kind == "movie" else body.get("first_air_date")),
            "overview": body.get("overview") or "",
            "poster_path": body.get("poster_path"),
            "poster": poster_file(body.get("poster_path")),
            "genres": [g.get("name") for g in body.get("genres") or [] if g.get("name")],
        }
        if kind == "movie":
            card["runtime"] = body.get("runtime") or None
        else:
            card["seasons"] = body.get("number_of_seasons") or None
            card["status"] = body.get("status") or None
            card["tvdb_id"] = (body.get("external_ids") or {}).get("tvdb_id") or None
        if not card["title"]:
            raise NotFound("TMDb returned no title for %s %d" % (kind, tmdb_id))
        return card

    #----- Posters
    def poster(self, name):
        m = POSTER_FILE.match(name or "")
        if not m:
            return None
        content_type = POSTER_TYPES[m.group(1)]
        path = os.path.join(self.poster_dir, name)
        try:
            with open(path, "rb") as fh:
                return fh.read(), content_type
        except OSError:
            pass
        request = urllib.request.Request(IMAGE + name, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                if response.getcode() != 200:
                    return None
                data = response.read()
        except (urllib.error.URLError, OSError) as exc:
            log.info("poster fetch failed for %s: %s", name, exc)
            return None
        part = "%s.%d.part" % (path, threading.get_ident())
        try:
            with open(part, "wb") as fh:
                fh.write(data)
            os.replace(part, path)
        except OSError as exc:
            log.debug("could not cache poster %s: %s", name, exc)
        return data, content_type
