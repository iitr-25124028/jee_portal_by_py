"""HTTP server and REST API for the JEE Exam & CBT Portal."""

import base64
import traceback
import csv
import html
import io
import json
import mimetypes
import os
import re
import secrets
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_DAYS,
    create_session,
    delete_session,
    get_current_user,
    hash_password,
    parse_iso,
    utcnow_iso,
    verify_password,
)
from db import db_session, get_db_path, init_db
from scoring import compute_quiz_rankings, grade_question, normalize_option_list, parse_numerical_value

import threading

# ---------------------------------------------------------------------------
# IP-based brute-force rate limiter for login/register
# ---------------------------------------------------------------------------
_rl_lock = threading.Lock()
_rl_attempts: dict[str, list[float]] = {}   # ip → [timestamp, ...]
_rl_lockouts: dict[str, float] = {}          # ip → locked-until timestamp

RATE_LIMIT_WINDOW_S = 15 * 60   # 15 minutes sliding window
RATE_LIMIT_MAX_TRIES = 10       # max failures before lockout
RATE_LIMIT_LOCKOUT_S = 30 * 60  # lockout duration: 30 minutes


def _rl_check(ip: str) -> str | None:
    """Return an error string if the IP is locked out, else None."""
    import time
    now = time.monotonic()
    with _rl_lock:
        # Expire lockout?
        if ip in _rl_lockouts:
            if now < _rl_lockouts[ip]:
                remaining = int(_rl_lockouts[ip] - now)
                mins = remaining // 60
                secs = remaining % 60
                return f"Too many failed attempts. Try again in {mins}m {secs}s."
            else:
                del _rl_lockouts[ip]
                _rl_attempts.pop(ip, None)
    return None


def _rl_record_failure(ip: str) -> None:
    """Record a failed login attempt for ip; lock out if threshold crossed."""
    import time
    now = time.monotonic()
    with _rl_lock:
        window_start = now - RATE_LIMIT_WINDOW_S
        attempts = [t for t in _rl_attempts.get(ip, []) if t > window_start]
        attempts.append(now)
        _rl_attempts[ip] = attempts
        if len(attempts) >= RATE_LIMIT_MAX_TRIES:
            _rl_lockouts[ip] = now + RATE_LIMIT_LOCKOUT_S
            _rl_attempts[ip] = []


def _rl_clear(ip: str) -> None:
    """Clear failed-attempt counter on successful login."""
    with _rl_lock:
        _rl_attempts.pop(ip, None)
        _rl_lockouts.pop(ip, None)


_rl_reg_attempts: dict[str, list[float]] = {}
RATE_LIMIT_REG_MAX = 15


def _rl_check_and_record_register(ip: str) -> str | None:
    """Sliding-window rate limiter for account registration."""
    import time
    now = time.monotonic()
    with _rl_lock:
        window_start = now - RATE_LIMIT_WINDOW_S
        hits = [t for t in _rl_reg_attempts.get(ip, []) if t > window_start]
        if len(hits) >= RATE_LIMIT_REG_MAX:
            _rl_reg_attempts[ip] = hits
            return "Too many registration attempts from this IP. Please try again later."
        hits.append(now)
        _rl_reg_attempts[ip] = hits
    return None


def csv_safe_cell(val):
    """Prevent CSV/spreadsheet formula injection on string cells."""
    if isinstance(val, (int, float)):
        return val
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        try:
            float(s)
            return s
        except ValueError:
            return "'" + s
    return s


def validate_image_url(url: str) -> str:
    """Validate question diagram URLs to prevent javascript:/data: XSS."""
    url = str(url or "").strip()
    if not url:
        return ""
    if url.startswith("/uploads/"):
        fname = url[len("/uploads/"):]
        if not re.fullmatch(r"[A-Za-z0-9._-]+", fname):
            raise ValueError("Invalid uploaded image path.")
        return url
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return url
    raise ValueError("image_url must be an /uploads/ path or valid http(s) URL.")


class PayloadTooLargeError(Exception):
    """Raised when an HTTP request body exceeds MAX_JSON_BODY_BYTES."""


# ---------------------------------------------------------------------------
# CSRF protection: double-submit cookie pattern
# ---------------------------------------------------------------------------
CSRF_HEADER = "X-CSRF-Token"
CSRF_COOKIE = "jee_csrf"

def _csrf_token_new() -> str:
    return secrets.token_urlsafe(32)


def _csrf_cookie_value(headers) -> str | None:
    """Extract CSRF token from the readable csrf cookie."""
    from http.cookies import SimpleCookie
    raw = headers.get("Cookie", "")
    if not raw:
        return None
    c = SimpleCookie()
    try:
        c.load(raw)
    except Exception:
        return None
    morsel = c.get(CSRF_COOKIE)
    return morsel.value if morsel else None


def _csrf_valid(headers) -> bool:
    """Compare X-CSRF-Token header against the csrf cookie (double-submit)."""
    header_val = headers.get(CSRF_HEADER, "").strip()
    cookie_val = _csrf_cookie_value(headers) or ""
    return bool(header_val and cookie_val and secrets.compare_digest(header_val, cookie_val))


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


def get_uploads_dir() -> str:
    return os.environ.get("JEE_UPLOADS_DIR", os.path.join(BASE_DIR, "uploads"))


ALLOWED_IMAGE_MIMES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_JSON_BODY_BYTES = 10 * 1024 * 1024


def format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds or 0))
    hrs, rem = divmod(seconds, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins:02d}m {secs:02d}s"
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def quiz_window_status(quiz_row: dict, now: datetime | None = None) -> str:
    """Return draft / pending (not yet published by an admin) or upcoming / live / ended."""
    paper_status = quiz_row.get("paper_status") or "published"
    if paper_status in ("draft", "pending") and not quiz_row.get("is_published"):
        return paper_status
    if not quiz_row.get("start_time") or not quiz_row.get("end_time"):
        return "draft"
    now = now or datetime.now(timezone.utc)
    start = parse_iso(quiz_row["start_time"])
    end = parse_iso(quiz_row["end_time"])
    if now < start:
        return "upcoming"
    if now > end:
        return "ended"
    return "live"


def results_released(quiz_row, now: datetime | None = None) -> bool:
    """Students may only see scores / ranks / answers once the quiz window has ended."""
    now = now or datetime.now(timezone.utc)
    try:
        return now > parse_iso(quiz_row["end_time"])
    except Exception:
        return False


def slot_error(start_time: str, end_time: str) -> str | None:
    if not start_time or not end_time:
        return "Start time and end time are required."
    try:
        s, e = parse_iso(start_time), parse_iso(end_time)
    except Exception:
        return "Invalid start or end time."
    if e <= s:
        return "End time must be after start time."
    return None


def volunteer_edit_block_reason(conn, qz) -> str | None:
    """Why a volunteer may NOT edit this paper right now (None = editable)."""
    if qz["paper_status"] == "pending":
        return "This paper is waiting for admin review. Withdraw it first if you want to edit it."
    if qz["paper_status"] == "published" or qz["is_published"]:
        return "Published papers can only be changed by an admin."
    if conn.execute("SELECT 1 FROM attempts WHERE quiz_id = ? LIMIT 1", (qz["id"],)).fetchone():
        return "This paper already has attempts and can only be changed by an admin."
    return None


def validate_and_normalize_question(payload: dict, default_order: int = 1) -> dict:
    qtype = str(payload.get("question_type", "")).strip().lower()
    if qtype not in ("single", "multiple", "numerical"):
        raise ValueError("question_type must be 'single', 'multiple', or 'numerical'")

    subject = str(payload.get("subject", "Physics")).strip() or "Physics"
    prompt = str(payload.get("prompt", "")).strip()
    if not prompt:
        raise ValueError("Question prompt is required")

    marks = float(payload.get("marks", 4.0))
    negative_marks = float(payload.get("negative_marks", 0.0 if qtype == "numerical" else 1.0))
    tolerance = float(payload.get("tolerance", 0.0) or 0.0)
    explanation = str(payload.get("explanation", "") or "").strip()
    image_url = validate_image_url(payload.get("image_url", ""))
    order = int(payload.get("question_order", default_order) or default_order)

    raw_options = payload.get("options", [])
    options = []
    if qtype in ("single", "multiple"):
        if not isinstance(raw_options, list) or len(raw_options) < 2:
            raise ValueError(f"{qtype} questions require at least 2 options")
        for idx, opt in enumerate(raw_options):
            if isinstance(opt, dict):
                oid = str(opt.get("id") or chr(65 + idx)).strip().upper()
                otext = str(opt.get("text", "")).strip()
            else:
                oid = chr(65 + idx)
                otext = str(opt).strip()
            if not otext:
                raise ValueError(f"Option {oid} text cannot be empty")
            options.append({"id": oid, "text": otext})
        valid_ids = {o["id"] for o in options}
    else:
        valid_ids = set()

    raw_correct = payload.get("correct_answer")
    if raw_correct is None:
        raw_correct = payload.get("correct")

    if qtype == "single":
        ans = str(raw_correct or "").strip().upper()
        if ans not in valid_ids:
            raise ValueError("Single correct answer must match one of the option IDs (e.g. A, B, C, D)")
        correct_json = json.dumps(ans)
    elif qtype == "multiple":
        ans_list = normalize_option_list(raw_correct)
        if not ans_list or not set(ans_list).issubset(valid_ids):
            raise ValueError("Multiple correct answer must include at least one valid option ID")
        correct_json = json.dumps(ans_list)
    else:
        num = parse_numerical_value(raw_correct)
        if num is None:
            raise ValueError("Numerical question requires a valid numeric correct_answer")
        correct_json = json.dumps(num)

    return {
        "question_order": order,
        "subject": subject,
        "question_type": qtype,
        "prompt": prompt,
        "image_url": image_url,
        "options_json": json.dumps(options),
        "correct_answer_json": correct_json,
        "tolerance": tolerance,
        "marks": marks,
        "negative_marks": negative_marks,
        "explanation": explanation,
    }


def parse_questions_from_csv(csv_text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    questions = []
    for idx, row in enumerate(reader, start=1):
        norm = {k.strip().lower(): (v.strip() if v is not None else "") for k, v in row.items() if k}
        qtype = norm.get("question_type", "single").lower()
        options = []
        if qtype in ("single", "multiple"):
            for opt_key in ("option_a", "option_b", "option_c", "option_d", "option_e"):
                val = norm.get(opt_key, "")
                if val:
                    options.append({"id": opt_key[-1].upper(), "text": val})
        questions.append(
            {
                "question_order": idx,
                "subject": norm.get("subject") or "Physics",
                "question_type": qtype,
                "prompt": norm.get("prompt", ""),
                "image_url": norm.get("image_url", ""),
                "options": options,
                "correct_answer": norm.get("correct_answer", ""),
                "tolerance": float(norm.get("tolerance") or 0.0),
                "marks": float(norm.get("marks") or 4.0),
                "negative_marks": float(norm.get("negative_marks") or (0.0 if qtype == "numerical" else 1.0)),
                "explanation": norm.get("explanation", ""),
            }
        )
    return questions


def build_attempt_result_payload(conn, attempt_id: int) -> dict | None:
    attempt_row = conn.execute(
        """
        SELECT a.*, qz.title AS quiz_title, qz.description AS quiz_description, qz.exam_type,
               qz.duration_minutes, qz.start_time, qz.end_time, qz.partial_marking,
               u.name AS student_name, u.email AS student_email, u.roll_number, u.target_exam
        FROM attempts a
        JOIN quizzes qz ON qz.id = a.quiz_id
        JOIN users u ON u.id = a.user_id
        WHERE a.id = ?
        """,
        (attempt_id,),
    ).fetchone()
    if not attempt_row:
        return None
    att = dict(attempt_row)

    rankings = compute_quiz_rankings(conn, att["quiz_id"])
    my_rank_entry = next((r for r in rankings if r["attempt_id"] == attempt_id), None)

    ans_rows = conn.execute(
        """
        SELECT q.id AS question_id, q.question_order, q.subject, q.question_type, q.prompt, q.image_url,
               q.options_json, q.correct_answer_json, q.tolerance, q.marks, q.negative_marks, q.explanation,
               aa.answer_json, aa.time_spent_seconds, aa.review_status,
               aa.is_correct, aa.is_partial, aa.is_attempted, aa.marks_awarded
        FROM questions q
        LEFT JOIN attempt_answers aa ON aa.question_id = q.id AND aa.attempt_id = ?
        WHERE q.quiz_id = ?
        ORDER BY q.question_order ASC, q.id ASC
        """,
        (attempt_id, att["quiz_id"]),
    ).fetchall()

    questions_detail = []
    subject_stats: dict[str, dict] = {}
    for row in ans_rows:
        item = dict(row)
        options = json.loads(item.pop("options_json") or "[]")
        correct_ans = json.loads(item.pop("correct_answer_json"))
        student_ans = json.loads(item.pop("answer_json") or "null")
        t_sec = int(item["time_spent_seconds"] or 0)
        is_attempted = bool(item["is_attempted"])
        is_correct = bool(item["is_correct"])
        is_partial = bool(item["is_partial"])
        marks_awarded = float(item["marks_awarded"] or 0.0)

        if not is_attempted:
            outcome = "unattempted"
        elif is_correct:
            outcome = "correct"
        elif is_partial:
            outcome = "partial"
        else:
            outcome = "wrong"

        q_detail = {
            "question_id": item["question_id"],
            "question_order": item["question_order"],
            "subject": item["subject"],
            "question_type": item["question_type"],
            "prompt": item["prompt"],
            "image_url": item.get("image_url", ""),
            "options": options,
            "correct_answer": correct_ans,
            "student_answer": student_ans,
            "tolerance": float(item["tolerance"] or 0.0),
            "marks": float(item["marks"]),
            "negative_marks": float(item["negative_marks"]),
            "marks_awarded": marks_awarded,
            "time_spent_seconds": t_sec,
            "outcome": outcome,
            "explanation": item["explanation"],
        }
        questions_detail.append(q_detail)

        subj = item["subject"]
        if subj not in subject_stats:
            subject_stats[subj] = {
                "subject": subj,
                "total_questions": 0,
                "correct": 0,
                "partial": 0,
                "wrong": 0,
                "unattempted": 0,
                "score": 0.0,
                "max_score": 0.0,
                "time_seconds": 0,
            }
        st = subject_stats[subj]
        st["total_questions"] += 1
        st["score"] = round(st["score"] + marks_awarded, 2)
        st["max_score"] = round(st["max_score"] + float(item["marks"]), 2)
        st["time_seconds"] += t_sec
        st[outcome] += 1

    return {
        "attempt": {
            "id": att["id"],
            "quiz_id": att["quiz_id"],
            "user_id": att["user_id"],
            "status": att["status"],
            "started_at": att["started_at"],
            "submitted_at": att["submitted_at"],
            "total_time_seconds": att["total_time_seconds"],
            "score": att["score"],
            "max_score": att["max_score"],
            "percentage": round((att["score"] / att["max_score"]) * 100, 1) if att["max_score"] > 0 else 0.0,
            "correct_count": att["correct_count"],
            "partial_count": att["partial_count"],
            "wrong_count": att["wrong_count"],
            "unattempted_count": att["unattempted_count"],
            "accuracy": att["accuracy"],
            "rank": my_rank_entry["rank"] if my_rank_entry else None,
            "total_candidates": my_rank_entry["total_candidates"] if my_rank_entry else len(rankings),
            "percentile": my_rank_entry["percentile"] if my_rank_entry else None,
        },
        "student": {
            "id": att["user_id"],
            "name": att["student_name"],
            "email": att["student_email"],
            "roll_number": att["roll_number"],
            "target_exam": att["target_exam"],
        },
        "quiz": {
            "id": att["quiz_id"],
            "title": att["quiz_title"],
            "description": att["quiz_description"],
            "exam_type": att["exam_type"],
            "duration_minutes": att["duration_minutes"],
            "start_time": att["start_time"],
            "end_time": att["end_time"],
            "partial_marking": bool(att["partial_marking"]),
        },
        "subject_breakdown": list(subject_stats.values()),
        "questions": questions_detail,
        "leaderboard": rankings[:25],
    }


def render_scorecard_html(payload: dict) -> str:
    att = payload["attempt"]
    stu = payload["student"]
    qz = payload["quiz"]
    questions = payload["questions"]
    subjects = payload["subject_breakdown"]

    def fmt_ans(val):
        if val is None or val == [] or val == "":
            return "Unattempted"
        if isinstance(val, list):
            return ", ".join(str(x) for x in val)
        return str(val)

    subj_rows = "".join(
        f"""
        <tr>
          <td>{html.escape(s['subject'])}</td>
          <td>{s['total_questions']}</td>
          <td>{s['correct']}</td>
          <td>{s['wrong']}</td>
          <td>{s['unattempted']}</td>
          <td><strong>{s['score']}</strong> / {s['max_score']}</td>
          <td>{format_duration(s['time_seconds'])}</td>
        </tr>
        """
        for s in subjects
    )

    def fmt_img_tag(image_url: str) -> str:
        if not image_url:
            return ""
        src = image_url
        if image_url.startswith("/uploads/"):
            fname = os.path.basename(image_url)
            fpath = os.path.join(get_uploads_dir(), fname)
            if os.path.isfile(fpath):
                mime, _ = mimetypes.guess_type(fpath)
                with open(fpath, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("ascii")
                src = f"data:{mime or 'image/png'};base64,{b64}"
        return f'<div style="margin-top:6px"><img src="{html.escape(src)}" alt="Diagram" style="max-width:220px;max-height:140px;border:1px solid #cbd5e1;border-radius:6px"></div>'

    q_rows = "".join(
        f"""
        <tr>
          <td>Q{q['question_order']}</td>
          <td>{html.escape(q['subject'])}</td>
          <td>{html.escape(q['question_type'].title())}</td>
          <td>{html.escape(q['prompt'][:140])}{'...' if len(q['prompt']) > 140 else ''}{fmt_img_tag(q.get('image_url', ''))}</td>
          <td>{html.escape(fmt_ans(q['student_answer']))}</td>
          <td>{html.escape(fmt_ans(q['correct_answer']))}</td>
          <td class="status-{q['outcome']}">{q['outcome'].upper()}</td>
          <td>{q['marks_awarded']:+g}</td>
          <td>{format_duration(q['time_spent_seconds'])}</td>
        </tr>
        """
        for q in questions
    )

    rank_text = f"#{att['rank']} of {att['total_candidates']}" if att.get("rank") else "Pending"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>JEE Scorecard — {html.escape(qz['title'])}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; margin: 32px; background: #f8fafc; }}
  .card {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 28px; max-width: 1000px; margin: 0 auto; }}
  .header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #1e3a8a; padding-bottom: 16px; margin-bottom: 20px; }}
  h1 {{ margin: 0 0 6px; font-size: 22px; color: #1e3a8a; }}
  .meta {{ font-size: 13px; color: #475569; line-height: 1.6; }}
  .kpis {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; margin-bottom: 24px; }}
  .kpi {{ background: #f1f5f9; border-radius: 8px; padding: 12px; text-align: center; }}
  .kpi .label {{ font-size: 11px; text-transform: uppercase; color: #64748b; letter-spacing: .04em; }}
  .kpi .val {{ font-size: 20px; font-weight: 700; color: #0f172a; margin-top: 4px; }}
  h2 {{ font-size: 16px; color: #1e293b; margin: 22px 0 10px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; vertical-align: top; }}
  th {{ background: #eff6ff; color: #1e3a8a; font-weight: 600; }}
  .status-correct {{ color: #15803d; font-weight: 700; }}
  .status-wrong {{ color: #b91c1c; font-weight: 700; }}
  .status-partial {{ color: #b45309; font-weight: 700; }}
  .status-unattempted {{ color: #64748b; font-weight: 600; }}
  @media print {{ body {{ margin: 0; background: #fff; }} .card {{ border: none; padding: 0; }} }}
</style>
</head>
<body>
<div class="card">
  <div class="header">
    <div>
      <h1>JEE Examination Official Scorecard</h1>
      <div class="meta">
        <strong>Paper:</strong> {html.escape(qz['title'])} ({html.escape(qz['exam_type'])})<br>
        <strong>Submitted:</strong> {html.escape(att['submitted_at'] or '')}
      </div>
    </div>
    <div class="meta" style="text-align:right">
      <strong>Candidate:</strong> {html.escape(stu['name'])}<br>
      <strong>Email:</strong> {html.escape(stu['email'])}<br>
      <strong>Roll No:</strong> {html.escape(stu['roll_number'] or 'N/A')}
    </div>
  </div>
  <div class="kpis">
    <div class="kpi"><div class="label">Total Score</div><div class="val">{att['score']} / {att['max_score']}</div></div>
    <div class="kpi"><div class="label">Rank</div><div class="val">{rank_text}</div></div>
    <div class="kpi"><div class="label">Accuracy</div><div class="val">{att['accuracy']}%</div></div>
    <div class="kpi"><div class="label">Correct / Wrong</div><div class="val">{att['correct_count']} / {att['wrong_count']}</div></div>
    <div class="kpi"><div class="label">Total Time</div><div class="val">{format_duration(att['total_time_seconds'])}</div></div>
  </div>
  <h2>Subject-Wise Performance</h2>
  <table>
    <thead><tr><th>Subject</th><th>Questions</th><th>Correct</th><th>Wrong</th><th>Unattempted</th><th>Score</th><th>Time Taken</th></tr></thead>
    <tbody>{subj_rows}</tbody>
  </table>
  <h2>Question-by-Question Analysis &amp; Time Breakdown</h2>
  <table>
    <thead><tr><th>Q#</th><th>Subject</th><th>Type</th><th>Question</th><th>Your Answer</th><th>Correct Answer</th><th>Result</th><th>Marks</th><th>Time Spent</th></tr></thead>
    <tbody>{q_rows}</tbody>
  </table>
</div>
</body>
</html>"""


def render_scorecard_csv(payload: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    att = payload["attempt"]
    stu = payload["student"]
    qz = payload["quiz"]
    writer.writerow([csv_safe_cell(x) for x in ["Quiz", qz["title"], "Student", stu["name"], "Email", stu["email"]]])
    writer.writerow([csv_safe_cell(x) for x in ["Score", f"{att['score']} / {att['max_score']}", "Rank", f"{att.get('rank') or '-'} / {att.get('total_candidates') or '-'}", "Accuracy", f"{att['accuracy']}%", "Total Time (s)", att["total_time_seconds"]]])
    writer.writerow([])
    writer.writerow(["Q#", "Subject", "Type", "Prompt", "Your Answer", "Correct Answer", "Status", "Marks Awarded", "Time Spent (s)"])
    for q in payload["questions"]:
        s_ans = ", ".join(q["student_answer"]) if isinstance(q["student_answer"], list) else ("" if q["student_answer"] is None else str(q["student_answer"]))
        c_ans = ", ".join(q["correct_answer"]) if isinstance(q["correct_answer"], list) else str(q["correct_answer"])
        writer.writerow([csv_safe_cell(x) for x in [q["question_order"], q["subject"], q["question_type"], q["prompt"], s_ans, c_ans, q["outcome"], q["marks_awarded"], q["time_spent_seconds"]]])
    return buf.getvalue()


class JEEHandler(BaseHTTPRequestHandler):
    server_version = "JEEPortal/1.0"

    def log_message(self, format, *args):
        # Quiet clean server logging unless error
        if os.environ.get("JEE_DEBUG"):
            super().log_message(format, *args)

    # Security headers sent on responses
    _BASE_SECURITY_HEADERS = [
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),
        ("X-XSS-Protection", "0"),
    ]
    _SECURITY_HEADERS = _BASE_SECURITY_HEADERS + [
        ("Content-Security-Policy",
         "default-src 'self'; img-src 'self' data: https:; "
         "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'"),
    ]

    def _add_security_headers(self, csp_override: str | None = None):
        for k, v in self._BASE_SECURITY_HEADERS:
            self.send_header(k, v)
        if csp_override is not None:
            self.send_header("Content-Security-Policy", csp_override)
        else:
            self.send_header("Content-Security-Policy", self._SECURITY_HEADERS[-1][1])

    def _cookie_secure_suffix(self) -> str:
        proto = self.headers.get("X-Forwarded-Proto", "").strip().lower()
        if proto == "https" or os.environ.get("JEE_COOKIE_SECURE") == "1":
            return "; Secure"
        return ""

    def _commit_before_response(self):
        """Persist this request's DB changes *before* replying, so an immediate follow-up
        request from the browser always sees them (db_session would otherwise commit only
        after the handler returned, i.e. after the response was already on the wire)."""
        conn = getattr(self, "_conn", None)
        if conn is not None:
            try:
                conn.commit()
            except Exception:
                pass

    def _send_json(self, status: int, data: dict | list, extra_headers: list[tuple[str, str]] | None = None):
        self._commit_before_response()
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._add_security_headers("default-src 'none'; frame-ancestors 'none'")
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status: int, content: str, content_type: str, filename: str | None = None):
        self._commit_before_response()
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        csp = "default-src 'none'; style-src 'unsafe-inline'; img-src data: https:;" if "text/html" in content_type else "default-src 'none';"
        self._add_security_headers(csp)
        if filename:
            safe_fname = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)
            self.send_header("Content-Disposition", f'attachment; filename="{safe_fname}"')
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        if length > MAX_JSON_BODY_BYTES:
            raise PayloadTooLargeError("Request body exceeds 10 MB limit.")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _csrf_guard(self) -> bool:
        """Return True if CSRF token is valid; send 403 and return False otherwise.

        Exempt: /api/auth/login and /api/auth/register (no session yet — no cookie to compare).
        Exempt: requests carrying an Authorization: Bearer token — a cross-site attacker
                cannot set arbitrary request headers, so Bearer auth is inherently CSRF-safe
                per RFC 9110 / OWASP Token-based Mitigation.
        All other state-changing requests (cookie-authenticated browser SPA) must pass
        the double-submit cookie check.
        """
        parsed = urlparse(self.path)
        # Auth endpoints that create the session are exempt (no csrf cookie yet)
        if parsed.path in ("/api/auth/login", "/api/auth/register"):
            return True
        # Bearer-token clients (API / tests) are inherently CSRF-safe
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return True
        if not _csrf_valid(self.headers):
            self._send_json(403, {"error": "CSRF validation failed. Please refresh the page and try again."})
            return False
        return True

    def _require_user(self, conn, role: str | None = None) -> dict | None:
        user = get_current_user(conn, self.headers)
        if not user:
            self._send_json(401, {"error": "Authentication required. Please sign in or create an account."})
            return None
        if role and user["role"] != role:
            self._send_json(403, {"error": f"{role.title()} access required."})
            return None
        return user

    def _require_staff(self, conn) -> dict | None:
        """Admin or volunteer."""
        user = get_current_user(conn, self.headers)
        if not user:
            self._send_json(401, {"error": "Authentication required. Please sign in or create an account."})
            return None
        if user["role"] not in ("admin", "volunteer"):
            self._send_json(403, {"error": "Admin or volunteer access required."})
            return None
        return user

    def _staff_quiz(self, conn, user, qz_id: int, edit: bool = False):
        """Load a quiz the staff member may touch. Volunteers only reach their own papers."""
        qz = conn.execute("SELECT * FROM quizzes WHERE id = ?", (qz_id,)).fetchone()
        if not qz or (user["role"] == "volunteer" and qz["created_by"] != user["id"]):
            self._send_json(404, {"error": "Quiz not found"})
            return None
        if edit and user["role"] == "volunteer":
            reason = volunteer_edit_block_reason(conn, qz)
            if reason:
                self._send_json(409, {"error": reason})
                return None
        return qz

    def _submit_response(self, conn, att_id: int):
        """Full scorecard once the window has ended; otherwise just an acknowledgement."""
        payload = build_attempt_result_payload(conn, att_id)
        if results_released(payload["quiz"]):
            return self._send_json(200, payload)
        return self._send_json(
            200,
            {
                "result_pending": True,
                "attempt_id": att_id,
                "quiz_title": payload["quiz"]["title"],
                "results_at": payload["quiz"]["end_time"],
                "submitted_at": payload["attempt"]["submitted_at"],
            },
        )

    def _serve_upload(self, rel_path: str):
        fname = os.path.basename(rel_path)
        uploads_dir = os.path.abspath(get_uploads_dir())
        full_path = os.path.abspath(os.path.join(uploads_dir, fname))
        if not fname or not full_path.startswith(uploads_dir) or not os.path.isfile(full_path):
            return self._send_json(404, {"error": "Image not found"})
        mime, _ = mimetypes.guess_type(full_path)
        ctype = mime or "application/octet-stream"
        if ctype == "image/svg+xml":
            ctype = "image/svg+xml; charset=utf-8"
        with open(full_path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "public, max-age=86400")
        # Sandbox uploaded assets so SVGs cannot execute scripts if opened directly
        self._add_security_headers("default-src 'none'; style-src 'unsafe-inline'; sandbox")
        self.end_headers()
        self.wfile.write(data)

    def _serve_static(self, rel_path: str):
        safe_path = os.path.normpath(rel_path).lstrip("/")
        if safe_path in ("", "."):
            safe_path = "index.html"
        full_path = os.path.abspath(os.path.join(STATIC_DIR, safe_path))
        if not full_path.startswith(os.path.abspath(STATIC_DIR)) or not os.path.isfile(full_path):
            full_path = os.path.join(STATIC_DIR, "index.html")
        mime, _ = mimetypes.guess_type(full_path)
        ctype = mime or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype = f"{ctype}; charset=utf-8"
        with open(full_path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self._add_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path.startswith("/uploads/"):
            return self._serve_upload(path[len("/uploads/"):])

        if not path.startswith("/api/"):
            return self._serve_static(path)

        try:
            with db_session(get_db_path()) as conn:
                self._conn = conn
                if path == "/api/health":
                    return self._send_json(200, {"status": "ok", "time": utcnow_iso()})

                if path == "/api/auth/csrf":
                    # Issues/refreshes a CSRF token without requiring a session.
                    # Called by the SPA on startup and after login.
                    csrf_tok = _csrf_token_new()
                    sec = self._cookie_secure_suffix()
                    csrf_cookie = f"{CSRF_COOKIE}={csrf_tok}; Path=/; SameSite=Strict{sec}; Max-Age={SESSION_TTL_DAYS * 86400}"
                    return self._send_json(200, {"csrf_token": csrf_tok}, [("Set-Cookie", csrf_cookie)])

                if path == "/api/auth/me":
                    user = get_current_user(conn, self.headers)
                    if not user:
                        return self._send_json(200, {"user": None})
                    # Strip the raw session token — it is already in the HttpOnly cookie.
                    # Sending it in the JSON body would let any JS (XSS) steal the session.
                    safe_user = {k: v for k, v in user.items() if k != "token"}
                    return self._send_json(200, {"user": safe_user})

                if path == "/api/public/overview":
                    now = datetime.now(timezone.utc)
                    rows = conn.execute(
                        """
                        SELECT qz.id, qz.title, qz.description, qz.exam_type, qz.duration_minutes,
                               qz.start_time, qz.end_time, qz.partial_marking,
                               COUNT(DISTINCT q.id) AS question_count,
                               COALESCE(SUM(q.marks), 0) AS total_marks,
                               (SELECT COUNT(*) FROM attempts a WHERE a.quiz_id = qz.id AND a.status = 'submitted') AS submission_count
                        FROM quizzes qz
                        LEFT JOIN questions q ON q.quiz_id = qz.id
                        WHERE qz.is_published = 1
                        GROUP BY qz.id
                        ORDER BY qz.start_time ASC
                        """
                    ).fetchall()
                    quizzes_out = []
                    for r in rows:
                        qz = dict(r)
                        qz["partial_marking"] = bool(qz["partial_marking"])
                        qz["status"] = quiz_window_status(qz, now)
                        quizzes_out.append(qz)
                    stats = {
                        "total_quizzes": len(quizzes_out),
                        "total_questions": conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
                        "total_students": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'student'").fetchone()[0],
                        "total_submissions": conn.execute("SELECT COUNT(*) FROM attempts WHERE status = 'submitted'").fetchone()[0],
                    }
                    return self._send_json(200, {"quizzes": quizzes_out, "stats": stats, "server_time": now.isoformat()})

                if path == "/api/quizzes":
                    user = self._require_user(conn)
                    if not user:
                        return
                    now = datetime.now(timezone.utc)
                    rows = conn.execute(
                        """
                        SELECT qz.*,
                               COUNT(q.id) AS question_count,
                               COALESCE(SUM(q.marks), 0) AS total_marks
                        FROM quizzes qz
                        LEFT JOIN questions q ON q.quiz_id = qz.id
                        WHERE qz.is_published = 1
                        GROUP BY qz.id
                        ORDER BY qz.start_time ASC
                        """
                    ).fetchall()
                    attempts_rows = conn.execute(
                        "SELECT * FROM attempts WHERE user_id = ?",
                        (user["id"],),
                    ).fetchall()
                    attempts_by_quiz = {a["quiz_id"]: dict(a) for a in attempts_rows}

                    result = []
                    for r in rows:
                        qz = dict(r)
                        qz["partial_marking"] = bool(qz["partial_marking"])
                        qz["status"] = quiz_window_status(qz, now)
                        att = attempts_by_quiz.get(qz["id"])
                        if att:
                            released = att["status"] != "submitted" or results_released(qz, now)
                            rank_info = None
                            if att["status"] == "submitted" and released:
                                rankings = compute_quiz_rankings(conn, qz["id"])
                                rank_info = next((x for x in rankings if x["attempt_id"] == att["id"]), None)
                            qz["my_attempt"] = {
                                "id": att["id"],
                                "status": att["status"],
                                "submitted_at": att["submitted_at"],
                                "result_available": released,
                                "results_at": qz["end_time"],
                                "score": att["score"] if released else None,
                                "max_score": att["max_score"] if released else None,
                                "accuracy": att["accuracy"] if released else None,
                                "total_time_seconds": att["total_time_seconds"] if released else None,
                                "rank": rank_info["rank"] if rank_info else None,
                                "total_candidates": rank_info["total_candidates"] if rank_info else None,
                            }
                        else:
                            qz["my_attempt"] = None
                        result.append(qz)
                    return self._send_json(200, {"quizzes": result, "server_time": now.isoformat()})

                if path == "/api/attempts/mine":
                    user = self._require_user(conn)
                    if not user:
                        return
                    rows = conn.execute(
                        """
                        SELECT a.*, qz.title AS quiz_title, qz.exam_type, qz.duration_minutes, qz.start_time, qz.end_time
                        FROM attempts a
                        JOIN quizzes qz ON qz.id = a.quiz_id
                        WHERE a.user_id = ? AND a.status = 'submitted'
                        ORDER BY a.submitted_at DESC
                        """,
                        (user["id"],),
                    ).fetchall()
                    items = []
                    for r in rows:
                        item = dict(r)
                        if not results_released(item):
                            # Quiz window still open: confirm the submission but reveal nothing about the result.
                            items.append({
                                "id": item["id"],
                                "quiz_id": item["quiz_id"],
                                "quiz_title": item["quiz_title"],
                                "exam_type": item["exam_type"],
                                "duration_minutes": item["duration_minutes"],
                                "submitted_at": item["submitted_at"],
                                "result_available": False,
                                "results_at": item["end_time"],
                            })
                            continue
                        rankings = compute_quiz_rankings(conn, item["quiz_id"])
                        my_r = next((x for x in rankings if x["attempt_id"] == item["id"]), None)
                        item["rank"] = my_r["rank"] if my_r else None
                        item["total_candidates"] = my_r["total_candidates"] if my_r else len(rankings)
                        item["percentile"] = my_r["percentile"] if my_r else None
                        item["percentage"] = round((item["score"] / item["max_score"]) * 100, 1) if item["max_score"] > 0 else 0.0
                        item["result_available"] = True
                        items.append(item)
                    return self._send_json(200, {"attempts": items})

                m_res = re.fullmatch(r"/api/attempts/(\d+)/result", path)
                if m_res:
                    user = self._require_user(conn)
                    if not user:
                        return
                    att_id = int(m_res.group(1))
                    payload = build_attempt_result_payload(conn, att_id)
                    if not payload:
                        return self._send_json(404, {"error": "Result not found"})
                    if user["role"] != "admin" and payload["attempt"]["user_id"] != user["id"]:
                        return self._send_json(403, {"error": "You can only view your own result."})
                    if user["role"] != "admin" and not results_released(payload["quiz"]):
                        return self._send_json(403, {
                            "error": "Results are released after the quiz window ends (" + str(payload["quiz"]["end_time"]) + ").",
                            "results_at": payload["quiz"]["end_time"],
                        })
                    if payload["attempt"]["status"] != "submitted":
                        return self._send_json(400, {"error": "Attempt has not been submitted yet."})
                    return self._send_json(200, payload)

                m_dl = re.fullmatch(r"/api/attempts/(\d+)/download", path)
                if m_dl:
                    user = self._require_user(conn)
                    if not user:
                        return
                    att_id = int(m_dl.group(1))
                    payload = build_attempt_result_payload(conn, att_id)
                    if not payload:
                        return self._send_json(404, {"error": "Result not found"})
                    if user["role"] != "admin" and payload["attempt"]["user_id"] != user["id"]:
                        return self._send_json(403, {"error": "Forbidden"})
                    if user["role"] != "admin" and not results_released(payload["quiz"]):
                        return self._send_json(403, {
                            "error": "Results are released after the quiz window ends (" + str(payload["quiz"]["end_time"]) + ").",
                            "results_at": payload["quiz"]["end_time"],
                        })
                    fmt = (qs.get("format", ["html"])[0] or "html").lower()
                    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", payload["quiz"]["title"]).strip("_").lower()[:40]
                    if fmt == "csv":
                        return self._send_text(200, render_scorecard_csv(payload), "text/csv; charset=utf-8", f"jee_result_{slug}_{att_id}.csv")
                    return self._send_text(200, render_scorecard_html(payload), "text/html; charset=utf-8", f"jee_scorecard_{slug}_{att_id}.html")

                # Admin GET routes
                if path == "/api/volunteer/overview":
                    vol = self._require_user(conn, role="volunteer")
                    if not vol:
                        return
                    now = datetime.now(timezone.utc)
                    rows = conn.execute(
                        """
                        SELECT qz.*,
                               COUNT(DISTINCT q.id) AS question_count,
                               COALESCE(SUM(q.marks), 0) AS total_marks
                        FROM quizzes qz
                        LEFT JOIN questions q ON q.quiz_id = qz.id
                        WHERE qz.created_by = ?
                        GROUP BY qz.id
                        ORDER BY qz.created_at DESC, qz.id DESC
                        """,
                        (vol["id"],),
                    ).fetchall()
                    papers = []
                    for r in rows:
                        qz = dict(r)
                        qz["partial_marking"] = bool(qz["partial_marking"])
                        qz["is_published"] = bool(qz["is_published"])
                        qz["status"] = quiz_window_status(qz, now)
                        papers.append(qz)
                    stats = {
                        "total_papers": len(papers),
                        "drafts": sum(1 for p in papers if p["paper_status"] == "draft"),
                        "pending": sum(1 for p in papers if p["paper_status"] == "pending"),
                        "published": sum(1 for p in papers if p["paper_status"] == "published"),
                        "total_questions": sum(p["question_count"] for p in papers),
                    }
                    return self._send_json(200, {"stats": stats, "quizzes": papers})

                if path == "/api/admin/volunteers":
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    rows = conn.execute(
                        """
                        SELECT u.id, u.name, u.email, u.roll_number, u.created_at,
                               COUNT(qz.id) AS papers_total,
                               COALESCE(SUM(CASE WHEN qz.paper_status = 'pending' THEN 1 ELSE 0 END), 0) AS papers_pending,
                               COALESCE(SUM(CASE WHEN qz.paper_status = 'published' THEN 1 ELSE 0 END), 0) AS papers_published
                        FROM users u
                        LEFT JOIN quizzes qz ON qz.created_by = u.id
                        WHERE u.role = 'volunteer'
                        GROUP BY u.id
                        ORDER BY u.created_at DESC
                        """
                    ).fetchall()
                    return self._send_json(200, {"volunteers": [dict(r) for r in rows]})

                if path == "/api/admin/overview":
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    now = datetime.now(timezone.utc)
                    quizzes = []
                    q_rows = conn.execute(
                        """
                        SELECT qz.*,
                               COUNT(DISTINCT q.id) AS question_count,
                               COALESCE(SUM(q.marks), 0) AS total_marks,
                               u.name AS creator_name,
                               u.role AS creator_role,
                               (SELECT COUNT(*) FROM attempts a WHERE a.quiz_id = qz.id AND a.status = 'submitted') AS submission_count
                        FROM quizzes qz
                        LEFT JOIN questions q ON q.quiz_id = qz.id
                        LEFT JOIN users u ON u.id = qz.created_by
                        GROUP BY qz.id
                        ORDER BY qz.created_at DESC, qz.id DESC
                        """
                    ).fetchall()
                    for r in q_rows:
                        qz = dict(r)
                        qz["partial_marking"] = bool(qz["partial_marking"])
                        qz["is_published"] = bool(qz["is_published"])
                        qz["status"] = quiz_window_status(qz, now)
                        quizzes.append(qz)

                    stats = {
                        "total_quizzes": len(quizzes),
                        "pending_review": sum(1 for x in quizzes if x["paper_status"] == "pending"),
                        "total_questions": conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0],
                        "total_students": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'student'").fetchone()[0],
                        "total_submissions": conn.execute("SELECT COUNT(*) FROM attempts WHERE status = 'submitted'").fetchone()[0],
                    }
                    return self._send_json(200, {"stats": stats, "quizzes": quizzes})

                m_aqz = re.fullmatch(r"/api/admin/quizzes/(\d+)", path)
                if m_aqz:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qz_id = int(m_aqz.group(1))
                    qz = self._staff_quiz(conn, actor, qz_id)
                    if not qz:
                        return
                    qz_dict = dict(qz)
                    block_reason = volunteer_edit_block_reason(conn, qz) if actor["role"] == "volunteer" else None
                    qz_dict["can_edit"] = block_reason is None
                    qz_dict["edit_block_reason"] = block_reason or ""
                    creator = conn.execute("SELECT name FROM users WHERE id = ?", (qz["created_by"],)).fetchone() if qz["created_by"] else None
                    qz_dict["creator_name"] = creator["name"] if creator else ""
                    qz_dict["partial_marking"] = bool(qz_dict["partial_marking"])
                    qz_dict["is_published"] = bool(qz_dict["is_published"])
                    q_rows = conn.execute(
                        "SELECT * FROM questions WHERE quiz_id = ? ORDER BY question_order ASC, id ASC",
                        (qz_id,),
                    ).fetchall()
                    questions = []
                    for r in q_rows:
                        item = dict(r)
                        item["options"] = json.loads(item.pop("options_json") or "[]")
                        item["correct_answer"] = json.loads(item.pop("correct_answer_json"))
                        questions.append(item)
                    return self._send_json(200, {"quiz": qz_dict, "questions": questions})

                m_ares = re.fullmatch(r"/api/admin/quizzes/(\d+)/results", path)
                if m_ares:
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    qz_id = int(m_ares.group(1))
                    qz = conn.execute("SELECT * FROM quizzes WHERE id = ?", (qz_id,)).fetchone()
                    if not qz:
                        return self._send_json(404, {"error": "Quiz not found"})
                    rankings = compute_quiz_rankings(conn, qz_id)
                    scores = [r["score"] for r in rankings]
                    summary = {
                        "total_candidates": len(rankings),
                        "highest_score": max(scores) if scores else 0,
                        "average_score": round(sum(scores) / len(scores), 2) if scores else 0,
                        "average_accuracy": round(sum(r["accuracy"] for r in rankings) / len(rankings), 1) if rankings else 0,
                    }
                    return self._send_json(200, {"quiz": dict(qz), "summary": summary, "rankings": rankings})

                m_aexp = re.fullmatch(r"/api/admin/quizzes/(\d+)/results/export", path)
                if m_aexp:
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    qz_id = int(m_aexp.group(1))
                    qz = conn.execute("SELECT * FROM quizzes WHERE id = ?", (qz_id,)).fetchone()
                    if not qz:
                        return self._send_json(404, {"error": "Quiz not found"})
                    rankings = compute_quiz_rankings(conn, qz_id)
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(["Rank", "Candidate Name", "Email", "Roll Number", "Score", "Max Score", "Accuracy (%)", "Correct", "Partial", "Wrong", "Unattempted", "Total Time (s)", "Percentile", "Submitted At"])
                    for r in rankings:
                        writer.writerow([csv_safe_cell(x) for x in [r["rank"], r["student_name"], r["student_email"], r["roll_number"], r["score"], r["max_score"], r["accuracy"], r["correct_count"], r["partial_count"], r["wrong_count"], r["unattempted_count"], r["total_time_seconds"], r["percentile"], r["submitted_at"]]])
                    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", qz["title"]).strip("_").lower()[:40]
                    return self._send_text(200, buf.getvalue(), "text/csv; charset=utf-8", f"rankings_{slug}.csv")

                if path == "/api/admin/students":
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    rows = conn.execute(
                        """
                        SELECT u.id, u.name, u.email, u.roll_number, u.target_exam, u.created_at,
                               COUNT(a.id) AS attempts_count,
                               COALESCE(ROUND(AVG(CASE WHEN a.max_score > 0 THEN (a.score / a.max_score) * 100 END), 1), 0) AS avg_percentage
                        FROM users u
                        LEFT JOIN attempts a ON a.user_id = u.id AND a.status = 'submitted'
                        WHERE u.role = 'student'
                        GROUP BY u.id
                        ORDER BY u.created_at DESC
                        """
                    ).fetchall()
                    return self._send_json(200, {"students": [dict(r) for r in rows]})

                return self._send_json(404, {"error": "Endpoint not found"})
        except Exception as exc:
            traceback.print_exc()
            return self._send_json(500, {"error": "Internal server error. Please try again."})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if not self._csrf_guard():
            return
        try:
            data = self._read_json_body()
        except PayloadTooLargeError as pte:
            return self._send_json(413, {"error": str(pte)})
        except Exception:
            return self._send_json(400, {"error": "Invalid JSON body"})

        try:
            with db_session(get_db_path()) as conn:
                self._conn = conn
                if path == "/api/auth/register":
                    client_ip = self.client_address[0]
                    reg_err = _rl_check_and_record_register(client_ip)
                    if reg_err:
                        return self._send_json(429, {"error": reg_err})
                    name = str(data.get("name", "")).strip()
                    email = str(data.get("email", "")).strip().lower()
                    password = str(data.get("password", ""))
                    target_exam = str(data.get("target_exam", "JEE Main & Advanced 2027")).strip()[:100]
                    roll_number = str(data.get("roll_number", "")).strip()[:40]

                    if len(name) < 2 or len(name) > 100:
                        return self._send_json(400, {"error": "Full name must be between 2 and 100 characters."})
                    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(email) > 160:
                        return self._send_json(400, {"error": "Please enter a valid email address."})
                    if len(password) < 8 or not any(c.isupper() for c in password) or not any(c.isdigit() for c in password):
                        return self._send_json(400, {"error": "Password must be at least 8 characters and include an uppercase letter and a digit."})

                    existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                    if existing:
                        return self._send_json(409, {"error": "An account with this email already exists."})

                    cur = conn.execute(
                        """
                        INSERT INTO users (name, email, password_hash, role, target_exam, roll_number, created_at)
                        VALUES (?, ?, ?, 'student', ?, ?, ?)
                        """,
                        (name, email, hash_password(password), target_exam, roll_number, utcnow_iso()),
                    )
                    uid = cur.lastrowid
                    if not roll_number:
                        roll_number = f"JEE27-{1200 + uid}"
                        conn.execute("UPDATE users SET roll_number = ? WHERE id = ?", (roll_number, uid))

                    token = create_session(conn, uid)
                    user = {
                        "id": uid,
                        "name": name,
                        "email": email,
                        "role": "student",
                        "target_exam": target_exam,
                        "roll_number": roll_number,
                    }
                    csrf_tok = _csrf_token_new()
                    sec = self._cookie_secure_suffix()
                    cookie = f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict{sec}; Max-Age={SESSION_TTL_DAYS * 86400}"
                    csrf_cookie = f"{CSRF_COOKIE}={csrf_tok}; Path=/; SameSite=Strict{sec}; Max-Age={SESSION_TTL_DAYS * 86400}"
                    return self._send_json(201, {"user": user}, [("Set-Cookie", cookie), ("Set-Cookie", csrf_cookie)])

                if path == "/api/auth/login":
                    client_ip = self.client_address[0]
                    rl_err = _rl_check(client_ip)
                    if rl_err:
                        return self._send_json(429, {"error": rl_err})
                    email = str(data.get("email", "")).strip().lower()
                    password = str(data.get("password", ""))
                    row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
                    if not row or not verify_password(password, row["password_hash"]):
                        _rl_record_failure(client_ip)
                        return self._send_json(401, {"error": "Invalid email or password."})
                    _rl_clear(client_ip)
                    token = create_session(conn, row["id"])
                    user = {
                        "id": row["id"],
                        "name": row["name"],
                        "email": row["email"],
                        "role": row["role"],
                        "target_exam": row["target_exam"],
                        "roll_number": row["roll_number"],
                    }
                    csrf_tok = _csrf_token_new()
                    sec = self._cookie_secure_suffix()
                    cookie = f"{SESSION_COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict{sec}; Max-Age={SESSION_TTL_DAYS * 86400}"
                    csrf_cookie = f"{CSRF_COOKIE}={csrf_tok}; Path=/; SameSite=Strict{sec}; Max-Age={SESSION_TTL_DAYS * 86400}"
                    return self._send_json(200, {"user": user}, [("Set-Cookie", cookie), ("Set-Cookie", csrf_cookie)])

                if path == "/api/auth/logout":
                    user = get_current_user(conn, self.headers)
                    if user:
                        delete_session(conn, user.get("token"))
                    sec = self._cookie_secure_suffix()
                    cookie = f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict{sec}; Max-Age=0"
                    csrf_clear = f"{CSRF_COOKIE}=; Path=/; SameSite=Strict{sec}; Max-Age=0"
                    return self._send_json(200, {"ok": True}, [("Set-Cookie", cookie), ("Set-Cookie", csrf_clear)])

                if path == "/api/auth/change-password":
                    user = self._require_user(conn)
                    if not user:
                        return
                    current_pw = str(data.get("current_password", ""))
                    new_pw = str(data.get("new_password", ""))
                    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
                    if not row or not verify_password(current_pw, row["password_hash"]):
                        return self._send_json(401, {"error": "Current password is incorrect."})
                    if len(new_pw) < 8 or not any(c.isupper() for c in new_pw) or not any(c.isdigit() for c in new_pw):
                        return self._send_json(400, {"error": "New password must be at least 8 characters and include an uppercase letter and a digit."})
                    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pw), user["id"]))
                    # Revoke all other sessions for this user so stolen tokens cannot persist
                    conn.execute("DELETE FROM sessions WHERE user_id = ? AND token != ?", (user["id"], user.get("token", "")))
                    return self._send_json(200, {"ok": True})

                m_start = re.fullmatch(r"/api/quizzes/(\d+)/start", path)
                if m_start:
                    user = self._require_user(conn)
                    if not user:
                        return
                    qz_id = int(m_start.group(1))
                    qz = conn.execute("SELECT * FROM quizzes WHERE id = ? AND is_published = 1", (qz_id,)).fetchone()
                    if not qz:
                        return self._send_json(404, {"error": "Quiz not found or not published."})
                    qz_dict = dict(qz)

                    existing_att = conn.execute(
                        "SELECT * FROM attempts WHERE quiz_id = ? AND user_id = ?",
                        (qz_id, user["id"]),
                    ).fetchone()
                    if existing_att and existing_att["status"] == "submitted":
                        return self._send_json(
                            409,
                            {"error": "You have already submitted this quiz.", "attempt_id": existing_att["id"]},
                        )

                    status = quiz_window_status(qz_dict)
                    if status == "upcoming":
                        return self._send_json(403, {"error": f"This quiz has not started yet. Scheduled start: {qz_dict['start_time']}"})
                    if status == "ended" and not existing_att:
                        return self._send_json(403, {"error": "This quiz window has already ended."})

                    q_rows = conn.execute(
                        "SELECT id, question_order, subject, question_type, prompt, image_url, options_json, marks, negative_marks FROM questions WHERE quiz_id = ? ORDER BY question_order ASC, id ASC",
                        (qz_id,),
                    ).fetchall()
                    if not q_rows:
                        return self._send_json(400, {"error": "This quiz has no questions yet."})

                    if existing_att:
                        att = dict(existing_att)
                    else:
                        now_iso = utcnow_iso()
                        cur = conn.execute(
                            """
                            INSERT INTO attempts (quiz_id, user_id, status, started_at)
                            VALUES (?, ?, 'in_progress', ?)
                            """,
                            (qz_id, user["id"], now_iso),
                        )
                        att = dict(conn.execute("SELECT * FROM attempts WHERE id = ?", (cur.lastrowid,)).fetchone())
                        for qr in q_rows:
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO attempt_answers (attempt_id, question_id, answer_json, time_spent_seconds, review_status)
                                VALUES (?, ?, 'null', 0, 'not_visited')
                                """,
                                (att["id"], qr["id"]),
                            )

                    saved_rows = conn.execute(
                        "SELECT question_id, answer_json, time_spent_seconds, review_status FROM attempt_answers WHERE attempt_id = ?",
                        (att["id"],),
                    ).fetchall()
                    saved_map = {r["question_id"]: dict(r) for r in saved_rows}

                    questions_out = []
                    for qr in q_rows:
                        sv = saved_map.get(qr["id"], {})
                        questions_out.append(
                            {
                                "id": qr["id"],
                                "question_order": qr["question_order"],
                                "subject": qr["subject"],
                                "question_type": qr["question_type"],
                                "prompt": qr["prompt"],
                                "image_url": qr["image_url"] or "",
                                "options": json.loads(qr["options_json"] or "[]"),
                                "marks": float(qr["marks"]),
                                "negative_marks": float(qr["negative_marks"]),
                                "saved_answer": json.loads(sv.get("answer_json") or "null"),
                                "time_spent_seconds": int(sv.get("time_spent_seconds") or 0),
                                "review_status": sv.get("review_status") or "not_visited",
                            }
                        )

                    # Compute remaining seconds based on started_at + duration_minutes
                    elapsed = int((datetime.now(timezone.utc) - parse_iso(att["started_at"])).total_seconds())
                    remaining = max(0, int(qz_dict["duration_minutes"]) * 60 - elapsed)

                    return self._send_json(
                        200,
                        {
                            "attempt": {
                                "id": att["id"],
                                "started_at": att["started_at"],
                                "remaining_seconds": remaining,
                            },
                            "quiz": {
                                "id": qz_dict["id"],
                                "title": qz_dict["title"],
                                "exam_type": qz_dict["exam_type"],
                                "duration_minutes": qz_dict["duration_minutes"],
                                "partial_marking": bool(qz_dict["partial_marking"]),
                            },
                            "questions": questions_out,
                        },
                    )

                m_save = re.fullmatch(r"/api/attempts/(\d+)/save", path)
                if m_save:
                    user = self._require_user(conn)
                    if not user:
                        return
                    att_id = int(m_save.group(1))
                    att = conn.execute("SELECT * FROM attempts WHERE id = ?", (att_id,)).fetchone()
                    if not att or att["user_id"] != user["id"]:
                        return self._send_json(404, {"error": "Attempt not found"})
                    if att["status"] != "in_progress":
                        return self._send_json(409, {"error": "Attempt already submitted"})

                    valid_qids = {
                        r["id"]
                        for r in conn.execute("SELECT id FROM questions WHERE quiz_id = ?", (att["quiz_id"],)).fetchall()
                    }
                    responses = data.get("responses", [])
                    for resp in responses:
                        qid = int(resp["question_id"])
                        if qid not in valid_qids:
                            return self._send_json(400, {"error": "Question does not belong to this quiz."})
                        ans_json = json.dumps(resp.get("answer"))
                        t_sec = max(0, int(resp.get("time_spent_seconds", 0) or 0))
                        rev_status = str(resp.get("review_status", "not_visited"))
                        conn.execute(
                            """
                            INSERT INTO attempt_answers (attempt_id, question_id, answer_json, time_spent_seconds, review_status)
                            VALUES (?, ?, ?, ?, ?)
                            ON CONFLICT(attempt_id, question_id) DO UPDATE SET
                                answer_json = excluded.answer_json,
                                time_spent_seconds = excluded.time_spent_seconds,
                                review_status = excluded.review_status
                            """,
                            (att_id, qid, ans_json, t_sec, rev_status),
                        )
                    return self._send_json(200, {"ok": True})

                m_sub = re.fullmatch(r"/api/attempts/(\d+)/submit", path)
                if m_sub:
                    user = self._require_user(conn)
                    if not user:
                        return
                    att_id = int(m_sub.group(1))
                    att = conn.execute("SELECT * FROM attempts WHERE id = ?", (att_id,)).fetchone()
                    if not att or att["user_id"] != user["id"]:
                        return self._send_json(404, {"error": "Attempt not found"})
                    if att["status"] == "submitted":
                        return self._submit_response(conn, att_id)

                    qz = conn.execute("SELECT * FROM quizzes WHERE id = ?", (att["quiz_id"],)).fetchone()
                    partial_marking = bool(qz["partial_marking"])
                    questions = conn.execute(
                        "SELECT * FROM questions WHERE quiz_id = ? ORDER BY question_order ASC, id ASC",
                        (att["quiz_id"],),
                    ).fetchall()

                    resp_map = {}
                    for r in data.get("responses", []):
                        resp_map[int(r["question_id"])] = r

                    existing_ans_rows = conn.execute(
                        "SELECT * FROM attempt_answers WHERE attempt_id = ?",
                        (att_id,),
                    ).fetchall()
                    existing_map = {r["question_id"]: dict(r) for r in existing_ans_rows}

                    total_score = 0.0
                    max_score = 0.0
                    correct_cnt = 0
                    partial_cnt = 0
                    wrong_cnt = 0
                    unattempted_cnt = 0
                    sum_q_time = 0

                    for q_row in questions:
                        q_dict = dict(q_row)
                        qid = q_dict["id"]
                        max_score += float(q_dict["marks"])

                        if qid in resp_map:
                            raw_ans = resp_map[qid].get("answer")
                            t_sec = max(0, int(resp_map[qid].get("time_spent_seconds", 0) or 0))
                            rev_status = str(resp_map[qid].get("review_status", "not_visited"))
                        elif qid in existing_map:
                            raw_ans = json.loads(existing_map[qid]["answer_json"] or "null")
                            t_sec = max(0, int(existing_map[qid]["time_spent_seconds"] or 0))
                            rev_status = existing_map[qid]["review_status"]
                        else:
                            raw_ans = None
                            t_sec = 0
                            rev_status = "not_visited"

                        sum_q_time += t_sec
                        graded = grade_question(q_dict, raw_ans, partial_marking=partial_marking)
                        total_score += graded["marks_awarded"]

                        if not graded["is_attempted"]:
                            unattempted_cnt += 1
                        elif graded["is_correct"]:
                            correct_cnt += 1
                        elif graded["is_partial"]:
                            partial_cnt += 1
                        else:
                            wrong_cnt += 1

                        conn.execute(
                            """
                            INSERT INTO attempt_answers (
                                attempt_id, question_id, answer_json, time_spent_seconds, review_status,
                                is_correct, is_partial, is_attempted, marks_awarded
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(attempt_id, question_id) DO UPDATE SET
                                answer_json = excluded.answer_json,
                                time_spent_seconds = excluded.time_spent_seconds,
                                review_status = excluded.review_status,
                                is_correct = excluded.is_correct,
                                is_partial = excluded.is_partial,
                                is_attempted = excluded.is_attempted,
                                marks_awarded = excluded.marks_awarded
                            """,
                            (
                                att_id,
                                qid,
                                json.dumps(graded["normalized_answer"]),
                                t_sec,
                                rev_status,
                                1 if graded["is_correct"] else 0,
                                1 if graded["is_partial"] else 0,
                                1 if graded["is_attempted"] else 0,
                                graded["marks_awarded"],
                            ),
                        )

                    attempted_total = correct_cnt + partial_cnt + wrong_cnt
                    accuracy = round((correct_cnt / attempted_total) * 100, 1) if attempted_total > 0 else 0.0
                    submitted_at = utcnow_iso()
                    req_total_time = int(data.get("total_time_seconds") or 0)
                    total_time = max(req_total_time, sum_q_time)

                    conn.execute(
                        """
                        UPDATE attempts SET
                            status = 'submitted',
                            submitted_at = ?,
                            total_time_seconds = ?,
                            score = ?,
                            max_score = ?,
                            correct_count = ?,
                            partial_count = ?,
                            wrong_count = ?,
                            unattempted_count = ?,
                            accuracy = ?
                        WHERE id = ?
                        """,
                        (
                            submitted_at,
                            total_time,
                            round(total_score, 2),
                            round(max_score, 2),
                            correct_cnt,
                            partial_cnt,
                            wrong_cnt,
                            unattempted_cnt,
                            accuracy,
                            att_id,
                        ),
                    )
                    return self._submit_response(conn, att_id)

                # Admin POST routes
                if path == "/api/admin/volunteers":
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    name = str(data.get("name", "")).strip()
                    email = str(data.get("email", "")).strip().lower()
                    password = str(data.get("password", ""))
                    if len(name) < 2 or len(name) > 100:
                        return self._send_json(400, {"error": "Full name must be between 2 and 100 characters."})
                    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email) or len(email) > 160:
                        return self._send_json(400, {"error": "Please enter a valid email address."})
                    if len(password) < 8 or not any(c.isupper() for c in password) or not any(c.isdigit() for c in password):
                        return self._send_json(400, {"error": "Password must be at least 8 characters and include an uppercase letter and a digit."})
                    if conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone():
                        return self._send_json(409, {"error": "An account with this email already exists."})
                    cur = conn.execute(
                        """
                        INSERT INTO users (name, email, password_hash, role, target_exam, roll_number, created_at)
                        VALUES (?, ?, ?, 'volunteer', 'NSS JEE Cell Volunteer', ?, ?)
                        """,
                        (name, email, hash_password(password), str(data.get("roll_number", "")).strip()[:40], utcnow_iso()),
                    )
                    return self._send_json(201, {"volunteer": {"id": cur.lastrowid, "name": name, "email": email}})

                m_vsub = re.fullmatch(r"/api/volunteer/quizzes/(\d+)/submit", path)
                if m_vsub:
                    vol = self._require_user(conn, role="volunteer")
                    if not vol:
                        return
                    qz_id = int(m_vsub.group(1))
                    qz = self._staff_quiz(conn, vol, qz_id)
                    if not qz:
                        return
                    if qz["paper_status"] != "draft":
                        return self._send_json(409, {"error": "Only draft papers can be submitted for review."})
                    if conn.execute("SELECT COUNT(*) FROM questions WHERE quiz_id = ?", (qz_id,)).fetchone()[0] == 0:
                        return self._send_json(400, {"error": "Add at least one question before submitting the paper for review."})
                    conn.execute(
                        "UPDATE quizzes SET paper_status = 'pending', submitted_at = ?, review_note = '' WHERE id = ?",
                        (utcnow_iso(), qz_id),
                    )
                    return self._send_json(200, {"ok": True, "paper_status": "pending"})

                m_vwd = re.fullmatch(r"/api/volunteer/quizzes/(\d+)/withdraw", path)
                if m_vwd:
                    vol = self._require_user(conn, role="volunteer")
                    if not vol:
                        return
                    qz_id = int(m_vwd.group(1))
                    qz = self._staff_quiz(conn, vol, qz_id)
                    if not qz:
                        return
                    if qz["paper_status"] != "pending":
                        return self._send_json(409, {"error": "Only papers waiting for review can be withdrawn."})
                    conn.execute("UPDATE quizzes SET paper_status = 'draft', submitted_at = NULL WHERE id = ?", (qz_id,))
                    return self._send_json(200, {"ok": True, "paper_status": "draft"})

                m_pub = re.fullmatch(r"/api/admin/quizzes/(\d+)/publish", path)
                if m_pub:
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    qz_id = int(m_pub.group(1))
                    qz = conn.execute("SELECT * FROM quizzes WHERE id = ?", (qz_id,)).fetchone()
                    if not qz:
                        return self._send_json(404, {"error": "Quiz not found"})
                    start_time = str(data.get("start_time", "")).strip()
                    end_time = str(data.get("end_time", "")).strip()
                    err = slot_error(start_time, end_time)
                    if err:
                        return self._send_json(400, {"error": err})
                    if parse_iso(end_time) <= datetime.now(timezone.utc):
                        return self._send_json(400, {"error": "The quiz slot must end in the future."})
                    if conn.execute("SELECT COUNT(*) FROM questions WHERE quiz_id = ?", (qz_id,)).fetchone()[0] == 0:
                        return self._send_json(400, {"error": "This paper has no questions yet."})
                    duration = max(1, int(data.get("duration_minutes") or qz["duration_minutes"]))
                    conn.execute(
                        """
                        UPDATE quizzes SET start_time = ?, end_time = ?, duration_minutes = ?,
                               is_published = 1, paper_status = 'published', review_note = ''
                        WHERE id = ?
                        """,
                        (start_time, end_time, duration, qz_id),
                    )
                    return self._send_json(200, {"ok": True, "paper_status": "published"})

                m_ret = re.fullmatch(r"/api/admin/quizzes/(\d+)/return", path)
                if m_ret:
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    qz_id = int(m_ret.group(1))
                    qz = conn.execute("SELECT * FROM quizzes WHERE id = ?", (qz_id,)).fetchone()
                    if not qz:
                        return self._send_json(404, {"error": "Quiz not found"})
                    if qz["paper_status"] != "pending":
                        return self._send_json(409, {"error": "Only papers awaiting review can be sent back."})
                    note = str(data.get("note", "")).strip()[:1000]
                    conn.execute("UPDATE quizzes SET paper_status = 'draft', review_note = ? WHERE id = ?", (note, qz_id))
                    return self._send_json(200, {"ok": True, "paper_status": "draft"})

                if path == "/api/admin/upload-image":
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    data_url = str(data.get("data_url", "")).strip()
                    m_img = re.match(r"^data:([a-zA-Z0-9.+/-]+);base64,(.+)$", data_url, re.DOTALL)
                    if not m_img:
                        return self._send_json(400, {"error": "Invalid image data URL."})
                    mime_type = m_img.group(1).lower()
                    if mime_type not in ALLOWED_IMAGE_MIMES:
                        return self._send_json(400, {"error": "Unsupported image format. Use PNG, JPG, GIF, WebP, or SVG."})
                    try:
                        raw_bytes = base64.b64decode(m_img.group(2), validate=True)
                    except Exception:
                        return self._send_json(400, {"error": "Invalid base64 image payload."})
                    if len(raw_bytes) == 0 or len(raw_bytes) > MAX_IMAGE_BYTES:
                        return self._send_json(400, {"error": "Image size must be between 1 byte and 5 MB."})

                    ext = ALLOWED_IMAGE_MIMES[mime_type]
                    uploads_dir = get_uploads_dir()
                    os.makedirs(uploads_dir, exist_ok=True)
                    fname = f"q_{secrets.token_hex(12)}.{ext}"
                    with open(os.path.join(uploads_dir, fname), "wb") as f:
                        f.write(raw_bytes)
                    return self._send_json(201, {"image_url": f"/uploads/{fname}"})

                if path == "/api/admin/quizzes":
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    title = str(data.get("title", "")).strip()
                    if not title:
                        return self._send_json(400, {"error": "Quiz title is required."})
                    if actor["role"] == "volunteer":
                        # Volunteers design papers only. The admin decides the quiz slot and publishes.
                        start_time, end_time, is_pub, paper_status = "", "", 0, "draft"
                    else:
                        start_time = str(data.get("start_time", "")).strip()
                        end_time = str(data.get("end_time", "")).strip()
                        err = slot_error(start_time, end_time)
                        if err:
                            return self._send_json(400, {"error": err})
                        is_pub = 1 if data.get("is_published", True) else 0
                        paper_status = "published" if is_pub else "draft"

                    cur = conn.execute(
                        """
                        INSERT INTO quizzes (title, description, exam_type, duration_minutes, start_time, end_time, partial_marking, is_published, created_by, created_at, paper_status)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            title,
                            str(data.get("description", "")).strip(),
                            str(data.get("exam_type", "JEE Main")).strip() or "JEE Main",
                            max(1, int(data.get("duration_minutes", 60) or 60)),
                            start_time,
                            end_time,
                            1 if data.get("partial_marking", True) else 0,
                            is_pub,
                            actor["id"],
                            utcnow_iso(),
                            paper_status,
                        ),
                    )
                    qz_row = dict(conn.execute("SELECT * FROM quizzes WHERE id = ?", (cur.lastrowid,)).fetchone())
                    return self._send_json(201, {"quiz": qz_row})

                m_add_q = re.fullmatch(r"/api/admin/quizzes/(\d+)/questions", path)
                if m_add_q:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qz_id = int(m_add_q.group(1))
                    if not self._staff_quiz(conn, actor, qz_id, edit=True):
                        return
                    max_order = conn.execute("SELECT COALESCE(MAX(question_order), 0) FROM questions WHERE quiz_id = ?", (qz_id,)).fetchone()[0]
                    try:
                        q_norm = validate_and_normalize_question(data, default_order=max_order + 1)
                    except ValueError as ve:
                        return self._send_json(400, {"error": str(ve)})

                    cur = conn.execute(
                        """
                        INSERT INTO questions (quiz_id, question_order, subject, question_type, prompt, image_url, options_json, correct_answer_json, tolerance, marks, negative_marks, explanation)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            qz_id,
                            q_norm["question_order"],
                            q_norm["subject"],
                            q_norm["question_type"],
                            q_norm["prompt"],
                            q_norm["image_url"],
                            q_norm["options_json"],
                            q_norm["correct_answer_json"],
                            q_norm["tolerance"],
                            q_norm["marks"],
                            q_norm["negative_marks"],
                            q_norm["explanation"],
                        ),
                    )
                    return self._send_json(201, {"question_id": cur.lastrowid})

                m_upload = re.fullmatch(r"/api/admin/quizzes/(\d+)/upload-paper", path)
                if m_upload:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qz_id = int(m_upload.group(1))
                    if not self._staff_quiz(conn, actor, qz_id, edit=True):
                        return

                    replace = bool(data.get("replace", False))
                    raw_questions = data.get("questions")
                    if raw_questions is None and isinstance(data.get("csv_text"), str):
                        raw_questions = parse_questions_from_csv(data["csv_text"])

                    if not isinstance(raw_questions, list) or len(raw_questions) == 0:
                        return self._send_json(400, {"error": "Paper upload requires at least one question."})

                    if replace:
                        conn.execute("DELETE FROM questions WHERE quiz_id = ?", (qz_id,))
                        base_order = 0
                    else:
                        base_order = conn.execute("SELECT COALESCE(MAX(question_order), 0) FROM questions WHERE quiz_id = ?", (qz_id,)).fetchone()[0]

                    inserted = 0
                    for idx, item in enumerate(raw_questions, start=1):
                        try:
                            q_norm = validate_and_normalize_question(item, default_order=base_order + idx)
                        except ValueError as ve:
                            return self._send_json(400, {"error": f"Question #{idx}: {ve}"})
                        conn.execute(
                            """
                            INSERT INTO questions (quiz_id, question_order, subject, question_type, prompt, image_url, options_json, correct_answer_json, tolerance, marks, negative_marks, explanation)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                qz_id,
                                base_order + idx,
                                q_norm["subject"],
                                q_norm["question_type"],
                                q_norm["prompt"],
                                q_norm["image_url"],
                                q_norm["options_json"],
                                q_norm["correct_answer_json"],
                                q_norm["tolerance"],
                                q_norm["marks"],
                                q_norm["negative_marks"],
                                q_norm["explanation"],
                            ),
                        )
                        inserted += 1

                    return self._send_json(201, {"inserted": inserted, "quiz_id": qz_id})

                return self._send_json(404, {"error": "Endpoint not found"})
        except Exception as exc:
            traceback.print_exc(); return self._send_json(500, {"error": "Internal server error. Please try again."})

    def do_PUT(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._csrf_guard():
            return
        try:
            data = self._read_json_body()
        except PayloadTooLargeError as pte:
            return self._send_json(413, {"error": str(pte)})
        except Exception:
            return self._send_json(400, {"error": "Invalid JSON body"})

        try:
            with db_session(get_db_path()) as conn:
                self._conn = conn
                m_qz = re.fullmatch(r"/api/admin/quizzes/(\d+)", path)
                if m_qz:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qz_id = int(m_qz.group(1))
                    existing = self._staff_quiz(conn, actor, qz_id, edit=True)
                    if not existing:
                        return
                    title = str(data.get("title", existing["title"])).strip()
                    if not title:
                        return self._send_json(400, {"error": "Quiz title is required."})
                    description = str(data.get("description", existing["description"])).strip()
                    exam_type = str(data.get("exam_type", existing["exam_type"])).strip()
                    duration = max(1, int(data.get("duration_minutes", existing["duration_minutes"])))
                    partial_marking = 1 if data.get("partial_marking", bool(existing["partial_marking"])) else 0

                    if actor["role"] == "volunteer":
                        # Volunteers cannot touch the schedule or publishing.
                        conn.execute(
                            "UPDATE quizzes SET title=?, description=?, exam_type=?, duration_minutes=?, partial_marking=? WHERE id=?",
                            (title, description, exam_type, duration, partial_marking, qz_id),
                        )
                        return self._send_json(200, {"ok": True})

                    start_time = str(data.get("start_time", existing["start_time"])).strip()
                    end_time = str(data.get("end_time", existing["end_time"])).strip()
                    is_published = bool(data.get("is_published", bool(existing["is_published"])))
                    if is_published or start_time or end_time:
                        err = slot_error(start_time, end_time)
                        if err:
                            return self._send_json(400, {"error": err})
                    if is_published:
                        paper_status = "published"
                    elif existing["paper_status"] == "published":
                        paper_status = "draft"
                    else:
                        paper_status = existing["paper_status"]

                    conn.execute(
                        """
                        UPDATE quizzes SET title=?, description=?, exam_type=?, duration_minutes=?,
                               start_time=?, end_time=?, partial_marking=?, is_published=?, paper_status=?
                        WHERE id=?
                        """,
                        (title, description, exam_type, duration, start_time, end_time, partial_marking, 1 if is_published else 0, paper_status, qz_id),
                    )
                    return self._send_json(200, {"ok": True})

                m_q = re.fullmatch(r"/api/admin/questions/(\d+)", path)
                if m_q:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qid = int(m_q.group(1))
                    existing = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
                    if not existing:
                        return self._send_json(404, {"error": "Question not found"})
                    if not self._staff_quiz(conn, actor, existing["quiz_id"], edit=True):
                        return
                    try:
                        q_norm = validate_and_normalize_question(data, default_order=existing["question_order"])
                    except ValueError as ve:
                        return self._send_json(400, {"error": str(ve)})
                    conn.execute(
                        """
                        UPDATE questions SET question_order=?, subject=?, question_type=?, prompt=?, image_url=?,
                               options_json=?, correct_answer_json=?, tolerance=?, marks=?, negative_marks=?, explanation=?
                        WHERE id=?
                        """,
                        (
                            q_norm["question_order"],
                            q_norm["subject"],
                            q_norm["question_type"],
                            q_norm["prompt"],
                            q_norm["image_url"],
                            q_norm["options_json"],
                            q_norm["correct_answer_json"],
                            q_norm["tolerance"],
                            q_norm["marks"],
                            q_norm["negative_marks"],
                            q_norm["explanation"],
                            qid,
                        ),
                    )
                    return self._send_json(200, {"ok": True})

                return self._send_json(404, {"error": "Endpoint not found"})
        except Exception as exc:
            traceback.print_exc(); return self._send_json(500, {"error": "Internal server error. Please try again."})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._csrf_guard():
            return

        try:
            with db_session(get_db_path()) as conn:
                self._conn = conn
                m_qz = re.fullmatch(r"/api/admin/quizzes/(\d+)", path)
                if m_qz:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qz_id = int(m_qz.group(1))
                    if not self._staff_quiz(conn, actor, qz_id, edit=True):
                        return
                    conn.execute("DELETE FROM quizzes WHERE id = ?", (qz_id,))
                    return self._send_json(200, {"ok": True})

                m_q = re.fullmatch(r"/api/admin/questions/(\d+)", path)
                if m_q:
                    actor = self._require_staff(conn)
                    if not actor:
                        return
                    qid = int(m_q.group(1))
                    existing = conn.execute("SELECT quiz_id FROM questions WHERE id = ?", (qid,)).fetchone()
                    if not existing:
                        return self._send_json(404, {"error": "Question not found"})
                    if not self._staff_quiz(conn, actor, existing["quiz_id"], edit=True):
                        return
                    conn.execute("DELETE FROM questions WHERE id = ?", (qid,))
                    return self._send_json(200, {"ok": True})

                m_vdel = re.fullmatch(r"/api/admin/volunteers/(\d+)", path)
                if m_vdel:
                    admin = self._require_user(conn, role="admin")
                    if not admin:
                        return
                    vid = int(m_vdel.group(1))
                    row = conn.execute("SELECT role FROM users WHERE id = ?", (vid,)).fetchone()
                    if not row or row["role"] != "volunteer":
                        return self._send_json(404, {"error": "Volunteer not found"})
                    # Their papers stay (created_by becomes NULL); their login sessions are removed.
                    conn.execute("DELETE FROM users WHERE id = ?", (vid,))
                    return self._send_json(200, {"ok": True})

                return self._send_json(404, {"error": "Endpoint not found"})
        except Exception as exc:
            traceback.print_exc(); return self._send_json(500, {"error": "Internal server error. Please try again."})


# ---------------------------------------------------------------------------
# Automatic housekeeping (runs at startup and every few hours)
# ---------------------------------------------------------------------------
CLEANUP_INTERVAL_S = 6 * 3600          # how often the cleanup runs
ORPHAN_IMAGE_MIN_AGE_S = 24 * 3600     # only delete unused images older than this


def run_cleanup() -> dict:
    """Remove leftovers that nothing uses any more. Never touches quizzes, questions,
    attempts, answers or users, and never deletes an image that a question still uses."""
    import time

    stats = {"expired_sessions": 0, "orphan_images": 0}

    # 1) Expired login sessions + the list of images that are still in use
    with db_session(get_db_path()) as conn:
        cur = conn.execute("DELETE FROM sessions WHERE expires_at < ?", (utcnow_iso(),))
        stats["expired_sessions"] = cur.rowcount
        used_images = {r[0] for r in conn.execute("SELECT image_url FROM questions WHERE image_url != ''")}

    # 2) Uploaded diagrams that no question uses (e.g. uploaded, then the question was deleted
    #    or replaced). The 24h age limit protects images that were just uploaded but not saved yet.
    uploads = get_uploads_dir()
    if os.path.isdir(uploads):
        cutoff = time.time() - ORPHAN_IMAGE_MIN_AGE_S
        for fname in os.listdir(uploads):
            if not re.fullmatch(r"q_[0-9a-f]{24}\.(png|jpg|gif|webp|svg)", fname):
                continue
            if f"/uploads/{fname}" in used_images:
                continue
            full = os.path.join(uploads, fname)
            try:
                if os.path.getmtime(full) < cutoff:
                    os.remove(full)
                    stats["orphan_images"] += 1
            except OSError:
                pass

    # 3) Old entries in the in-memory login/registration rate limiter
    now_mono = time.monotonic()
    with _rl_lock:
        window_start = now_mono - RATE_LIMIT_WINDOW_S
        for table in (_rl_attempts, _rl_reg_attempts):
            for ip in list(table):
                table[ip] = [t for t in table[ip] if t > window_start]
                if not table[ip]:
                    del table[ip]
        for ip in [ip for ip, until in _rl_lockouts.items() if until <= now_mono]:
            del _rl_lockouts[ip]

    # 4) Shrink the SQLite write-ahead log file (jee_portal.db-wal)
    try:
        conn = get_connection()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    except Exception:
        pass
    return stats


def _cleanup_loop():
    import time
    while True:
        try:
            st = run_cleanup()
            print(f"[cleanup] removed {st['expired_sessions']} expired sessions, {st['orphan_images']} unused images", flush=True)
        except Exception:
            traceback.print_exc()
        time.sleep(CLEANUP_INTERVAL_S)


def ensure_admin_exists(conn) -> None:
    """On a brand-new empty database, create the first admin so someone can log in.
    Does nothing if any user already exists. No demo data is created."""
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
        return
    email = os.environ.get("JEE_ADMIN_EMAIL", "admin@jeeportal.in").strip().lower()
    password = os.environ.get("JEE_ADMIN_PASSWORD", "").strip() or "Admin@123"
    if os.environ.get("JEE_ENV", "").lower() == "production" and not os.environ.get("JEE_ADMIN_PASSWORD"):
        print("[SECURITY WARNING] JEE_ADMIN_PASSWORD is not set; using the default admin password. Change it after first login!", flush=True)
    conn.execute(
        "INSERT INTO users (name, email, password_hash, role, target_exam, roll_number, created_at) VALUES (?, ?, ?, 'admin', 'Faculty / Exam Controller', 'ADMIN-01', ?)",
        ("Administrator", email, hash_password(password), utcnow_iso()),
    )
    print(f"[setup] Created first admin account: {email}", flush=True)


def run_server(port: int = 8080):
    init_db(get_db_path())
    with db_session(get_db_path()) as conn:
        ensure_admin_exists(conn)

    threading.Thread(target=_cleanup_loop, daemon=True).start()

    host = os.environ.get("HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, port), JEEHandler)
    print(f"JEE Exam Portal running at http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    run_server(port)
