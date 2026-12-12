# request

A small family media request site.  Anyone on the network searches TMDb for a movie or TV show, opens a title card and taps Request.  Requests land in a SQLite database that the admin tracks at '/admin', and each one goes Done on its own once the title shows up in the library.

The request page is open, mobile friendly and asks for no name.  '/admin' is desktop only and sits behind an optional login:  password, TOTP authenticator, or both, the same model procrustes uses.

## Pages

| Path | What it is | Session |
| --- | --- | --- |
| '/' | The request page:  search, title card, Request | never needed |
| '/admin' | Open, Done and All requests;  read only, since completion is automatic | required while authentication is on |
| '/admin/settings' | The TMDb API key | required while authentication is on |
| '/admin/account' | Authentication switch, session lifetime, login mode, password, authenticator, users | required while authentication is on |

A TV request covers the whole show.  A title with an Open request shows "Requested" on its card for everyone, and a second request for it adds nothing.  A title in the library shows "Already in the library" in place of the Request button.

## Running it

```
cp .env.example .env
docker compose up -d --build
```

Then open 'https://<host>:<HOST_PORT>/admin' first.  The first visit asks "Require Authentication?";  Yes creates the first admin account, No leaves '/admin' open.  Then save a TMDb key on '/admin/settings';  the request page stays closed until a key is accepted.

## Environment

Host-side values in '.env':

| Variable | Meaning |
| --- | --- |
| 'CONFIG_PATH' | Host directory mounted at '/config';  holds the database, the self-signed certificate, the logs and the TMDb caches |
| 'MOVIES_PATH' | Host movie library, mounted read only at '/library/movies' |
| 'TV_PATH' | Host TV library, mounted read only at '/library/tv' |
| 'HOST_PORT' | Host port published to the container's 443 |

Container values, set in 'docker-compose.yml' or with '-e' on 'docker run':

| Variable | Default | Meaning |
| --- | --- | --- |
| 'PUID' | required | User id the process runs as;  the '/config' directory itself is chowned to it |
| 'PGID' | required | Group id the process runs as |
| 'CONFIG_DIR' | '/config' | Where the config mount is inside the container |
| 'LIBRARY_MOVIES' | unset | Container path of the movie library mount;  optional |
| 'LIBRARY_TV' | unset | Container path of the TV library mount;  optional |
| 'CERT_DIR' | '/certs' | Directory holding a supplied certificate pair |
| 'TLS_CERT_FILE' | 'fullchain.pem' | Certificate file name inside 'CERT_DIR' |
| 'TLS_KEY_FILE' | 'privkey.pem' | Key file name inside 'CERT_DIR' |
| 'TLS_HOSTNAMES' | 'localhost,127.0.0.1' | Names and addresses written into the self-signed certificate |
| 'WEB_PORT' | '443' | Port the HTTPS listener binds inside the container |
| 'LOG_LEVEL' | 'info' | 'debug', 'info', 'warning' or 'error' |

## Libraries

The movie and TV libraries are mounted read only and nothing writes to them.  The site lists each library's top-level folder names and reads the procrustes id tags in them, 'Title (Year) [tmdbid-N]' and '[tvdbid-N]';  a title already held shows "Already in the library" in place of the Request button, and its search result is marked "In library".  The listing is kept in memory, taken at startup and again every hour.  After each listing, every Open request whose title is now in the library goes to Done;  a TV request is also matched by the show's TVDB id, looked up from TMDb.  A newly added title is recognized at the next hourly listing or a restart.  A folder without either tag is not recognized.  Each library is optional:  to leave one out, remove both its mount and its 'LIBRARY_*' line.  A 'LIBRARY_*' line naming a path that is not a directory inside the container stops it at startup.  Docker creates an empty directory for a host path that does not exist, and that passes the check, so a mistyped host path shows up only as an empty library.

## docker run

```
docker run -d \
  --name request \
  --restart unless-stopped \
  --pull=always \
  --network bond0 \
  --ip 172.22.140.211 \
  -e PUID=99 \
  -e PGID=100 \
  -e CONFIG_DIR=/config \
  -e LIBRARY_MOVIES=/library/movies \
  -e LIBRARY_TV=/library/tv \
  -e CERT_DIR=/certs \
  -e TLS_CERT_FILE=fullchain.pem \
  -e TLS_KEY_FILE=privkey.pem \
  -e LOG_LEVEL=info \
  -e WEB_PORT=443 \
  -v /mnt/cache/appdata/request/config:/config \
  -v /mnt/data/media/movies:/library/movies:ro \
  -v /mnt/data/media/tv:/library/tv:ro \
  -v /mnt/cache/appdata/swag/certs-dist:/certs:ro \
  ghcr.io/vhye76/request:latest
```

On a macvlan or ipvlan network such as 'bond0' the container has its own address and needs no '-p';  on the default bridge, replace '--network' and '--ip' with '-p <host port>:443'.

## TLS

The site serves HTTPS only, with no HTTP listener.  To supply a certificate, mount its directory read only at '/certs' (add '- /path/to/certs:/certs:ro' under 'volumes');  both 'TLS_CERT_FILE' and 'TLS_KEY_FILE' must be present, and one without the other stops the container.  With no certificate mounted the container generates a self-signed ECDSA pair under '/config/tls/', valid for 397 days, and regenerates it at startup when it is missing, does not load, expires within 30 days, or its names differ from 'TLS_HOSTNAMES'.

## The config mount

```
/config/
  request.db          requests, settings, users, sessions
  tls/                the self-signed pair, when no certificate is mounted
  logs/request.log    rotating, 10 MiB, five kept
  cache/tmdb/         TMDb answers, reused for a day
  cache/posters/      poster images, kept
```

## Logs

Logs go to stdout ('docker logs request') and to '/config/logs/request.log'.  At 'info' the startup prints every container value, one line per mounted library ('library movie mounted at /library/movies') or 'no library is mounted', the stored settings, and warnings for a self-signed certificate, authentication switched off, no admin account yet, or no TMDb key.  After that, each request opened or repeated, the library id counts at each hourly listing, each request that goes Done when its title is found in the library, each setting change, and each login.  'debug' adds every TMDb call, cache hit and HTTP request line.

## API

Open without a session:

| Method | Path | Body or query | Answer |
| --- | --- | --- | --- |
| GET | '/api/health' | | '{"ok": true, "version": ...}' |
| GET | '/api/open' | | '{"open": bool}', whether a TMDb key is set |
| GET | '/api/search' | 'q', 1 to 100 characters | '{"results": [{kind, tmdb_id, title, year, poster, in_library}]}';  409 with no key.  The query is searched as typed and again with filler words ('the', 'and', 'in', 'of' and similar) removed, and the merged results are ranked by how closely each title matches |
| GET | '/api/title/<kind>/<tmdb_id>' | | the card:  title, year, overview, genres, poster, runtime or seasons and status, 'in_library', and 'requested' when the title has an Open request |
| POST | '/api/request' | '{"kind", "tmdb_id"}' | '{"ok": true, "requested": true}';  409 when the title is in the library |
| GET | '/api/poster/<file>' | | the image, fetched from TMDb and cached |
| GET | '/api/login' | | '{"enabled", "setup"}' |
| POST | '/api/setup', '/api/setup/totp', '/api/login' | | first run and sign in |

Behind the session while authentication is on:

| Method | Path | Body or query |
| --- | --- | --- |
| GET | '/api/status' | |
| GET | '/api/admin/requests' | 'status' of 'open', 'done' or 'all' |
| GET, POST | '/api/settings' | '{"set": {...}}' or '{"reset": [...]}' |
| GET | '/api/account' | |
| POST | '/api/logout', '/api/account/...', '/api/users', '/api/users/<name>/delete' | |

'POST /api/request' takes only the kind and the TMDb id;  the server reads the title, year, overview and poster from TMDb itself and stores that snapshot with the request.

## Validation

```
python3 -m compileall -q app
python3 -c "import app.main"
python3 -m app.check_names
```

The CI workflow runs these three, then builds and pushes the image to GHCR as 'ghcr.io/<owner>/request'.  It runs on a push to main that changes 'app/**', 'entrypoint.sh', 'Dockerfile' or '.dockerignore', and on a manual run from the Actions tab.  Every build moves 'latest' and adds a short commit tag;  the version tag from 'VERSION' in 'app/__init__.py' goes only on the first build of that version.

## Module tree

```
app/
  __init__.py      VERSION
  main.py          startup
  config.py        environment
  store.py         SQLite store
  settings.py      stored settings
  tmdb.py          TMDb client, caches, posters
  match.py         filler-word query variants and title ranking
  library.py       library id listing and the hourly sweep that completes requests
  auth.py          passwords, TOTP, sessions, lockout
  tls.py           certificate resolution and generation
  runner.py        subprocess helper for openssl
  check_names.py   undefined-name check
  webui.py         HTTPS server and routes
  static/          the pages, vanilla JS
```
