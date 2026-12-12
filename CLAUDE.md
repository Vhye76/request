# request - repository rules

Comments, documentation style, commits and validation follow the global CLAUDE.md.  This file carries only what is specific to this repository.

## Relation to procrustes

'app/auth.py', 'app/tls.py', 'app/check_names.py' and the 'Server' and 'Handler' skeleton in 'app/webui.py' are taken from procrustes.  The login, TLS and listener rules in the procrustes CLAUDE.md, sections 25 (the web UI decision) and 29 (authentication), apply here unchanged, with the cookie named 'request_session' and the issuer 'request'.

## Dependencies

'app/' is a single stdlib Python package with two third-party modules:  'argon2-cffi' for argon2id and 'qrcode' for the enrollment SVG, both from Alpine ('py3-argon2-cffi', 'py3-qrcode') and imported only by 'app/auth.py'.  No 'requests' package, no npm, no framework, no CDN.  'app/static/' is vanilla JS.

## Open and gated routes

The request page and its API are open by design:  '/', '/api/open', '/api/search', '/api/title/...', '/api/poster/...' and 'POST /api/request'.  Anyone who reaches the port can submit requests and drive TMDb searches against the stored key.  Everything under '/admin' and every other '/api/' route passes 'Handler._user', the one gate.  The request page loads no admin script and links nowhere under '/admin'.

## Requests

A request stores a snapshot of TMDb's title, year, overview and poster path taken by the server at request time;  'POST /api/request' accepts only 'kind' and 'tmdb_id', so the stored fields cannot come from the page.  '/admin' never calls TMDb to list requests.

At most one Open request exists per title, enforced by the partial unique index 'requests_open' on '(kind, tmdb_id) WHERE status = 'open''.  A repeat request answers the same result and adds no row.  Nothing deletes a request.

Status is 'open' or 'done'.  A request goes Done only when the library sweep finds its title;  '/admin' is read only and no route changes a status.  The title card exposes whether an Open request exists, and nothing else about requests reaches the request page.

## TMDb

The key lives in the settings table, set on '/admin/settings' and checked with 'tmdb.check_key' before it is stored;  without it the request routes answer 409.  The browser never contacts TMDb:  posters are proxied through '/api/poster/<file>', where 'file' must match 'tmdb.POSTER_FILE', so the fetch can only reach 'image.tmdb.org' under the w342 path.  API answers are cached for 'tmdb.CACHE_SECONDS';  posters are cached without expiry.

## Libraries

'LIBRARY_MOVIES' and 'LIBRARY_TV' name read-only library mounts, each optional, read by 'config.Config' and stopping startup when set to a path that is not a directory.  'library.Library' lists only the top-level folder names, reads the '[tmdbid-N]' and '[tvdbid-N]' tags procrustes writes into them, and holds the ids in memory.  Its sweep thread lists at startup and every 'RESCAN_SECONDS', then moves each Open request whose title is held to Done;  a TV request is also matched by the TVDB id from 'client.details', so no tvdb id is stored.  A title whose id is held shows "Already in the library" in place of the Request button, and 'POST /api/request' answers 409 for it.  A folder with neither tag is never matched.  The container never writes to a library:  the read-only mount is the guarantee, and the entrypoint never chowns them.

## Store

'store.SCHEMA' is the whole schema with no upgrade code, so a schema change before 1.0.0 means wiping 'request.db', which loses stored requests.

## Image

Packages:  python3, py3-argon2-cffi, py3-qrcode, bash, coreutils, ca-certificates, openssl, tini, su-exec, shadow, libcap, libcap-utils.  The build gate asserts argon2 and qrcode import and that the image's openssl generates and loads the self-signed pair.  'cap_net_bind_service' is set on the resolved python binary.  '/config' is the only writable mount;  the image is published to GHCR only.

## Versioning

'VERSION' in 'app/__init__.py' is the single definition, read by the workflow, the User-Agent, the startup log and '/api/health'.  '0.x.0' is new features, '0.0.x' a bug fix, 'x.0.0' a release.  Every change to a path that triggers the image build raises 'VERSION' in the same change, because the version tag is applied only once per version.  The workflow applies the version tag once, to the first build of that version, after GHCR answers 404 for it;  a 200 leaves the tag where it is and any other answer fails the job.  'latest' moves on every build.
