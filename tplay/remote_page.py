"""The phone remote page (served by netcontrol.ControlServer). Kept in code so app builds include it."""

PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#1c1c1e">
<title>T-Play remote</title>
<style>
  :root { --bg: #1c1c1e; --panel: #232326; --line: #3a3a3d; --text: #f5f5f7; --soft: #c7c7cc; --muted: #8e8e93;
          --accent: #ff8a1f; }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text); font: 16px/1.4 -apple-system, "Inter", "Segoe UI",
         Roboto, sans-serif; padding: max(16px, env(safe-area-inset-top)) 16px 24px; }
  .wrap { max-width: 460px; margin: 0 auto; }
  h1 { font-size: 26px; margin: 4px 0 2px; letter-spacing: -0.02em; }
  .muted { color: var(--muted); font-size: 13px; }
  .card { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 16px; margin-top: 14px; }
  .pill { display: inline-block; padding: 3px 10px; border-radius: 12px; background: #2a2a2d; font-size: 13px;
          font-weight: 600; }
  .title { font-size: 18px; font-weight: 650; margin-top: 10px; }
  .row { display: flex; align-items: center; gap: 12px; justify-content: center; margin-top: 16px; }
  button { font: inherit; color: var(--text); background: #2a2a2d; border: 1px solid var(--line); border-radius: 12px;
           min-height: 52px; min-width: 64px; padding: 0 16px; font-weight: 600; }
  button.play { background: var(--accent); color: var(--bg); border: 0; min-width: 84px; border-radius: 42px; min-height: 64px; font-size: 18px; }
  button:active { transform: scale(0.97); }
  input[type=range] { width: 100%; accent-color: var(--accent); height: 36px; }
  select, input[type=password] { width: 100%; font: inherit; color: var(--text); background: #2a2a2d;
           border: 1px solid var(--line); border-radius: 10px; min-height: 48px; padding: 0 12px; }
  .hidden { display: none; }
  .error { color: #ff8a80; margin-top: 10px; font-size: 14px; }
  #banner { margin-top: 14px; border-radius: 14px; padding: 16px; color: #fff; }
  #banner h2 { margin: 0 0 6px; font-size: 26px; line-height: 1.15; }
  #banner p { margin: 4px 0; font-size: 18px; }
  #banner .small { font-size: 14px; opacity: 0.95; }
  .testband { background: repeating-linear-gradient(135deg, #ffd600 0 14px, #000 14px 28px); color: #fff; font-weight: 800;
              text-align: center; padding: 6px; border-radius: 8px; margin-bottom: 8px; }
  .testband span { background: #000; color: #ffd600; padding: 2px 8px; }
  button.em { background: #b71c1c; color: #fff; border: 0; width: 100%; min-height: 56px; font-size: 18px; margin-top: 14px; }
  button.kind { width: 100%; min-height: 56px; margin-top: 8px; color: #fff; border: 3px solid transparent; font-size: 17px; }
  button.kind.on { border-color: #fff; }
  #hold { position: relative; overflow: hidden; width: 100%; min-height: 64px; margin-top: 12px; background: #b71c1c; color: #fff;
          border: 0; font-size: 18px; touch-action: none; user-select: none; }
  #hold i { position: absolute; left: 0; top: 0; bottom: 0; width: 0; background: rgba(255,255,255,0.35); }
  #hold b { position: relative; }
  .honest { background: #3a1f1f; border: 1px solid #ff5f57; border-radius: 10px; padding: 10px; font-weight: 700; margin-bottom: 8px; }
  textarea { width: 100%; font: inherit; color: var(--text); background: #2a2a2d; border: 1px solid var(--line); border-radius: 10px;
             padding: 8px; margin-top: 8px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="muted">T-PLAY REMOTE</div>
  <h1 id="zone">T-Play</h1>
  <div class="muted" id="where"></div>

  <div class="card" id="login">
    <div style="font-weight:600">Enter your PIN</div>
    <div class="muted">Ask your manager for the staff or manager PIN.</div>
    <input type="password" id="pin" inputmode="numeric" autocomplete="off" style="margin-top:12px">
    <button class="play" style="width:100%;margin-top:12px;border-radius:12px;min-height:52px" id="go">Open</button>
    <div class="error" id="loginError"></div>
  </div>

  <div id="main" class="hidden">
    <div id="banner" class="hidden" role="alert" aria-live="assertive"></div>
    <button class="em hidden" id="emBtn">EMERGENCY</button>
    <div class="card hidden" id="emSheet">
      <div class="honest" id="emHonest">This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.</div>
      <div style="font-weight:600">Send an emergency message</div>
      <button class="kind" data-kind="fire" style="background:#A50E0E">Fire / evacuate</button>
      <button class="kind" data-kind="shelter" style="background:#854700">Shelter in place</button>
      <button class="kind" data-kind="weather" style="background:#0B3D91">Severe weather</button>
      <button class="kind" data-kind="custom" style="background:#4A148C">Custom message</button>
      <textarea id="emText" class="hidden" maxlength="280" rows="3" placeholder="Your message (up to 280 characters)" aria-label="Custom message"></textarea>
      <label style="display:block;margin-top:12px"><input type="checkbox" id="emTest"> Test / drill (zones show TEST)</label>
      <label style="display:block;margin-top:8px">Send to
        <select id="emScope"><option value="lan">All zones on this network</option><option value="self">This zone only</option></select></label>
      <button id="hold" aria-describedby="holdHelp"><i></i><b id="holdLabel">Hold to send</b></button>
      <div class="muted" id="holdHelp">Hold the button for 2 seconds. Letting go early cancels.</div>
      <div class="muted" id="holdLive" aria-live="polite"></div>
      <button style="width:100%;margin-top:10px" id="emConfirm">Send with a confirm step</button>
      <button style="width:100%;margin-top:10px" id="emClose">Close</button>
    </div>
    <div id="musicPart">
    <div class="card">
      <span class="pill" id="state">…</span>
      <div class="title" id="title">—</div>
      <div class="muted" id="artist"></div>
      <div class="muted" id="schedule" style="margin-top:8px"></div>
      <div class="row">
        <button id="prev" aria-label="Previous">⏮</button>
        <button class="play" id="toggle" aria-label="Play or pause">▶</button>
        <button id="next" aria-label="Next">⏭</button>
      </div>
    </div>
    <div class="card">
      <div style="display:flex;justify-content:space-between"><span>Volume</span><span id="volText"></span></div>
      <input type="range" id="volume" min="0" max="100">
      <div class="row" style="margin-top:6px"><button id="mute" style="width:100%">Mute</button></div>
    </div>
    <div class="card hidden" id="music">
      <div style="font-weight:600;margin-bottom:8px">Change music</div>
      <select id="choice"></select>
      <button style="width:100%;margin-top:10px" id="playChoice">Play this</button>
    </div>
    </div>
    <div class="muted" style="margin-top:14px;text-align:center"><span id="role"></span> · <a href="#" id="logout" style="color:var(--soft)">Change PIN</a></div>
    <div class="error" id="error"></div>
  </div>
</div>
<script>
(function () {
  // The PIN is typed once and exchanged for a session token (valid for a shift); only the token is kept and sent.
  var token = "";
  try { token = localStorage.getItem("tplay-session") || ""; localStorage.removeItem("tplay-pin"); } catch (e) {}
  var role = "", status = null, dragging = false;
  var $ = function (id) { return document.getElementById(id); };

  function call(path, body) {
    return fetch(path, {method: body ? "POST" : "GET", headers: {"X-TPlay-Session": token, "Content-Type": "application/json"},
                        body: body ? JSON.stringify(body) : undefined})
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || r.status); return d; }); });
  }
  function show(s) {
    status = s; role = s.role || role;
    $("zone").textContent = s.zone || "T-Play";
    $("where").textContent = s.outlet || "";
    var words = {playing: "● Playing", paused: "Paused", stopped: "Stopped", reconnecting: "Reconnecting"};
    $("state").textContent = words[s.state] || s.state;
    $("state").style.color = s.state === "playing" ? "#61c554" : "#f4bf4f";
    $("title").textContent = s.title || "Nothing playing";
    $("artist").textContent = s.artist || "";
    $("schedule").textContent = s.schedule || "";
    $("toggle").textContent = s.state === "playing" ? "❚❚" : "▶";
    $("volume").max = s.max_volume || 100;
    if (!dragging) { $("volume").value = s.volume; }
    $("volText").textContent = s.muted ? "Muted" : s.volume + "%";
    $("mute").textContent = s.muted ? "Unmute" : "Mute";
    $("role").textContent = role === "manager" ? "Manager" : role === "emergency" ? "Emergency" : "Staff";
    $("musicPart").classList.toggle("hidden", role === "emergency");     // the emergency PIN sees the emergency part only
    showEmergency(s);
    var music = $("music");
    if (role === "manager") {
      music.classList.remove("hidden");
      var options = (s.playlists || []).map(function (p) { return ["play_playlist", p, "Playlist: " + p]; })
        .concat((s.streams || []).map(function (x) { return ["play_stream", x[0], "Live: " + (x[1] || x[0])]; }));
      var sel = $("choice"), key = JSON.stringify(options);
      if (sel.dataset.key !== key) {
        sel.innerHTML = ""; sel.dataset.key = key;
        options.forEach(function (o) { var el = document.createElement("option"); el.value = JSON.stringify(o); el.textContent = o[2]; sel.appendChild(el); });
      }
    } else { music.classList.add("hidden"); }
  }
  var kind = "", holdTimer = 0, holdStart = 0, holdMs = 2000, lastBanner = "";
  function line(parent, text, cls) { var p = document.createElement("p"); if (cls) p.className = cls; p.textContent = text; parent.appendChild(p); return p; }
  function showEmergency(s) {
    var b = s.emergency_banner || {}, box = $("banner");
    var sig = role + JSON.stringify(b);
    if (sig === lastBanner && !box.classList.contains("hidden")) return;     // an unchanged banner is not rebuilt: a hold in progress must survive the poll
    lastBanner = sig;
    var canSend = !!s.can_send || role === "manager" || role === "emergency";
    $("emBtn").classList.toggle("hidden", !canSend || !!b.on);
    box.innerHTML = "";
    if (!b.on && !b.clearing) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    if (!b.on) {
      box.style.background = "#1B5E20"; var h = document.createElement("h2"); h.textContent = "ALL CLEAR"; box.appendChild(h);
      line(box, "The emergency is over. Music returns in a moment."); return;
    }
    box.style.background = b.colour || "#A50E0E";
    if (b.test) { var t = document.createElement("div"); t.className = "testband"; var sp = document.createElement("span"); sp.textContent = "TEST \u2013 DRILL \u2013 NO ACTION NEEDED"; t.appendChild(sp); box.appendChild(t); }
    var h2 = document.createElement("h2"); h2.textContent = (b.test ? "TEST \u2013 " : "") + b.title; box.appendChild(h2);
    if (b.text) line(box, b.text);
    if (b.text2) line(box, b.text2);
    var when = b.at ? new Date(b.at) : null;
    line(box, "Sent " + (when && !isNaN(when) ? when.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) : "") + (b.by ? " by " + b.by : ""), "small");
    if (b.more) line(box, "+" + b.more + " more active alert" + (b.more > 1 ? "s" : ""), "small");
    (b.results || []).forEach(function (r) { line(box, r.zone + ": " + (r.ok ? "reached" : "NOT reached (" + r.error + ")"), "small"); });
    line(box, "This does not replace the building's certified fire alarm. In a fire, follow the building's alarm and evacuation plan.", "small");
    if (role === "manager" || role === "emergency") {
      var lab = document.createElement("label"); lab.className = "small"; var cb = document.createElement("input"); cb.type = "checkbox"; cb.id = "emFalse";
      lab.appendChild(cb); lab.appendChild(document.createTextNode(" This was a false alarm")); box.appendChild(lab);
      var go = document.createElement("button"); go.textContent = "Hold to give the All clear"; go.style.cssText = "width:100%;margin-top:10px;background:#1B5E20;color:#fff;border:0";
      go.setAttribute("aria-label", "Hold for 2 seconds to give the All clear");
      var clearTimer = 0, stop = function () { if (clearTimer) { clearTimeout(clearTimer); clearTimer = 0; go.textContent = "Hold to give the All clear"; } };
      var begin = function () { if (clearTimer) return; go.textContent = "Keep holding\u2026";
        clearTimer = setTimeout(function () { clearTimer = 0; go.textContent = "Hold to give the All clear"; lastBanner = ""; act("emergency_clear", {false_alarm: cb.checked}); }, holdMs); };
      go.addEventListener("pointerdown", function (e) { e.preventDefault(); begin(); });
      ["pointerup", "pointerleave", "pointercancel", "blur"].forEach(function (n) { go.addEventListener(n, stop); });
      go.addEventListener("keydown", function (e) { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); begin(); } });
      go.addEventListener("keyup", function (e) { if (e.key === " " || e.key === "Enter") stop(); });
      box.appendChild(go);
    }
  }
  function chooseKind(k) {
    kind = k; var all = document.querySelectorAll("button.kind");
    for (var i = 0; i < all.length; i++) all[i].classList.toggle("on", all[i].dataset.kind === k);
    $("emText").classList.toggle("hidden", !(k === "custom" && role === "manager"));
    var names = {fire: "FIRE \u2013 EVACUATE NOW", shelter: "SHELTER IN PLACE", weather: "SEVERE WEATHER WARNING", custom: "ATTENTION"};
    $("holdLabel").textContent = "Hold to send " + names[k];
    $("hold").setAttribute("aria-label", "Hold for 2 seconds to send " + names[k]);
  }
  function sendEmergency() {
    if (!kind) { $("holdLive").textContent = "Choose a type of message first."; return; }
    var value = {kind: kind, test: $("emTest").checked, scope: $("emScope").value};
    if (kind === "custom" && role === "manager") value.text = $("emText").value;
    act("emergency_start", value); $("emSheet").classList.add("hidden"); $("emTest").checked = false;
  }
  function holdStop(why) { if (holdTimer) { cancelAnimationFrame(holdTimer); holdTimer = 0; $("hold").firstChild.style.width = "0"; if (why) $("holdLive").textContent = why; } }
  function holdBegin() {
    if (holdTimer || !kind) { if (!kind) $("holdLive").textContent = "Choose a type of message first."; return; }
    holdStart = Date.now();
    var step = function () {
      var p = Math.min(1, (Date.now() - holdStart) / holdMs); $("hold").firstChild.style.width = (p * 100) + "%";
      $("holdLive").textContent = "Holding\u2026 " + Math.round(p * 2) + " of 2 seconds";
      if (p >= 1) { holdTimer = 0; $("hold").firstChild.style.width = "0"; $("holdLive").textContent = "Sent."; sendEmergency(); return; }
      holdTimer = requestAnimationFrame(step);
    };
    holdTimer = requestAnimationFrame(step);
  }
  $("emBtn").onclick = function () { $("emSheet").classList.remove("hidden"); chooseKind(kind || ""); };
  $("emClose").onclick = function () { holdStop(); $("emSheet").classList.add("hidden"); };
  Array.prototype.forEach.call(document.querySelectorAll("button.kind"), function (btn) { btn.onclick = function () { chooseKind(btn.dataset.kind); }; });
  var hold = $("hold");
  hold.addEventListener("pointerdown", function (e) { e.preventDefault(); holdBegin(); });
  ["pointerup", "pointerleave", "pointercancel"].forEach(function (n) { hold.addEventListener(n, function () { holdStop("Cancelled. Hold for the full 2 seconds to send."); }); });
  hold.addEventListener("keydown", function (e) { if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); holdBegin(); } });
  hold.addEventListener("keyup", function (e) { if (e.key === " " || e.key === "Enter") holdStop("Cancelled. Hold for the full 2 seconds to send."); });
  $("emConfirm").onclick = function () {
    if (!kind) { $("holdLive").textContent = "Choose a type of message first."; return; }
    if (confirm("Send " + $("holdLabel").textContent.replace("Hold to send ", "") + (($("emTest").checked) ? " (TEST)" : "") + " now?")) sendEmergency();
  };
  function refresh() {
    if (!token) return;
    call("/remote/status").then(function (s) {
      $("login").classList.add("hidden"); $("main").classList.remove("hidden"); $("error").textContent = ""; show(s);
    }).catch(function (e) {
      if (String(e.message).indexOf("PIN") >= 0) { logout("Please enter the PIN again."); } else { $("error").textContent = "Not connected: " + e.message; }
    });
  }
  function act(action, value) {
    call("/remote/command", {action: action, value: value}).then(show)
      .catch(function (e) { $("error").textContent = e.message; });
  }
  function logout(message) {
    token = ""; try { localStorage.removeItem("tplay-session"); } catch (e) {}
    $("main").classList.add("hidden"); $("login").classList.remove("hidden");
    $("loginError").textContent = message || "";
  }
  $("go").onclick = function () {
    var pin = $("pin").value.trim(); $("pin").value = "";
    fetch("/remote/login", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({pin: pin})})
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || r.status); return d; }); })
      .then(function (d) { token = d.token; role = d.role || role; try { localStorage.setItem("tplay-session", token); } catch (e) {} $("loginError").textContent = ""; refresh(); })
      .catch(function (e) { $("loginError").textContent = e.message; });
  };
  $("pin").onkeydown = function (e) { if (e.key === "Enter") $("go").onclick(); };
  $("prev").onclick = function () { act("previous"); };
  $("next").onclick = function () { act("next"); };
  $("toggle").onclick = function () { act(status && status.state === "playing" ? "pause" : "play"); };
  $("mute").onclick = function () { act("mute"); };
  $("volume").oninput = function () { dragging = true; $("volText").textContent = this.value + "%"; };
  $("volume").onchange = function () { dragging = false; act("volume", parseInt(this.value, 10)); };
  $("playChoice").onclick = function () { var o = JSON.parse($("choice").value || "null"); if (o) act(o[0], o[1]); };
  $("logout").onclick = function (e) { e.preventDefault(); logout(""); };
  refresh();
  setInterval(refresh, 3000);
})();
</script>
</body>
</html>
"""
