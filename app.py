cat > app.py <<'PY'
#!/usr/bin/env python3
# PyApp Manager Web GUI (Flask) — integrates your deploy script with upload + live logs
import os, socket, shutil, subprocess
from pathlib import Path
from functools import wraps
from flask import Flask, request, render_template_string, Response, abort

# ===== Config =====
BASE_DIR = os.environ.get("BASE_DIR", "/var/www/py_apps")
SYSTEMD_DIR = os.environ.get("SYSTEMD_DIR", "/etc/systemd/system")
SERVICE_PREFIX = os.environ.get("SERVICE_PREFIX", "pyapp_")
SERVER_IP = os.environ.get("SERVER_IP", "")
DEPLOY_SCRIPT = os.environ.get("DEPLOY_SCRIPT", "/usr/local/bin/deploy_python_app.sh")
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/tmp/pyapp_manager_uploads")
Path(UPLOAD_DIR).mkdir(parents=True, exist_ok=True)

ADMIN_USER = os.environ.get("API_ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("API_ADMIN_PASS", "change-me-now")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", os.urandom(32))

# ===== Auth =====
def check_auth(u, p): return u == ADMIN_USER and p == ADMIN_PASS
def authenticate():
    return Response("Authentication required", 401, {"WWW-Authenticate": 'Basic realm="PyApp Manager"'})
def requires_auth(f):
    @wraps(f)
    def _w(*a, **k):
        auth = request.authorization
        if not auth or not check_auth(auth.username, auth.password): return authenticate()
        return f(*a, **k)
    return _w

# ===== Helpers =====
def service_name_for(name): return f"{SERVICE_PREFIX}{name}"
def service_file_for(name): return Path(SYSTEMD_DIR) / f"{service_name_for(name)}.service"
def app_dir_for(name): return Path(BASE_DIR) / name

def detect_ip():
    if SERVER_IP: return SERVER_IP
    try:
        import socket
        s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8",80))
        ip=s.getsockname()[0]; s.close(); return ip
    except Exception: return "<server-ip>"

def parse_port(unit):
    if not unit.exists(): return ""
    try:
        for line in unit.read_text().splitlines():
            if line.startswith("ExecStart="):
                parts=line.split("=",1)[1].split()
                for i,t in enumerate(parts):
                    if t=="--port" and i+1<len(parts): return parts[i+1]
                    if t.startswith("--port="): return t.split("=",1)[1]
    except Exception: pass
    return ""

def parse_exec(unit):
    if not unit.exists(): return ""
    for line in unit.read_text().splitlines():
        if line.startswith("ExecStart="): return line.split("=",1)[1]
    return ""

def systemctl(*args):
    return subprocess.run(["systemctl", *args], capture_output=True, text=True)

def journal_tail(unit, lines=200):
    return subprocess.Popen(["journalctl","-u",unit,"-n",str(lines),"--no-pager"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

def list_apps():
    out=[]
    base=Path(BASE_DIR)
    if not base.exists(): return out
    for d in sorted(p for p in base.iterdir() if p.is_dir()):
        name=d.name; unit=service_file_for(name); svc=service_name_for(name)
        port=parse_port(unit); url=f"http://{detect_ip()}:{port}" if port else "-"
        status=systemctl("is-active", svc).stdout.strip() or "inactive"
        out.append({"name":name,"service":svc,"status":status,"port":port or "-","url":url,"exec":parse_exec(unit)})
    return out

# ===== UI =====
PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PyApp Manager</title>
<style>body{font-family:system-ui,-apple-system,Segoe UI,Roboto,Ubuntu,Helvetica,Arial,sans-serif;background:#0b1220;color:#e5e7eb;margin:0;padding:24px}
h1{font-size:22px;margin:0 0 16px}.toolbar{display:flex;gap:12px;margin:0 0 16px}
.card{background:#0f172a;border:1px solid #1f2937;border-radius:16px;padding:16px;box-shadow:0 10px 30px rgba(0,0,0,.25)}
table{width:100%;border-collapse:separate;border-spacing:0}th,td{padding:12px 10px;text-align:left;border-bottom:1px solid #1f2937}
th{font-weight:600;color:#cbd5e1;background:#0b1220}.badge{padding:4px 10px;border-radius:9999px;font-size:12px;border:1px solid #334155}
.ok{background:#052e16;color:#86efac;border-color:#166534}.warn{background:#3f1d1d;color:#fca5a5;border-color:#7f1d1d}
.btn{padding:8px 12px;border-radius:10px;border:1px solid #374151;background:#111827;color:#e5e7eb;cursor:pointer}.btn:hover{background:#0b1220}
.primary{border-color:#2e7ddf}code{color:#93c5fd}a{color:#93c5fd;text-decoration:none}</style>
<script>
function doAction(app, action){ if(action==='delete' && !confirm('Delete '+app+'?')) return;
  fetch(`/action/${app}/${action}`, {method:'POST'}).then(()=>window.location.reload());}
function viewLogs(app){ window.location = `/logs/${app}?lines=300`; }
</script></head><body>
<div class="card">
  <h1>PyApp Manager</h1>
  <div class="toolbar"><a class="btn primary" href="/deploy">➕ Deploy new app</a></div>
  <p>Base dir: <code>{{ base_dir }}</code> • Units: <code>{{ systemd_dir }}</code></p>
  <table><thead><tr><th>App</th><th>Service</th><th>Status</th><th>Port</th><th>URL</th><th>ExecStart</th><th>Actions</th></tr></thead><tbody>
  {% for a in apps %}
    <tr><td><b>{{ a.name }}</b></td><td><code>{{ a.service }}</code></td>
    <td>{% if a.status=='active' %}<span class="badge ok">active</span>{% else %}<span class="badge warn">{{ a.status }}</span>{% endif %}</td>
    <td>{{ a.port }}</td>
    <td>{% if a.url!='-' %}<a target="_blank" href="{{ a.url }}">{{ a.url }}</a>{% else %}-{% endif %}</td>
    <td style="max-width:420px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="{{ a.exec }}">{{ a.exec }}</td>
    <td>
      <button class="btn" onclick="doAction('{{ a.name }}','start')">Start</button>
      <button class="btn" onclick="doAction('{{ a.name }}','restart')">Restart</button>
      <button class="btn" onclick="doAction('{{ a.name }}','stop')">Stop</button>
      <button class="btn" onclick="viewLogs('{{ a.name }}')">Logs</button>
      <button class="btn" style="border-color:#7f1d1d;color:#fca5a5" onclick="doAction('{{ a.name }}','delete')">Delete</button>
    </td></tr>
  {% endfor %}
  {% if apps|length == 0 %}<tr><td colspan="7">(No apps found)</td></tr>{% endif %}
  </tbody></table>
</div></body></html>"""

DEPLOY_FORM = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Deploy</title>
<style>body{font-family:system-ui,-apple-system,Segoe UI,Roboto,Ubuntu,Helvetica,Arial,sans-serif;background:#0b1220;color:#e5e7eb;margin:0;padding:24px}
.card{background:#0f172a;border:1px solid #1f2937;border-radius:16px;padding:16px;max-width:720px;margin:auto}
.btn{padding:8px 12px;border-radius:10px;border:1px solid #374151;background:#111827;color:#e5e7eb;cursor:pointer}
label{display:block;margin:10px 0 4px}input[type=text],input[type=file]{width:100%;padding:10px;border-radius:10px;border:1px solid #374151;background:#0b1220;color:#e5e7eb}
a{color:#93c5fd;text-decoration:none}</style></head>
<body><div class="card"><h2>Deploy new app</h2>
<form action="/deploy" method="post" enctype="multipart/form-data">
<label>App name</label><input type="text" name="app_name" placeholder="e.g., kasun_api" required>
<label>ZIP file</label><input type="file" name="zip_file" accept=".zip" required>
<p style="margin-top:12px"><button class="btn" type="submit">Deploy</button> <a class="btn" href="/">Cancel</a></p>
</form></div></body></html>"""

DEPLOY_STREAM = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Deploying {{ app }}</title>
<style>body{font-family:system-ui,-apple-system,Segoe UI,Roboto,Ubuntu,Helvetica,Arial,sans-serif;background:#0b1220;color:#e5e7eb;margin:0;padding:24px}
.card{background:#0f172a;border:1px solid #1f2937;border-radius:16px;padding:16px;max-width:900px;margin:auto}
pre{white-space:pre-wrap;background:#0b1220;border:1px solid #1f2937;border-radius:12px;padding:12px;min-height:320px}</style></head>
<body><div class="card"><h2>Deploying <code>{{ app }}</code></h2><pre id="log">Starting...</pre><p><a href="/">Back to dashboard</a></p></div>
<script>
const log=document.getElementById('log');const es=new EventSource('/deploy/stream?token={{ token }}');
es.onmessage=(e)=>{log.textContent += "\\n"+e.data; log.scrollTop=log.scrollHeight}; es.onerror=()=>{es.close()};
</script></body></html>"""

# ===== Routes =====
@app.route("/")
@requires_auth
def index():
    return render_template_string(PAGE, apps=list_apps(), base_dir=BASE_DIR, systemd_dir=SYSTEMD_DIR)

@app.get("/deploy")
@requires_auth
def deploy_form():
    return render_template_string(DEPLOY_FORM)

_tokens = {}

@app.post("/deploy")
@requires_auth
def deploy_start():
    f = request.files.get("zip_file")
    app_name = request.form.get("app_name","").trim() if hasattr(str, "trim") else request.form.get("app_name","").strip()
    if not app_name or not f: abort(400,"missing app_name or zip_file")
    up = Path(UPLOAD_DIR)/f"{app_name}.zip"; f.save(str(up))
    import secrets; token = secrets.token_hex(16); _tokens[token] = {"app":app_name, "zip":str(up)}
    return render_template_string(DEPLOY_STREAM, app=app_name, token=token)

@app.get("/deploy/stream")
@requires_auth
def deploy_stream():
    token = request.args.get("token",""); 
    if token not in _tokens: abort(404)
    data=_tokens.pop(token); app_name=data["app"]; zip_path=data["zip"]
    def sse():
        yield "data: 🚀 Starting deploy for %s\n\n" % app_name
        try:
            p = subprocess.Popen([DEPLOY_SCRIPT, app_name, zip_path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            assert p.stdout is not None
            for line in p.stdout:
                yield "data: %s\n\n" % line.rstrip("\n")
            rc = p.wait()
            if rc==0: yield "data: ✅ Deploy finished successfully.\n\n"
            else:     yield f"data: ❌ Deploy failed with exit code {rc}. Check logs.\n\n"
        except FileNotFoundError:
            yield "data: ❌ DEPLOY_SCRIPT not found. Set DEPLOY_SCRIPT env.\n\n"
        except Exception as e:
            yield f"data: ❌ Error: {e}\n\n"
    return Response(sse(), mimetype="text/event-stream")

@app.post("/action/<app_name>/<action>")
@requires_auth
def action(app_name, action):
    svc = service_name_for(app_name); unit = service_file_for(app_name); appdir = app_dir_for(app_name)
    if action not in {"start","stop","restart","delete"}: abort(400,"invalid action")
    if action=="delete":
        systemctl("stop", svc); systemctl("disable", svc)
        try: unit.exists() and unit.unlink()
        except Exception: pass
        if appdir.exists(): shutil.rmtree(appdir, ignore_errors=True)
        systemctl("daemon-reload"); return ("deleted", 200)
    res = systemctl(action, svc); return (res.stdout or action, 200 if res.returncode==0 else 500)

@app.get("/logs/<app_name>")
@requires_auth
def logs(app_name):
    svc = service_name_for(app_name)
    try: lines = int(request.args.get("lines",200))
    except: lines = 200
    def gen():
        p = journal_tail(svc, lines)
        try:
            if p.stdout:
                for line in p.stdout: yield line
        finally:
            try: p.terminate()
            except: pass
    return Response(gen(), mimetype="text/plain")

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
PY
