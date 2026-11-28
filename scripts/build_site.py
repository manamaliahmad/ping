#!/usr/bin/env python3
"""Generate the Arexora static site (v6 — owner's ocean palette +
single SVG line-icon family) from servers.json + checks.json +
categories.json + icons.json.

Design law: research_notes/google-clean-ui-design-research-20261126-1329/
report.md section 5 (tokens, components, 10 rules). Homepage composition:
Chrome new-tab page (centred wordmark, ONE pill search that doubles as the
task-recommendation input, one row of round category shortcuts, whitespace).
Palette (owner, 2026-11-26): 001D39 / 0A4174 / 49769F / 4E8EA2 / 6EA2B3 /
7BBDE8 / BDD8E9 — flat tones only, no gradients. All UI icons are one
inline-SVG stroke family (ICON_PATHS / GLYPHS); no emoji glyphs in chrome.

Data integrity: this script READS the four data files and never writes
them. Install generation (install_bits) is byte-identical to v1-v4.
"""
import base64, html, json, os, re, sys, urllib.parse
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from categorize import CATEGORIES, CATEGORY_LABELS, FULL_WORD, categorize

ROOT = os.environ.get("PING_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
servers = {s["name"]: s for s in json.load(open(f"{ROOT}/data/servers.json"))["servers"]}
try:
    icons_map = json.load(open(f"{ROOT}/data/icons.json"))
except Exception:
    icons_map = {}
try:
    categories = json.load(open(f"{ROOT}/data/categories.json"))
except Exception:
    categories = {}
checks = json.load(open(f"{ROOT}/data/checks.json"))
results = checks["results"]
by = checks["by_status"]
n = checks["checked"]
working = by.get("working", 0)
auth = by.get("needs-auth", 0)
unreach = by.get("unreachable", 0)
gen_dt = datetime.fromisoformat(checks["generated_at"])
gen_str = gen_dt.strftime("%d %b %Y")
gen_full = gen_dt.strftime("%d %b %Y, %H:%M UTC")

def slugify(name, used):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "server"
    base, i = s, 2
    while s in used:
        s = f"{base}-{i}"; i += 1
    used.add(s)
    return s

def short_name(name):
    tail = name.split("/")[-1]
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", tail).strip("-") or "server"

ACRONYMS = {"mcp": "MCP", "ai": "AI", "api": "API", "url": "URL", "json": "JSON",
            "sql": "SQL", "pdf": "PDF", "csv": "CSV", "github": "GitHub",
            "gpt": "GPT", "llm": "LLM", "id": "ID", "ui": "UI", "db": "DB",
            "sdk": "SDK", "ocr": "OCR", "tts": "TTS", "sms": "SMS", "os": "OS"}

def display_name(name):
    tail = name.split("/")[-1]
    words = []
    for p in re.split(r"[-_\s]+", tail):
        if not p:
            continue
        low = p.lower()
        if low in ACRONYMS:
            words.append(ACRONYMS[low])
        elif p.isupper() and len(p) <= 4:
            words.append(p)
        else:
            words.append(p[:1].upper() + p[1:])
    return " ".join(words) or tail

def install_bits(r):
    """Install generation. cfg/cursor/claude identical to v1/v2. Added in v3:
    Codex command + config.toml lines, VS Code deep link + its JSON object."""
    url = r["remote_url"]
    sname = short_name(r["name"])
    cfg = json.dumps({"mcpServers": {sname: {"url": url}}}, indent=2)
    b64 = base64.b64encode(json.dumps({"url": url}).encode()).decode()
    cursor = ("cursor://anysphere.cursor-deeplink/mcp/install?name=" +
              urllib.parse.quote(sname) + "&config=" + urllib.parse.quote(b64))
    claude = f"claude mcp add --transport http {sname} {url}"
    codex = f"codex mcp add {sname} --url {url}"
    codex_toml = f'[mcp_servers.{sname}]\nurl = "{url}"'
    vs_obj = {"name": sname, "type": "http", "url": url}
    vscode_json = json.dumps(vs_obj, indent=2)
    vscode = "vscode:mcp/install?" + urllib.parse.quote(json.dumps(vs_obj))
    return {"cfg": cfg, "cursor": cursor, "claude": claude, "codex": codex,
            "codex_toml": codex_toml, "vscode": vscode, "vscode_json": vscode_json,
            "sname": sname}

# status key -> (badge word, css suffix)
STATUS = {
    "working":     ("Working", "working"),
    "needs-auth":  ("Needs sign-in", "auth"),
    "unreachable": ("Not working", "down"),
}
used = set()
for r in results:
    r["slug"] = slugify(r["name"], used)
    r["meta"] = servers.get(r["name"], {})
    r["display"] = display_name(r["name"])
    # categories.json is the source of truth (never rewritten here);
    # categorize() is only an in-memory fallback for a missing name.
    r["cat"] = categories.get(r["name"]) or categorize(
        r["name"], r["meta"].get("title"), r["meta"].get("description"))
cat_counts = Counter(r["cat"] for r in results)

def badge_html(r, big=False):
    word, suf = STATUS[r["status"]]
    cls = "badge b-" + suf + (" big" if big else "")
    return (f'<span class="{cls}"><span class="b-ic">'
            f'{icon(STATUS_ICON[r["status"]])}</span>{word}</span>')

# Letter-tile tones rotate through the owner's palette (white text, except
# the sky tone which takes navy text for contrast).
LETTER_TONES = 5

def icon_html(r, root, big=False):
    """48px (card) / 56px (detail) rounded tile on a pale palette tint.
    Real brand icon centred inside, else the initial letter on a palette
    tone (deterministic per server)."""
    wrap = "icon-tile big" if big else "icon-tile"
    rec = icons_map.get(r["name"])
    if rec and rec.get("file"):
        return (f'<span class="{wrap}"><img src="{root}icons/{rec["file"]}" '
                f'alt="{html.escape(r["display"])}" loading="lazy"></span>')
    letter = next((c.upper() for c in r["display"] if c.isalnum()), "?")
    tone = sum(r["slug"].encode()) % LETTER_TONES
    return f'<span class="{wrap} letter lt-{tone}">{letter}</span>'

order = {"working": 0, "needs-auth": 1, "unreachable": 2}
results.sort(key=lambda r: (order[r["status"]], r["name"].lower()))

# One consistent inline-SVG line-icon family (v6): 24px viewBox, 1.8px
# stroke, round caps/joins, currentColor everywhere — no emoji/UI glyphs.
def _svg(paths):
    return (f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{paths}</svg>')

ICON_PATHS = {
    "search": '<circle cx="11" cy="11" r="6.5"/><line x1="15.8" y1="15.8" x2="20.5" y2="20.5"/>',
    "check": '<polyline points="4.5 12.5 10 18 19.5 6.5"/>',
    "key": '<circle cx="8" cy="15.5" r="4.5"/><path d="M11.3 12.2L20.5 3"/><path d="M17.5 6l2.5 2.5"/>',
    "x": '<line x1="6" y1="6" x2="18" y2="18"/><line x1="18" y1="6" x2="6" y2="18"/>',
    "copy": '<rect x="9" y="9" width="11.5" height="11.5" rx="2"/><path d="M5.5 15h-.8A1.7 1.7 0 0 1 3 13.3V4.7A1.7 1.7 0 0 1 4.7 3h8.6A1.7 1.7 0 0 1 15 4.7v.8"/>',
    "arrow-down": '<line x1="12" y1="4" x2="12" y2="19"/><polyline points="5.5 12.5 12 19 18.5 12.5"/>',
    "arrow-left": '<line x1="20" y1="12" x2="5" y2="12"/><polyline points="11 5.5 5 12 11 18.5"/>',
    "external": '<path d="M13.5 4H20v6.5"/><path d="M20 4L11 13"/><path d="M19 13.5V19a1.5 1.5 0 0 1-1.5 1.5h-12A1.5 1.5 0 0 1 4 19V7a1.5 1.5 0 0 1 1.5-1.5H11"/>',
    "shield-check": '<path d="M12 3l7 2.5v5.2c0 4.6-3 7.6-7 9.3-4-1.7-7-4.7-7-9.3V5.5z"/><polyline points="9 11.5 11.2 13.7 15 9.8"/>',
    "grid": '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><rect x="13" y="13" width="7" height="7" rx="1.5"/>',
}

def icon(name):
    return _svg(ICON_PATHS[name])

# Status key -> badge icon name (words + symbols carry the meaning).
STATUS_ICON = {"working": "check", "needs-auth": "key", "unreachable": "x"}

GLYPHS = {
    "Developer Tools": _svg('<polyline points="8 6 3 12 8 18"/><polyline points="16 6 21 12 16 18"/>'),
    "AI & Models": _svg('<path d="M12 3.5l1.8 5.2 5.2 1.8-5.2 1.8L12 17.5l-1.8-5.2L5 10.5l5.2-1.8z"/><path d="M18.6 15.4l.8 2.3 2.3.8-2.3.8-.8 2.3-.8-2.3-2.3-.8 2.3-.8z"/>'),
    "Search & Web": _svg('<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17"/><path d="M12 3.5c2.4 2.3 3.6 5.2 3.6 8.5s-1.2 6.2-3.6 8.5c-2.4-2.3-3.6-5.2-3.6-8.5s1.2-6.2 3.6-8.5z"/>'),
    "Data & Databases": _svg('<ellipse cx="12" cy="5.5" rx="7.5" ry="2.8"/><path d="M4.5 5.5v13c0 1.6 3.4 2.8 7.5 2.8s7.5-1.2 7.5-2.8v-13"/><path d="M4.5 12c0 1.6 3.4 2.8 7.5 2.8s7.5-1.2 7.5-2.8"/>'),
    "Finance & Payments": _svg('<rect x="2.5" y="5.5" width="19" height="13" rx="2"/><line x1="2.5" y1="10" x2="21.5" y2="10"/><line x1="6" y1="15" x2="10" y2="15"/>'),
    "Shopping & Prices": _svg('<path d="M5 8h14l-1.2 12.2a2 2 0 0 1-2 1.8H8.2a2 2 0 0 1-2-1.8z"/><path d="M8.5 10.5V7a3.5 3.5 0 0 1 7 0v3.5"/>'),
    "Games": _svg('<rect x="2.5" y="8" width="19" height="9" rx="4.5"/><line x1="7.5" y1="10.5" x2="7.5" y2="14.5"/><line x1="5.5" y1="12.5" x2="9.5" y2="12.5"/><circle cx="15.5" cy="11.5" r="0.6"/><circle cx="17.8" cy="14" r="0.6"/>'),
    "Files & Storage": _svg('<path d="M4 5.5A1.5 1.5 0 0 1 5.5 4h5l2 2.5h6A1.5 1.5 0 0 1 20 8v10.5a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5z"/>'),
    "Design & Media": _svg('<path d="M12 3.5a8.5 8.5 0 1 0 0 17c1.4 0 2-.9 2-1.9 0-.8-.5-1.3-.5-2.1 0-.9.7-1.5 1.7-1.5h1.6a3.7 3.7 0 0 0 3.7-3.7C20.5 6.9 16.7 3.5 12 3.5z"/><circle cx="7.8" cy="10.2" r="1.15" fill="currentColor" stroke="none"/><circle cx="11" cy="7.2" r="1.15" fill="currentColor" stroke="none"/><circle cx="15.2" cy="8" r="1.15" fill="currentColor" stroke="none"/>'),
    "Productivity": _svg('<path d="M3 17l2 2 4-4"/><path d="M3 7l2 2 4-4"/><path d="M13 6h8"/><path d="M13 12h8"/><path d="M13 18h8"/>'),
    "Communication": _svg('<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 4v-4H6.5A2.5 2.5 0 0 1 4 13.5z"/>'),
    "Travel & Maps": _svg('<path d="M12 21s-6.5-5.6-6.5-10.3A6.5 6.5 0 0 1 12 4a6.5 6.5 0 0 1 6.5 6.7C18.5 15.4 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.3"/>'),
    "Other": _svg('<rect x="3.5" y="3.5" width="8" height="8" rx="1.5"/><circle cx="16.8" cy="16.8" r="3.7"/><path d="M16.8 3.8l3.9 6.7h-7.8z"/>'),
    "All tools": _svg(ICON_PATHS["arrow-down"]),
}

# ---------- shared page furniture ----------
def head_html(title, root, mini_search=False):
    ms = ""
    if mini_search:
        ms = (f'<form class="mini-search" action="{root}index.html" method="get" '
              f'onsubmit="return miniGo(event,\'{root}\')">'
              f'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
              f'stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/>'
              f'<line x1="15.8" y1="15.8" x2="20.5" y2="20.5"/></svg>'
              f'<input type="search" name="q" placeholder="Search tools" aria-label="Search tools"></form>')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><link rel="stylesheet" href="{root}styles.css"></head>
<body><header class="site-header"><div class="page header-in">
<a class="brand-sm" href="{root}index.html">Arexora</a>
<nav class="main-nav"><a href="{root}index.html">Browse</a><a href="{root}about.html">About</a><a href="{root}submit.html">Submit a tool</a></nav>
{ms}</div></header><main class="page">"""

FOOT = """</main><footer class="site-footer"><div class="page">
<div class="foot-cols">
<div class="foot-col"><h4>Directory</h4>
<a href="{root}index.html">All tools</a>
<a href="{root}about.html">How we test</a>
<a href="{root}submit.html">Submit a tool</a></div>
<div class="foot-col"><h4>Categories</h4>
{cat_links}</div>
<div class="foot-col"><h4>Source</h4>
<a href="https://registry.modelcontextprotocol.io">Official MCP Registry</a>
<a href="{root}about.html">How we test</a></div>
</div>
<p class="foot-note">Every answer on this site comes from a real test we ran ourselves, not from what a tool says about itself. Last tested: {gen}.</p>
<p class="foot-line">© 2026 Arexora · Tools are tested by hand · Not affiliated with Google</p>
</div></footer>
<script>
function miniGo(e, root) {{
  e.preventDefault();
  const v = e.target.querySelector('input').value.trim();
  location.href = root + 'index.html' + (v ? '#q=' + encodeURIComponent(v) : '');
  return false;
}}
</script></body></html>"""

def foot_html(root):
    top = sorted(cat_counts.items(),
                 key=lambda kv: (-kv[1], CATEGORY_LABELS.index(kv[0])
                                   if kv[0] in CATEGORY_LABELS else 99))[:4]
    links = "".join(
        f'<a href="{root}index.html#cat={urllib.parse.quote(label)}">{html.escape(label)}</a>'
        for label, _ in top)
    return FOOT.format(root=root, cat_links=links, gen=gen_str)

# ---------- install tabs (detail pages) ----------
TAB_DEFS = [
    ("cursor", "Cursor"),
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("vscode", "VS Code"),
    ("redcat", "RedCat"),
    ("other", "Other"),
]

def tab_bar():
    btns = "".join(
        f'<button type="button" class="itab" data-tab="{k}" role="tab" id="tab-{k}" '
        f'aria-selected="{"true" if i == 0 else "false"}" aria-controls="panel-{k}" '
        f'tabindex="{"0" if i == 0 else "-1"}">{label}</button>'
        for i, (k, label) in enumerate(TAB_DEFS))
    return f'<div class="itab-bar" role="tablist" aria-label="Choose your app">{btns}</div>'

TABS_JS = """
function activateTab(root, key, focus) {
  root.querySelectorAll('[data-tab]').forEach(x => {
    const on = x.dataset.tab === key;
    x.setAttribute('aria-selected', on ? 'true' : 'false');
    x.tabIndex = on ? 0 : -1;
    if (on && focus) x.focus();
  });
  root.querySelectorAll('[data-panel]').forEach(p => { p.hidden = p.dataset.panel !== key; });
  try { history.replaceState(null, '', '#install-' + key); } catch (e) {}
}
function wireTabs(scope) {
  scope.querySelectorAll('[data-tabs]').forEach(root => {
    const tabs = [...root.querySelectorAll('[data-tab]')];
    tabs.forEach((b, i) => {
      b.addEventListener('click', () => activateTab(root, b.dataset.tab, false));
      b.addEventListener('keydown', e => {
        let j = null;
        if (e.key === 'ArrowRight') j = (i + 1) % tabs.length;
        if (e.key === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
        if (j !== null) { e.preventDefault(); activateTab(root, tabs[j].dataset.tab, true); }
      });
    });
    const h = location.hash || '';
    if (h.startsWith('#install')) {
      const key = h.slice('#install-'.length);
      if (tabs.some(t => t.dataset.tab === key)) {
        activateTab(root, key, false);
        setTimeout(() => root.scrollIntoView({block: 'start'}), 60);
      } else if (h === '#install') {
        setTimeout(() => root.scrollIntoView({block: 'start'}), 60);
      }
    }
  });
}
function wireCopy(scope) {
  scope.querySelectorAll('[data-copybtn]').forEach(b => b.addEventListener('click', () => {
    const el = document.getElementById(b.dataset.copybtn);
    if (!el) return;
    navigator.clipboard.writeText(el.textContent).then(() => {
      const lbl = b.querySelector('.copy-lbl');
      if (!lbl) return;
      lbl.textContent = 'Copied'; b.classList.add('ok');
      setTimeout(() => { lbl.textContent = 'Copy'; b.classList.remove('ok'); }, 1700);
    });
  }));
}
"""

def codebox(pid, val, small=False):
    cls = "codebox small" if small else "codebox"
    return (f'<div class="{cls}"><button type="button" class="copy" '
            f'data-copybtn="{pid}">{icon("copy")}<span class="copy-lbl">Copy</span>'
            f'</button><pre id="{pid}">'
            f'{html.escape(val)}</pre></div>')

def panels_html(bits):
    return f"""
<div class="itab-panel" data-panel="cursor" role="tabpanel" id="panel-cursor" aria-labelledby="tab-cursor">
<p class="beginner">Easiest — one click, no typing.</p>
<a class="btn" href="{bits['cursor']}">Add to Cursor</a>
<p class="cap">Cursor will open and ask you to confirm. That is the whole setup.</p>
</div>
<div class="itab-panel" data-panel="claude" role="tabpanel" id="panel-claude" aria-labelledby="tab-claude" hidden>
<p class="beginner">Use the terminal? Paste this one command.</p>
{codebox('d-claude', bits['claude'])}
<p class="cap">Run it once, then restart Claude Code.</p>
</div>
<div class="itab-panel" data-panel="codex" role="tabpanel" id="panel-codex" aria-labelledby="tab-codex" hidden>
<p class="beginner">For OpenAI's Codex — one command.</p>
{codebox('d-codex', bits['codex'])}
<div class="devnote"><p class="cap">…or add these lines to <code>~/.codex/config.toml</code>:</p>
{codebox('d-toml', bits['codex_toml'], small=True)}</div>
</div>
<div class="itab-panel" data-panel="vscode" role="tabpanel" id="panel-vscode" aria-labelledby="tab-vscode" hidden>
<p class="beginner">One click for VS Code.</p>
<a class="btn" href="{bits['vscode']}">Add to VS Code</a>
<div class="devnote"><p class="cap">Terminal instead? Run <code>code --add-mcp</code> with this JSON:</p>
{codebox('d-vsjson', bits['vscode_json'], small=True)}</div>
</div>
<div class="itab-panel" data-panel="redcat" role="tabpanel" id="panel-redcat" aria-labelledby="tab-redcat" hidden>
<p class="beginner">For RedCat and other AI agents — use the ready-made code.</p>
{codebox('d-cfg', bits['cfg'])}
<p class="cap">Copy this code into your agent's tools / connectors settings.</p>
</div>
<div class="itab-panel" data-panel="other" role="tabpanel" id="panel-other" aria-labelledby="tab-other" hidden>
<p class="beginner">Works in almost any app that supports MCP tools.</p>
{codebox('d-cfg2', bits['cfg'])}
<p class="cap">Paste into your app's MCP settings file.</p>
</div>"""

def detail_tabs(r, bits):
    auth_note = (f'<p class="auth-note"><span class="note-ic">{icon("key")}</span>'
                 'Note: this tool asks you to sign in before it works.</p>'
                 if r["status"] == "needs-auth" else "")
    return f"""
<div class="install" id="install" data-tabs>
{tab_bar()}
<div class="install-body">{auth_note}{panels_html(bits)}</div>
</div>"""

# ---------- detail pages ----------
VERDICT_TITLE = {
    "working":     "In plain words: this tool is working",
    "needs-auth":  "In plain words: this tool is alive, but it needs sign-in first",
    "unreachable": "In plain words: this tool is not working",
}
VERDICT_BODY = {
    "working":     "We tested it ourselves and it answered, so we could see what it can do.",
    "needs-auth":  "It answered with a sign-in request, so nobody can publicly check what it does until they sign in.",
    "unreachable": "We tested it ourselves and it did not answer — it may be switched off, broken, or its address may be wrong.",
}
for r in results:
    word, suf = STATUS[r["status"]]
    m = r["meta"]
    url = r["remote_url"]
    bits = install_bits(r)
    checked_date = datetime.fromisoformat(r["checked_at"]).strftime("%d %b %Y")
    desc_full = (m.get("description") or "").strip()
    tools_txt = str(r["tool_count"]) if r["tool_count"] is not None else "—"
    speed_line = ""
    if r["latency_ms"] is not None:
        speed_line = f' It took about {r["latency_ms"] / 1000:.1f} seconds to answer from our test computer — from your home it may be faster.'
    if r["tools"]:
        tool_items = "".join(
            f'<li><span class="tick">{icon("check")}</span><code>{html.escape(t)}</code></li>' for t in r["tools"])
        tools_section = (f'<h2>What this tool can do</h2>'
                         f'<p class="sec-sub">It gives your AI assistant these abilities:</p>'
                         f'<ul class="caps">{tool_items}</ul>')
    elif r["status"] == "needs-auth":
        tools_section = ("<h2>What this tool can do</h2>"
                         "<p>We could not see its abilities, because it asks for sign-in before showing them.</p>")
    else:
        tools_section = ("<h2>What this tool can do</h2>"
                         "<p>We could not see its abilities, because it did not answer our test.</p>")
    site_url = m.get("websiteUrl")
    repo = m.get("repository")
    visit = (f'<a class="btn-text" href="{html.escape(site_url)}">Visit website {icon("external")}</a>'
             if site_url else "")
    repo_link = (f'<a class="btn-text" href="{html.escape(repo)}">Code (GitHub) {icon("external")}</a>'
                 if repo else "")
    err_html = f'<p><strong>Test note (technical):</strong> {html.escape(r["error"])}</p>' if r.get("error") else ""
    page = head_html(f'{r["display"]} — Arexora', "../", mini_search=True) + f"""
<p class="back"><a href="../index.html">{icon("arrow-left")} All tools</a></p>
<div class="srv-head">{icon_html(r, '../', big=True)}<div class="srv-head-txt">
<h1 class="srv-name">{html.escape(r['display'])}</h1>
<p class="srv-orig">{html.escape(r['name'])}</p></div></div>
<p class="srv-desc">{html.escape(desc_full)}</p>
<section class="verdict v-{suf}">
<h3 class="verdict-title">{VERDICT_TITLE[r['status']]}</h3>
<p class="verdict-body">{VERDICT_BODY[r['status']]}{speed_line} <span class="tested-on">Tested on {checked_date}.</span></p>
</section>
<div class="stat-strip detail-stats">
<div class="dstat"><strong>{word}</strong><span>Status</span></div>
<div class="dstat"><strong>{html.escape(r['cat'])}</strong><span>Category</span></div>
<div class="dstat"><strong>{tools_txt}</strong><span>Things it can do</span></div>
<div class="dstat"><strong>{checked_date}</strong><span>Last tested</span></div>
</div>
<div class="install-row"><a class="btn btn-install-lg" href="#install">Install</a>{visit}{repo_link}</div>
{tools_section}
<h2 id="install-h">Add this tool to your app</h2>
<p class="sec-sub">Pick the app you use — it takes under a minute.</p>
{detail_tabs(r, bits)}
<details class="expert">
<summary>Safety fingerprint (for experts)</summary>
<p>Tool-list fingerprint (SHA-256 of the sorted tool names) — if a tool quietly changes what it does, this number changes too:</p>
<p class="hash"><code>{r['tools_hash'] or '—'}</code></p>
<p>Tool address (endpoint): <code>{html.escape(url)}</code></p>
<p>Version: <code>{html.escape(str(m.get('version') or '—'))}</code></p>
{err_html}
</details>
<script>
{TABS_JS}
wireTabs(document);
wireCopy(document);
</script>
""" + foot_html("../")
    open(f"{ROOT}/site/servers/{r['slug']}.html", "w").write(page)

# ---------- submit ----------
submit = head_html("Submit a tool — Arexora", "", mini_search=True) + """
<div class="prose">
<h1>How a tool gets listed here</h1>
<p>You cannot add a tool directly on this site — and that is on purpose. Every tool here comes from one official place, the <a href="https://registry.modelcontextprotocol.io">official MCP Registry</a>, so nobody can pay to get listed, and there is one trusted source.</p>
<h2>If you made a tool</h2>
<ol>
<li><strong>Publish it to the official MCP Registry</strong> — your listing there (called <code>server.json</code>) needs a “remotes” entry, which is your tool's public address. The registry's publishing guide explains how.</li>
<li><strong>We find it automatically.</strong> We regularly read the registry, take every tool that has a public address, and test it ourselves.</li>
<li><strong>Your page appears here</strong> with our honest verdict — working, needs sign-in, or not working — plus its answer speed and the list of things it can do.</li>
</ol>
<h2>Claiming your page</h2>
<p>Soon, makers will be able to claim their page with their GitHub account, so they can fix the description and add help pages. That is planned for the next version — in this version it is not switched on yet. We would rather say that plainly than pretend a button works when it does not.</p>
<h2>Want a better verdict?</h2>
<p>Your verdict is simply what our test found. If your tool shows “Not working”, check that its public address answers the standard first message a real AI app sends (called an <code>initialize</code> request) without needing sign-in. If it does need sign-in, it will show “Needs sign-in” — that is normal and honest for private tools.</p>
</div>
""" + foot_html("")
open(f"{ROOT}/site/submit.html", "w").write(submit)

# ---------- about ----------
about = head_html("How we test — Arexora", "", mini_search=True) + """
<div class="prose">
<h1>How we test</h1>
<p>Arexora is a checking service for AI tools (called MCP servers). Lists and directories repeat what a tool's maker <em>says</em> about it. We write down what the tool actually <em>does</em> when a real AI app connects to it.</p>
<h2>What we do, step by step</h2>
<ol>
<li>We read the <a href="https://registry.modelcontextprotocol.io">official MCP Registry</a> and pick every tool that has a public address.</li>
<li>For each tool, we send it the same first “hello” message a real AI app sends (an <code>initialize</code> request), and we wait up to 10 seconds for an answer.</li>
<li>If it answers, we finish the handshake and ask for its list of abilities (its “tools”). We save the names, and a fingerprint of the list — so if a tool quietly changes what it does later, the change becomes visible.</li>
<li>We note how long the answer took, and when we tested.</li>
</ol>
<h2>What the labels mean</h2>
<ul>
<li><strong>Working</strong> — the tool answered our test properly, and we could read what it can do.</li>
<li><strong>Needs sign-in</strong> — the tool is alive but asked for sign-in (it replied with a 401/403 “who are you?” message). Because of that, nobody can publicly check what it does.</li>
<li><strong>Not working</strong> — it did not give a proper answer in time: it may be switched off, broken, or its address may be wrong.</li>
</ul>
<h2>Honest limits of this version</h2>
<ul>
<li>Each tool in this version was tested <strong>once, when this site was built</strong>. Testing tools again and again, all day, is the next step.</li>
<li>We do <strong>not</strong> read or audit a tool's code, and “Working” is <strong>not</strong> a safety certificate — it means the tool answered correctly at the moment we tested it.</li>
<li>Answer speeds are measured from our test computer, and include the distance across the internet — treat them as a rough guide, not an exact promise.</li>
<li>Only tools published in the official registry appear here for now.</li>
</ul>
</div>
""" + foot_html("")
open(f"{ROOT}/site/about.html", "w").write(about)

# ---------- index ----------
cards = []
servers_js = []
for r in results:
    m = r["meta"]
    desc = (m.get("description") or "").strip()
    desc1 = desc.split("\n")[0].strip()
    blob = (r["display"] + " " + r["name"] + " " + (m.get("title") or "") +
            " " + desc + " " + r["cat"]).lower().replace("\n", " ")
    servers_js.append({"slug": r["slug"], "display": r["display"],
                       "name": r["name"], "title": m.get("title") or "",
                       "desc": desc, "cat": r["cat"], "status": r["status"],
                       "tools": r["tool_count"] if r["tool_count"] is not None else -1})
    cards.append(f"""<article class="card" data-status="{r['status']}" data-cat="{html.escape(r['cat'], quote=True)}" data-blob="{html.escape(blob, quote=True)}" data-slug="{r['slug']}">
<div class="card-row1">{icon_html(r, '')}{badge_html(r)}</div>
<h3><a href="servers/{r['slug']}.html">{html.escape(r['display'])}</a></h3>
<p class="card-desc">{html.escape(desc1)}</p>
<div class="card-row2"><span class="cat-chip">{html.escape(r['cat'])}</span><a class="btn btn-card" href="servers/{r['slug']}.html#install">Install</a></div>
</article>""")

# Category shortcuts: top categories by count ("Other" is not a shortcut),
# plus the fixed final "All tools" tile — 8 tiles max.
shortcut_cats = [label for label, _ in sorted(
    ((label, c) for label, c in cat_counts.items() if label != "Other"),
    key=lambda kv: (-kv[1], CATEGORY_LABELS.index(kv[0])
                    if kv[0] in CATEGORY_LABELS else 99))[:7]]
tiles = []
for label in shortcut_cats:
    tiles.append(f'<button type="button" class="tile" data-cat-link="{html.escape(label, quote=True)}">'
                 f'<span class="tile-circle">{GLYPHS.get(label, GLYPHS["Other"])}</span>'
                 f'<span class="tile-label">{html.escape(label)}</span></button>')
tiles.append(f'<button type="button" class="tile" data-cat-link="all">'
             f'<span class="tile-circle">{GLYPHS["All tools"]}</span>'
             f'<span class="tile-label">All tools</span></button>')
tiles_html = "".join(tiles)

status_chips = "".join([
    '<button type="button" class="chip fchip active" data-f="all">All status</button>',
    f'<button type="button" class="chip fchip" data-f="working">{icon("check")}Working · {working}</button>',
    f'<button type="button" class="chip fchip" data-f="needs-auth">{icon("key")}Needs sign-in · {auth}</button>',
    f'<button type="button" class="chip fchip" data-f="unreachable">{icon("x")}Not working · {unreach}</button>',
])
cat_chips = ['<button type="button" class="chip catchip active" data-c="all">All categories</button>']
for label in CATEGORY_LABELS:
    cat_chips.append(
        f'<button type="button" class="chip catchip" data-c="{html.escape(label, quote=True)}">'
        f'{html.escape(label)} · {cat_counts.get(label, 0)}</button>')
cat_chips = "".join(cat_chips)

INDEX_JS = """
const grid = document.getElementById('grid');
const cardEls = [...grid.children];
const cardData = cardEls.map(c => ({status: c.dataset.status, cat: c.dataset.cat, blob: c.dataset.blob, slug: c.dataset.slug}));
const cardBySlug = {}; cardEls.forEach(c => cardBySlug[c.dataset.slug] = c);
const bySlug = {}; SERVERS.forEach(s => bySlug[s.slug] = s);
const state = {status: 'all', cat: 'all', q: ''};
const countEl = document.getElementById('count');
const emptyEl = document.getElementById('empty');
function syncChips() {
  document.querySelectorAll('.fchip').forEach(ch => ch.classList.toggle('active', ch.dataset.f === state.status));
  document.querySelectorAll('.catchip').forEach(ch => ch.classList.toggle('active', ch.dataset.c === state.cat));
  document.querySelectorAll('.tile').forEach(t => t.classList.toggle('active', t.dataset.catLink === state.cat));
}
function apply() {
  let shown = 0;
  cardEls.forEach((c, i) => { const v = cardVisible(cardData[i], state); c.hidden = !v; if (v) shown++; });
  countEl.textContent = 'Showing ' + shown + ' of __TOTAL__ tools';
  emptyEl.hidden = shown > 0;
  syncChips();
}
function setStatus(f) { state.status = f; apply(); }
function setCategory(c) { state.cat = c; apply(); }
function resetFilters() { state.status = 'all'; state.cat = 'all'; state.q = ''; apply(); }
const qInput = document.getElementById('q');
const recSec = document.getElementById('rec');
const recTitle = document.getElementById('rec-title');
const recNote = document.getElementById('rec-note');
const recGrid = document.getElementById('rec-grid');
function whyLine(sv) {
  let w = 'Working now · ' + sv.cat;
  if (sv.tools >= 0) w += ' · ' + sv.tools + ' things it can do';
  return w;
}
function runSearch(scroll) {
  const text = qInput.value.trim();
  if (!text) { recSec.hidden = true; state.q = ''; apply(); return; }
  state.q = text.split(/\\s+/).length <= 2 ? text.toLowerCase() : '';
  const r = recommend(text);
  recTitle.textContent = 'Recommended for: \\u201C' + text + '\\u201D';
  recGrid.innerHTML = '';
  if (r.recs.length) {
    recNote.hidden = true;
    r.recs.forEach(rc => {
      const src = cardBySlug[rc.slug]; if (!src) return;
      const clone = src.cloneNode(true);
      clone.hidden = false;
      const why = document.createElement('p');
      why.className = 'why'; why.textContent = whyLine(bySlug[rc.slug]);
      clone.appendChild(why);
      recGrid.appendChild(clone);
    });
  } else if (r.bestCat) {
    recNote.textContent = 'No working tool matches that yet \\u2014 here is the closest category. You can also browse all tools below.';
    recNote.hidden = false;
    setCategory(r.bestCat);
  } else {
    recNote.textContent = 'No working tool matches that yet. Try different words \\u2014 or browse all tools below.';
    recNote.hidden = false;
  }
  recSec.hidden = false;
  apply();
  if (scroll) recSec.scrollIntoView({behavior: 'smooth', block: 'start'});
}
document.getElementById('pill').addEventListener('submit', e => { e.preventDefault(); runSearch(true); });
let deb = null;
qInput.addEventListener('input', () => { clearTimeout(deb); deb = setTimeout(() => runSearch(false), 500); });
document.getElementById('miniForm').addEventListener('submit', e => {
  e.preventDefault();
  qInput.value = document.getElementById('q2').value;
  runSearch(true);
});
document.getElementById('rec-hide').addEventListener('click', () => { recSec.hidden = true; });
document.querySelectorAll('.fchip').forEach(ch => ch.addEventListener('click', () => setStatus(ch.dataset.f)));
document.querySelectorAll('.catchip').forEach(ch => ch.addEventListener('click', () => setCategory(ch.dataset.c)));
document.querySelectorAll('.tile').forEach(t => t.addEventListener('click', () => {
  setCategory(t.dataset.catLink);
  document.getElementById('tools').scrollIntoView({behavior: 'smooth', block: 'start'});
}));
document.getElementById('clearFilters').addEventListener('click', resetFilters);
const miniHeader = document.getElementById('miniHeader');
addEventListener('scroll', () => {
  miniHeader.classList.toggle('show', scrollY > innerHeight * 0.72);
}, {passive: true});
(function () {
  const h = location.hash || '';
  if (h.startsWith('#cat=')) {
    setCategory(decodeURIComponent(h.slice(5)));
    document.getElementById('tools').scrollIntoView();
  } else if (h.startsWith('#q=')) {
    qInput.value = decodeURIComponent(h.slice(3));
    runSearch(false);
  }
})();
apply();
"""

PURE_JS = """/*PURE-START*/
function kwMatch(text, kw, fullWord) {
  let i = text.indexOf(kw);
  while (i >= 0) {
    const before = i === 0 ? '' : text.charAt(i - 1);
    const after = text.charAt(i + kw.length);
    const beforeOk = !/[a-z0-9]/.test(before);
    const afterOk = !fullWord || !/[a-z0-9]/.test(after);
    if (beforeOk && afterOk) return true;
    i = text.indexOf(kw, i + 1);
  }
  return false;
}
function catScoresFor(text) {
  const scores = {};
  for (const label of Object.keys(KEYWORDS)) {
    let s = 0;
    for (const kw of KEYWORDS[label]) if (kwMatch(text, kw, FULL_WORD.indexOf(kw) >= 0)) s++;
    scores[label] = s;
  }
  return scores;
}
function cardVisible(d, s) {
  if (s.status !== 'all' && d.status !== s.status) return false;
  if (s.cat !== 'all' && d.cat !== s.cat) return false;
  if (s.q) {
    const terms = s.q.split(/\\s+/).filter(t => t.length >= 2);
    for (const t of terms) if (d.blob.indexOf(t) < 0) return false;
  }
  return true;
}
function recommend(text) {
  const lower = text.toLowerCase();
  const cs = catScoresFor(lower);
  let bestCat = null, bestCatScore = 0;
  for (const label of Object.keys(cs)) if (cs[label] > bestCatScore) { bestCatScore = cs[label]; bestCat = label; }
  const words = Array.from(new Set(lower.split(/[^a-z0-9]+/).filter(w => w.length >= 3)));
  const recs = [];
  for (const sv of SERVERS) {
    if (sv.status !== 'working') continue;
    let score = 3 * (cs[sv.cat] || 0);
    const head = (sv.display + ' ' + sv.name + ' ' + sv.title).toLowerCase();
    const body = (sv.desc || '').toLowerCase();
    for (const w of words) {
      if (head.indexOf(w) >= 0) score += 2;
      else if (body.indexOf(w) >= 0) score += 1;
    }
    if (score >= 3) recs.push({slug: sv.slug, score: score});
  }
  recs.sort((a, b) => b.score - a.score);
  return {recs: recs.slice(0, 6), bestCat: bestCatScore > 0 ? bestCat : null, bestCatScore: bestCatScore};
}
/*PURE-END*/"""

servers_json = json.dumps(servers_js).replace("</", "<\\/")
keywords_json = json.dumps({label: kws for label, kws in CATEGORIES}).replace("</", "<\\/")
fullword_json = json.dumps(sorted(FULL_WORD))
index_js = (INDEX_JS.replace("__TOTAL__", str(n))
            .replace("/*PURE*/", PURE_JS))
# Pure block goes first in the script; data consts precede it.
script_block = ("<script>\nconst SERVERS = " + servers_json + ";\n" +
                "const KEYWORDS = " + keywords_json + ";\n" +
                "const FULL_WORD = " + fullword_json + ";\n" +
                PURE_JS + "\n" + index_js + "\n</script>")

index = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Arexora — AI tools that actually work</title><link rel="stylesheet" href="styles.css"></head>
<body>
<header class="home-topbar"><div class="page header-in">
<a class="brand-sm" href="index.html">Arexora</a>
<nav class="top-links"><a href="about.html">About</a><a href="submit.html">Submit a tool</a><a href="#tools">Browse all</a></nav>
</div></header>
<div class="mini-header" id="miniHeader"><div class="page mini-in">
<a class="brand-sm" href="index.html">Arexora</a>
<form class="mini-search grow" id="miniForm"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><line x1="15.8" y1="15.8" x2="20.5" y2="20.5"/></svg><input id="q2" type="search" placeholder="Search tools" aria-label="Search tools"></form>
<nav class="top-links"><a href="about.html">About</a><a href="submit.html">Submit a tool</a></nav>
</div></div>
<main class="page">
<section class="hero">
<h1 class="wordmark">Arex<span class="wm-accent">ora</span></h1>
<form class="pill" id="pill" role="search">
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="6.5"/><line x1="15.8" y1="15.8" x2="20.5" y2="20.5"/></svg>
<input id="q" type="search" placeholder="Describe your task — e.g. 'check my website for errors' — or search a tool…" aria-label="Describe your task or search a tool">
<button class="pill-btn" type="submit">Find tools</button>
</form>
<p class="helper">Free · No sign-up · Works with Cursor, Claude Code, Codex &amp; VS Code</p>
<div class="shortcuts">{tiles_html}</div>
</section>
<section id="rec" class="rec" hidden>
<div class="rec-head"><h2 id="rec-title"></h2><button id="rec-hide" class="btn-text" type="button">Hide</button></div>
<p id="rec-note" class="rec-note" hidden></p>
<div id="rec-grid" class="grid"></div>
</section>
<section class="below" id="browse">
<div class="stat-strip">
<div class="dstat"><span class="dstat-ic ic-tested">{icon("search")}</span><strong>{n}</strong><span>tools tested</span></div>
<div class="dstat"><span class="dstat-ic ic-working">{icon("check")}</span><strong>{working}</strong><span>working now</span></div>
<div class="dstat"><span class="dstat-ic ic-auth">{icon("key")}</span><strong>{auth}</strong><span>need sign-in</span></div>
<div class="dstat"><span class="dstat-ic ic-down">{icon("x")}</span><strong>{unreach}</strong><span>not working</span></div>
</div>
<p class="checked-note">{icon("shield-check")} Last tested: {gen_str} · Tools come from the official MCP Registry · <a href="about.html">How we test</a></p>
<div class="chips-bar" id="tools">
<div class="chips-row">{status_chips}</div>
<div class="chips-row">{cat_chips}</div>
</div>
<p id="count" class="count"></p>
<section id="grid" class="grid">{''.join(cards)}</section>
<p id="empty" class="empty" hidden>No tools match those filters. <button type="button" class="btn-text" id="clearFilters">Clear filters</button></p>
</section>
<section class="how">
<h2>How it works</h2>
<div class="how-grid">
<div><h3>1. Describe your task</h3><p>Type what you want to do in the box above — or browse all the tools below.</p></div>
<div><h3>2. We test every tool</h3><p>Each tool here was connected to and tested by us, so “Working” means it really answered.</p></div>
<div><h3>3. Install in your app</h3><p>Open a tool, pick your app in the install tabs, and follow the one step shown.</p></div>
</div>
</section>
"""
_foot = foot_html("")
_foot_head, _sep, _foot_tail = _foot.partition("<script>")
index += _foot_head + script_block + "\n<script>" + _foot_tail
open(f"{ROOT}/site/index.html", "w").write(index)

# ---------- styles (v6: owner's ocean palette, flat tones, no gradients) ----------
# Palette (owner, exact): 001D39 / 0A4174 / 49769F / 4E8EA2 / 6EA2B3 /
# 7BBDE8 / BDD8E9. Derived tints (white mixes, documented):
# --text-2 #244A6C = 001D39+49769F 50/50; --tint-icon #EEF5FA = BDD8E9 25%;
# --surface-low #E5EFF6 = BDD8E9 40%; --primary-container #DBEAF3 = BDD8E9 55%;
# --surface-high #D1E4F0 = BDD8E9 70%; --border-search #ACC9DE = BDD8E9 85%+49769F 15%;
# --warning #3A648B = 49769F 80%+001D39 20%; --warning-bg #E2E9F0 = 49769F 16%;
# --error #4F7D91 = 6EA2B3 72%+001D39 28%; --error-bg #DFEBEE = 6EA2B3 22%.
css = """
:root{
  --bg:#FFFFFF; --surface:#FFFFFF; --surface-low:#E5EFF6; --surface-container:#E5EFF6; --surface-high:#D1E4F0;
  --tint-icon:#EEF5FA;
  --text:#001D39; --text-2:#244A6C; --text-3:#49769F;
  --primary:#0A4174; --primary-hover:#001D39; --primary-pressed:#001D39; --primary-container:#DBEAF3; --on-primary-container:#001D39;
  --link:#0A4174;
  --success:#0A4174; --success-bg:#DBEAF3;
  --warning:#3A648B; --warning-bg:#E2E9F0;
  --error:#4F7D91; --error-bg:#DFEBEE;
  --neutral-bg:#E5EFF6;
  --border:#BDD8E9; --border-search:#ACC9DE; --focus:#0A4174;
  --s1:4px; --s2:8px; --s3:12px; --s4:16px; --s5:24px; --s6:32px; --s7:48px; --s8:64px; --s9:96px;
  --r-xs:4px; --r-sm:8px; --r-md:12px; --r-lg:16px; --r-xl:28px; --r-full:999px;
  --shadow-search:0 1px 6px rgba(0,29,57,.28);
  --shadow-card-hover:0 1px 6px rgba(0,29,57,.18);
  --stack:"Google Sans","Product Sans",Inter,Roboto,-apple-system,"Segoe UI",Arial,sans-serif;
  --mono:ui-monospace,"SF Mono",Roboto Mono,Menlo,Consolas,monospace;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;font-family:var(--stack);color:var(--text);background:var(--bg);font-size:16px;line-height:1.5;-webkit-font-smoothing:antialiased}
.page{max-width:1280px;margin:0 auto;padding:0 24px}
a{color:var(--link);text-decoration:none}
a:hover{text-decoration:underline}
button{font-family:inherit}
code{font-family:var(--mono);font-size:13px;background:var(--surface-container);padding:1px 5px;border-radius:var(--r-xs)}
[hidden]{display:none!important}
/* ---------- headers ---------- */
.home-topbar{height:56px;background:var(--bg)}
.site-header{height:64px;background:var(--bg);border-bottom:1px solid var(--border)}
.header-in{display:flex;align-items:center;gap:32px;height:100%}
.brand-sm{font-size:20px;font-weight:500;color:var(--text);letter-spacing:-.3px;white-space:nowrap}
.brand-sm:hover{text-decoration:none}
.site-header .brand-sm{font-size:22px}
.top-links{margin-left:auto;display:flex;gap:24px}
.top-links a{font-size:14px;color:var(--text)}
.main-nav{display:flex;gap:24px}
.main-nav a{font-size:14px;color:var(--text)}
.mini-search{margin-left:auto;display:flex;align-items:center;gap:8px;background:var(--surface-low);border-radius:var(--r-full);height:40px;padding:0 16px;width:280px;max-width:40vw}
.mini-search svg{width:18px;height:18px;color:var(--text-2);flex:0 0 auto}
.mini-search input{border:0;background:none;outline:none;font:inherit;font-size:14px;color:var(--text);width:100%}
.mini-search input::placeholder{color:var(--text-3)}
.mini-header{position:fixed;top:0;left:0;right:0;height:64px;background:var(--bg);border-bottom:1px solid var(--border);z-index:40;opacity:0;visibility:hidden;transform:translateY(-8px);transition:opacity .18s,transform .18s,visibility .18s}
.mini-header.show{opacity:1;visibility:visible;transform:none}
.mini-in{display:flex;align-items:center;gap:24px;height:100%}
.mini-search.grow{flex:1;max-width:520px;margin-left:0}
/* ---------- hero (Chrome NTP composition) ---------- */
.hero{padding-top:15vh;text-align:center}
.wordmark{font-size:64px;font-weight:500;letter-spacing:-1.5px;line-height:1;margin:0;color:var(--text)}
.wm-accent{color:var(--primary)}
.pill{display:flex;align-items:center;gap:12px;width:min(680px,calc(100vw - 32px));height:56px;margin:28px auto 0;background:var(--surface);border:1px solid var(--border-search);border-radius:28px;padding:0 8px 0 20px;text-align:left}
.pill:hover{box-shadow:var(--shadow-search)}
.pill:focus-within{box-shadow:var(--shadow-search);border-color:transparent}
.pill svg{width:20px;height:20px;color:var(--text-2);flex:0 0 auto}
.pill input{flex:1;border:0;outline:none;font:inherit;font-size:16px;color:var(--text);background:none;min-width:0}
.pill input::placeholder{color:var(--text-3)}
.pill-btn{height:40px;padding:0 20px;border:0;border-radius:20px;background:var(--primary);color:#fff;font-size:14px;font-weight:500;cursor:pointer;flex:0 0 auto}
.pill-btn:hover{background:var(--primary-hover)}
.helper{font-size:13px;color:var(--text-2);margin:20px 0 0}
.shortcuts{display:flex;justify-content:center;gap:8px;margin-top:32px;flex-wrap:nowrap}
.tile{width:112px;padding:12px 4px 8px;background:none;border:0;border-radius:var(--r-md);cursor:pointer;display:flex;flex-direction:column;align-items:center}
.tile:hover{background:var(--surface-low)}
.tile-circle{width:48px;height:48px;border-radius:50%;background:var(--primary-container);display:flex;align-items:center;justify-content:center;color:var(--primary);transition:background .15s}
.tile-circle svg{width:24px;height:24px}
.tile:hover .tile-circle{background:var(--surface-high)}
.tile.active .tile-circle{background:var(--primary);color:#fff}
.tile-label{font-size:13px;color:var(--text);margin-top:8px;line-height:1.25;max-width:104px}
.tile.active .tile-label{font-weight:500}
/* ---------- recommendation ---------- */
.rec{margin-top:64px;scroll-margin-top:80px}
.rec-head{display:flex;align-items:baseline;justify-content:space-between;gap:16px}
.rec h2{font-size:24px;font-weight:400;margin:0}
.btn-text{background:none;border:0;color:var(--primary);font-size:14px;font-weight:500;cursor:pointer;padding:8px}
.btn-text:hover{text-decoration:underline}
.rec-note{font-size:16px;color:var(--text-2);margin:12px 0 0}
.rec .grid{margin-top:16px}
.why{font-size:12.5px;color:var(--success);font-weight:500;margin:10px 0 0}
/* ---------- below the fold ---------- */
.below{margin-top:96px}
.stat-strip{display:flex;flex-wrap:wrap;padding:16px 0}
.dstat{padding:0 24px;text-align:left}
.dstat:first-child{padding-left:0}
.dstat + .dstat{border-left:1px solid var(--border)}
.dstat strong{display:block;font-size:20px;font-weight:500;color:var(--text)}
.dstat span{font-size:12px;color:var(--text-2)}
.dstat .dstat-ic{display:flex;margin:0 0 6px}
.dstat-ic svg{width:20px;height:20px}
.ic-tested{color:#49769F}.ic-working{color:#0A4174}.ic-auth{color:#4E8EA2}.ic-down{color:#6EA2B3}
.checked-note{font-size:12.5px;color:var(--text-2);margin:4px 0 0}
.checked-note svg{width:14px;height:14px;vertical-align:-2px;color:var(--primary)}
.chips-bar{position:sticky;top:64px;background:var(--bg);z-index:30;padding:12px 0;scroll-margin-top:72px}
.chips-row{display:flex;gap:8px;flex-wrap:wrap}
.chips-row + .chips-row{margin-top:8px}
.chip{height:36px;padding:0 16px;border-radius:var(--r-full);border:1px solid var(--border);background:var(--surface);color:var(--text-2);font-size:14px;font-weight:500;cursor:pointer;white-space:nowrap;display:inline-flex;align-items:center;gap:7px}
.chip svg{width:14px;height:14px;flex:0 0 auto}
.chip:hover{background:var(--surface-container)}
.chip.active{background:var(--primary-container);color:var(--on-primary-container);border-color:transparent}
.count{font-size:12.5px;color:var(--text-2);margin:8px 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(264px,1fr));gap:16px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--r-md);padding:16px;position:relative;display:flex;flex-direction:column}
.card:hover{border-color:#7BBDE8}
.card[hidden]{display:none}
.card-row1{display:flex;justify-content:space-between;align-items:flex-start;gap:8px}
.icon-tile{width:48px;height:48px;border-radius:var(--r-md);background:var(--tint-icon);display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;overflow:hidden;padding:7px}
.icon-tile img{width:100%;height:100%;object-fit:contain}
.icon-tile.letter{color:#fff;font-size:20px;font-weight:500;padding:0}
.icon-tile.letter.lt-0{background:#0A4174}
.icon-tile.letter.lt-1{background:#49769F}
.icon-tile.letter.lt-2{background:#4E8EA2}
.icon-tile.letter.lt-3{background:#6EA2B3}
.icon-tile.letter.lt-4{background:#7BBDE8;color:#001D39}
.icon-tile.big{width:56px;height:56px;border-radius:var(--r-lg);padding:8px}
.icon-tile.big.letter{font-size:24px;padding:0}
.badge{display:inline-flex;align-items:center;gap:6px;height:24px;padding:0 8px;border-radius:var(--r-full);font-size:12px;font-weight:500;white-space:nowrap}
.badge .b-ic{display:inline-flex;flex:0 0 auto}
.badge .b-ic svg{width:12px;height:12px}
.badge.big .b-ic svg{width:14px;height:14px}
.badge.big{height:28px;font-size:13px;padding:0 12px}
.b-working{background:var(--success-bg);color:var(--success)}
.b-auth{background:var(--warning-bg);color:var(--warning)}
.b-down{background:var(--error-bg);color:var(--error)}
.card h3{font-size:16px;font-weight:500;line-height:24px;margin:12px 0 0}
.card h3 a{color:var(--text)}
.card h3 a:hover{text-decoration:none}
.card h3 a::after{content:"";position:absolute;inset:0}
.card-desc{font-size:14px;line-height:20px;color:var(--text-2);margin:4px 0 0;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.card-row2{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:16px}
.cat-chip{height:24px;display:inline-flex;align-items:center;padding:0 8px;border-radius:12px;background:var(--surface-low);color:var(--text-2);font-size:12px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:150px}
.btn{display:inline-flex;align-items:center;justify-content:center;background:var(--primary);color:#fff;border:0;border-radius:var(--r-full);font-size:14px;font-weight:500;cursor:pointer;text-decoration:none}
.btn:hover{background:var(--primary-hover);text-decoration:none}
.btn-card{height:36px;padding:0 16px;position:relative;z-index:1}
.empty{font-size:16px;color:var(--text-2);padding:24px 0 48px}
/* ---------- how it works ---------- */
.how{margin-top:64px;border-top:1px solid var(--border);padding-top:32px}
.how h2{font-size:24px;font-weight:400;margin:0 0 24px}
.how-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:32px}
.how h3{font-size:16px;font-weight:500;margin:0 0 8px}
.how p{font-size:14px;line-height:20px;color:var(--text-2);margin:0}
/* ---------- detail pages ---------- */
.back{margin:24px 0 16px;font-size:14px}
.back a{display:inline-flex;align-items:center;gap:6px}
.back svg{width:16px;height:16px}
.btn-text svg{width:14px;height:14px;vertical-align:-2px;margin-left:2px}
.srv-head{display:flex;gap:16px;align-items:center}
.srv-name{font-size:28px;font-weight:400;line-height:36px;margin:0;word-break:break-word}
.srv-orig{color:var(--text-3);font-size:13px;margin:2px 0 0;word-break:break-all}
.srv-desc{font-size:16px;line-height:24px;color:var(--text-2);max-width:800px;margin:16px 0 0}
.verdict{border-radius:var(--r-lg);padding:16px 20px;margin:24px 0 0;max-width:800px}
.v-working{background:var(--success-bg)}
.v-auth{background:var(--warning-bg)}
.v-down{background:var(--error-bg)}
.verdict-title{font-size:16px;font-weight:500;margin:0}
.verdict-body{font-size:14px;line-height:20px;margin:8px 0 0}
.tested-on{color:var(--text-2)}
.detail-stats{margin-top:8px}
.detail-stats .dstat strong{font-size:16px}
.install-row{display:flex;align-items:center;gap:24px;margin:24px 0 8px;flex-wrap:wrap}
.btn-install-lg{height:44px;width:200px;font-size:15px}
main h2{font-size:24px;font-weight:400;line-height:32px;margin:48px 0 0}
.sec-sub{font-size:14px;color:var(--text-2);margin:8px 0 0}
.caps{list-style:none;padding:0;margin:16px 0 0;max-width:800px}
.caps li{display:flex;align-items:center;gap:12px;padding:6px 0;font-size:15px}
.caps .tick{color:var(--primary);flex:0 0 auto;display:inline-flex}
.caps .tick svg{width:16px;height:16px}
.caps code{background:none;padding:0;font-size:13.5px;color:var(--text)}
/* ---------- install tabs (secondary tabs, spec 5d) ---------- */
.install{border:1px solid var(--border);border-radius:var(--r-lg);overflow:hidden;max-width:800px;margin-top:16px;scroll-margin-top:80px}
.itab-bar{display:flex;gap:4px;border-bottom:1px solid var(--border);height:48px;padding:0 8px;overflow-x:auto;background:var(--surface)}
.itab{padding:0 16px;height:48px;font-size:14px;font-weight:500;color:var(--text-2);background:none;border:none;position:relative;white-space:nowrap;cursor:pointer;flex:0 0 auto}
.itab:hover{color:var(--text)}
.itab[aria-selected="true"]{color:var(--text)}
.itab[aria-selected="true"]::after{content:"";position:absolute;left:0;right:0;bottom:0;height:2px;background:var(--primary);border-radius:2px 2px 0 0}
.install-body{padding:20px}
.itab-panel[hidden]{display:none}
.beginner{font-size:16px;margin:0 0 16px}
.itab-panel .btn{height:40px;padding:0 20px}
.codebox{position:relative;background:var(--surface-container);border-radius:var(--r-sm);padding:12px 16px}
.codebox pre{margin:0;font-family:var(--mono);font-size:13px;line-height:20px;color:var(--text);overflow-x:auto;white-space:pre-wrap;word-break:break-all;padding-right:72px}
.codebox.small pre{font-size:12.5px}
.copy{position:absolute;top:8px;right:8px;height:36px;padding:0 14px;background:var(--surface);border:1px solid var(--border);border-radius:var(--r-full);font-size:14px;font-weight:500;color:var(--text);cursor:pointer;z-index:1;display:inline-flex;align-items:center;gap:6px}
.copy svg{width:14px;height:14px}
.copy:hover{background:var(--surface-low)}
.copy.ok{color:var(--primary);border-color:var(--primary)}
.devnote{margin-top:16px;border-top:1px solid var(--border);padding-top:12px}
.cap{color:var(--text-2);font-size:13px;margin:0 0 8px}
.itab-panel > .cap{margin:12px 0 0}
.auth-note{background:var(--warning-bg);color:var(--warning);border-radius:var(--r-sm);padding:10px 14px;font-size:14px;font-weight:500;margin:0 0 16px;display:flex;align-items:center;gap:8px}
.auth-note .note-ic{display:inline-flex;flex:0 0 auto}
.auth-note .note-ic svg{width:16px;height:16px}
.expert{margin:32px 0 16px;border:1px dashed var(--border);border-radius:var(--r-lg);padding:16px 20px;max-width:800px}
.expert summary{cursor:pointer;font-weight:500;color:var(--text-2);font-size:14px}
.expert p{font-size:14px}
.hash{word-break:break-all;color:var(--text-2)}
/* ---------- prose pages ---------- */
.prose{max-width:800px}
.prose h1{font-size:28px;font-weight:400;line-height:36px;margin:32px 0 16px}
.prose h2{font-size:24px;font-weight:400;margin:32px 0 8px}
.prose p,.prose li{font-size:16px;line-height:24px}
.prose li{margin:8px 0}
/* ---------- footer ---------- */
.site-footer{background:#001D39;margin-top:64px;padding:40px 0 32px}
.foot-cols{display:flex;gap:64px;flex-wrap:wrap}
.foot-col h4{font-size:14px;font-weight:500;margin:0 0 12px;color:#FFFFFF}
.foot-col a{display:block;font-size:13px;color:#BDD8E9;margin:8px 0}
.foot-col a:hover{color:#FFFFFF}
.foot-note{font-size:13px;color:#97B3C6;margin:24px 0 0;max-width:800px}
.foot-line{font-size:12px;color:#7591A6;margin:8px 0 0}
/* ---------- responsive ---------- */
@media(max-width:720px){
  .page{padding:0 16px}
  .wordmark{font-size:40px;letter-spacing:-.5px}
  .pill{height:52px;border-radius:26px}
  .shortcuts{flex-wrap:wrap;max-width:368px;margin-left:auto;margin-right:auto}
  .tile{width:80px}
  .tile-label{max-width:76px}
  .how-grid{grid-template-columns:1fr;gap:24px}
  .main-nav{display:none}
  .mini-search{width:auto;flex:1}
  .btn-install-lg{width:100%}
  .dstat{padding:0 16px}
  .hero{padding-top:10vh}
}
"""
open(f"{ROOT}/site/styles.css", "w").write(css)
print(f"Arexora site built: {len(results)} detail pages, stats n={n} working={working} auth={auth} unreach={unreach}")
print("categories:", dict(cat_counts))
_icon_have = sum(1 for v in icons_map.values() if v and v.get("file"))
print(f"icons: {_icon_have}/{len(results)} brand icons, {len(results) - _icon_have} letter tiles")
print("shortcuts:", shortcut_cats + ["All tools"])
