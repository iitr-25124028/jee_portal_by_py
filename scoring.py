"""Grading engine and ranking calculations for JEE question types."""

import json
from typing import Any


def normalize_option_list(val: Any) -> list[str]:
    if val is None or val == "":
        return []
    if isinstance(val, list):
        items = [str(x).strip().upper() for x in val if str(x).strip() != ""]
        return sorted(set(items))
    if isinstance(val, str):
        stripped = val.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return sorted({str(x).strip().upper() for x in parsed if str(x).strip() != ""})
            except Exception:
                pass
        parts = [p.strip().upper() for p in stripped.split(",") if p.strip()]
        return sorted(set(parts))
    return [str(val).strip().upper()]


def parse_numerical_value(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None
    return None


def grade_question(question: dict, submitted_answer: Any, partial_marking: bool = True) -> dict:
    """
    Grade a single question response.

    Returns dict:
        is_attempted: bool
        is_correct: bool
        is_partial: bool
        marks_awarded: float
        normalized_answer: Any
    """
    qtype = question["question_type"]
    marks = float(question.get("marks", 4.0))
    neg = float(question.get("negative_marks", 1.0))
    correct_raw = json.loads(question["correct_answer_json"]) if isinstance(question.get("correct_answer_json"), str) else question["correct_answer_json"]

    if qtype == "single":
        selected = ""
        if isinstance(submitted_answer, list):
            selected = str(submitted_answer[0]).strip().upper() if submitted_answer else ""
        elif submitted_answer is not None:
            selected = str(submitted_answer).strip().upper()

        if not selected:
            return {
                "is_attempted": False,
                "is_correct": False,
                "is_partial": False,
                "marks_awarded": 0.0,
                "normalized_answer": None,
            }

        expected = str(correct_raw).strip().upper()
        if selected == expected:
            return {
                "is_attempted": True,
                "is_correct": True,
                "is_partial": False,
                "marks_awarded": round(marks, 2),
                "normalized_answer": selected,
            }
        return {
            "is_attempted": True,
            "is_correct": False,
            "is_partial": False,
            "marks_awarded": round(-neg, 2),
            "normalized_answer": selected,
        }

    if qtype == "multiple":
        selected_set = set(normalize_option_list(submitted_answer))
        expected_set = set(normalize_option_list(correct_raw))

        if not selected_set:
            return {
                "is_attempted": False,
                "is_correct": False,
                "is_partial": False,
                "marks_awarded": 0.0,
                "normalized_answer": [],
            }

        if selected_set == expected_set:
            return {
                "is_attempted": True,
                "is_correct": True,
                "is_partial": False,
                "marks_awarded": round(marks, 2),
                "normalized_answer": sorted(selected_set),
            }

        # Any incorrect option chosen -> negative marks
        has_wrong = len(selected_set - expected_set) > 0
        if has_wrong or not partial_marking:
            return {
                "is_attempted": True,
                "is_correct": False,
                "is_partial": False,
                "marks_awarded": round(-neg, 2),
                "normalized_answer": sorted(selected_set),
            }

        # JEE Advanced style partial marking: subset of correct options with no wrong options
        if len(expected_set) > 0:
            if marks == 4.0 and len(expected_set) >= 3:
                unit = 1.0
            else:
                unit = marks / len(expected_set)
            awarded = min(marks, round(len(selected_set) * unit, 2))
        else:
            awarded = 0.0
        return {
            "is_attempted": True,
            "is_correct": False,
            "is_partial": True,
            "marks_awarded": awarded,
            "normalized_answer": sorted(selected_set),
        }

    if qtype == "numerical":
        num_val = parse_numerical_value(submitted_answer)
        if num_val is None:
            return {
                "is_attempted": False,
                "is_correct": False,
                "is_partial": False,
                "marks_awarded": 0.0,
                "normalized_answer": None,
            }

        expected_num = parse_numerical_value(correct_raw)
        tolerance = float(question.get("tolerance", 0.0) or 0.0)
        if expected_num is not None and abs(num_val - expected_num) <= tolerance + 1e-9:
            return {
                "is_attempted": True,
                "is_correct": True,
                "is_partial": False,
                "marks_awarded": round(marks, 2),
                "normalized_answer": num_val,
            }
        return {
            "is_attempted": True,
            "is_correct": False,
            "is_partial": False,
            "marks_awarded": round(-neg, 2),
            "normalized_answer": num_val,
        }

    raise ValueError(f"Unsupported question type: {qtype}")


def compute_quiz_rankings(conn, quiz_id: int) -> list[dict]:
    """
    Compute competition rankings for all submitted attempts of a quiz.
    Ordered by score DESC, accuracy DESC, total_time_seconds ASC, submitted_at ASC.
    """
    rows = conn.execute(
        """
        SELECT
            a.id AS attempt_id,
            a.quiz_id,
            a.user_id,
            u.name AS student_name,
            u.email AS student_email,
            u.roll_number,
            u.target_exam,
            a.score,
            a.max_score,
            a.correct_count,
            a.partial_count,
            a.wrong_count,
            a.unattempted_count,
            a.accuracy,
            a.total_time_seconds,
            a.started_at,
            a.submitted_at
        FROM attempts a
        JOIN users u ON u.id = a.user_id
        WHERE a.quiz_id = ? AND a.status = 'submitted'
        ORDER BY a.score DESC, a.accuracy DESC, a.total_time_seconds ASC, a.submitted_at ASC
        """,
        (quiz_id,),
    ).fetchall()

    total_candidates = len(rows)
    rankings: list[dict] = []
    prev_key = None
    current_rank = 0

    for idx, r in enumerate(rows, start=1):
        item = dict(r)
        tie_key = (round(float(item["score"]), 2), round(float(item["accuracy"]), 2), int(item["total_time_seconds"]))
        if tie_key != prev_key:
            current_rank = idx
            prev_key = tie_key
        item["rank"] = current_rank
        item["total_candidates"] = total_candidates
        if total_candidates > 0:
            item["percentile"] = round(((total_candidates - current_rank + 1) / total_candidates) * 100, 1)
        else:
            item["percentile"] = 0.0
        rankings.append(item)

    return rankings
