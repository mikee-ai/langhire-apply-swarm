#!/usr/bin/env python3
"""LangHire apply loop — capped, business-hours, human-spaced. collect->apply Easy Apply via configured LLM."""
import json, os, time, random, subprocess, urllib.request
HOME=os.path.expanduser("~"); SWARM=f"{HOME}/langhire-swarm"; STATE=f"{SWARM}/state"
LOGF=f"{SWARM}/logs/applyloop.log"; PAUSE=f"{STATE}/PAUSE"; NEEDH=f"{STATE}/NEEDS_HUMAN"; DAILY=f"{STATE}/daily.json"; API="http://127.0.0.1:8743"
WORKERS=int(os.environ.get("WORKERS","2")); BATCH=int(os.environ.get("BATCH","3"))
MIN_PENDING=int(os.environ.get("MIN_PENDING","3")); COLLECT_MAX=int(os.environ.get("COLLECT_MAX","6"))
DAILY_CAP=int(os.environ.get("DAILY_CAP","18")); BH_START=int(os.environ.get("BUSINESS_START","8")); BH_END=int(os.environ.get("BUSINESS_END","20"))
GAP_MIN=int(os.environ.get("GAP_MIN","900")); GAP_MAX=int(os.environ.get("GAP_MAX","2100"))
os.makedirs(STATE,exist_ok=True)
def log(m): line=f"{time.strftime('%Y-%m-%d %H:%M:%S')} {m}"; print(line,flush=True); open(LOGF,"a").write(line+"\n")
def tok(): return open(f"{HOME}/.config/langhire/.api_token").read().strip()
def api(path,method="GET",body=None,timeout=30):
    data=json.dumps(body).encode() if body is not None else None
    req=urllib.request.Request(API+path,data=data,method=method,headers={"Authorization":f"Bearer {tok()}","Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r: return json.loads(r.read() or b"{}")
    except Exception as e: log(f"api err {method} {path}: {e}"); return {}
def alert(msg):
    log(f"ALERT: {msg}")
    try: subprocess.run([f"{SWARM}/bin/alert.sh",msg],timeout=20)
    except Exception: pass
def wait_idle(path,max_s=3000):
    t=0
    while t<max_s:
        if api(path).get("running") is False: return True
        time.sleep(10); t+=10
    return False
def linkedin_ok(): return (api("/auth/status").get("linkedin") or {}).get("logged_in") is True
def pending_easy():
    d=api("/jobs"); jobs=list(d.values()) if isinstance(d,dict) else (d or [])
    return sum(1 for x in jobs if isinstance(x,dict) and x.get("easy_apply") and x.get("status")=="pending")
def today(): return time.strftime("%Y-%m-%d")
def applied_total(): return api("/jobs/stats").get("applied",0) or 0
def daily_state():
    try: d=json.load(open(DAILY))
    except Exception: d={}
    if d.get("date")!=today() or "start" not in d:
        d={"date":today(),"start":applied_total()}; json.dump(d,open(DAILY,"w"))
    return d
titles=(api("/profile").get("target_job_titles") or [""]); ti=0
log(f"=== apply loop CAPPED workers={WORKERS} batch={BATCH} cap={DAILY_CAP}/day hrs={BH_START}-{BH_END} titles={titles} ===")
while True:
  try:
    if os.path.exists(PAUSE): time.sleep(60); continue
    h=time.localtime().tm_hour
    if not (BH_START<=h<BH_END): log(f"outside business hours (h={h}); sleep 15m"); time.sleep(900); continue
    ds=daily_state(); done=applied_total()-ds["start"]
    if done>=DAILY_CAP: log(f"daily cap {done}/{DAILY_CAP}; sleep 30m"); time.sleep(1800); continue
    if not linkedin_ok():
        open(NEEDH,"w").write("linkedin"); alert(f"LinkedIn logged out -> paused. Re-login via noVNC then rm {NEEDH}"); time.sleep(120); continue
    if os.path.exists(NEEDH): os.remove(NEEDH)
    pe=pending_easy(); log(f"applied_today={done}/{DAILY_CAP} pending_easy={pe}")
    if pe<MIN_PENDING:
        t=titles[ti%len(titles)]; ti+=1; log(f"top-up collect '{t}' remote max={COLLECT_MAX}")
        api("/jobs/collect","POST",{"title":t,"max_jobs":COLLECT_MAX,"source":"linkedin","filters":{"work_type":"2"}}); wait_idle("/jobs/collect/status")
    n=min(BATCH, DAILY_CAP-done)
    log(f"apply easy workers={WORKERS} limit={n}")
    api("/apply/start","POST",{"mode":"easy","workers":WORKERS,"limit":n}); wait_idle("/apply/status")
    if not linkedin_ok(): open(NEEDH,"w").write("checkpoint"); alert("LinkedIn session lost (checkpoint?) -> paused."); time.sleep(120); continue
    done=applied_total()-ds["start"]; gap=random.randint(GAP_MIN,GAP_MAX)
    log(f"batch done applied_today={done}/{DAILY_CAP}; sleep {gap//60}m"); time.sleep(gap)
  except Exception as e:
    log(f"loop error: {e}"); time.sleep(60)
