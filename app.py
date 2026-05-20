import os
import json
import re
import urllib.request
import PyPDF2
from flask import Flask, request, jsonify, render_template, session, redirect, url_for
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

# ── App setup ──────────────────────────────────────────────────────────────────
app = Flask(__name__, template_folder="templates", static_folder="static")
app.secret_key = "quiz_secret_key_2024"
CORS(app)

# ── Database ───────────────────────────────────────────────────────────────────
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///quiz.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

# ── Login manager ──────────────────────────────────────────────────────────────
login_manager = LoginManager(app)
login_manager.login_view = "login_page"

# ── OpenRouter setup ───────────────────────────────────────────────────────────
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")
OPENROUTER_MODEL   = "nvidia/nemotron-3-super-120b-a12b:free"

# ── Models ─────────────────────────────────────────────────────────────────────
class User(UserMixin, db.Model):
    id       = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email    = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    quizzes  = db.relationship("QuizHistory", backref="user", lazy=True)

class QuizHistory(db.Model):
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    topic      = db.Column(db.String(200), nullable=False)
    difficulty = db.Column(db.String(20), nullable=False)
    score      = db.Column(db.Integer, nullable=False)
    total      = db.Column(db.Integer, nullable=False)
    date       = db.Column(db.DateTime, default=datetime.utcnow)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ── Helpers ────────────────────────────────────────────────────────────────────
def call_openrouter(prompt: str) -> str:
    """Call OpenRouter API and return raw text response."""
    payload = json.dumps({
        "model": OPENROUTER_MODEL,
        "messages": [{"role": "user", "content": prompt}]
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:5000",
            "X-Title": "AI Quiz Generator"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    return result["choices"][0]["message"]["content"]


def generate_with_gemini(topic: str, difficulty: str, num_questions: int = 5) -> list:
    """Generate quiz questions via OpenRouter."""
    prompt = f"""
Generate exactly {num_questions} multiple-choice quiz questions about "{topic}" at {difficulty} difficulty level.

Return ONLY a valid JSON array with no extra text, markdown, or code fences.
Each element must have exactly these keys:
  "question" : string
  "options"  : array of exactly 4 strings
  "answer"   : one of "A", "B", "C", or "D"

Example:
[
  {{
    "question": "Sample question?",
    "options": ["Option A", "Option B", "Option C", "Option D"],
    "answer": "A"
  }}
]
"""
    text = call_openrouter(prompt).strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def generate_from_pdf(pdf_text: str, difficulty: str, num_questions: int = 5) -> list:
    """Generate questions from extracted PDF text via OpenRouter."""
    prompt = f"""
Based on the following text, generate exactly {num_questions} multiple-choice quiz questions at {difficulty} difficulty level.

TEXT:
{pdf_text[:3000]}

Return ONLY a valid JSON array with no extra text, markdown, or code fences.
Each element must have exactly these keys:
  "question" : string
  "options"  : array of exactly 4 strings
  "answer"   : one of "A", "B", "C", or "D"
"""
    text = call_openrouter(prompt).strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


# ── Page routes ────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    if current_user.is_authenticated:
        return render_template("index.html", user=current_user)
    return redirect(url_for("login_page"))

@app.route("/login")
def login_page():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    return render_template("login.html")

@app.route("/register")
def register_page():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    return render_template("register.html")

@app.route("/dashboard")
@login_required
def dashboard():
    history = QuizHistory.query.filter_by(user_id=current_user.id)\
                               .order_by(QuizHistory.date.desc()).all()
    return render_template("dashboard.html", user=current_user, history=history)

# ── Auth API ───────────────────────────────────────────────────────────────────
@app.route("/api/register", methods=["POST"])
def register():
    data     = request.json
    username = data.get("username", "").strip()
    email    = data.get("email", "").strip()
    password = data.get("password", "")

    if not username or not email or not password:
        return jsonify({"error": "All fields are required"}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({"error": "Username already taken"}), 400
    if User.query.filter_by(email=email).first():
        return jsonify({"error": "Email already registered"}), 400

    user = User(
        username=username,
        email=email,
        password=generate_password_hash(password)
    )
    db.session.add(user)
    db.session.commit()
    login_user(user)
    return jsonify({"message": "Registered successfully", "username": user.username})

@app.route("/api/login", methods=["POST"])
def login():
    data     = request.json
    username = data.get("username", "").strip()
    password = data.get("password", "")

    user = User.query.filter_by(username=username).first()
    if not user or not check_password_hash(user.password, password):
        return jsonify({"error": "Invalid username or password"}), 401

    login_user(user)
    return jsonify({"message": "Login successful", "username": user.username})

@app.route("/api/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return jsonify({"message": "Logged out"})

# ── Quiz API ───────────────────────────────────────────────────────────────────
@app.route("/generate", methods=["POST"])
@login_required
def generate():
    data       = request.json
    topic      = data.get("topic", "").strip()
    difficulty = data.get("difficulty", "medium").lower()
    num_q      = int(data.get("num_questions", 5))

    if not topic:
        return jsonify({"error": "Topic is required"}), 400
    if not OPENROUTER_API_KEY or OPENROUTER_API_KEY == "PASTE_YOUR_OPENROUTER_KEY_HERE":
        return jsonify({"error": "OpenRouter API key not configured."}), 500

    try:
        questions = generate_with_gemini(topic, difficulty, num_q)
        return jsonify({"data": questions, "topic": topic, "difficulty": difficulty})
    except Exception as e:
        return jsonify({"error": f"AI generation failed: {str(e)}"}), 500


@app.route("/generate-from-pdf", methods=["POST"])
@login_required
def generate_pdf():
    if "pdf" not in request.files:
        return jsonify({"error": "No PDF file uploaded"}), 400

    pdf_file   = request.files["pdf"]
    difficulty = request.form.get("difficulty", "medium")
    num_q      = int(request.form.get("num_questions", 5))

    if not OPENROUTER_API_KEY or OPENROUTER_API_KEY == "PASTE_YOUR_OPENROUTER_KEY_HERE":
        return jsonify({"error": "OpenRouter API key not configured."}), 500

    try:
        reader   = PyPDF2.PdfReader(pdf_file)
        pdf_text = " ".join(page.extract_text() or "" for page in reader.pages)

        if not pdf_text.strip():
            return jsonify({"error": "Could not extract text from PDF"}), 400

        questions = generate_from_pdf(pdf_text, difficulty, num_q)
        topic     = pdf_file.filename.replace(".pdf", "")
        return jsonify({"data": questions, "topic": topic, "difficulty": difficulty})
    except Exception as e:
        return jsonify({"error": f"PDF processing failed: {str(e)}"}), 500


@app.route("/save-score", methods=["POST"])
@login_required
def save_score():
    data = request.json
    record = QuizHistory(
        user_id    = current_user.id,
        topic      = data.get("topic", "Unknown"),
        difficulty = data.get("difficulty", "medium"),
        score      = data.get("score", 0),
        total      = data.get("total", 5)
    )
    db.session.add(record)
    db.session.commit()
    return jsonify({"message": "Score saved"})


@app.route("/api/history")
@login_required
def history():
    records = QuizHistory.query.filter_by(user_id=current_user.id)\
                               .order_by(QuizHistory.date.desc()).limit(20).all()
    return jsonify([{
        "topic"      : r.topic,
        "difficulty" : r.difficulty,
        "score"      : r.score,
        "total"      : r.total,
        "percent"    : round(r.score / r.total * 100),
        "date"       : r.date.strftime("%d %b %Y, %I:%M %p")
    } for r in records])


@app.route("/api/stats")
@login_required
def stats():
    records = QuizHistory.query.filter_by(user_id=current_user.id).all()
    if not records:
        return jsonify({"total_quizzes": 0, "avg_score": 0, "best_score": 0, "topics": 0})

    total    = len(records)
    avg      = round(sum(r.score / r.total * 100 for r in records) / total)
    best     = max(round(r.score / r.total * 100) for r in records)
    topics   = len(set(r.topic for r in records))
    return jsonify({"total_quizzes": total, "avg_score": avg, "best_score": best, "topics": topics})


@app.route("/api/hint", methods=["POST"])
@login_required
def hint():
    data     = request.json
    question = data.get("question", "")
    options  = data.get("options", [])
    prompt = f"""Question: {question}
Options: A) {options[0] if len(options)>0 else ''}, B) {options[1] if len(options)>1 else ''}, C) {options[2] if len(options)>2 else ''}, D) {options[3] if len(options)>3 else ''}

Give a helpful hint (1-2 sentences) that guides the student toward the correct answer WITHOUT revealing it directly. Be subtle."""
    try:
        return jsonify({"hint": call_openrouter(prompt).strip()})
    except:
        return jsonify({"hint": "Think carefully about each option!"})


@app.route("/api/study-plan", methods=["POST"])
@login_required
def study_plan():
    data     = request.json
    topic    = data.get("topic", "")
    wrong_qs = data.get("wrong_questions", [])
    score    = data.get("score", 0)
    total    = data.get("total", 5)
    wrong_text = "\n".join([f"- {q}" for q in wrong_qs[:5]]) if wrong_qs else "None"
    prompt = f"""A student scored {score}/{total} on a quiz about "{topic}".
Weak areas (questions they got wrong):
{wrong_text}

Create a concise 3-day study plan to improve their knowledge. Format as:
Day 1: [specific task]
Day 2: [specific task]
Day 3: [specific task]
Keep each day to 1-2 sentences. Be practical and specific."""
    try:
        return jsonify({"plan": call_openrouter(prompt).strip()})
    except:
        return jsonify({"plan": "Day 1: Review core concepts\nDay 2: Practice problems\nDay 3: Take another quiz"})


@app.route("/api/chat", methods=["POST"])
@login_required
def chat():
    data    = request.json
    topic   = data.get("topic", "general knowledge")
    message = data.get("message", "")
    history = data.get("history", [])
    messages = [{"role":"system","content":f"You are a helpful quiz tutor specializing in '{topic}'. Answer questions clearly and educationally in 2-4 sentences. Stay focused on the topic."}]
    for h in history[-6:]:
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role":"user","content":message})
    payload = json.dumps({"model": OPENROUTER_MODEL, "messages": messages}).encode("utf-8")
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={"Authorization":f"Bearer {OPENROUTER_API_KEY}","Content-Type":"application/json","HTTP-Referer":"http://localhost:5000","X-Title":"AI Quiz Generator"},
        method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        return jsonify({"reply": result["choices"][0]["message"]["content"].strip()})
    except Exception as e:
        return jsonify({"reply": "Sorry, I couldn't process that. Try again!"})
@login_required
def explain():
    data     = request.json
    question = data.get("question", "")
    options  = data.get("options", [])
    answer   = data.get("answer", "")
    idx      = {"A":0,"B":1,"C":2,"D":3}.get(answer, 0)
    correct  = options[idx] if idx < len(options) else ""
    prompt = f"""Question: {question}
Options: {', '.join([f'{k}) {v}' for k,v in zip(['A','B','C','D'], options)])}
Correct Answer: {answer}) {correct}
Give a clear, concise explanation (2-3 sentences) of why this is the correct answer. Be educational and direct."""
    try:
        return jsonify({"explanation": call_openrouter(prompt).strip()})
    except:
        return jsonify({"explanation": "Could not load explanation."})


@app.route("/api/suggest-difficulty", methods=["POST"])
@login_required
def suggest_difficulty():
    topic = request.json.get("topic", "").strip()
    if not topic:
        return jsonify({"difficulty": "medium", "reason": ""})
    prompt = f"""For the topic "{topic}", suggest the most appropriate quiz difficulty.
Reply ONLY with JSON: {{"difficulty": "easy|medium|hard", "reason": "one sentence why"}}"""
    try:
        text = call_openrouter(prompt).strip()
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        return jsonify(json.loads(text))
    except:
        return jsonify({"difficulty": "medium", "reason": "Medium difficulty recommended."})


@app.route("/api/ai-feedback", methods=["POST"])
@login_required
def ai_feedback():
    data       = request.json
    topic      = data.get("topic", "")
    score      = data.get("score", 0)
    total      = data.get("total", 5)
    difficulty = data.get("difficulty", "medium")
    wrong_qs   = data.get("wrong_questions", [])
    pct        = round(score / total * 100) if total else 0
    wrong_text = "\n".join([f"- {q}" for q in wrong_qs[:3]]) if wrong_qs else "None"
    prompt = f"""A student completed a quiz on "{topic}" at {difficulty} difficulty.
Score: {score}/{total} ({pct}%)
Wrong questions: {wrong_text}
Give personalized feedback in 3-4 sentences: acknowledge performance, point out weak areas, give one study tip. Be encouraging but honest."""
    try:
        return jsonify({"feedback": call_openrouter(prompt).strip()})
    except:
        return jsonify({"feedback": "Keep practicing to improve your score!"})


# ── Init & run ─────────────────────────────────────────────────────────────────
with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(debug=True)
