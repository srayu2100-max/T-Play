# Zone control and the phone remote: how they are protected

(Applies to T-Play after 0.5.4. Talio's own connection is separate: see `TALIO-API.md`.)

## Discovery and the network key

* Each player announces itself with one UDP message to port 47800 (`{"tplay":1,"port":47810..47909,"zone":…}`).
  Anyone on the network can send such a message, so an announcement **proves nothing**.
* The **network key is never sent**. A controller asks a zone with `GET /status` or `POST /command` and adds
  `X-TPlay-Auth: ts=<unix seconds>;nonce=<24 hex>;sig=<hex>`, where
  `sig = HMAC-SHA256(key, "TPlay1\n<METHOD>\n<path>\n<ts>\n<nonce>\n<sha256(body)>")`.
* The player accepts a request once: the time must be within 120 seconds of its own clock, the nonce must be new
  (kept 4 minutes), and the signature must match. A copied or changed request gets `401`.
* The player's `200` answer carries `X-TPlay-Proof = HMAC-SHA256(key, "TPlay1-answer\n<nonce>\n<sha256(answer)>")`.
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
* Wrong PINs: 5 per minute per address, 20 per minute for all addresses together. Past the second limit the whole
  remote is locked (1, 2, 4 … minutes up to an hour; the count starts again after an hour of peace), a message is shown
  in T-Play's window and written to the log. Phones that are already logged in keep working.
* New PINs need 6 digits.
* A manager can only start a stream the zone already lists and an announcement set up on that computer; links and
  files cannot be typed on a phone.
* Settings → Zone control → "Listen only on this address" keeps zone control and the remote off other network cards.

## Where music may come from

See `tplay/sources.py` and `TALIO-API.md`: the same check covers Talio, `/command` and `/remote/command`.
