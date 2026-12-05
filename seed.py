"""Database seeder for JEE Exam Portal with realistic JEE papers, students, and sample attempts."""

import json
import os
from datetime import datetime, timedelta, timezone

from auth import hash_password
from scoring import grade_question


def seed_initial_data(conn) -> None:
    """Populate initial admin, demo students, sample JEE quizzes, and sample attempts if empty."""
    existing_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if existing_users > 0:
        return

    now = datetime.now(timezone.utc).replace(microsecond=0)

    admin_email = os.environ.get("JEE_ADMIN_EMAIL", "admin@jeeportal.in").strip().lower()
    admin_password = os.environ.get("JEE_ADMIN_PASSWORD", "").strip()
    if not admin_password:
        admin_password = "Admin@123"
        if os.environ.get("JEE_ENV", "").lower() == "production":
            print(
                "[SECURITY WARNING] JEE_ADMIN_PASSWORD is not set; using default seeded password. "
                "Set JEE_ADMIN_PASSWORD or change it via /api/auth/change-password immediately!",
                flush=True,
            )

    # 1. Seed Admin and Demo Students
    users = [
        ("Dr. Vikram Sarabhai (Admin)", admin_email, hash_password(admin_password), "admin", "Faculty / Exam Controller", "ADMIN-01"),
        ("Aarav Sharma", "aarav@student.in", hash_password("Student@123"), "student", "JEE Advanced 2027", "JEE27-1042"),
        ("Priya Nair", "priya@student.in", hash_password("Student@123"), "student", "JEE Main & Advanced 2027", "JEE27-1089"),
        ("Rohan Verma", "rohan@student.in", hash_password("Student@123"), "student", "JEE Main 2027", "JEE27-1154"),
        ("Meera Iyer (Volunteer)", "volunteer@jeeportal.in", hash_password("Volunteer@123"), "volunteer", "NSS JEE Cell Volunteer", "VOL-01"),
    ]
    user_ids = {}
    for name, email, pw_hash, role, target, roll in users:
        cur = conn.execute(
            """
            INSERT INTO users (name, email, password_hash, role, target_exam, roll_number, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (name, email, pw_hash, role, target, roll, now.isoformat()),
        )
        user_ids[email] = cur.lastrowid

    admin_id = user_ids[admin_email]

    # 2. Seed Quizzes (2 Live + 2 Upcoming)
    quizzes = [
        {
            "key": "main_mock_1",
            "title": "JEE Main 2026 Full Mock Test — Paper 1",
            "description": "Balanced PCM mock paper featuring Single Correct MCQs, Multiple Correct MCQs, and Numerical Value questions with NTA-style per-question timing analysis.",
            "exam_type": "JEE Main + Adv Mix",
            "duration_minutes": 45,
            "start_time": (now - timedelta(hours=3)).isoformat(),
            "end_time": (now + timedelta(days=7)).isoformat(),
            "partial_marking": 1,
            "is_published": 1,
            "questions": [
                {
                    "subject": "Physics",
                    "question_type": "single",
                    "prompt": "A particle is projected vertically upwards with velocity v₀. At what height will its kinetic energy become one-third of its potential energy (taking reference potential energy as zero at the point of projection)?",
                    "options": [
                        {"id": "A", "text": "v₀² / (4g)"},
                        {"id": "B", "text": "3v₀² / (8g)"},
                        {"id": "C", "text": "v₀² / (2g)"},
                        {"id": "D", "text": "3v₀² / (4g)"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "Total energy E = ½mv₀². Given K = U/3, so E = K + U = 4U/3 = (4/3)mgh = ½mv₀² ⇒ h = 3v₀²/(8g).",
                },
                {
                    "subject": "Physics",
                    "question_type": "multiple",
                    "prompt": "A parallel plate capacitor of capacitance C is charged to potential V₀ and then disconnected from the battery. A dielectric slab of dielectric constant K > 1 is now completely inserted between the plates. Which of the following statements are CORRECT?",
                    "options": [
                        {"id": "A", "text": "The charge on the plates remains unchanged."},
                        {"id": "B", "text": "The potential difference between the plates decreases to V₀/K."},
                        {"id": "C", "text": "The electrostatic energy stored increases by a factor of K."},
                        {"id": "D", "text": "The electric field inside the dielectric decreases by a factor of K."},
                    ],
                    "correct": ["A", "B", "D"],
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 2.0,
                    "explanation": "Since the battery is disconnected, charge Q remains constant (A). C' = KC, so V' = Q/C' = V₀/K (B), E' = V'/d = E₀/K (D), and U' = Q²/(2KC) = U₀/K (decreases, so C is wrong).",
                },
                {
                    "subject": "Physics",
                    "question_type": "numerical",
                    "prompt": "Two resistors of 6 Ω and 3 Ω are connected in parallel, and this combination is connected in series with a 2 Ω resistor across a 12 V ideal battery. Find the total current (in Amperes) drawn from the battery.",
                    "options": [],
                    "correct": 3,
                    "tolerance": 0.01,
                    "marks": 4.0,
                    "negative_marks": 0.0,
                    "explanation": "R_parallel = (6 × 3)/(6 + 3) = 2 Ω. Total resistance R_total = 2 + 2 = 4 Ω. Current I = V / R_total = 12 / 4 = 3 A.",
                },
                {
                    "subject": "Physics",
                    "question_type": "single",
                    "prompt": "In Young's double-slit experiment using monochromatic light of wavelength λ, the intensity at a point on the screen where path difference is λ is K units. What is the intensity at a point where path difference is λ/3?",
                    "options": [
                        {"id": "A", "text": "K / 2"},
                        {"id": "B", "text": "K / 4"},
                        {"id": "C", "text": "3K / 4"},
                        {"id": "D", "text": "K"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "I = I_max cos²(φ/2). For Δx = λ, φ = 2π ⇒ I = I_max = K. For Δx = λ/3, φ = 2π/3 ⇒ cos²(π/3) = 1/4, so I = K/4.",
                },
                {
                    "subject": "Chemistry",
                    "question_type": "single",
                    "prompt": "Which of the following species has a square planar geometry and is diamagnetic?",
                    "options": [
                        {"id": "A", "text": "[NiCl₄]²⁻"},
                        {"id": "B", "text": "[Ni(CN)₄]²⁻"},
                        {"id": "C", "text": "[Fe(CN)₆]³⁻"},
                        {"id": "D", "text": "[CoF₆]³⁻"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "In [Ni(CN)₄]²⁻, Ni²⁺ (d⁸) pairs up under strong field CN⁻ ligands, resulting in dsp² hybridization (square planar) and zero unpaired electrons (diamagnetic).",
                },
                {
                    "subject": "Chemistry",
                    "question_type": "multiple",
                    "prompt": "For an ideal gas undergoing a reversible isothermal expansion from volume V₁ to V₂ (V₂ > V₁), which of the following thermodynamic relations are TRUE?",
                    "options": [
                        {"id": "A", "text": "ΔU = 0"},
                        {"id": "B", "text": "ΔH = 0"},
                        {"id": "C", "text": "q = -w > 0"},
                        {"id": "D", "text": "ΔS_system < 0"},
                    ],
                    "correct": ["A", "B", "C"],
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 2.0,
                    "explanation": "For an ideal gas at constant T, ΔU = 0 and ΔH = 0. Since expansion occurs, w < 0 and q = -w > 0. Entropy increases (ΔS = nR ln(V₂/V₁) > 0), so D is false.",
                },
                {
                    "subject": "Chemistry",
                    "question_type": "numerical",
                    "prompt": "Calculate the pH of a 0.005 M aqueous solution of Ba(OH)₂ at 298 K assuming complete dissociation (log₁₀ 1 = 0, K_w = 10⁻¹⁴).",
                    "options": [],
                    "correct": 12,
                    "tolerance": 0.05,
                    "marks": 4.0,
                    "negative_marks": 0.0,
                    "explanation": "Ba(OH)₂ dissociates to give 2 OH⁻ ions, so [OH⁻] = 2 × 0.005 = 0.01 M = 10⁻² M. pOH = 2 ⇒ pH = 14 - 2 = 12.",
                },
                {
                    "subject": "Chemistry",
                    "question_type": "single",
                    "prompt": "The correct decreasing order of basicity in aqueous solution among methylamine (CH₃NH₂), dimethylamine ((CH₃)₂NH), trimethylamine ((CH₃)₃N), and ammonia (NH₃) is:",
                    "options": [
                        {"id": "A", "text": "(CH₃)₃N > (CH₃)₂NH > CH₃NH₂ > NH₃"},
                        {"id": "B", "text": "(CH₃)₂NH > CH₃NH₂ > (CH₃)₃N > NH₃"},
                        {"id": "C", "text": "CH₃NH₂ > (CH₃)₂NH > (CH₃)₃N > NH₃"},
                        {"id": "D", "text": "(CH₃)₂NH > (CH₃)₃N > CH₃NH₂ > NH₃"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "Due to the combined inductive, solvation, and steric effects in aqueous medium, methyl-substituted amines follow 2° > 1° > 3° > NH₃.",
                },
                {
                    "subject": "Mathematics",
                    "question_type": "single",
                    "prompt": "If α and β are the roots of x² - 5x + 3 = 0, what is the value of α³ + β³?",
                    "options": [
                        {"id": "A", "text": "80"},
                        {"id": "B", "text": "95"},
                        {"id": "C", "text": "110"},
                        {"id": "D", "text": "125"},
                    ],
                    "correct": "A",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "α + β = 5 and αβ = 3. α³ + β³ = (α + β)³ - 3αβ(α + β) = 125 - 3(3)(5) = 125 - 45 = 80.",
                },
                {
                    "subject": "Mathematics",
                    "question_type": "multiple",
                    "prompt": "Let f(x) = x³ - 3x + 1 for x ∈ ℝ. Which of the following statements are CORRECT?",
                    "options": [
                        {"id": "A", "text": "f(x) has a local maximum at x = -1."},
                        {"id": "B", "text": "f(x) has a local minimum at x = 1."},
                        {"id": "C", "text": "f(x) = 0 has three distinct real roots."},
                        {"id": "D", "text": "f(x) is strictly increasing on (-1, 1)."},
                    ],
                    "correct": ["A", "B", "C"],
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 2.0,
                    "explanation": "f'(x) = 3(x² - 1). f' changes + to - at x = -1 (local max f(-1) = 3 > 0) and - to + at x = 1 (local min f(1) = -1 < 0). Since local max > 0 and local min < 0, f(x)=0 has 3 distinct real roots.",
                },
                {
                    "subject": "Mathematics",
                    "question_type": "numerical",
                    "prompt": "Evaluate the definite integral ∫₀^(π/2) [ sin(x) / (sin(x) + cos(x)) ] dx. Express your answer as a decimal.",
                    "options": [],
                    "correct": 0.785,
                    "tolerance": 0.02,
                    "marks": 4.0,
                    "negative_marks": 0.0,
                    "explanation": "Using King's property ∫₀ᵃ f(x)dx = ∫₀ᵃ f(a-x)dx, 2I = ∫₀^(π/2) 1 dx = π/2 ⇒ I = π/4 ≈ 0.7854.",
                },
                {
                    "subject": "Mathematics",
                    "question_type": "single",
                    "prompt": "What is the number of 4-digit numbers greater than 5000 that can be formed using the digits {1, 3, 5, 7, 9} without repetition?",
                    "options": [
                        {"id": "A", "text": "48"},
                        {"id": "B", "text": "72"},
                        {"id": "C", "text": "96"},
                        {"id": "D", "text": "120"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "Thousands place can be {5, 7, 9} (3 choices). Remaining 3 places can be filled from remaining 4 digits in 4 × 3 × 2 = 24 ways. Total = 3 × 24 = 72.",
                },
            ],
        },
        {
            "key": "adv_sprint",
            "title": "JEE Advanced Physics & Calculus Sprint",
            "description": "High-yield JEE Advanced pattern test with Multiple Correct (partial marking) and Numerical Integer questions.",
            "exam_type": "JEE Advanced",
            "duration_minutes": 30,
            "start_time": (now - timedelta(hours=1)).isoformat(),
            "end_time": (now + timedelta(days=5)).isoformat(),
            "partial_marking": 1,
            "is_published": 1,
            "questions": [
                {
                    "subject": "Physics",
                    "question_type": "multiple",
                    "prompt": "A solid sphere of mass M and radius R rolls without slipping down an inclined plane of inclination θ. Which statements are TRUE?",
                    "options": [
                        {"id": "A", "text": "The friction force acting on the sphere is static in nature."},
                        {"id": "B", "text": "The acceleration of the center of mass is (5/7) g sinθ."},
                        {"id": "C", "text": "Work done by friction on the sphere is zero."},
                        {"id": "D", "text": "Rotational kinetic energy equals translational kinetic energy."},
                    ],
                    "correct": ["A", "B", "C"],
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 2.0,
                    "explanation": "For pure rolling, contact point is at rest so friction is static (A) and does zero net work (C). a = g sinθ / (1 + 2/5) = (5/7)g sinθ (B). K_rot / K_trans = 2/5 ≠ 1.",
                },
                {
                    "subject": "Mathematics",
                    "question_type": "numerical",
                    "prompt": "Find the area bounded by the parabola y = x² and the line y = 4 (in square units, rounded to 2 decimals).",
                    "options": [],
                    "correct": 10.67,
                    "tolerance": 0.05,
                    "marks": 4.0,
                    "negative_marks": 0.0,
                    "explanation": "Area = 2 ∫₀² (4 - x²) dx = 2 [4x - x³/3]₀² = 2 (8 - 8/3) = 32/3 ≈ 10.67.",
                },
                {
                    "subject": "Chemistry",
                    "question_type": "single",
                    "prompt": "For a first-order reaction, the time required for 75% completion is how many times the half-life (t₁/₂)?",
                    "options": [
                        {"id": "A", "text": "1.5"},
                        {"id": "B", "text": "2.0"},
                        {"id": "C", "text": "3.0"},
                        {"id": "D", "text": "4.0"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "75% completion leaves 25% = (1/2)² of reactant, which takes exactly 2 half-lives.",
                },
                {
                    "subject": "Physics",
                    "question_type": "numerical",
                    "prompt": "A projectile is fired at 45° with speed 20√2 m/s (g = 10 m/s²). Find the maximum height reached in meters.",
                    "options": [],
                    "correct": 20,
                    "tolerance": 0.01,
                    "marks": 4.0,
                    "negative_marks": 0.0,
                    "explanation": "u_y = u sin45° = 20 m/s. H_max = u_y² / (2g) = 400 / 20 = 20 m.",
                },
            ],
        },
        {
            "key": "upcoming_grand",
            "title": "All India JEE Grand Test — Series 2",
            "description": "Scheduled full-syllabus competitive test with All-India percentile ranking. Review syllabus before window opens.",
            "exam_type": "JEE Main",
            "duration_minutes": 180,
            "start_time": (now + timedelta(hours=4)).isoformat(),
            "end_time": (now + timedelta(days=2)).isoformat(),
            "partial_marking": 0,
            "is_published": 1,
            "questions": [
                {
                    "subject": "Physics",
                    "question_type": "single",
                    "prompt": "Dimensional formula of Planck's constant is identical to that of:",
                    "options": [
                        {"id": "A", "text": "Linear momentum"},
                        {"id": "B", "text": "Angular momentum"},
                        {"id": "C", "text": "Torque"},
                        {"id": "D", "text": "Power"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "Both h and angular momentum L have dimensions [ML²T⁻¹].",
                },
                {
                    "subject": "Mathematics",
                    "question_type": "numerical",
                    "prompt": "Find the determinant of the 2×2 matrix [[5, 3], [2, 4]].",
                    "options": [],
                    "correct": 14,
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 0.0,
                    "explanation": "det = 5×4 - 3×2 = 20 - 6 = 14.",
                },
            ],
        },
        {
            "key": "upcoming_org_calc",
            "title": "Organic Chemistry & Differential Equations Test",
            "description": "Focused weekend assessment covering Reaction Mechanisms, Stereochemistry, and ODEs.",
            "exam_type": "Chapter Test",
            "duration_minutes": 60,
            "start_time": (now + timedelta(days=2, hours=5)).isoformat(),
            "end_time": (now + timedelta(days=4)).isoformat(),
            "partial_marking": 1,
            "is_published": 1,
            "questions": [
                {
                    "subject": "Chemistry",
                    "question_type": "single",
                    "prompt": "Which intermediate is formed in an SN1 solvolysis of tert-butyl bromide?",
                    "options": [
                        {"id": "A", "text": "Carbanion"},
                        {"id": "B", "text": "Carbocation"},
                        {"id": "C", "text": "Free radical"},
                        {"id": "D", "text": "Carbene"},
                    ],
                    "correct": "B",
                    "tolerance": 0.0,
                    "marks": 4.0,
                    "negative_marks": 1.0,
                    "explanation": "SN1 proceeds via a planar carbocation intermediate.",
                }
            ],
        },
    ]

    quiz_id_map = {}
    quiz_questions_map = {}
    for qz in quizzes:
        cur = conn.execute(
            """
            INSERT INTO quizzes (title, description, exam_type, duration_minutes, start_time, end_time, partial_marking, is_published, created_by, created_at, paper_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                qz["title"],
                qz["description"],
                qz["exam_type"],
                qz["duration_minutes"],
                qz["start_time"],
                qz["end_time"],
                qz["partial_marking"],
                qz["is_published"],
                admin_id,
                now.isoformat(),
                "published" if qz["is_published"] else "draft",
            ),
        )
        qz_id = cur.lastrowid
        quiz_id_map[qz["key"]] = qz_id
        quiz_questions_map[qz["key"]] = []

        for idx, q in enumerate(qz["questions"], start=1):
            q_cur = conn.execute(
                """
                INSERT INTO questions (quiz_id, question_order, subject, question_type, prompt, options_json, correct_answer_json, tolerance, marks, negative_marks, explanation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    qz_id,
                    idx,
                    q["subject"],
                    q["question_type"],
                    q["prompt"],
                    json.dumps(q["options"]),
                    json.dumps(q["correct"]),
                    q["tolerance"],
                    q["marks"],
                    q["negative_marks"],
                    q["explanation"],
                ),
            )
            q_row = dict(q)
            q_row["id"] = q_cur.lastrowid
            q_row["correct_answer_json"] = json.dumps(q["correct"])
            quiz_questions_map[qz["key"]].append(q_row)

    # 3. Seed Realistic Past Attempts for Demo Students on Quiz 1 (so Leaderboard & Admin Results are populated)
    q1_id = quiz_id_map["main_mock_1"]
    q1_questions = quiz_questions_map["main_mock_1"]

    sample_submissions = [
        {
            "email": "aarav@student.in",
            "offset_mins": 95,
            "answers": [
                ("B", 48),
                (["A", "B", "D"], 76),
                (3, 42),
                ("B", 55),
                ("B", 38),
                (["A", "B"], 84),  # partial
                (12, 50),
                ("B", 32),
                ("A", 45),
                (["A", "B", "C"], 92),
                (0.79, 68),
                ("B", 61),
            ],
        },
        {
            "email": "priya@student.in",
            "offset_mins": 70,
            "answers": [
                ("B", 62),
                (["A", "B", "C"], 95),  # wrong because C included
                (3, 51),
                ("C", 74),  # wrong
                ("B", 29),
                (["A", "B", "C"], 65),
                (12, 44),
                ("B", 40),
                ("A", 53),
                (["A", "B", "C"], 108),
                (0.785, 81),
                ("B", 58),
            ],
        },
        {
            "email": "rohan@student.in",
            "offset_mins": 45,
            "answers": [
                ("A", 70),  # wrong
                (["A", "D"], 88),  # partial
                (3, 60),
                (None, 22),  # unattempted
                ("B", 45),
                (["A", "C"], 90),  # partial
                (11.5, 65),  # wrong
                ("D", 50),  # wrong
                ("A", 64),
                (["A", "B"], 110),  # partial
                (None, 30),  # unattempted
                ("B", 72),
            ],
        },
    ]

    for sub in sample_submissions:
        uid = user_ids[sub["email"]]
        total_time = sum(t for _, t in sub["answers"])
        submitted_at = (now - timedelta(minutes=sub["offset_mins"])).isoformat()
        started_at = (now - timedelta(minutes=sub["offset_mins"]) - timedelta(seconds=total_time)).isoformat()

        total_score = 0.0
        max_score = sum(float(q["marks"]) for q in q1_questions)
        correct_cnt = 0
        partial_cnt = 0
        wrong_cnt = 0
        unattempted_cnt = 0
        graded_rows = []

        for q_obj, (ans_val, t_sec) in zip(q1_questions, sub["answers"]):
            res = grade_question(q_obj, ans_val, partial_marking=True)
            total_score += res["marks_awarded"]
            if not res["is_attempted"]:
                unattempted_cnt += 1
                rev_status = "not_answered"
            elif res["is_correct"]:
                correct_cnt += 1
                rev_status = "answered"
            elif res["is_partial"]:
                partial_cnt += 1
                rev_status = "answered"
            else:
                wrong_cnt += 1
                rev_status = "answered"
            graded_rows.append((q_obj["id"], res, t_sec, rev_status))

        attempted_total = correct_cnt + partial_cnt + wrong_cnt
        accuracy = round((correct_cnt / attempted_total) * 100, 1) if attempted_total > 0 else 0.0

        att_cur = conn.execute(
            """
            INSERT INTO attempts (
                quiz_id, user_id, status, started_at, submitted_at, total_time_seconds,
                score, max_score, correct_count, partial_count, wrong_count, unattempted_count, accuracy
            ) VALUES (?, ?, 'submitted', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                q1_id,
                uid,
                started_at,
                submitted_at,
                total_time,
                round(total_score, 2),
                round(max_score, 2),
                correct_cnt,
                partial_cnt,
                wrong_cnt,
                unattempted_cnt,
                accuracy,
            ),
        )
        att_id = att_cur.lastrowid

        for q_id, res, t_sec, rev_status in graded_rows:
            conn.execute(
                """
                INSERT INTO attempt_answers (
                    attempt_id, question_id, answer_json, time_spent_seconds, review_status,
                    is_correct, is_partial, is_attempted, marks_awarded
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    att_id,
                    q_id,
                    json.dumps(res["normalized_answer"]),
                    t_sec,
                    rev_status,
                    1 if res["is_correct"] else 0,
                    1 if res["is_partial"] else 0,
                    1 if res["is_attempted"] else 0,
                    res["marks_awarded"],
                ),
            )
