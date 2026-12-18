"""guard.py — तेज़ नियम-आधारित सुरक्षा (बिना AI के, हर रिक्वेस्ट पर चलता है)।
SQLite में इवेंट, ब्लॉक, रद्द टोकन रखता है। किसी भी ऐप (Flask/FastAPI/http.server) में जुड़ता है।"""
import sqlite3, time, os, hashlib

DB = os.environ.get("GUARD_DB", "guard.db")
ALLOW = {x.strip() for x in os.environ.get("GUARD_ALLOW", "127.0.0.1,::1").split(",") if x.strip()}
MAX_BLOCK_MIN = 1440  # किसी भी ब्लॉक की अधिकतम सीमा: 24 घंटे

def _db():
    c = sqlite3.connect(DB, timeout=10)
    c.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, ip TEXT, user TEXT, detail TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS blocks(ip TEXT PRIMARY KEY, until REAL, reason TEXT, by TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS revoked(fp TEXT PRIMARY KEY, until REAL, reason TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS actions(id INTEGER PRIMARY KEY, ts REAL, ip TEXT, action TEXT, reason TEXT, by TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, ts REAL, ip TEXT, text TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS ev_ip ON events(ip, ts)")
    return c

def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()[:16]  # असली टोकन कभी सेव नहीं होता

def is_blocked(ip):
    if ip in ALLOW: return False
    with _db() as c:
        r = c.execute("SELECT until FROM blocks WHERE ip=?", (ip,)).fetchone()
    return bool(r and r[0] > time.time())

def is_token_revoked(token):
    with _db() as c:
        r = c.execute("SELECT until FROM revoked WHERE fp=?", (fingerprint(token),)).fetchone()
    return bool(r and r[0] > time.time())

def block(ip, minutes, reason, by="rule"):
    if ip in ALLOW or not ip: return False
    minutes = max(1, min(int(minutes), MAX_BLOCK_MIN))
    with _db() as c:
        c.execute("INSERT OR REPLACE INTO blocks VALUES(?,?,?,?)", (ip, time.time() + minutes * 60, reason, by))
        c.execute("INSERT INTO actions(ts,ip,action,reason,by) VALUES(?,?,?,?,?)", (time.time(), ip, f"block {minutes}m", reason, by))
    return True

def unblock(ip):
    with _db() as c: c.execute("DELETE FROM blocks WHERE ip=?", (ip,))

def revoke_token_fp(fp, minutes, reason, by="rule"):
    minutes = max(1, min(int(minutes), MAX_BLOCK_MIN))
    with _db() as c:
        c.execute("INSERT OR REPLACE INTO revoked VALUES(?,?,?)", (fp, time.time() + minutes * 60, reason))
        c.execute("INSERT INTO actions(ts,ip,action,reason,by) VALUES(?,?,?,?,?)", (time.time(), "-", f"revoke {fp}", reason, by))

def alert(ip, text):
    with _db() as c: c.execute("INSERT INTO alerts(ts,ip,text) VALUES(?,?,?)", (time.time(), ip, text[:500]))

def _count(c, kind, ip, secs, distinct_user=False):
    col = "COUNT(DISTINCT user)" if distinct_user else "COUNT(*)"
    return c.execute(f"SELECT {col} FROM events WHERE kind=? AND ip=? AND ts>?", (kind, ip, time.time() - secs)).fetchone()[0]

# (kind, window_sec, limit, distinct_user, block_minutes, reason)
RULES = [
    ("login_fail",    300, 8,  False, 15, "बहुत ज़्यादा गलत लॉगिन (brute force)"),
    ("login_fail",    600, 15, True,  60, "एक IP से कई अलग यूज़र पर कोशिश (credential stuffing)"),
    ("token_invalid", 300, 10, False, 30, "बार-बार अमान्य टोकन"),
    ("not_found",     120, 25, False, 30, "फ़ोल्डर/पेज स्कैनिंग"),
    ("req",            60, 300, False, 10, "रिक्वेस्ट की बाढ़ (flood)"),
]

def record(kind, ip, user="", detail=""):
    """हर घटना यहाँ दर्ज करें। अगर नियम टूटा तो IP तुरंत ब्लॉक होगा। True = अब ब्लॉक है।"""
    if not ip: return False
    hit = None
    with _db() as c:
        c.execute("INSERT INTO events(ts,kind,ip,user,detail) VALUES(?,?,?,?,?)",
                  (time.time(), kind, ip, (user or "")[:80], (detail or "")[:300]))
        if ip not in ALLOW:
            for k, win, lim, dist, mins, why in RULES:
                if k == kind and _count(c, k, ip, win, dist) >= lim:
                    hit = (mins, why); break
    c.close()
    if hit:  # पहला कनेक्शन बंद होने के बाद ही ब्लॉक लिखो (database lock से बचाव)
        block(ip, hit[0], hit[1], "rule")
        return True
    return False

def check(ip, token=None):
    """रिक्वेस्ट की शुरुआत में बुलाएँ। (ठीक है?, कारण)"""
    if is_blocked(ip): return False, "ip_blocked"
    if token and is_token_revoked(token): return False, "token_revoked"
    return True, ""

def flask_hook(app, get_token=lambda r: r.headers.get("Authorization", "").replace("Bearer ", "") or None):
    """Flask के लिए एक लाइन:  guard.flask_hook(app)"""
    from flask import request, abort
    @app.before_request
    def _guard():
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
        ok, why = check(ip, get_token(request))
        if not ok: abort(403)
        record("req", ip)
    @app.after_request
    def _after(resp):
        if resp.status_code == 404:
            ip = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
            record("not_found", ip, detail=request.path)
        return resp
    return app
