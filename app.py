"""Phone attendance line (NBS / Yemot API extension) - entry point.

Run locally:   python app.py            (http://localhost:5000/admin)
Production:    gunicorn -w 2 -b 0.0.0.0:$PORT app:app
"""
import os

# Load settings from a .env file next to this script, if present.
_env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(_env):
    for _line in open(_env, encoding="utf-8"):
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

from flask import Flask, redirect  # noqa: E402

# When gunicorn kills a stuck worker (SIGABRT after its timeout), first write where every thread was stuck.
import faulthandler  # noqa: E402
import signal  # noqa: E402
try:
    _dbp = os.environ.get("DB_PATH") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "attendance.db")
    _fh = open(os.path.join(os.path.dirname(_dbp) or ".", "ivr_trace.log"), "a", encoding="utf-8")
    faulthandler.register(signal.SIGABRT, file=_fh, all_threads=True, chain=True)
    faulthandler.register(signal.SIGTERM, file=_fh, all_threads=True, chain=True)
except Exception:
    pass

import db  # noqa: E402
from admin import bp as admin_bp  # noqa: E402
from ivr import bp as ivr_bp  # noqa: E402
import report  # noqa: E402

db.init_db()
import moreshet  # noqa: E402
moreshet.assign_defaults()
import money  # noqa: E402
money.seed_once()
import family  # noqa: E402
family.run_once()
family.run_once_2()
family.run_once_3()
import trips as _trips
_trips.move_old_short_once()
_trips.move_old_long_once()
import campaign  # noqa: E402
campaign.init()
import agent  # noqa: E402
agent.init()
if not db.get_setting("horaah_only_off"):     # 29/11/2026: Kollel Horaah avrechim (not in Kollel Chatzos) - inactive
    with db.connect() as _c:
        _off = [x[0] for x in _c.execute("SELECT name FROM employees WHERE active=1 AND in_day=1 AND in_night=0 "
                                         "AND role='employee'")]
        _c.execute("UPDATE employees SET active=0 WHERE active=1 AND in_day=1 AND in_night=0 AND role='employee'")
    db.set_setting("horaah_only_off", db.now().isoformat() + " | " + ", ".join(_off))
with db.connect() as _c:            # old error texts held the whole request address (with the token): remove them
    _c.execute("UPDATE message_recipients SET delivery_status='call failed (address too long)' WHERE delivery_status LIKE '%token=%'")
    _c.execute("UPDATE messages SET call_result='FAILED (address too long)' WHERE call_result LIKE '%token=%'")
if os.environ.get("DISABLE_REPORT_THREAD") != "1":
    report.start_background()

app = Flask(__name__)
app.register_blueprint(ivr_bp)
app.register_blueprint(admin_bp)


@app.route("/requests.txt")
@app.route("/open-requests")
def open_requests():
    """Read-only: the open requests from the phone line (9 -> 9 -> 2), with the secret key. Nothing else."""
    import hmac
    import assistant
    from flask import request, Response
    if not hmac.compare_digest(request.args.get("key", ""), assistant.read_key()):
        return Response("not found", status=404)
    import agent
    qs = agent.questions_text()
    out = Response(assistant.as_text(assistant.requests_list("open")) + ("\n\n--- שאלות ---\n" + qs if qs else ""),
                   mimetype="text/plain; charset=utf-8")
    out.headers["Cache-Control"] = "no-store, private, max-age=0"      # a ".txt" address was kept by the network cache
    return out


def _agent_ok():
    import hmac
    import assistant
    from flask import request
    return hmac.compare_digest(request.args.get("key", "") or request.headers.get("X-Key", ""), assistant.read_key())


@app.route("/agent/employees")
def agent_employees():
    from flask import jsonify, Response
    import agent
    if not _agent_ok():
        return Response("not found", status=404)
    return jsonify(agent.employees())


@app.route("/agent/action", methods=["POST"])
def agent_action():
    from flask import jsonify, request, Response
    import agent
    if not _agent_ok():
        return Response("not found", status=404)
    a = request.get_json(force=True, silent=True) or {}
    try:
        ok, msg = agent.do(a)
    except Exception as ex:                      # a bad request must not break anything
        ok, msg = False, f"{type(ex).__name__}: {ex}"
    agent.log(a, f"{ok} {msg}")
    return jsonify({"ok": ok, "message": msg})


@app.route("/agent/request", methods=["POST"])
def agent_request():
    from flask import jsonify, request, Response
    import agent
    if not _agent_ok():
        return Response("not found", status=404)
    a = request.get_json(force=True, silent=True) or {}
    ok = agent.set_request(a.get("id"), a.get("status", "done"), a.get("note"))
    agent.log({"request": a}, ok)
    return jsonify({"ok": ok})


@app.route("/agent/question", methods=["POST"])
def agent_question():
    from flask import jsonify, request, Response
    import agent
    if not _agent_ok():
        return Response("not found", status=404)
    a = request.get_json(force=True, silent=True) or {}
    qid = agent.ask(a.get("request_id"), a.get("text", ""), a.get("options"), a.get("employee_id"))
    agent.log({"question": a}, qid)
    return jsonify({"ok": bool(qid), "id": qid})


@app.route("/diag")
def diag():
    """Read-only, with the requests key: the last phone requests (time, how long, what was sent back, errors)."""
    import hmac
    import html
    import assistant
    from flask import request, Response
    if not hmac.compare_digest(request.args.get("key", ""), assistant.read_key()):
        return Response("not found", status=404)
    n = min(int(request.args.get("n", 80)), 500)
    only_err = request.args.get("err") == "1"
    with db.connect() as c:
        c.execute("CREATE TABLE IF NOT EXISTS ivr_log (id INTEGER PRIMARY KEY, t TEXT, call TEXT, phone TEXT, ms INTEGER, "
                  "req TEXT, resp TEXT, err TEXT)")
        rows = c.execute("SELECT * FROM ivr_log " + ("WHERE err IS NOT NULL " if only_err else "") +
                         "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        slow = c.execute("SELECT COUNT(*), AVG(ms), MAX(ms) FROM ivr_log WHERE t >= ?",
                         ((db.now().replace(microsecond=0) - __import__("datetime").timedelta(hours=24)).isoformat()[:19],)).fetchone()
    import ivr as _ivr_mod
    try:
        with open(_ivr_mod.TRACE_FILE, encoding="utf-8") as f:
            tail = f.read()[-60000:].splitlines()[-int(request.args.get("t", 60)):]
    except OSError:
        tail = ["(no trace yet)"]
    lines = ["--- trace (last lines) ---"] + tail + ["", f"last error: {db.get_setting('ivr_last_error') or '-'}", "",
             f"24h: {slow[0]} requests, avg {int(slow[1] or 0)} ms, max {slow[2]} ms", ""]
    for r in rows:
        lines.append(f"{r['t']} | {r['call']} | {r['phone']} | {r['ms']}ms | {r['req']} -> {r['resp'][:200]}"
                     + (f"\n   ERROR: {r['err'][-600:]}" if r["err"] else ""))
    out = Response("\n".join(lines), mimetype="text/plain; charset=utf-8")
    out.headers["Cache-Control"] = "no-store, private, max-age=0"
    return out


@app.route("/health")
def health():
    return "ok"


@app.route("/")
def home():
    return redirect("/admin/")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
