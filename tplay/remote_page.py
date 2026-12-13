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
    $("role").textContent = role === "manager" ? "Manager" : "Staff";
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
