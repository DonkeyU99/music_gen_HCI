"""Run the formative study page locally and keep each participant's answers as a JSON file.

    python study/formative/serve.py                 # then open http://localhost:8780
    python study/formative/serve.py --out DIR       # where answers go (default: study/formative/results, git-ignored)

Open http://localhost:8780/#results for the researcher view, and http://localhost:8780/listen for the
labelled listening comparison of the same tracks (researchers only). Standard library only.
Routes: GET / (the study page), GET /listen (the comparison page) and /listening_test.json (its data),
GET /stimuli/<file>.mp4 (with Range, so the video can seek), GET /api/health, GET /api/sessions (all answers),
GET|PUT /api/sessions/<P01..P99> (one participant), GET /api/listening and PUT /api/listening/<name> (ratings
from the comparison page, saved as <out>/listening/<name>.json).
"""
import argparse, json, os, re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
PID = re.compile(r"^P\d{2}$")
SKELETON = ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"></head><body>{}</body></html>')


class Handler(BaseHTTPRequestHandler):
    out = HERE / "results"
    stimuli = HERE / "stimuli"

    def send(self, code, body, ctype, **headers):
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers.items(): self.send_header(k.replace("_", "-"), v)
        self.end_headers(); self.wfile.write(body)

    def json(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?")[0].split("#")[0]
        if path in ("/", "/index.html"):
            return self.send(200, SKELETON.format((HERE / "index.html").read_text()).encode(), "text/html; charset=utf-8")
        if path == "/listen":
            return self.send(200, (HERE / "listen.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/listening_test.json":
            return self.send(200, (HERE / "listening_test.json").read_bytes(), "application/json")
        if path == "/api/listening":
            return self.json([json.loads(p.read_text()) for p in sorted((self.out / "listening").glob("*.json"))])
        if path == "/api/health":
            return self.json({"ok": True, "out": str(self.out)})
        if path == "/api/sessions":
            return self.json([json.loads(p.read_text()) for p in sorted(self.out.glob("P*.json"))])
        m = re.fullmatch(r"/api/sessions/(P\d{2})", path)
        if m:
            p = self.out / f"{m.group(1)}.json"
            return self.json(json.loads(p.read_text())) if p.is_file() else self.json({"error": "not found"}, 404)
        m = re.fullmatch(r"/stimuli/([A-Za-z0-9_]+\.mp4)", path)
        if m and (self.stimuli / m.group(1)).is_file():
            return self.video(self.stimuli / m.group(1))
        self.send(404, b"not found", "text/plain")

    def video(self, p):
        data, rng = p.read_bytes(), self.headers.get("Range")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if not m:
            return self.send(200, data, "video/mp4", Accept_Ranges="bytes")
        a = int(m.group(1)) if m.group(1) else 0
        b = min(int(m.group(2)) if m.group(2) else len(data) - 1, len(data) - 1)
        self.send_response(206); self.send_header("Content-Type", "video/mp4"); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}"); self.send_header("Content-Length", str(b - a + 1))
        self.end_headers(); self.wfile.write(data[a:b + 1])

    def do_PUT(self):
        m = re.fullmatch(r"/api/listening/([A-Za-z0-9_-]{1,20})", self.path)
        if m:
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                assert isinstance(body, dict) and isinstance(body.get("ratings"), dict)
            except Exception:
                return self.json({"error": "body must be {rater, ratings}"}, 400)
            (self.out / "listening").mkdir(parents=True, exist_ok=True)
            (self.out / "listening" / f"{m.group(1)}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1))
            return self.json({"saved": m.group(1)})
        m = re.fullmatch(r"/api/sessions/(P\d{2})", self.path)
        if not m:
            return self.json({"error": "use /api/sessions/P01..P99"}, 404)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            assert isinstance(body, dict) and body.get("pid") == m.group(1)
        except Exception:
            return self.json({"error": "body must be the session object of that participant"}, 400)
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / f"{m.group(1)}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1))
        self.json({"saved": m.group(1)})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8780)
    ap.add_argument("--out", default=os.environ.get("FORMATIVE_OUT", str(HERE / "results")), help="folder for the answer files")
    a = ap.parse_args()
    Handler.out = Path(a.out)
    print(f"formative study at http://localhost:{a.port}  (researcher view: http://localhost:{a.port}/#results, "
          f"listening comparison: http://localhost:{a.port}/listen)\n"
          f"answers are saved in {Handler.out}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
