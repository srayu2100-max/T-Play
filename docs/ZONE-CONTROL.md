# Zone control and the phone remote: how they are protected

(Applies to T-Play after 0.5.4. Talio's own connection is separate: see `TALIO-API.md`.)

## Discovery and the network key

* Each player announces itself with one UDP message to port 47800 (`{"tplay":1,"port":47810..47909,"zone":…}`).
  Anyone on the network can send such a message, so an announcement **proves nothing**.
* The **network key is never sent**. A controller asks a zone with `GET /status` or `POST /command` and adds
  `X-TPlay-Auth: ts=<unix seconds>;nonce=<24 hex>;sig=<hex>`, where
  `sig = HMAC-SHA256(key, "TPlay3\n<METHOD>\n<path>\n<zone id>\n<ts>\n<nonce>\n<sha256(body)>")`.
* `<zone id>` is the zone's own random id (made once, kept in its settings, never exported). The controller learns it
  from the signed answer to its first `GET /status` (that one question is signed for no zone, `<zone id>` empty) and
  signs every later request for it, so a request signed for zone A gets `401` on zone B. The signature does not contain
  the address, so port forwarding, NAT, VPNs and DNS names all work. If a zone's id changes (a reset), the `401` makes
  the controller ask `/status` again and retry once.
* The player accepts a request once: the time must be within 5 minutes of its own clock, the nonce must be new
  (kept 10 minutes), and the signature must match. A copied or changed request gets `401`.
* **Clocks:** if the signature is right but the time is off, the `401` says `clock differs by N minutes`, carries the
  player's `time` and an `X-TPlay-Proof` over it. The controller believes it only with a correct proof for its own
  nonce, and only up to one hour; a `401` without proof (anyone can send one) never changes anything. It then signs
  with that player's time (one more round trip) and the zone card/status bar
  names the zone whose clock is wrong. A wrong key or a stranger gets no such hint.
* The player's `200` answer (and a clock `401`) carries `X-TPlay-Proof = HMAC-SHA256(key, "TPlay1-answer\n<nonce>\n<sha256(answer)>")`.
  The controller refuses an answer without a correct proof, so a computer that merely announced itself (and does not
  hold the key) is shown as "did not prove that it knows the network key" and gets nothing but a signed status request.
* Not covered: the traffic itself is still plain HTTP (anyone on the network can read the status, and can forward a
  signed request once within the two minutes). Use a VPN between buildings, and a separate network for guests; TLS
  with a certificate per business is the next step.
* Older T-Play versions (0.5.4 and before) sent the key in `X-TPlay-Key`; the player no longer accepts it, and a new
  controller cannot talk to an old player. All computers of a business must run the same release.

## Phone remote

* The page asks for the PIN once (`POST /remote/login`, `{"pin":…}`) and gets a random session token (12 hours) that it
  sends as `X-TPlay-Session` afterwards. A session ends when its PIN is changed. The `X-TPlay-PIN` header still works
  for scripts, with the same limits.
* Wrong PINs: the PIN is compared first, so a right PIN from an address that is not locked is answered at once, even
  during an attack. Only wrong tries are counted. 5 wrong tries in a minute lock that address for 1 minute, then
  2, 4 ... up to 10 minutes for each further lock (a right PIN from a locked address is refused too). Above 20 wrong
  tries a minute from all addresses together each wrong try is also delayed a second in its own thread (no queue, and
  right PINs never wait), and a warning is shown in T-Play's window and written to the log.
* Guessing cost: one address gets about 5 tries per 10 minutes once it has been locked a few times, i.e. under 1,000
  tries a day. A 6-digit PIN (a million) therefore takes years from one address, 8 digits far longer; many
  addresses speed it up and trigger the warning. A PIN is not a strong secret: use 8 digits and keep the remote off
  untrusted networks.
* `/remote/login` needs `Content-Type: application/json` (`415` otherwise, not counted) and, when the browser sends an
  `Origin`, it must be this page's own address (`403`), so another web page cannot make wrong tries from a visitor's phone.
* New PINs need 6 digits.
* A manager can only start a stream the zone already lists and an announcement set up on that computer; links and
  files cannot be typed on a phone.
* Settings → Zone control → "Listen only on this address" keeps zone control and the remote off other network cards.

## Where music may come from

See `tplay/sources.py` and `TALIO-API.md`: the same check covers Talio, `/command` and `/remote/command`.

## Release notes for the update that brings this (0.5.5)

* **Versions cannot control each other.** A computer with this update cannot control, or be controlled by, one with
  0.5.4 or older, because the network key is no longer sent. Update every T-Play computer of the business on the same
  day (they update themselves; check Settings › About on each).
* **Phones sign in again** to the phone remote (the old saved PIN is not used any more).
* **PINs need 6 to 8 digits.** A shorter PIN already saved still works until it is changed, but Settings will not save a
  remote with a shorter one.
* If Talio sends a stream from the venue's own network, or a music folder this computer does not use yet, T-Play leaves
  it out (and keeps what it had): tick "Let Talio and other controllers start streams from this network" or add a song
  from that folder to a playlist on the computer. Settings › Talio shows what was left out, and Talio gets it in
  `status.blocked` and `results[].config_warning`.
* Where guest Wi-Fi shares the network, set "Listen only on this address" in Settings › Zone control.


## Emergency announcement (0.6.0)

> **This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.**

Everything below is on top of the rules above (signed requests, replay protection, owner-only files). Emergency
messages travel on the venue network without Talio or the internet.

* **Actions.** `emergency_start` (value: an alert), `emergency_clear` (value: an All clear) and `emergency_status` are
  signed zone-control actions like `play`. A start is refused (400) when the alert does not pass its checks; `emergency_status`
  answers with the zone's `status.emergency` (see `TALIO-API.md`). While an emergency is active the music actions are
  refused.
* **Relay.** The computer that starts an alert sends it to every zone it knows (the Zone controller list), in parallel,
  one retry at 3 s and one at 10 s. A receiver marks the alert `relayed` and **never relays it again** (one hop), so a
  loop is impossible. Zones on one computer share one full-screen message and one sound; the first zone claims the relay.
  A receiver whose All clear was lost asks the sender's `emergency_status` every 30 s; if the sender cannot be reached
  the alert stays, with a notice (the safe side).
* **Phone remote roles.** `/remote/login` now knows three PINs: staff, manager and **emergency** (6 to 8 digits, different
  from the others). The emergency PIN sees only the emergency part of the page and may call only `emergency_start`,
  `emergency_clear` and `emergency_status`: it cannot pause or change the music. A manager may also send a custom text;
  a staff PIN gets `emergency_status`, and `emergency_start` only when the owner ticks "The phone remote's staff PIN may
  also send an emergency message". Staff cannot give the All clear. Everything an alert needs except kind, test, scope
  and (manager only) text is filled in by T-Play; a phone cannot choose a title, recipients or an origin.
* **`POST /trigger`.** A building system (BMS, gateway, Node-RED) starts a message through an input configured on
  that computer. The body is `{"v": 1, "input": "<id>", "action": "start|clear|test|heartbeat", "ts": <unix s>,
  "nonce": "<hex>", "sig": "<hex>"}` with `sig = HMAC-SHA256(trigger key, "TPlayTrigger1\n<input>\n<action>\n<ts>\n<nonce>")`.
  The window is 5 minutes and nonces are remembered (a replay is 401). The sender chooses only the action: the kind,
  text and reach come from the input's settings. Limits: 10 accepted actions per minute per input, and 5 wrong
  signatures per minute from one address lock that address for a minute (429; HTTP only: a UDP datagram is never locked out by address). A key that was made with "plain" may send
  `Authorization: Bearer <key>` with `{"input","action"}` for `start`, `test` and `heartbeat`, never `clear`.
* **UDP.** The same signed JSON as one datagram (at most 1 KB) to `emergency_udp_port` (default 47801; bound like zone
  control). It is signed only, and **nothing is ever sent back**, so the port cannot reflect traffic. Plain keys do not
  work over UDP (a key in a broadcast datagram would leak).
* **Keys.** `emergency_trigger_keys` (per input), `emergency_inputs`, `emergency_pin`, `emergency_on`,
  `emergency_udp_port`, `remote_staff_emergency` and `emergency_send_pin` are stored owner-only, are never exported with
  the settings, and are never imported or set by Talio. The trigger key is not the network key: a building system never
  holds the key that controls the music.
