
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash
)
import sqlite3
import os
import uuid
import shutil
from datetime import datetime
from functools import wraps
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = "civicfix-secret-key-change-this"

DATABASE = "civicfix.db"

UPLOAD_FOLDER = "static/uploads"
CAMERA_FOLDER = "static/camera_uploads"

IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
CAMERA_EXTENSIONS = IMAGE_EXTENSIONS | {
    "mp4", "mov", "avi", "webm"
}

app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(CAMERA_FOLDER, exist_ok=True)


# ---------------- DATABASE ----------------

def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with get_db() as db:

        db.execute("""
            CREATE TABLE IF NOT EXISTS complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                problem_type TEXT NOT NULL,
                location TEXT NOT NULL,
                description TEXT NOT NULL,
                photo TEXT,
                status TEXT DEFAULT 'Pending',
                after_photo TEXT,
                completed_at TEXT,
                repeat_issue INTEGER DEFAULT 0,
                reappeared INTEGER DEFAULT 0,
                latitude REAL,
                longitude REAL
            )
        """)

        existing = {
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(complaints)"
            ).fetchall()
        }

        extra_columns = {
            "after_photo": "TEXT",
            "completed_at": "TEXT",
            "repeat_issue": "INTEGER DEFAULT 0",
            "reappeared": "INTEGER DEFAULT 0",
            "latitude": "REAL",
            "longitude": "REAL"
        }

        for column, definition in extra_columns.items():
            if column not in existing:
                db.execute(
                    f"ALTER TABLE complaints ADD COLUMN {column} {definition}"
                )

        db.execute("""
            CREATE TABLE IF NOT EXISTS camera_detections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                camera_id TEXT NOT NULL,
                location TEXT NOT NULL,
                issue_type TEXT NOT NULL,
                description TEXT,
                media_file TEXT NOT NULL,
                media_type TEXT NOT NULL,
                latitude REAL,
                longitude REAL,
                status TEXT DEFAULT 'Awaiting Review',
                created_at TEXT NOT NULL
            )
        """)


# ---------------- FILE UPLOAD ----------------

def save_file(file, folder, allowed_extensions):

    if not file or not file.filename:
        return None

    original_name = secure_filename(file.filename)

    if "." not in original_name:
        return None

    extension = original_name.rsplit(".", 1)[1].lower()

    if extension not in allowed_extensions:
        return None

    unique_name = f"{uuid.uuid4().hex}_{original_name}"

    file.save(os.path.join(folder, unique_name))

    return unique_name


# ---------------- ADMIN LOGIN ----------------

def admin_required(function):

    @wraps(function)
    def wrapper(*args, **kwargs):

        if not session.get("admin_logged_in"):
            flash("Please login as administrator.")
            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return wrapper


# ---------------- MONITORING ----------------

def get_monitoring_status(completed_at, reappeared):

    if reappeared:
        return "Problem Reappeared"

    if not completed_at:
        return "Not Started"

    try:
        completed = datetime.fromisoformat(completed_at)

        elapsed = (datetime.now() - completed).days
        remaining = 7 - elapsed

        if remaining > 0:
            return f"Monitoring: {remaining} day(s) remaining"

        return "7-Day Period Completed"

    except (ValueError, TypeError):
        return "Not Started"


def get_all_complaints():

    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM complaints ORDER BY id DESC"
        ).fetchall()

    complaints = []

    for row in rows:

        item = dict(row)

        item["monitoring_status"] = get_monitoring_status(
            item["completed_at"],
            item["reappeared"]
        )

        complaints.append(item)

    return complaints


def get_camera_detections():

    with get_db() as db:
        rows = db.execute("""
            SELECT * FROM camera_detections
            ORDER BY id DESC
        """).fetchall()

    return [dict(row) for row in rows]


def get_repeat_summary():

    complaints = get_all_complaints()
    groups = {}

    for item in complaints:

        key = (
            item["problem_type"].strip().lower(),
            item["location"].strip().lower()
        )

        if key not in groups:

            groups[key] = {
                "problem_type": item["problem_type"],
                "location": item["location"],
                "total": 0,
                "complaint_ids": []
            }

        groups[key]["total"] += 1
        groups[key]["complaint_ids"].append(item["id"])

    return [
        value for value in groups.values()
        if value["total"] > 1
    ]


# ---------------- HOME PAGE ----------------

@app.route("/")
def home():

    return render_template("index.html")


# ---------------- CITIZEN DASHBOARD ----------------

@app.route("/citizen")
def citizen():

    return render_template(
        "citizen.html",
        complaints=get_all_complaints()
    )


@app.route("/report")
def report():

    return render_template("report.html")


@app.route("/submit", methods=["POST"])
def submit():

    problem_type = request.form.get(
        "problem_type", ""
    ).strip()

    location = request.form.get(
        "location", ""
    ).strip()

    description = request.form.get(
        "description", ""
    ).strip()

    latitude = request.form.get("latitude") or None
    longitude = request.form.get("longitude") or None

    if not problem_type or not location or not description:

        flash("Please fill in all required fields.")
        return redirect(url_for("citizen"))

    photo = save_file(
        request.files.get("photo"),
        UPLOAD_FOLDER,
        IMAGE_EXTENSIONS
    )

    with get_db() as db:

        previous = db.execute("""
            SELECT id FROM complaints
            WHERE LOWER(TRIM(problem_type)) = LOWER(TRIM(?))
            AND LOWER(TRIM(location)) = LOWER(TRIM(?))
        """, (problem_type, location)).fetchone()

        db.execute("""
            INSERT INTO complaints (
                problem_type,
                location,
                description,
                photo,
                repeat_issue,
                latitude,
                longitude
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            problem_type,
            location,
            description,
            photo,
            1 if previous else 0,
            latitude,
            longitude
        ))

    flash("Complaint submitted successfully!")

    return redirect(url_for("citizen"))


@app.route("/complaints")
def complaints():

    return render_template(
        "complaints.html",
        complaints=get_all_complaints()
    )


# ---------------- LOGIN ----------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if session.get("admin_logged_in"):
        return redirect(url_for("admin"))

    if request.method == "POST":

        username = request.form.get("username", "")
        password = request.form.get("password", "")

        if username == "admin" and password == "civicfix123":

            session["admin_logged_in"] = True

            flash("Login successful!")

            return redirect(url_for("admin"))

        flash("Invalid username or password.")

    return render_template("login.html")


@app.route("/logout")
def logout():

    session.pop("admin_logged_in", None)

    return redirect(url_for("home"))


# ---------------- ADMIN DASHBOARD ----------------

@app.route("/admin")
@admin_required
def admin():

    complaints = get_all_complaints()

    problem_summary = {}

    for item in complaints:

        category = item["problem_type"]

        problem_summary[category] = (
            problem_summary.get(category, 0) + 1
        )

    return render_template(
        "admin.html",
        complaints=complaints,
        camera_detections=get_camera_detections(),
        problem_summary=[
            {
                "problem_type": key,
                "total": value
            }
            for key, value in problem_summary.items()
        ],
        repeat_summary=get_repeat_summary()
    )


# ---------------- CIVICVISION CAMERA UPLOAD ----------------

@app.route("/camera/upload", methods=["POST"])
@admin_required
def camera_upload():

    source = request.form.get("source", "").strip()
    camera_id = request.form.get("camera_id", "").strip()
    location = request.form.get("location", "").strip()
    issue_type = request.form.get("issue_type", "").strip()
    description = request.form.get("description", "").strip()

    latitude = request.form.get("latitude") or None
    longitude = request.form.get("longitude") or None

    if source not in ["Vehicle Camera", "Traffic CCTV"]:

        flash("Select a valid camera source.")
        return redirect(url_for("admin"))

    if not camera_id or not location or not issue_type:

        flash("Camera ID, location and issue type are required.")
        return redirect(url_for("admin"))

    media = request.files.get("media")

    if not media or not media.filename:

        flash("Please select an image or video.")
        return redirect(url_for("admin"))

    extension = media.filename.rsplit(".", 1)[-1].lower()

    saved_file = save_file(
        media,
        CAMERA_FOLDER,
        CAMERA_EXTENSIONS
    )

    if not saved_file:

        flash("Unsupported file. Upload an image or video.")
        return redirect(url_for("admin"))

    media_type = (
        "video"
        if extension in {"mp4", "mov", "avi", "webm"}
        else "image"
    )

    with get_db() as db:

        db.execute("""
            INSERT INTO camera_detections (
                source,
                camera_id,
                location,
                issue_type,
                description,
                media_file,
                media_type,
                latitude,
                longitude,
                status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            source,
            camera_id,
            location,
            issue_type,
            description,
            saved_file,
            media_type,
            latitude,
            longitude,
            "Awaiting Review",
            datetime.now().strftime("%Y-%m-%d %H:%M")
        ))

    flash("Camera footage received. Awaiting admin verification.")

    return redirect(url_for("admin"))


# ---------------- APPROVE CAMERA DETECTION ----------------

@app.route("/camera/approve/<int:detection_id>", methods=["POST"])
@admin_required
def approve_detection(detection_id):

    with get_db() as db:

        detection = db.execute("""
            SELECT * FROM camera_detections
            WHERE id = ?
        """, (detection_id,)).fetchone()

        if not detection:

            flash("Camera detection not found.")
            return redirect(url_for("admin"))

        if detection["status"] != "Awaiting Review":

            flash("This detection has already been reviewed.")
            return redirect(url_for("admin"))

        previous = db.execute("""
            SELECT id FROM complaints
            WHERE LOWER(TRIM(problem_type)) = LOWER(TRIM(?))
            AND LOWER(TRIM(location)) = LOWER(TRIM(?))
        """, (
            detection["issue_type"],
            detection["location"]
        )).fetchone()

        # STEP 4: COPY APPROVED CAMERA IMAGE
        # This makes the image visible in the complaints section.

        photo = None

        if detection["media_type"] == "image":

            original_path = os.path.join(
                CAMERA_FOLDER,
                detection["media_file"]
            )

            photo = "camera_" + detection["media_file"]

            destination_path = os.path.join(
                UPLOAD_FOLDER,
                photo
            )

            shutil.copy2(
                original_path,
                destination_path
            )

        # CREATE CIVICFIX COMPLAINT

        db.execute("""
            INSERT INTO complaints (
                problem_type,
                location,
                description,
                photo,
                repeat_issue,
                latitude,
                longitude
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            detection["issue_type"],
            detection["location"],
            detection["description"] or
            f"Reported through {detection['source']} ({detection['camera_id']})",
            photo,
            1 if previous else 0,
            detection["latitude"],
            detection["longitude"]
        ))

        # UPDATE CAMERA DETECTION STATUS

        db.execute("""
            UPDATE camera_detections
            SET status = 'Approved'
            WHERE id = ?
        """, (detection_id,))

    flash("Detection approved and complaint created.")

    return redirect(url_for("admin"))


# ---------------- REJECT CAMERA DETECTION ----------------

@app.route("/camera/reject/<int:detection_id>", methods=["POST"])
@admin_required
def reject_detection(detection_id):

    with get_db() as db:

        db.execute("""
            UPDATE camera_detections
            SET status = 'Rejected'
            WHERE id = ? AND status = 'Awaiting Review'
        """, (detection_id,))

    flash("Camera detection rejected.")

    return redirect(url_for("admin"))


# ---------------- UPDATE COMPLAINT STATUS ----------------

@app.route("/update/<int:complaint_id>", methods=["POST"])
@admin_required
def update_status(complaint_id):

    status = request.form.get("status")

    allowed = [
        "Pending",
        "Under Repair",
        "Completed"
    ]

    if status not in allowed:

        flash("Invalid status.")
        return redirect(url_for("admin"))

    with get_db() as db:

        if status == "Completed":

            db.execute("""
                UPDATE complaints
                SET status = ?,
                    completed_at = ?,
                    reappeared = 0
                WHERE id = ?
            """, (
                status,
                datetime.now().isoformat(),
                complaint_id
            ))

        else:

            db.execute("""
                UPDATE complaints
                SET status = ?,
                    completed_at = NULL
                WHERE id = ?
            """, (status, complaint_id))

    flash("Complaint status updated.")

    return redirect(url_for("admin"))


# ---------------- REPAIR PROOF ----------------

@app.route("/proof/<int:complaint_id>", methods=["POST"])
@admin_required
def upload_proof(complaint_id):

    photo = save_file(
        request.files.get("after_photo"),
        UPLOAD_FOLDER,
        IMAGE_EXTENSIONS
    )

    if not photo:

        flash("Please upload a valid repair image.")
        return redirect(url_for("admin"))

    with get_db() as db:

        old = db.execute(
            "SELECT after_photo FROM complaints WHERE id = ?",
            (complaint_id,)
        ).fetchone()

        if not old:

            flash("Complaint not found.")
            return redirect(url_for("admin"))

        if old["after_photo"]:

            path = os.path.join(
                UPLOAD_FOLDER,
                old["after_photo"]
            )

            if os.path.exists(path):
                os.remove(path)

        db.execute("""
            UPDATE complaints
            SET after_photo = ?
            WHERE id = ?
        """, (photo, complaint_id))

    flash("Repair proof uploaded.")

    return redirect(url_for("admin"))


# ---------------- REPORT REAPPEARANCE ----------------

@app.route("/reappear/<int:complaint_id>", methods=["POST"])
def report_reappearance(complaint_id):

    with get_db() as db:

        result = db.execute(
            "SELECT status FROM complaints WHERE id = ?",
            (complaint_id,)
        ).fetchone()

        if result and result["status"] == "Completed":

            db.execute("""
                UPDATE complaints
                SET reappeared = 1,
                    repeat_issue = 1,
                    status = 'Reopened'
                WHERE id = ?
            """, (complaint_id,))

            flash("Problem reappearance reported.")

        else:

            flash("Only completed complaints can be reopened.")

    return redirect(url_for("citizen"))


# ---------------- DELETE COMPLAINT ----------------

@app.route("/delete/<int:complaint_id>", methods=["POST"])
@admin_required
def delete_complaint(complaint_id):

    with get_db() as db:

        item = db.execute(
            "SELECT photo, after_photo FROM complaints WHERE id = ?",
            (complaint_id,)
        ).fetchone()

        if item:

            for filename in [
                item["photo"],
                item["after_photo"]
            ]:

                if filename:

                    path = os.path.join(
                        UPLOAD_FOLDER,
                        filename
                    )

                    if os.path.exists(path):
                        os.remove(path)

            db.execute(
                "DELETE FROM complaints WHERE id = ?",
                (complaint_id,)
            )

    flash("Complaint deleted.")

    return redirect(url_for("admin"))


# ---------------- RUN APPLICATION ----------------

if __name__ == "__main__":

    init_db()

    app.run(debug=True)
