import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from functools import wraps
from flask import Flask, jsonify, render_template_string, request

app = Flask(__name__)

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
ADMIN_PASS = os.environ.get("ADMIN_PASS", "Matematik20")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "bilimsinov-secret-token")
DB_PATH = os.environ.get("DB_PATH", "bilimsinov.db")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        INSERT OR IGNORE INTO settings (key, value) VALUES ('exam_open', '1');

        CREATE TABLE IF NOT EXISTS sections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS problems (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            section_id INTEGER NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
            text TEXT NOT NULL,
            image_data TEXT,
            correct_answer TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            norm_name TEXT NOT NULL UNIQUE,
            section_id INTEGER NOT NULL,
            section_title TEXT NOT NULL,
            answer_score INTEGER NOT NULL DEFAULT 0,
            method_score INTEGER NOT NULL DEFAULT 0,
            total_score INTEGER NOT NULL DEFAULT 0,
            ai_comment TEXT NOT NULL,
            details_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """)


def norm_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {ADMIN_TOKEN}":
            return jsonify({"error": "Ruxsat yo'q"}), 401
        return fn(*args, **kwargs)
    return wrapper


def call_gemini_grade(problem_text, image_data, correct_answer, student_method, student_answer):
    if not GEMINI_API_KEY:
        return 0, 0, "Serverda GEMINI_API_KEY sozlanmagan."

    prompt = (
        "Sen matematika masalalarini tekshiruvchi qat'iy AI hakamsan.\n"
        f"Masalaning to'g'ri javobi: {correct_answer}\n"
        f"O'quvchining javobi: {student_answer}\n"
        f"O'quvchining yechilish usuli: {student_method}\n\n"
        "Qoidalar:\n"
        "- answer_score: javob to'g'ri bo'lsa 1, aks holda 0.\n"
        "- method_score: yechilish usuli mantiqiy va to'g'ri bo'lsa 0 dan 3 gacha butun son.\n"
        "- comment: o'zbek tilida qisqa izoh.\n"
        'Faqat JSON qaytar: {"answer_score":0,"method_score":0,"comment":"..."}'
    )

    parts = [{"text": prompt}]
    if image_data and image_data.startswith("data:image/"):
        header, b64 = image_data.split(",", 1)
        mime = header.split(";")[0].replace("data:", "")
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    payload = json.dumps({
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json"}
    }).encode("utf-8")

    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(raw)
            a_score = max(0, min(1, int(parsed.get("answer_score", 0))))
            m_score = max(0, min(3, int(parsed.get("method_score", 0))))
            comment = str(parsed.get("comment", "Tekshirildi."))
            return a_score, m_score, comment
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError):
            time.sleep(1.5 * (attempt + 1))

    return 0, 0, "AI vaqtincha javob bermadi; keyinroq qayta tekshiring."


HTML_PAGE = """<!doctype html>
<html lang="uz">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>BilimSinov AI</title>
  <style>
    body{font-family:system-ui,sans-serif;max-width:920px;margin:24px auto;padding:0 16px;background:#f8fafc;color:#0f172a}
    .card{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:16px;margin-bottom:14px}
    input,select,textarea,button{font:inherit;padding:8px 10px;border-radius:8px;border:1px solid #cbd5e1}
    textarea{width:100%;min-height:70px;box-sizing:border-box}
    button{background:#2563eb;color:#fff;border:none;cursor:pointer}
    button.secondary{background:#475569}
    .row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
    table{width:100%;border-collapse:collapse}
    th,td{border-bottom:1px solid #e2e8f0;padding:8px;text-align:left}
    img.prob{max-width:320px;border-radius:8px;display:block;margin-top:8px}
    .hidden{display:none}
    @media print{.no-print{display:none}}
  </style>
</head>
<body>
  <div class="card row no-print" style="justify-content:space-between">
    <strong>BilimSinov AI</strong>
    <div class="row">
      <button class="secondary" onclick="showTab('student')">O'quvchi</button>
      <button class="secondary" onclick="openAdminModal()">Admin</button>
    </div>
  </div>

  <div id="studentTab">
    <div class="card">
      <div id="examBanner"></div>
      <div class="row" style="margin-top:10px">
        <input id="studentName" placeholder="Ism Familiya" style="flex:1" />
        <select id="sectionSelect" onchange="loadProblems()"></select>
      </div>
    </div>
    <div id="problemsBox"></div>
    <div class="card no-print">
      <button id="submitBtn" onclick="submitExam()">Javoblarni yuborish</button>
      <div id="submitMsg" style="margin-top:8px"></div>
    </div>
  </div>

  <div id="adminTab" class="hidden">
    <div class="card row no-print">
      <button onclick="toggleExam()">Sinovni to'xtatish / boshlash</button>
      <button class="secondary" onclick="window.print()">PDF (Chop etish)</button>
      <input id="newSection" placeholder="Yangi bo'lim nomi" />
      <button onclick="addSection()">Bo'lim qo'shish</button>
    </div>
    <div class="card no-print">
      <h3>Masalalar</h3>
      <div class="row">
        <select id="adminSectionSelect"></select>
        <input id="probText" placeholder="Masala matni" style="flex:1" />
        <input id="probAnswer" placeholder="To'g'ri javob" />
        <input id="probImage" type="file" accept="image/*" />
        <button onclick="addProblem()">Qo'shish</button>
      </div>
    </div>
    <div class="card">
      <h3>Natijalar (ball bo'yicha)</h3>
      <table>
        <thead><tr><th>#</th><th>Ism Familiya</th><th>Bo'lim</th><th>Ball</th><th>Izoh</th></tr></thead>
        <tbody id="resultsBody"></tbody>
      </table>
    </div>
  </div>

<script>
let adminToken = "";
let currentProblems = [];

function showTab(tab){
  document.getElementById("studentTab").classList.toggle("hidden", tab !== "student");
  document.getElementById("adminTab").classList.toggle("hidden", tab !== "admin");
}

async function openAdminModal(){
  const pass = prompt("Admin paroli:");
  if(!pass) return;
  const r = await fetch("/api/admin/login", {
    method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({password: pass})
  });
  if(!r.ok){ alert("Parol noto'g'ri"); return; }
  const d = await r.json();
  adminToken = d.token;
  showTab("admin");
  loadAdminResults();
}

async function loadSections(){
  const r = await fetch("/api/bootstrap");
  const d = await r.json();
  const open = d.exam_open;
  document.getElementById("examBanner").innerHTML = open
    ? "Holat: <b>Sinov ochiq</b>"
    : "Holat: <b style='color:#dc2626'>Sinov to'xtatilgan</b>";
  document.getElementById("submitBtn").disabled = !open;

  const s1 = document.getElementById("sectionSelect");
  const s2 = document.getElementById("adminSectionSelect");
  s1.innerHTML = s2.innerHTML = d.sections.map(s => `<option value="${s.id}">${s.title}</option>`).join("");
  loadProblems();
}

async function loadProblems(){
  const sid = document.getElementById("sectionSelect").value;
  if(!sid){ document.getElementById("problemsBox").innerHTML = "<div class='card'>Bo'lim yo'q.</div>"; return; }
  const r = await fetch(`/api/sections/${sid}/problems`);
  currentProblems = await r.json();
  document.getElementById("problemsBox").innerHTML = currentProblems.map((p, i) => `
    <div class="card">
      <b>${i+1}. ${p.text}</b>
      ${p.image_data ? `<img class="prob" src="${p.image_data}" />` : ""}
      <p><textarea id="method_${p.id}" placeholder="Yechilish usuli..."></textarea></p>
      <input id="ans_${p.id}" placeholder="Yakuniy javob" />
    </div>
  `).join("");
}

function fileToBase64(file){
  return new Promise((res, rej) => {
    const reader = new FileReader();
    reader.onload = () => res(reader.result);
    reader.onerror = rej;
    reader.readAsDataURL(file);
  });
}

async function addSection(){
  const title = document.getElementById("newSection").value.trim();
  if(!title) return;
  await fetch("/api/admin/sections", {
    method:"POST",
    headers:{"Content-Type":"application/json","Authorization":"Bearer "+adminToken},
    body: JSON.stringify({title})
  });
  document.getElementById("newSection").value = "";
  loadSections();
}

async function addProblem(){
  const section_id = Number(document.getElementById("adminSectionSelect").value);
  const text = document.getElementById("probText").value.trim();
  const correct_answer = document.getElementById("probAnswer").value.trim();
  const file = document.getElementById("probImage").files[0];
  if(!section_id || !text || !correct_answer) return alert("Maydonlarni to'ldiring");
  const image_data = file ? await fileToBase64(file) : null;
  await fetch("/api/admin/problems", {
    method:"POST",
    headers:{"Content-Type":"application/json","Authorization":"Bearer "+adminToken},
    body: JSON.stringify({section_id, text, correct_answer, image_data})
  });
  document.getElementById("probText").value = "";
  document.getElementById("probAnswer").value = "";
  document.getElementById("probImage").value = "";
  loadProblems();
}

async function toggleExam(){
  await fetch("/api/admin/toggle-exam", {
    method:"POST", headers:{"Authorization":"Bearer "+adminToken}
  });
  loadSections();
}

async function submitExam(){
  const full_name = document.getElementById("studentName").value.trim();
  const section_id = Number(document.getElementById("sectionSelect").value);
  if(!full_name) return alert("Ism familiya kiriting");
  const answers = currentProblems.map(p => ({
    problem_id: p.id,
    method: document.getElementById("method_"+p.id).value,
    answer: document.getElementById("ans_"+p.id).value
  }));
  const r = await fetch("/api/submissions", {
    method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({full_name, section_id, answers})
  });
  const d = await r.json();
  document.getElementById("submitMsg").innerText = r.ok
    ? `Qabul qilindi! Jami ball: ${d.total_score}`
    : (d.error || "Xatolik");
}

async function loadAdminResults(){
  const r = await fetch("/api/admin/results", {
    headers:{"Authorization":"Bearer "+adminToken}
  });
  const rows = await r.json();
  document.getElementById("resultsBody").innerHTML = rows.map((x,i) =>
    `<tr><td>${i+1}</td><td>${x.full_name}</td><td>${x.section_title}</td><td><b>${x.total_score}</b></td><td>${x.ai_comment}</td></tr>`
  ).join("");
}

loadSections();
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(HTML_PAGE)


@app.route("/api/bootstrap")
def bootstrap():
    with get_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key='exam_open'").fetchone()
        exam_open = (row["value"] == "1") if row else True
        sections = [dict(r) for r in db.execute("SELECT id, title FROM sections ORDER BY id DESC")]
    return jsonify({"exam_open": exam_open, "sections": sections})


@app.route("/api/sections/<int:sid>/problems")
def section_problems(sid):
    with get_db() as db:
        rows = db.execute(
            "SELECT id, section_id, text, image_data FROM problems WHERE section_id=? ORDER BY id",
            (sid,)
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/admin/login", methods=["POST"])
def admin_login():
    data = request.get_json(force=True) or {}
    if data.get("password") != ADMIN_PASS:
        return jsonify({"error": "Noto'g'ri parol"}), 401
    return jsonify({"token": ADMIN_TOKEN})


@app.route("/api/admin/toggle-exam", methods=["POST"])
@require_admin
def toggle_exam():
    with get_db() as db:
        row = db.execute("SELECT value FROM settings WHERE key='exam_open'").fetchone()
        new_val = "0" if (row and row["value"] == "1") else "1"
        db.execute("UPDATE settings SET value=? WHERE key='exam_open'", (new_val,))
    return jsonify({"exam_open": new_val == "1"})


@app.route("/api/admin/sections", methods=["POST"])
@require_admin
def add_section():
    title = (request.get_json(force=True) or {}).get("title", "").strip()
    if not title:
        return jsonify({"error": "Nom kiriting"}), 400
    with get_db() as db:
        cur = db.execute("INSERT INTO sections(title) VALUES(?)", (title,))
    return jsonify({"id": cur.lastrowid, "title": title})


@app.route("/api/admin/problems", methods=["POST"])
@require_admin
def add_problem():
    d = request.get_json(force=True) or {}
    with get_db() as db:
        cur = db.execute(
            "INSERT INTO problems(section_id, text, image_data, correct_answer) VALUES(?,?,?,?)",
            (d["section_id"], d["text"], d.get("image_data"), d["correct_answer"])
        )
    return jsonify({"id": cur.lastrowid})


@app.route("/api/submissions", methods=["POST"])
def submit_exam():
    d = request.get_json(force=True) or {}
    full_name = (d.get("full_name") or "").strip()
    n_name = norm_name(full_name)
    section_id = d.get("section_id")
    if not n_name:
        return jsonify({"error": "Ism familiya majburiy"}), 400

    with get_db() as db:
        st = db.execute("SELECT value FROM settings WHERE key='exam_open'").fetchone()
        if not st or st["value"] != "1":
            return jsonify({"error": "Sinov to'xtatilgan"}), 403
        if db.execute("SELECT 1 FROM submissions WHERE norm_name=?", (n_name,)).fetchone():
            return jsonify({"error": "Bu ism-familiya bilan allaqachon javob yuborilgan"}), 409

        sec = db.execute("SELECT title FROM sections WHERE id=?", (section_id,)).fetchone()
        if not sec:
            return jsonify({"error": "Bo'lim topilmadi"}), 404

        probs = {
            r["id"]: dict(r)
            for r in db.execute("SELECT id, text, image_data, correct_answer FROM problems WHERE section_id=?", (section_id,))
        }

        ans_map = {a["problem_id"]: a for a in (d.get("answers") or [])}
        total_a = total_m = 0
        details = []
        comments = []

        for pid, p in probs.items():
            a_item = ans_map.get(pid, {})
            a_score, m_score, comment = call_gemini_grade(
                p["text"], p["image_data"], p["correct_answer"],
                a_item.get("method", ""), a_item.get("answer", "")
            )
            total_a += a_score
            total_m += m_score
            comments.append(f"#{pid}: {comment}")
            details.append({"problem_id": pid, "answer_score": a_score, "method_score": m_score, "comment": comment})

        total = total_a + total_m
        db.execute(
            """INSERT INTO submissions(
                full_name, norm_name, section_id, section_title,
                answer_score, method_score, total_score, ai_comment, details_json, created_at
            ) VALUES(?,?,?,?,?,?,?,?,?,datetime('now'))""",
            (full_name, n_name, section_id, sec["title"], total_a, total_m, total, " | ".join(comments), json.dumps(details))
        )

    return jsonify({"total_score": total, "answer_score": total_a, "method_score": total_m})


@app.route("/api/admin/results")
@require_admin
def admin_results():
    with get_db() as db:
        rows = db.execute(
            "SELECT full_name, section_title, total_score, ai_comment FROM submissions ORDER BY total_score DESC, id ASC"
        ).fetchall()
    return jsonify([dict(r) for r in rows])


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
