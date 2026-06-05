#!/usr/bin/env python3
"""LangHire autonomous self-healer (qwen3-vl). Deterministic recovery + bounded git-gated code-patching.
Rails: ~/LangHire source only (NOT .venv), git commit before+after, py_compile, healthcheck auto-revert,
rate-limited, signature-dedup (won't re-patch same error), alert on every patch."""
import json, os, re, time, hashlib, subprocess, urllib.request, urllib.error
HOME=os.path.expanduser("~"); SWARM=f"{HOME}/langhire-swarm"; STATE=f"{SWARM}/state"
LOGF=f"{SWARM}/logs/healer.log"; REPO=f"{HOME}/LangHire"; API="http://127.0.0.1:8743"; OLLAMA="http://127.0.0.1:11434"
SIGF=f"{STATE}/last_heal_sig"
MODEL=os.environ.get("HEAL_MODEL","qwen3-vl:30b-a3b-instruct")
CHECK_EVERY=int(os.environ.get("CHECK_EVERY","120")); MAX_PATCHES_PER_HR=int(os.environ.get("MAX_PATCHES_PER_HR","3"))
ENABLE_PATCH=os.environ.get("ENABLE_PATCH","1")=="1"
os.makedirs(STATE,exist_ok=True); patch_times=[]
def log(m):
    line=f"{time.strftime('%Y-%m-%d %H:%M:%S')} {m}"; print(line,flush=True); open(LOGF,"a").write(line+"\n")
def alert(msg):
    log(f"ALERT: {msg}")
    try: subprocess.run([f"{SWARM}/bin/alert.sh",msg],timeout=20)
    except Exception: pass
def sh(cmd,timeout=180):
    env=dict(os.environ,XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}")
    try: return subprocess.run(cmd,shell=True,capture_output=True,text=True,timeout=timeout,env=env)
    except Exception as e: log(f"sh err: {e}"); return subprocess.CompletedProcess(cmd,1,"","")
def tok():
    try: return open(f"{HOME}/.config/langhire/.api_token").read().strip()
    except Exception: return ""
def api(path,timeout=8):
    try:
        req=urllib.request.Request(API+path,headers={"Authorization":f"Bearer {tok()}"})
        with urllib.request.urlopen(req,timeout=timeout) as r: return r.status,json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code,{}
    except Exception: return 0,{}
def backend_up(): code,_=api("/"); return code!=0
def vnc_up(): return os.path.exists("/tmp/.X11-unix/X2")
def linkedin_ok(): _,d=api("/auth/status"); return (d.get("linkedin") or {}).get("logged_in") is True
def model_ok():
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags",timeout=8) as r: data=json.loads(r.read())
        return any(MODEL.split(":")[0] in m.get("name","") for m in data.get("models",[]))
    except Exception: return False
def warm_model():
    try:
        b={"model":MODEL,"prompt":"ok","stream":False,"keep_alive":"24h"}
        urllib.request.urlopen(urllib.request.Request(f"{OLLAMA}/api/generate",data=json.dumps(b).encode(),headers={"Content-Type":"application/json"}),timeout=240)
    except Exception as e: log(f"warm err: {e}")
def recent_traceback():
    out=sh("journalctl --user -u langhire-backend.service --no-pager -n 150 2>/dev/null").stdout or ""
    al=f"{SWARM}/logs/applyloop.log"
    if os.path.exists(al): out+="\n"+open(al).read()[-8000:]
    if "Traceback (most recent call last)" not in out: return None
    files=re.findall(r'File "([^"]*/LangHire/[^"]+\.py)", line (\d+)', out)
    files=[(f,l) for f,l in files if "/.venv/" not in f and "/site-packages/" not in f and "/build/" not in f]
    if not files: return None
    fp,ln=files[-1]; blk=out[out.rfind("Traceback (most recent call last)"):][:4000]
    return fp,int(ln),blk
def sig_of(tb):
    fp,ln,blk=tb; last=[l for l in blk.strip().splitlines() if l.strip()]
    return hashlib.md5((fp+"|"+(last[-1] if last else "")).encode()).hexdigest()
def last_sig():
    try: return open(SIGF).read().strip()
    except Exception: return ""
def ollama_fix(fp,blk):
    try: src=open(fp).read()
    except Exception: return None
    if len(src.splitlines())>450: log(f"{fp} too big to auto-fix"); return None
    prompt=(f"You are fixing a Python bug. File {os.path.relpath(fp,REPO)} raised:\n\n{blk}\n\n"
            f"Current content:\n```python\n{src}\n```\n\nReturn ONLY the corrected COMPLETE file in one ```python block. "
            "Make the MINIMAL change to fix the error. No new features, no extra comments.")
    body={"model":MODEL,"prompt":prompt,"stream":False,"options":{"temperature":0,"num_ctx":32768},"keep_alive":"24h"}
    try:
        req=urllib.request.Request(f"{OLLAMA}/api/generate",data=json.dumps(body).encode(),headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(req,timeout=400) as r: resp=json.loads(r.read()).get("response","")
    except Exception as e: log(f"ollama_fix err: {e}"); return None
    m=re.search(r"```(?:python)?\n(.*?)```",resp,re.S); return m.group(1) if m else None
def git(c): return sh(f"cd {REPO} && git {c}")
def try_patch(tb):
    global patch_times; now=time.time(); patch_times=[t for t in patch_times if now-t<3600]
    if len(patch_times)>=MAX_PATCHES_PER_HR: alert("self-heal: max patches/hr; pausing patching."); return
    fp,ln,blk=tb; log(f"code error {fp}:{ln} -> asking qwen3-vl for fix")
    new=ollama_fix(fp,blk)
    if not new: log("no usable fix"); return
    tmp=fp+".heal.tmp"; open(tmp,"w").write(new)
    ok=sh(f"python3 -m py_compile {tmp}").returncode==0; os.remove(tmp)
    if not ok: log("proposed fix invalid python; skip"); return
    git("add -A"); git('commit -m "[self-heal] checkpoint" --allow-empty')
    before=git("rev-parse HEAD").stdout.strip()
    open(fp,"w").write(new); git("add -A"); git(f'commit -m "[self-heal] patch {os.path.relpath(fp,REPO)}"')
    patch_times.append(now); sh("systemctl --user restart langhire-backend.service"); time.sleep(18)
    if backend_up() and recent_traceback() is None:
        alert(f"self-heal PATCHED {os.path.relpath(fp,REPO)}; backend healthy. Review: git -C {REPO} show HEAD")
    else:
        git(f"reset --hard {before}"); sh("systemctl --user restart langhire-backend.service")
        alert(f"self-heal patch to {os.path.relpath(fp,REPO)} did NOT help; REVERTED to {before[:8]}. Needs human.")
log(f"=== healer start model={MODEL} patch={ENABLE_PATCH} every={CHECK_EVERY}s ===")
while True:
  try:
    issues=[]
    if not vnc_up(): issues.append("vnc"); sh("systemctl --user restart langhire-vnc.service")
    if not backend_up(): issues.append("backend-down"); sh("systemctl --user restart langhire-backend.service"); time.sleep(12)
    if not model_ok(): issues.append("model"); warm_model()
    if backend_up() and not linkedin_ok() and not os.path.exists(f"{STATE}/NEEDS_HUMAN"):
        open(f"{STATE}/NEEDS_HUMAN","w").write("linkedin"); alert("self-heal: LinkedIn logged out — manual re-login via noVNC needed.")
    tb=recent_traceback()
    if ENABLE_PATCH and tb:
        s=sig_of(tb)
        if s!=last_sig():
            open(SIGF,"w").write(s); issues.append("code-patch"); try_patch(tb)
    log("health OK" if not issues else f"acted: {','.join(issues)}")
    time.sleep(CHECK_EVERY)
  except Exception as e:
    log(f"healer loop error: {e}"); time.sleep(60)
