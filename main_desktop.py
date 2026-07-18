import os
import sys
import time
import sqlite3
import threading
import re
import random
import string
from flask import Flask, render_template_string, request, redirect, url_for, session, jsonify, flash, send_from_directory
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = "academic_insight_platform_secure_key_2026"
DB_FILE = "project_database.db"
UPLOAD_FOLDER = os.path.abspath("shared_documents")

ALLOWED_EXTENSIONS = {
    'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'txt', 'rtf',
    'png', 'jpg', 'jpeg', 'gif', 'zip', 'rar', 'csv', 'xml', 'json',
    'mp4', 'mp3', 'wav', 'avi', 'mkv', 'mov'
}

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# ---------- DATABASE ----------
def get_db_connection():
    conn = sqlite3.connect(DB_FILE, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Users
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            matric_number TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            role TEXT CHECK(role IN ('student','lecturer','rep','admin')) NOT NULL,
            full_name TEXT NOT NULL,
            faculty TEXT NOT NULL,
            department TEXT NOT NULL,
            level INTEGER,
            password_hash TEXT NOT NULL,
            plain_password TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    for col in ['level', 'plain_password']:
        try:
            cursor.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError:
            pass

    # Timetable
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS timetable (
            schedule_id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_code TEXT NOT NULL,
            lecturer_id INTEGER,
            tagged_lecturer_id INTEGER,
            creator_id INTEGER,
            faculty TEXT NOT NULL,
            department TEXT NOT NULL,
            level INTEGER NOT NULL,
            day_of_week TEXT CHECK(day_of_week IN ('Mon','Tue','Wed','Thu','Fri')) NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            venue TEXT NOT NULL,
            status TEXT CHECK(status IN ('scheduled','cancelled','rescheduled')) DEFAULT 'scheduled',
            approval_status TEXT CHECK(approval_status IN ('pending','verified','rejected')) DEFAULT 'verified',
            last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    try:
        cursor.execute("ALTER TABLE timetable ADD COLUMN level INTEGER NOT NULL DEFAULT 100")
    except sqlite3.OperationalError:
        pass

    # Forum messages
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS chat_messages (
            message_id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_code TEXT NOT NULL,
            department TEXT NOT NULL,
            sender_id INTEGER,
            sender_name TEXT NOT NULL,
            sender_role TEXT NOT NULL,
            content TEXT NOT NULL,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Direct messages
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS direct_messages (
            dm_id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_id INTEGER NOT NULL,
            sender_name TEXT NOT NULL,
            sender_matric TEXT NOT NULL,
            sender_role TEXT NOT NULL,
            receiver_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    try:
        cursor.execute("ALTER TABLE direct_messages ADD COLUMN is_read INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass

    # Learning materials
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS learning_materials (
            material_id INTEGER PRIMARY KEY AUTOINCREMENT,
            department TEXT NOT NULL,
            uploader_name TEXT NOT NULL,
            display_name TEXT NOT NULL,
            stored_filename TEXT NOT NULL,
            file_type TEXT NOT NULL,
            file_size INTEGER DEFAULT 0,
            download_count INTEGER DEFAULT 0,
            uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # Notifications
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notifications (
            notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            type TEXT CHECK(type IN ('routine','forum','document')) NOT NULL,
            message_text TEXT NOT NULL,
            is_read INTEGER DEFAULT 0,
            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications(user_id, is_read)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_notifications_type ON notifications(type)")

    # Default users
    cursor.execute("SELECT COUNT(*) FROM users")
    if cursor.fetchone()[0] == 0:
        default_users = [
            ('220591313', 'samad.balogun220591313@st.lasu.edu.ng', 'student', 'Balogun Samad Opeyemi', 'Science', 'Computer Science', 200, generate_password_hash('student123'), 'student123'),
            ('220591319', 'eniolabi.ibilola@university.edu.ng', 'rep', 'Ibilola Eniolabi Gboluwaga', 'Science', 'Computer Science', 200, generate_password_hash('rep123'), 'rep123'),
            ('101010101', 'adebayo.ade@university.edu.ng', 'lecturer', 'Dr. Adebayo', 'Science', 'Computer Science', None, generate_password_hash('lecturer123'), 'lecturer123'),
        ]
        cursor.executemany('''
            INSERT INTO users (matric_number, email, role, full_name, faculty, department, level, password_hash, plain_password)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', default_users)

    conn.commit()
    conn.close()

# ---------- HELPERS ----------
def check_login_role(allowed_roles):
    def decorator(func):
        def wrapper(*args, **kwargs):
            if 'user_id' not in session:
                if 'admin' in allowed_roles:
                    return redirect(url_for('admin_login_view'))
                return redirect(url_for('login_view'))
            if session.get('role') not in allowed_roles:
                return "Access Denied: Unauthorized account level.", 403
            return func(*args, **kwargs)
        wrapper.__name__ = func.__name__
        return wrapper
    return decorator

def get_file_size(filepath):
    try:
        return os.path.getsize(filepath)
    except:
        return 0

def format_file_size(bytes_val):
    if bytes_val == 0:
        return "0 B"
    for unit in ['B', 'KB', 'MB', 'GB']:
        if bytes_val < 1024.0:
            return f"{bytes_val:.1f} {unit}"
        bytes_val /= 1024.0
    return f"{bytes_val:.1f} TB"

def get_file_icon(file_type):
    icons = {
        'pdf': '📄', 'doc': '📝', 'docx': '📝', 'xls': '📊', 'xlsx': '📊',
        'ppt': '📽️', 'pptx': '📽️', 'txt': '📃', 'png': '🖼️', 'jpg': '🖼️',
        'jpeg': '🖼️', 'gif': '🖼️', 'zip': '📦', 'rar': '📦', 'mp4': '🎬', 'mp3': '🎵',
    }
    return icons.get(file_type.lower(), '📁')

# ---------- HARDCODED ADMIN CREDENTIALS ----------
ADMIN_EMAIL = "samad.balogun220591313@st.lasu.edu.ng"
ADMIN_PASSWORD_HASH = generate_password_hash("adedayo16$$")

# ---------- ROUTES ----------
@app.route('/', methods=['GET', 'POST'])
def login_view():
    if request.method == 'POST':
        matric = request.form.get('matric_number', '').strip()
        pwd = request.form.get('password', '').strip()
        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE matric_number = ? AND role != "admin"', (matric,)).fetchone()
        conn.close()
        if user and check_password_hash(user['password_hash'], pwd):
            session['user_id'] = user['user_id']
            session['matric_number'] = user['matric_number']
            session['role'] = user['role']
            session['full_name'] = user['full_name']
            session['faculty'] = user['faculty']
            session['department'] = user['department']
            session['level'] = user['level']
            return redirect(url_for('dashboard_view', tab='timetable'))
        else:
            flash("Invalid registration number or password.", "danger")
    return render_template_string(LOGIN_TEMPLATE)

@app.route('/register', methods=['GET', 'POST'])
def register_view():
    if request.method == 'POST':
        matric = request.form.get('matric_number', '').strip()
        email = request.form.get('email', '').strip().lower()
        full_name = request.form.get('full_name', '').strip()
        faculty = request.form.get('faculty')
        department = request.form.get('department')
        level = request.form.get('level')
        password = request.form.get('password', '').strip()

        if not re.match(r"^[a-z]+\.[a-z]+[0-9]*@st\.lasu\.edu\.ng$", email):
            flash("Email must be institutional format (e.g., name.surname@st.lasu.edu.ng).", "danger")
            return render_template_string(REGISTER_TEMPLATE)
        if not level or not level.isdigit() or int(level) not in [100,200,300,400,500]:
            flash("Please select a valid level (100-500).", "danger")
            return render_template_string(REGISTER_TEMPLATE)
        level = int(level)
        hashed = generate_password_hash(password)
        try:
            conn = get_db_connection()
            conn.execute('''
                INSERT INTO users (matric_number, email, role, full_name, faculty, department, level, password_hash, plain_password)
                VALUES (?, ?, 'student', ?, ?, ?, ?, ?, ?)
            ''', (matric, email, full_name, faculty, department, level, hashed, password))
            conn.commit()
            conn.close()
            flash("Profile created! You can now login.", "success")
            return redirect(url_for('login_view'))
        except sqlite3.IntegrityError as e:
            if 'matric_number' in str(e):
                flash("Matric Number already registered.", "danger")
            elif 'email' in str(e):
                flash("Email already registered.", "danger")
            else:
                flash("Registration failed: duplicate entry.", "danger")
    return render_template_string(REGISTER_TEMPLATE)

@app.route('/dashboard')
@check_login_role(['student', 'lecturer', 'rep'])
def dashboard_view():
    conn = get_db_connection()
    my_id = session['user_id']
    role = session['role']
    dept = session['department']
    level = session.get('level')

    if role == 'student':
        schedules = conn.execute(
            "SELECT * FROM timetable WHERE department = ? AND level = ? AND approval_status = 'verified' ORDER BY day_of_week, start_time",
            (dept, level)
        ).fetchall()
    elif role == 'lecturer':
        schedules = conn.execute(
            "SELECT * FROM timetable WHERE department = ? ORDER BY level, day_of_week, start_time",
            (dept,)
        ).fetchall()
    else:  # rep
        schedules = conn.execute(
            "SELECT * FROM timetable WHERE department = ? AND level = ? ORDER BY day_of_week, start_time",
            (dept, level)
        ).fetchall()

    # DM contact list
    if role == 'student':
        contacts = conn.execute('''
            SELECT user_id, full_name, role, matric_number, level
            FROM users
            WHERE role = 'rep' AND department = ? AND level = ?
        ''', (dept, level)).fetchall()
    elif role == 'rep':
        contacts = conn.execute('''
            SELECT user_id, full_name, role, matric_number, level
            FROM users
            WHERE role = 'lecturer' AND department = ?
        ''', (dept,)).fetchall()
    else:  # lecturer
        contacts = conn.execute('''
            SELECT user_id, full_name, role, matric_number, level
            FROM users
            WHERE role = 'rep' AND department = ?
        ''', (dept,)).fetchall()

    files = conn.execute("SELECT * FROM learning_materials WHERE department = ? ORDER BY uploaded_at DESC", (dept,)).fetchall()
    files_with_size = []
    for f in files:
        d = dict(f)
        d['size_display'] = format_file_size(d.get('file_size', 0))
        d['icon'] = get_file_icon(d.get('file_type', ''))
        files_with_size.append(d)

    target_id = request.args.get('chat_with_id')
    chat_history = []
    target_info = None
    if target_id:
        target_info = conn.execute("SELECT user_id, full_name, role, matric_number, level FROM users WHERE user_id = ?", (target_id,)).fetchone()
        if target_info:
            chat_history = conn.execute('''
                SELECT * FROM direct_messages
                WHERE (sender_id = ? AND receiver_id = ?) OR (sender_id = ? AND receiver_id = ?)
                ORDER BY timestamp ASC
            ''', (my_id, target_id, target_id, my_id)).fetchall()
            conn.execute("UPDATE direct_messages SET is_read = 1 WHERE sender_id = ? AND receiver_id = ?", (target_id, my_id))
            conn.commit()
    conn.close()
    active_tab = request.args.get('tab', 'timetable')
    return render_template_string(DASHBOARD_TEMPLATE,
                                  schedules=schedules,
                                  interact_list=contacts,
                                  chat_history=chat_history,
                                  target_info=target_info,
                                  uploaded_files=files_with_size,
                                  active_tab=active_tab,
                                  my_id=my_id,
                                  my_level=level,
                                  my_role=role)

# ---------- CHANGE PASSWORD ----------
@app.route('/change_password', methods=['POST'])
@check_login_role(['student', 'lecturer', 'rep'])
def change_password():
    current = request.form.get('current_password', '').strip()
    new = request.form.get('new_password', '').strip()
    confirm = request.form.get('confirm_password', '').strip()
    if new != confirm:
        flash("New passwords do not match.", "danger")
        return redirect(url_for('dashboard_view', tab='settings'))
    if len(new) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for('dashboard_view', tab='settings'))
    conn = get_db_connection()
    user = conn.execute("SELECT password_hash FROM users WHERE user_id = ?", (session['user_id'],)).fetchone()
    if not user or not check_password_hash(user['password_hash'], current):
        flash("Current password is incorrect.", "danger")
        conn.close()
        return redirect(url_for('dashboard_view', tab='settings'))
    hashed = generate_password_hash(new)
    conn.execute("UPDATE users SET password_hash = ?, plain_password = ? WHERE user_id = ?", (hashed, new, session['user_id']))
    conn.commit()
    conn.close()
    flash("Password changed successfully.", "success")
    return redirect(url_for('dashboard_view', tab='settings'))

# ---------- ADMIN ----------
@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login_view():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        pwd = request.form.get('password', '').strip()
        if email == ADMIN_EMAIL and check_password_hash(ADMIN_PASSWORD_HASH, pwd):
            session['user_id'] = 9999
            session['matric_number'] = 'ADMIN'
            session['role'] = 'admin'
            session['full_name'] = 'System Administrator'
            session['faculty'] = 'Central'
            session['department'] = 'All Departments'
            session['level'] = None
            return redirect(url_for('admin_dashboard_view'))
        else:
            flash("Invalid admin credentials.", "danger")
    return render_template_string(ADMIN_LOGIN_TEMPLATE)

@app.route('/admin/dashboard')
@check_login_role(['admin'])
def admin_dashboard_view():
    conn = get_db_connection()
    users = conn.execute("SELECT user_id, matric_number, email, role, full_name, faculty, department, level, plain_password, created_at FROM users ORDER BY created_at DESC").fetchall()
    pending = conn.execute("SELECT * FROM timetable WHERE approval_status = 'pending' ORDER BY last_updated DESC").fetchall()
    conn.close()
    return render_template_string(ADMIN_DASHBOARD_TEMPLATE, users=users, pending_schedules=pending)

@app.route('/admin/create_user', methods=['POST'])
@check_login_role(['admin'])
def admin_create_user():
    try:
        matric = request.form.get('matric_number', '').strip()
        email = request.form.get('email', '').strip()
        full_name = request.form.get('full_name', '').strip()
        faculty = request.form.get('faculty')
        department = request.form.get('department')
        role = request.form.get('role')
        level = request.form.get('level', '').strip()
        password = request.form.get('password', '').strip()

        if role not in ['lecturer', 'rep']:
            flash("Invalid role.", "danger")
            return redirect(url_for('admin_dashboard_view'))

        if role == 'rep':
            if not level or not level.isdigit() or int(level) not in [100,200,300,400,500]:
                flash("For Class Rep, select a valid level (100-500).", "danger")
                return redirect(url_for('admin_dashboard_view'))
            level = int(level)
        else:
            level = None

        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return redirect(url_for('admin_dashboard_view'))

        hashed = generate_password_hash(password)

        conn = get_db_connection()
        conn.execute('''
            INSERT INTO users (matric_number, email, role, full_name, faculty, department, level, password_hash, plain_password)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (matric, email, role, full_name, faculty, department, level, hashed, password))
        conn.commit()
        conn.close()
        flash(f"User created: {full_name} ({role.upper()}) – Password: {password}", "success")
    except sqlite3.IntegrityError as e:
        if 'matric_number' in str(e):
            flash("Error: Matric Number already exists.", "danger")
        elif 'email' in str(e):
            flash("Error: Email already exists.", "danger")
        else:
            flash(f"Error: {str(e)}", "danger")
    except Exception as e:
        flash(f"Unexpected error: {str(e)}", "danger")
    return redirect(url_for('admin_dashboard_view'))

@app.route('/admin/remove_user/<int:user_id>', methods=['POST'])
@check_login_role(['admin'])
def admin_remove_user(user_id):
    if user_id == session['user_id']:
        flash("Cannot remove yourself.", "danger")
        return redirect(url_for('admin_dashboard_view'))
    conn = get_db_connection()
    conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()
    flash("User deleted.", "success")
    return redirect(url_for('admin_dashboard_view'))

@app.route('/admin/change_password/<int:user_id>', methods=['POST'])
@check_login_role(['admin'])
def admin_change_password(user_id):
    new_password = request.form.get('new_password', '').strip()
    if len(new_password) < 6:
        flash("Password must be at least 6 characters.", "danger")
        return redirect(url_for('admin_dashboard_view'))
    hashed = generate_password_hash(new_password)
    conn = get_db_connection()
    if user_id == session['user_id']:
        flash("Use the admin login page to change your own password.", "danger")
        conn.close()
        return redirect(url_for('admin_dashboard_view'))
    conn.execute("UPDATE users SET password_hash = ?, plain_password = ? WHERE user_id = ?", (hashed, new_password, user_id))
    conn.commit()
    conn.close()
    flash(f"Password updated for user ID {user_id}.", "success")
    return redirect(url_for('admin_dashboard_view'))

# ---------- TIMETABLE (with notifications) ----------
def notify_timetable_targets(department, level, message):
    try:
        conn = get_db_connection()
        targets = conn.execute(
            "SELECT user_id FROM users WHERE department = ? AND level = ? AND role IN ('student','rep')",
            (department, level)
        ).fetchall()
        for row in targets:
            conn.execute(
                "INSERT INTO notifications (user_id, type, message_text) VALUES (?, 'routine', ?)",
                (row['user_id'], message)
            )
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[NOTIFICATION ERROR] routine: {e}")

@app.route('/timetable/add', methods=['POST'])
@check_login_role(['lecturer', 'rep'])
def add_timetable():
    try:
        course = request.form.get('course_code').upper().strip()
        day = request.form.get('day_of_week')
        start = request.form.get('start_time')
        end = request.form.get('end_time')
        venue = request.form.get('venue')
        status = request.form.get('status')
        level = request.form.get('level', '').strip()

        conn = get_db_connection()
        role = session['role']
        dept = session['department']
        my_id = session['user_id']
        my_level = session.get('level')

        if role == 'rep':
            if my_level is None:
                flash("Your account has no level. Contact admin.", "danger")
                conn.close()
                return redirect(url_for('dashboard_view', tab='timetable'))
            level = my_level
        else:
            if not level or not level.isdigit() or int(level) not in [100,200,300,400,500]:
                flash("Select a valid level for this schedule.", "danger")
                conn.close()
                return redirect(url_for('dashboard_view', tab='timetable'))
            level = int(level)

        search = f"%{course[:3]}%"
        lecturer_match = conn.execute(
            "SELECT user_id FROM users WHERE role = 'lecturer' AND department = ? AND (full_name LIKE ? OR email LIKE ?)",
            (dept, search, search)
        ).fetchone()
        tagged = lecturer_match['user_id'] if lecturer_match else None

        if role == 'rep':
            approval = 'pending'
            flash_msg = f"Schedule submitted for {course} (Level {level}). Awaiting verification."
        else:
            approval = 'verified'
            flash_msg = f"Timetable published for Level {level}."
            notify_timetable_targets(dept, level, f"New routine: {course} at {venue} ({day} {start}-{end})")

        conn.execute('''
            INSERT INTO timetable (course_code, lecturer_id, tagged_lecturer_id, creator_id, faculty, department, level, day_of_week, start_time, end_time, venue, status, approval_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (course, my_id if role=='lecturer' else None, tagged, my_id, session['faculty'], dept, level, day, start, end, venue, status, approval))
        conn.commit()
        conn.close()
        flash(flash_msg, "success")
    except Exception as e:
        flash(f"Error adding timetable: {str(e)}", "danger")
    return redirect(url_for('dashboard_view', tab='timetable'))

@app.route('/timetable/verify/<int:schedule_id>/<string:action>')
@check_login_role(['lecturer', 'admin'])
def verify_timetable(schedule_id, action):
    status = 'verified' if action == 'approve' else 'rejected'
    conn = get_db_connection()
    row = conn.execute("SELECT department, level, course_code, venue, day_of_week, start_time, end_time FROM timetable WHERE schedule_id = ?", (schedule_id,)).fetchone()
    if status == 'verified' and row:
        dept = row['department']
        level = row['level']
        course = row['course_code']
        venue = row['venue']
        day = row['day_of_week']
        start = row['start_time']
        end = row['end_time']
        notify_timetable_targets(dept, level, f"Verified routine: {course} at {venue} ({day} {start}-{end})")

    conn.execute("UPDATE timetable SET approval_status = ?, last_updated = CURRENT_TIMESTAMP WHERE schedule_id = ?", (status, schedule_id))
    conn.commit()
    conn.close()
    flash(f"Timetable {status}.", "success")
    if session['role'] == 'admin':
        return redirect(url_for('admin_dashboard_view'))
    return redirect(url_for('dashboard_view', tab='timetable'))

# ---------- FORUM (with notifications) ----------
def notify_forum_targets(department, sender_id, sender_name, message):
    try:
        conn = get_db_connection()
        targets = conn.execute(
            "SELECT user_id FROM users WHERE department = ? AND user_id != ?",
            (department, sender_id)
        ).fetchall()
        for row in targets:
            conn.execute(
                "INSERT INTO notifications (user_id, type, message_text) VALUES (?, 'forum', ?)",
                (row['user_id'], f"New forum message from {sender_name}: {message[:50]}...")
            )
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[NOTIFICATION ERROR] forum: {e}")

@app.route('/chat/post', methods=['POST'])
@check_login_role(['student', 'lecturer', 'rep'])
def post_chat():
    content = request.form.get('content', '').strip()
    if content:
        conn = get_db_connection()
        sender_id = session['user_id']
        sender_name = session['full_name']
        dept = session['department']
        conn.execute('''
            INSERT INTO chat_messages (course_code, department, sender_id, sender_name, sender_role, content)
            VALUES ('GENERAL', ?, ?, ?, ?, ?)
        ''', (dept, sender_id, sender_name, session['role'], content))
        conn.commit()
        conn.close()
        notify_forum_targets(dept, sender_id, sender_name, content)
    return redirect(url_for('dashboard_view', tab='forum'))

# ---------- DOCUMENTS (with notifications) ----------
def notify_document_targets(department, uploader_name, document_title):
    try:
        conn = get_db_connection()
        targets = conn.execute(
            "SELECT user_id FROM users WHERE department = ? AND user_id != ?",
            (department, session['user_id'])
        ).fetchall()
        for row in targets:
            conn.execute(
                "INSERT INTO notifications (user_id, type, message_text) VALUES (?, 'document', ?)",
                (row['user_id'], f"New document uploaded by {uploader_name}: {document_title}")
            )
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[NOTIFICATION ERROR] document: {e}")

@app.route('/documents/upload', methods=['POST'])
@check_login_role(['student', 'lecturer', 'rep'])
def upload_document():
    try:
        if 'doc_file' not in request.files:
            flash("No file part.", "danger")
            return redirect(url_for('dashboard_view', tab='repo'))
        file = request.files['doc_file']
        display_title = request.form.get('display_name', '').strip()
        if file.filename == '':
            flash("No file selected.", "danger")
            return redirect(url_for('dashboard_view', tab='repo'))
        if not allowed_file(file.filename):
            flash(f"Invalid format. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}", "danger")
            return redirect(url_for('dashboard_view', tab='repo'))
        ext = file.filename.rsplit('.', 1)[1].lower()
        secure_name = secure_filename(file.filename)
        unique_name = f"{int(time.time())}_{secure_name}"
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], unique_name)
        file.save(file_path)
        if not os.path.exists(file_path):
            flash("File could not be saved.", "danger")
            return redirect(url_for('dashboard_view', tab='repo'))
        file_size = get_file_size(file_path)
        final_title = display_title if display_title else secure_name

        conn = get_db_connection()
        conn.execute('''
            INSERT INTO learning_materials (department, uploader_name, display_name, stored_filename, file_type, file_size)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (session['department'], session['full_name'], final_title, unique_name, ext, file_size))
        conn.commit()
        conn.close()
        flash(f"Upload successful! Size: {format_file_size(file_size)}", "success")
        notify_document_targets(session['department'], session['full_name'], final_title)
    except Exception as e:
        flash(f"Upload error: {str(e)}", "danger")
    return redirect(url_for('dashboard_view', tab='repo'))

# ---------- NOTIFICATION API ENDPOINTS ----------
@app.route('/api/notifications')
@check_login_role(['student', 'lecturer', 'rep'])
def get_notifications():
    user_id = session['user_id']
    conn = get_db_connection()
    counts = conn.execute('''
        SELECT type, COUNT(*) as count
        FROM notifications
        WHERE user_id = ? AND is_read = 0
        GROUP BY type
    ''', (user_id,)).fetchall()
    latest = conn.execute('''
        SELECT message_text, type, timestamp
        FROM notifications
        WHERE user_id = ? AND is_read = 0
        ORDER BY timestamp DESC
        LIMIT 5
    ''', (user_id,)).fetchall()
    conn.close()
    result = {
        'counts': {row['type']: row['count'] for row in counts},
        'latest': [dict(row) for row in latest]
    }
    return jsonify(result)

@app.route('/api/mark_read/<notification_type>', methods=['POST'])
@check_login_role(['student', 'lecturer', 'rep'])
def mark_read(notification_type):
    if notification_type not in ['routine', 'forum', 'document']:
        return jsonify({'error': 'Invalid type'}), 400
    user_id = session['user_id']
    conn = get_db_connection()
    conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND type = ?", (user_id, notification_type))
    conn.commit()
    conn.close()
    return jsonify({'success': True})

@app.route('/documents/download/<int:file_id>')
@check_login_role(['student', 'lecturer', 'rep'])
def download_file(file_id):
    try:
        conn = get_db_connection()
        file_record = conn.execute("SELECT * FROM learning_materials WHERE material_id = ?", (file_id,)).fetchone()
        if not file_record:
            flash("File not found.", "danger")
            conn.close()
            return redirect(url_for('dashboard_view', tab='repo'))
        conn.execute("UPDATE learning_materials SET download_count = download_count + 1 WHERE material_id = ?", (file_id,))
        conn.commit()
        conn.close()
        filename = file_record['stored_filename']
        display_name = file_record['display_name']
        _, ext = os.path.splitext(filename)
        if not ext:
            ext = f".{file_record['file_type']}"
        clean_name = secure_filename(display_name)
        if not clean_name:
            clean_name = f"document_{file_id}"
        if not clean_name.endswith(ext):
            clean_name += ext
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        if not os.path.exists(file_path):
            flash("File no longer exists.", "danger")
            return redirect(url_for('dashboard_view', tab='repo'))
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename, as_attachment=True, download_name=clean_name)
    except Exception as e:
        flash(f"Download error: {str(e)}", "danger")
        return redirect(url_for('dashboard_view', tab='repo'))

# ---------- DIRECT MESSAGES ----------
@app.route('/direct_message/send', methods=['POST'])
@check_login_role(['student', 'lecturer', 'rep'])
def send_direct_message():
    receiver = request.form.get('receiver_id')
    content = request.form.get('content', '').strip()
    if not receiver or not content:
        return redirect(url_for('dashboard_view', tab='dm'))
    conn = get_db_connection()
    target = conn.execute("SELECT role FROM users WHERE user_id = ?", (receiver,)).fetchone()
    sender_role = session['role']
    authorized = False
    if sender_role == 'student':
        if target and target['role'] == 'rep':
            authorized = True
    else:
        if target and target['role'] in ['lecturer', 'rep']:
            authorized = True
    if authorized:
        conn.execute('''
            INSERT INTO direct_messages (sender_id, sender_name, sender_matric, sender_role, receiver_id, content, is_read)
            VALUES (?, ?, ?, ?, ?, ?, 0)
        ''', (session['user_id'], session['full_name'], session['matric_number'], session['role'], receiver, content))
        conn.commit()
        flash("Message sent.", "success")
    else:
        flash("You are not allowed to message this user.", "danger")
    conn.close()
    return redirect(url_for('dashboard_view', tab='dm', chat_with_id=receiver))

@app.route('/logout')
def logout():
    is_admin = session.get('role') == 'admin'
    session.clear()
    if is_admin:
        return redirect(url_for('admin_login_view'))
    return redirect(url_for('login_view'))

# ---------- TEMPLATES ----------
LOGIN_TEMPLATE = """
<!DOCTYPE html>
<html>
<head><title>Academic Portal - Login</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:linear-gradient(135deg,#f5f7fa,#e4e8f0);margin:0;display:flex;justify-content:center;align-items:center;min-height:100vh}
.login-box{background:#ffffff;padding:40px 35px;border-radius:20px;box-shadow:0 12px 40px rgba(0,0,0,0.1);width:100%;max-width:400px;box-sizing:border-box;border:1px solid rgba(0,0,0,0.05);margin:20px}
.header-title{font-size:1.7rem;color:#1e293b;font-weight:700;text-align:center;margin-bottom:6px;letter-spacing:.5px}
.header-subtitle{font-size:.9rem;color:#64748b;font-weight:500;margin-bottom:30px;text-align:center}
.form-field{margin-bottom:20px}
label{display:block;margin-bottom:8px;font-weight:600;font-size:.85rem;color:#334155}
input{width:100%;padding:13px 16px;border:1px solid #d1d5db;border-radius:12px;font-size:.95rem;box-sizing:border-box;background-color:#f8fafc;color:#0f172a;transition:all .25s}
input:focus{border-color:#4f46e5;background-color:#ffffff;outline:none;box-shadow:0 0 0 3px rgba(79,70,229,0.2)}
.password-container{position:relative;display:flex;align-items:center}
.toggle-btn{position:absolute;right:14px;background:none;border:none;cursor:pointer;color:#4f46e5;font-size:.75rem;font-weight:700;padding:4px}
button[type=submit]{background:#4f46e5;color:#fff;border:none;width:100%;padding:14px;font-size:1rem;font-weight:600;border-radius:12px;cursor:pointer;margin-top:15px;transition:background .2s}
button[type=submit]:hover{background:#4338ca}
.alert-box{background:#fee2e2;color:#991b1b;padding:12px;border-radius:10px;margin-bottom:20px;font-size:.85rem;border:1px solid #fecaca}
.success-box{background:#d1fae5;color:#065f46;padding:12px;border-radius:10px;margin-bottom:20px;font-size:.85rem;border:1px solid #a7f3d0}
.footer-action{text-align:center;margin-top:28px}
.action-link{font-size:.88rem;color:#4f46e5;text-decoration:none;font-weight:600}
.action-link:hover{text-decoration:underline}
</style>
</head>
<body>
<div class="login-box">
<div class="header-title">Academic Portal</div>
<div class="header-subtitle">Sign in to your dashboard</div>
{% with messages = get_flashed_messages(with_categories=true) %}
  {% if messages %}
    <div class="{% if messages[0][0]=='success' %}success-box{% else %}alert-box{% endif %}">{{ messages[0][1] }}</div>
  {% endif %}
{% endwith %}
<form method="POST" autocomplete="off">
<div class="form-field"><label>Matric / Registration Number</label><input type="text" name="matric_number" placeholder="Enter ID number" required autocomplete="off" value=""></div>
<div class="form-field"><label>Password</label><div class="password-container"><input type="password" name="password" id="passwordField" placeholder="Enter password" required autocomplete="new-password" value=""><button type="button" class="toggle-btn" onclick="togglePasswordVisibility('passwordField', this)">SHOW</button></div></div>
<button type="submit">Log In</button>
</form>
<div class="footer-action"><a href="/register" class="action-link">Create Student Account</a></div>
</div>
<script>
window.addEventListener('load',function(){document.querySelector('input[name="matric_number"]').value='';document.querySelector('input[name="password"]').value='';});
function togglePasswordVisibility(fieldId,btn){const f=document.getElementById(fieldId);if(f.type==="password"){f.type="text";btn.innerText="HIDE";}else{f.type="password";btn.innerText="SHOW";}}
</script>
</body>
</html>
"""

REGISTER_TEMPLATE = """
<!DOCTYPE html>
<html>
<head><title>Academic Portal - Register</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:linear-gradient(135deg,#f5f7fa,#e4e8f0);margin:0;display:flex;justify-content:center;align-items:center;min-height:100vh}
.register-box{background:#ffffff;padding:35px;border-radius:20px;box-shadow:0 12px 40px rgba(0,0,0,0.1);width:100%;max-width:440px;box-sizing:border-box;border:1px solid rgba(0,0,0,0.05);margin:20px}
.header-title{font-size:1.5rem;color:#1e293b;font-weight:700;text-align:center;margin-bottom:4px}
.header-subtitle{font-size:.85rem;color:#64748b;font-weight:500;margin-bottom:25px;text-align:center}
.form-field{margin-bottom:16px}
label{display:block;margin-bottom:6px;font-weight:600;font-size:.85rem;color:#334155}
input,select{width:100%;padding:12px 14px;border:1px solid #d1d5db;border-radius:12px;font-size:.95rem;box-sizing:border-box;background-color:#f8fafc;color:#0f172a;transition:all .25s}
input:focus,select:focus{border-color:#4f46e5;background-color:#ffffff;outline:none}
.password-container{position:relative;display:flex;align-items:center}
.toggle-btn{position:absolute;right:14px;background:none;border:none;cursor:pointer;color:#4f46e5;font-size:.8rem;font-weight:700;padding:4px}
button[type=submit]{background:#4f46e5;color:#fff;border:none;width:100%;padding:14px;font-size:1rem;font-weight:600;border-radius:12px;cursor:pointer;margin-top:15px}
button[type=submit]:hover{background:#4338ca}
.alert-box{background:#fee2e2;color:#991b1b;padding:12px;border-radius:10px;margin-bottom:20px;font-size:.85rem;border:1px solid #fecaca}
.footer-action{text-align:center;margin-top:20px}
.back-link{font-size:.88rem;color:#64748b;text-decoration:none;font-weight:500}
.back-link:hover{color:#1e293b;text-decoration:underline}
</style>
</head>
<body>
<div class="register-box">
<div class="header-title">Student Sign Up</div>
<div class="header-subtitle">Create your portal access profile</div>
{% with messages = get_flashed_messages() %}
  {% if messages %}<div class="alert-box">{{ messages[0] }}</div>{% endif %}
{% endwith %}
<form method="POST" autocomplete="off">
<div class="form-field"><label>Full Name</label><input type="text" name="full_name" placeholder="e.g. Samad Balogun" required autocomplete="off" value=""></div>
<div class="form-field"><label>Matriculation Number</label><input type="text" name="matric_number" placeholder="e.g. 220591313" required autocomplete="off" value=""></div>
<div class="form-field"><label>Institutional Email</label><input type="email" name="email" placeholder="samad.balogun220591313@st.lasu.edu.ng" required autocomplete="off" value=""></div>
<div style="display:flex;gap:12px;">
<div class="form-field" style="flex:1"><label>Faculty</label><select name="faculty" id="facSelect" onchange="updateDepts()" required><option value="Science">Science</option><option value="Engineering">Engineering</option><option value="Arts">Arts</option></select></div>
<div class="form-field" style="flex:1"><label>Department</label><select name="department" id="deptSelect" required></select></div>
</div>
<div class="form-field"><label>Level (Year)</label><select name="level" required><option value="">-- Select Level --</option><option value="100">100</option><option value="200">200</option><option value="300">300</option><option value="400">400</option><option value="500">500</option></select></div>
<div class="form-field"><label>Password</label><div class="password-container"><input type="password" name="password" id="regPassword" placeholder="Create password" required autocomplete="new-password" value=""><button type="button" class="toggle-btn" onclick="togglePasswordVisibility('regPassword', this)">SHOW</button></div></div>
<button type="submit">Create Account</button>
</form>
<div class="footer-action"><a href="/" class="back-link">Return to Login</a></div>
</div>
<script>
const structureMap={'Science':['Computer Science','Microbiology','Biochemistry'],'Engineering':['Mechanical Eng','Electrical Eng','Civil Eng'],'Arts':['History','English','Philosophy']};
function updateDepts(){const fac=document.getElementById('facSelect').value;const deptBox=document.getElementById('deptSelect');deptBox.innerHTML="";structureMap[fac].forEach(d=>{let opt=document.createElement('option');opt.value=d;opt.innerText=d;deptBox.appendChild(opt);});}
function togglePasswordVisibility(fieldId,btn){const f=document.getElementById(fieldId);if(f.type==="password"){f.type="text";btn.innerText="HIDE";}else{f.type="password";btn.innerText="SHOW";}}
window.addEventListener('load',function(){document.querySelectorAll('input[type="text"],input[type="email"],input[type="password"]').forEach(el=>el.value='');updateDepts();});
</script>
</body>
</html>
"""

ADMIN_LOGIN_TEMPLATE = """
<!DOCTYPE html>
<html>
<head><title>Admin Login</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#0f111a;margin:0;display:flex;justify-content:center;align-items:center;min-height:100vh;color:#fff}
.admin-box{background:#1e2235;padding:35px;border-radius:16px;width:100%;max-width:380px;box-sizing:border-box;border:1px solid rgba(255,255,255,0.06)}
.title{font-size:1.5rem;font-weight:700;text-align:center;margin-bottom:25px;color:#38bdf8}
.form-field{margin-bottom:18px}
label{display:block;margin-bottom:6px;font-weight:600;font-size:.85rem;color:#cbd5e0}
input{width:100%;padding:12px 14px;border:1px solid rgba(255,255,255,0.1);border-radius:10px;font-size:.95rem;box-sizing:border-box;background:#161925;color:#fff}
input:focus{border-color:#4f46e5;outline:none}
button{background:#4f46e5;color:#fff;border:none;width:100%;padding:14px;font-size:1rem;font-weight:600;border-radius:10px;cursor:pointer;margin-top:10px;transition:background .2s}
button:hover{background:#4338ca}
.error-message{background:rgba(245,101,101,0.15);color:#fc8181;padding:10px;border-radius:8px;margin-bottom:15px;font-size:.85rem;border:1px solid rgba(245,101,101,0.3)}
</style>
</head>
<body>
<div class="admin-box">
<div class="title">Admin Login</div>
{% with messages = get_flashed_messages() %}{% if messages %}<div class="error-message">{{ messages[0] }}</div>{% endif %}{% endwith %}
<form method="POST" autocomplete="off">
<div class="form-field"><label>Admin Email</label><input type="email" name="email" required autocomplete="off" placeholder="admin@domain.com" value=""></div>
<div class="form-field"><label>Password</label><input type="password" name="password" required autocomplete="new-password" placeholder="Enter password" value=""></div>
<button type="submit">Login</button>
</form>
</div>
<script>
window.addEventListener('load', function() {
    document.querySelector('input[name="email"]').value = '';
    document.querySelector('input[name="password"]').value = '';
});
</script>
</body>
</html>
"""

# ---- DASHBOARD_TEMPLATE (with notification badges and polling) ----
DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html>
<head><title>Academic Portal - Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
:root{--bg-primary:#f8fafc;--bg-sidebar:#0f172a;--accent-blue:#2563eb;--accent-hover:#1d4ed8;--text-dark:#1e293b;--border-color:#cbd5e1}
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background-color:var(--bg-primary);margin:0;padding:0;height:100vh;display:flex;overflow:hidden}
.sidebar{width:260px;background:var(--bg-sidebar);color:#fff;display:flex;flex-direction:column;justify-content:space-between;border-right:1px solid #1e293b;z-index:10;flex-shrink:0}
.main-workspace{flex-grow:1;display:flex;flex-direction:column;background:var(--bg-primary);height:100vh;overflow:hidden}
.brand-section{padding:20px;background:#020617;border-bottom:1px solid #1e293b}
.brand-section h2{margin:0;font-size:1.1rem;letter-spacing:.5px}
.user-tag{font-size:.75rem;color:#94a3b8;display:block;margin-top:4px}
.nav-menu{padding:15px 10px;display:flex;flex-direction:column;gap:6px;flex-grow:1}
.nav-tab-btn{background:transparent;color:#94a3b8;border:none;padding:12px 14px;border-radius:8px;text-align:left;font-size:.9rem;font-weight:600;cursor:pointer;transition:all .2s;display:flex;align-items:center;justify-content:space-between;position:relative}
.nav-tab-btn:hover,.nav-tab-btn.active{background:rgba(255,255,255,0.1);color:#fff}
.nav-tab-btn.active{border-left:4px solid var(--accent-blue)}
.notification-badge{background:#ef4444;color:#fff;border-radius:50%;padding:2px 8px;font-size:.7rem;font-weight:700;margin-left:8px;min-width:20px;text-align:center}
.sidebar-footer{padding:15px;background:#020617;border-top:1px solid #1e293b}
.logout-btn{display:block;background:#ef4444;color:#fff;text-align:center;text-decoration:none;padding:10px;border-radius:8px;font-size:.85rem;font-weight:bold;transition:background .2s}
.logout-btn:hover{background:#dc2626}
.workspace-panel{display:none;flex-direction:column;height:100%;box-sizing:border-box;padding:24px;overflow-y:auto}
.workspace-panel.active-panel{display:flex}
.panel-header{margin-bottom:20px;border-bottom:2px solid #e2e8f0;padding-bottom:12px;flex-shrink:0}
.panel-header h3{margin:0;color:var(--text-dark);font-size:1.4rem}
.card-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px}
.info-card{background:#fff;padding:16px;border-radius:12px;box-shadow:0 1px 4px rgba(0,0,0,0.05);border:1px solid #e2e8f0;transition:box-shadow .2s}
.info-card:hover{box-shadow:0 4px 12px rgba(0,0,0,0.1)}
.chat-feed{flex-grow:1;padding:16px;overflow-y:auto;display:flex;flex-direction:column;gap:10px;background:#f1f5f9;min-height:200px}
.chat-bubble{padding:10px 14px;border-radius:12px;background:#fff;max-width:75%;width:fit-content;box-shadow:0 1px 2px rgba(0,0,0,0.05);word-wrap:break-word}
.chat-bubble.teacher{border-left:4px solid var(--accent-blue);background:#eff6ff}
.chat-bubble.rep{border-left:4px solid #f59e0b;background:#fffbeb}
.chat-meta{font-size:.72rem;font-weight:bold;color:#64748b;margin-bottom:4px}
.input-bar{display:flex;gap:8px;padding:12px;background:#fff;border-top:1px solid #e2e8f0;flex-shrink:0}
.input-bar input{flex-grow:1;padding:12px;border:1px solid var(--border-color);border-radius:8px;font-size:.95rem;transition:border-color .2s}
.input-bar input:focus{border-color:var(--accent-blue);outline:none}
.input-bar button{background:var(--accent-blue);color:#fff;border:none;padding:0 20px;border-radius:8px;font-weight:bold;cursor:pointer;transition:background .2s}
.input-bar button:hover{background:var(--accent-hover)}
.alert-flash{padding:12px;background:#dbeafe;color:#1e40af;border-radius:8px;margin-bottom:16px;font-size:.9rem;font-weight:500}
.alert-flash.danger{background:#fee2e2;color:#991b1b}
.alert-flash.success{background:#d1fae5;color:#065f46}
.split-dm-layout{display:flex;height:calc(100vh - 180px);background:#fff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;flex-grow:1}
.dm-sidebar{width:250px;border-right:1px solid #e2e8f0;background:#f8fafc;overflow-y:auto;flex-shrink:0}
.dm-active-chat{flex-grow:1;display:flex;flex-direction:column;background:#fff;min-width:0}
.dm-user-item{padding:14px;border-bottom:1px solid #e2e8f0;cursor:pointer;text-decoration:none;color:var(--text-dark);display:block;transition:background .15s;position:relative}
.dm-user-item:hover,.dm-user-item.active-user{background:#e2e8f0}
.dm-user-item .unread-badge{background:#ef4444;color:#fff;border-radius:50%;padding:2px 8px;font-size:.7rem;font-weight:700;position:absolute;right:10px;top:50%;transform:translateY(-50%);min-width:20px;text-align:center}
.dm-user-item .level-tag-small{font-size:.7rem;color:#64748b;margin-left:4px}
.file-upload-section{background:#fff;padding:20px;border-radius:12px;border:1px solid #e2e8f0;margin-bottom:20px;flex-shrink:0}
.file-item{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px;background:#fff;border-radius:8px;border:1px solid #e2e8f0;transition:all .2s;margin-bottom:8px}
.file-item:hover{border-color:var(--accent-blue)}
.file-info{flex-grow:1;min-width:0}
.file-info .name{font-weight:600;color:var(--text-dark);word-break:break-word}
.file-info .meta{font-size:.75rem;color:#64748b;display:block;margin-top:2px}
.download-btn{background:#10b981;color:#fff;border:none;padding:8px 16px;border-radius:6px;font-weight:600;cursor:pointer;text-decoration:none;font-size:.85rem;transition:background .2s;white-space:nowrap}
.download-btn:hover{background:#059669}
.download-btn .count{font-size:.7rem;opacity:.8;margin-left:4px}
.empty-state{color:#94a3b8;text-align:center;padding:40px;font-size:.95rem}
.badge{display:inline-block;padding:2px 8px;border-radius:12px;font-size:.7rem;font-weight:600;text-transform:uppercase}
.badge-success{background:#d1fae5;color:#10b981}
.badge-warning{background:#fffbeb;color:#f59e0b}
.badge-danger{background:#fee2e2;color:#ef4444}
.badge-info{background:#dbeafe;color:#2563eb}
.level-tag{display:inline-block;background:#e2e8f0;color:#1e293b;padding:0 8px;border-radius:4px;font-size:.7rem;font-weight:600;margin-left:6px}
.settings-form{max-width:400px;margin:0 auto;background:#fff;padding:20px;border-radius:12px;border:1px solid #e2e8f0}
.settings-form input{width:100%;padding:10px;margin-bottom:12px;border:1px solid #d1d5db;border-radius:8px;font-size:.95rem}
.settings-form button{background:var(--accent-blue);color:#fff;border:none;padding:12px;border-radius:8px;font-weight:600;cursor:pointer;width:100%}
.settings-form button:hover{background:var(--accent-hover)}
@media(max-width:768px){.sidebar{width:200px}.split-dm-layout{flex-direction:column;height:auto}.dm-sidebar{width:100%;border-right:none;border-bottom:1px solid #e2e8f0;max-height:200px}.card-grid{grid-template-columns:1fr}}
.toast-container{position:fixed;top:20px;right:20px;z-index:9999;max-width:350px}
.toast{background:#1e2235;color:#fff;padding:15px 20px;border-radius:10px;margin-bottom:10px;box-shadow:0 4px 12px rgba(0,0,0,0.3);border-left:4px solid #4f46e5;animation:slideIn .3s ease}
.toast .toast-title{font-weight:600;font-size:.9rem;margin-bottom:4px}
.toast .toast-message{font-size:.85rem;color:#a0aec0}
.toast .toast-time{font-size:.7rem;color:#64748b;margin-top:4px}
@keyframes slideIn{from{transform:translateX(100%);opacity:0}to{transform:translateX(0);opacity:1}}
</style>
</head>
<body>
<div class="sidebar">
<div class="brand-section"><h2>Academic Hub</h2><span class="user-tag">{{ session['full_name'] }} ({{ session['role'].upper() }}){% if my_level %} - Level {{ my_level }}{% endif %}</span></div>
<div class="nav-menu">
<button class="nav-tab-btn {% if active_tab == 'timetable' %}active{% endif %}" onclick="switchPanel('timetable-tab', this)" id="timetableTabBtn">
    Lecture Routines
    <span id="routineBadge" class="notification-badge" style="display:none;">0</span>
</button>
<button class="nav-tab-btn {% if active_tab == 'forum' %}active{% endif %}" onclick="switchPanel('forum-tab', this)" id="forumTabBtn">
    Group Forum
    <span id="forumBadge" class="notification-badge" style="display:none;">0</span>
</button>
<button class="nav-tab-btn {% if active_tab == 'dm' %}active{% endif %}" id="dmNavBtn" onclick="switchPanel('dm-tab', this)">
    Direct Messenger
    <span id="dmBadge" style="display:none;" class="notification-badge">0</span>
</button>
<button class="nav-tab-btn {% if active_tab == 'repo' %}active{% endif %}" onclick="switchPanel('repo-tab', this)" id="repoTabBtn">
    Doc Upload
    <span id="repoBadge" class="notification-badge" style="display:none;">0</span>
</button>
<button class="nav-tab-btn {% if active_tab == 'settings' %}active{% endif %}" onclick="switchPanel('settings-tab', this)">Settings</button>
</div>
<div class="sidebar-footer"><a href="/logout" class="logout-btn">Terminate Session</a></div>
</div>
<div class="main-workspace">
{% with messages = get_flashed_messages(with_categories=true) %}
  {% if messages %}<div style="padding:20px 24px 0 24px;"><div class="alert-flash {% if messages[0][0]=='danger' %}danger{% elif messages[0][0]=='success' %}success{% endif %}">{{ messages[0][1] }}</div></div>{% endif %}
{% endwith %}

<!-- Timetable tab -->
<div id="timetable-tab" class="workspace-panel {% if active_tab == 'timetable' %}active-panel{% endif %}">
<div class="panel-header"><h3>Lecture Routines Dashboard - {{ session['department'] }}{% if my_level %} (Level {{ my_level }}){% endif %}</h3></div>
{% if session['role'] in ['lecturer','rep'] %}
<div class="file-upload-section"><h4 style="margin-top:0;color:var(--text-dark);">Configure Lecture Blocks</h4>
<form action="/timetable/add" method="POST" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;align-items:end;">
<div><label style="font-size:.8rem;font-weight:600;">Course Code</label><input type="text" name="course_code" placeholder="CSC 401" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;" required></div>
<div><label style="font-size:.8rem;font-weight:600;">Week Day</label><select name="day_of_week" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;"><option value="Mon">Monday</option><option value="Tue">Tuesday</option><option value="Wed">Wednesday</option><option value="Thu">Thursday</option><option value="Fri">Friday</option></select></div>
<div><label style="font-size:.8rem;font-weight:600;">Commence</label><input type="time" name="start_time" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;" required></div>
<div><label style="font-size:.8rem;font-weight:600;">Conclude</label><input type="time" name="end_time" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;" required></div>
<div><label style="font-size:.8rem;font-weight:600;">Facility Venue</label><input type="text" name="venue" placeholder="Hall 1" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;" required></div>
<div><label style="font-size:.8rem;font-weight:600;">Event Context</label><select name="status" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;"><option value="scheduled">Scheduled</option><option value="rescheduled">Rescheduled</option><option value="cancelled">Cancelled</option></select></div>
{% if session['role'] == 'lecturer' %}
<div><label style="font-size:.8rem;font-weight:600;">Level</label><select name="level" style="width:100%;padding:8px;border:1px solid var(--border-color);border-radius:6px;" required><option value="">Select Level</option><option value="100">100</option><option value="200">200</option><option value="300">300</option><option value="400">400</option><option value="500">500</option></select></div>
{% else %}
<input type="hidden" name="level" value="{{ my_level }}"><div style="display:flex;align-items:center;padding:8px;background:#f1f5f9;border-radius:6px;color:#475569;"><span style="font-weight:600;">Level: {{ my_level }}</span></div>
{% endif %}
<button type="submit" style="background:var(--accent-blue);color:#fff;border:none;padding:10px;font-weight:bold;border-radius:6px;cursor:pointer;">Publish Block</button>
</form></div>{% endif %}
<div class="card-grid">{% for row in schedules %}
<div class="info-card" style="border-top:4px solid {% if row['status']=='cancelled' %}#ef4444{% elif row['status']=='rescheduled' %}#f59e0b{% else %}#10b981{% endif %};"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;"><b style="font-size:1.1rem;color:var(--text-dark);">{{ row['course_code'] }}</b><span class="badge {% if row['status']=='cancelled' %}badge-danger{% elif row['status']=='rescheduled' %}badge-warning{% else %}badge-success{% endif %}">{{ row['status'] }}</span></div><p style="margin:4px 0;font-size:.9rem;color:#475569;"><b>Timeline:</b> {{ row['day_of_week'] }}s | {{ row['start_time'] }} - {{ row['end_time'] }}</p><p style="margin:4px 0;font-size:.9rem;color:#475569;"><b>Location:</b> {{ row['venue'] }}</p><p style="margin:4px 0;font-size:.8rem;color:#94a3b8;">Level: <span class="level-tag">{{ row['level'] }}</span> | Verification: <b>{{ row['approval_status'].upper() }}</b></p>
{% if session['role'] == 'lecturer' and row['approval_status'] == 'pending' %}<div style="margin-top:12px;display:flex;gap:8px;"><a href="/timetable/verify/{{ row['schedule_id'] }}/approve" style="flex:1;text-align:center;background:#10b981;color:#fff;text-decoration:none;font-size:.8rem;font-weight:bold;padding:6px;border-radius:4px;">Approve</a><a href="/timetable/verify/{{ row['schedule_id'] }}/reject" style="flex:1;text-align:center;background:#ef4444;color:#fff;text-decoration:none;font-size:.8rem;font-weight:bold;padding:6px;border-radius:4px;">Deny</a></div>{% endif %}
</div>{% else %}<div class="empty-state" style="grid-column:1/-1;">No verified routine logs for your level / department.</div>{% endfor %}</div></div>

<!-- Forum tab -->
<div id="forum-tab" class="workspace-panel {% if active_tab == 'forum' %}active-panel{% endif %}"><div class="panel-header"><h3>Course Group Forum - {{ session['department'] }}</h3></div><div class="chat-feed" id="forumChatContainer"><div class="empty-state">Loading messages...</div></div><form action="/chat/post" method="POST" class="input-bar"><input type="text" name="content" placeholder="Broadcast a general communication to the forum..." required autocomplete="off"><button type="submit">Send</button></form></div>

<!-- DM tab -->
<div id="dm-tab" class="workspace-panel {% if active_tab == 'dm' %}active-panel{% endif %}"><div class="panel-header"><h3>Direct Messenger Workspace</h3></div><div class="split-dm-layout"><div class="dm-sidebar" id="dmSidebar"><h5 style="margin:12px;color:#64748b;text-transform:uppercase;font-size:.75rem;">Verified Contacts</h5><div id="dmContactList">{% for contact in interact_list %}<a href="/dashboard?tab=dm&chat_with_id={{ contact['user_id'] }}" class="dm-user-item {% if target_info and target_info['user_id'] == contact['user_id'] %}active-user{% endif %}" data-userid="{{ contact['user_id'] }}"><b style="font-size:.9rem;display:block;">{{ contact['full_name'] }}</b><span style="font-size:.75rem;color:#64748b;text-transform:uppercase;">{{ contact['role'] }}{% if contact['level'] %} - Level {{ contact['level'] }}{% endif %}</span></a>{% else %}<p style="padding:12px;font-size:.85rem;color:#64748b;">No interactive entities provisioned.</p>{% endfor %}</div></div><div class="dm-active-chat">{% if target_info %}<div style="padding:12px;border-bottom:1px solid #e2e8f0;background:#f8fafc;flex-shrink:0;"><b style="color:var(--text-dark);">Conversation with: {{ target_info['full_name'] }}</b> <span style="font-size:.8rem;color:#64748b;">({{ target_info['role'].upper() }} - {{ target_info['matric_number'] }}{% if target_info['level'] %} - Level {{ target_info['level'] }}{% endif %})</span></div><div class="chat-feed" style="background:#ffffff;" id="dmChatContainer">{% for msg in chat_history %}<div class="chat-bubble {% if msg['sender_id'] == session['user_id'] %}rep{% else %}teacher{% endif %}" style="{% if msg['sender_id'] == session['user_id'] %}align-self:flex-end;border-left:4px solid #10b981;background:#f0fdf4;{% endif %}"><div class="chat-meta">{{ msg['sender_name'] }} [{{ msg['sender_role'].upper() }}]</div><div style="font-size:.95rem;color:var(--text-dark);word-wrap:break-word;">{{ msg['content'] }}</div></div>{% else %}<div class="empty-state">Secure link established. Send an initial message to start chat.</div>{% endfor %}</div><form action="/direct_message/send" method="POST" class="input-bar" style="border-top:1px solid #e2e8f0;flex-shrink:0;"><input type="hidden" name="receiver_id" value="{{ target_info['user_id'] }}"><input type="text" name="content" placeholder="Type a secure private message..." required autocomplete="off"><button type="submit" style="background:#10b981;">Send</button></form>{% else %}<div class="empty-state" style="flex-grow:1;display:flex;align-items:center;justify-content:center;flex-direction:column;"><p style="font-size:1.1rem;">Select a contact from the sidebar</p><p style="font-size:.9rem;color:#94a3b8;">Click on any user to start a private conversation</p></div>{% endif %}</div></div></div>

<!-- Doc Upload tab -->
<div id="repo-tab" class="workspace-panel {% if active_tab == 'repo' %}active-panel{% endif %}"><div class="panel-header"><h3>Document Upload Repository - {{ session['department'] }}</h3></div><div class="file-upload-section"><h4 style="margin-top:0;color:var(--text-dark);">Publish Document Resource</h4><form action="/documents/upload" method="POST" enctype="multipart/form-data" style="display:flex;flex-wrap:wrap;gap:16px;align-items:end;"><div style="flex:2;min-width:200px;"><label style="display:block;margin-bottom:6px;font-size:.85rem;font-weight:600;">Display Title</label><input type="text" name="display_name" placeholder="e.g. Past Questions Guide" style="width:100%;padding:10px;border:1px solid var(--border-color);border-radius:8px;"></div><div style="flex:2;min-width:200px;"><label style="display:block;margin-bottom:6px;font-size:.85rem;font-weight:600;">Select Document File</label><input type="file" name="doc_file" style="width:100%;padding:8px;" required></div><button type="submit" style="background:var(--accent-blue);color:#fff;border:none;padding:12px 24px;font-weight:bold;border-radius:8px;cursor:pointer;">Upload Resource</button></form><small style="color:#64748b;display:block;margin-top:8px;">Supported resources: PDF, Office Docs, Text, Archives, Images up to 50MB.</small></div><div style="margin-top:20px;"><h4 style="margin:0 0 16px 0;color:var(--text-dark);">Available Reference Archives</h4><div style="display:flex;flex-direction:column;gap:12px;">{% for file in uploaded_files %}<div class="file-item"><div class="file-info"><span class="name">{{ file['icon'] }} {{ file['display_name'] }}</span><span class="meta">Uploaded by: {{ file['uploader_name'] }} | Type: {{ file['file_type'].upper() }} | Size: {{ file['size_display'] }} | Downloads: {{ file['download_count'] }}</span></div><a href="/documents/download/{{ file['material_id'] }}" class="download-btn" target="_blank">Download <span class="count">({{ file['download_count'] }})</span></a></div>{% else %}<div class="empty-state">No reference documents published for this group forum sector yet.</div>{% endfor %}</div></div></div>

<!-- Settings tab -->
<div id="settings-tab" class="workspace-panel {% if active_tab == 'settings' %}active-panel{% endif %}">
<div class="panel-header"><h3>Account Settings</h3></div>
<div class="settings-form">
<h4 style="text-align:center;color:var(--text-dark);">Change Password</h4>
<form action="/change_password" method="POST">
<input type="password" name="current_password" placeholder="Current Password" required>
<input type="password" name="new_password" placeholder="New Password (min 6 chars)" required>
<input type="password" name="confirm_password" placeholder="Confirm New Password" required>
<button type="submit">Update Password</button>
</form>
</div>
</div>

</div> <!-- end main-workspace -->
<div class="toast-container" id="toastContainer"></div>
<script>
// ---------- Notification polling and badges ----------
function fetchNotifications() {
    fetch('/api/notifications')
        .then(response => response.json())
        .then(data => {
            const counts = data.counts || {};
            updateBadge('routineBadge', counts.routine || 0);
            updateBadge('forumBadge', counts.forum || 0);
            updateBadge('repoBadge', counts.document || 0);
            // DM badge (still from direct-messages)
            fetch('/api/direct-messages')
                .then(r => r.json())
                .then(dmData => {
                    const dmUnread = dmData.unread ? dmData.unread.length : 0;
                    updateBadge('dmBadge', dmUnread);
                })
                .catch(e => console.error('DM badge error:', e));
            // Show toasts for latest notifications
            const latest = data.latest || [];
            if (latest.length > 0) {
                latest.forEach(notif => {
                    let title = '';
                    if (notif.type === 'routine') title = 'New Lecture Routine';
                    else if (notif.type === 'forum') title = 'New Forum Message';
                    else if (notif.type === 'document') title = 'New Document Upload';
                    else title = 'Notification';
                    showToast(title, notif.message_text);
                });
            }
        })
        .catch(err => console.error('Notification fetch error:', err));
}

function updateBadge(elementId, count) {
    const badge = document.getElementById(elementId);
    if (!badge) return;
    if (count > 0) {
        badge.style.display = 'inline';
        badge.textContent = count;
    } else {
        badge.style.display = 'none';
    }
}

// ----- Mark read on tab click -----
function markTabRead(tabType) {
    let endpoint = '';
    if (tabType === 'timetable-tab') endpoint = '/api/mark_read/routine';
    else if (tabType === 'forum-tab') endpoint = '/api/mark_read/forum';
    else if (tabType === 'repo-tab') endpoint = '/api/mark_read/document';
    else return;
    fetch(endpoint, { method: 'POST' })
        .then(r => r.json())
        .then(data => {})
        .catch(err => console.error('Mark read error:', err));
}

// ----- Override switchPanel to mark read -----
const originalSwitchPanel = switchPanel;
switchPanel = function(panelId, btnElement) {
    originalSwitchPanel(panelId, btnElement);
    markTabRead(panelId);
};

// ----- Polling for forum chat (existing) -----
function pollForumChatEngine(){
    fetch('/api/messages')
        .then(r => r.json())
        .then(data => {
            const box = document.getElementById('forumChatContainer');
            if(!box) return;
            let html = "";
            if(data.length === 0) html = '<div class="empty-state">No messages yet. Start the conversation!</div>';
            else data.forEach(msg => {
                let cls = "";
                if(msg.sender_role === 'lecturer') cls = "teacher";
                if(msg.sender_role === 'rep') cls = "rep";
                html += `<div class="chat-bubble ${cls}"><div class="chat-meta">${msg.sender_name} [${msg.sender_role.toUpperCase()}]</div><div style="font-size:.95rem;color:var(--text-dark);word-wrap:break-word;">${msg.content}</div></div>`;
            });
            box.innerHTML = html;
            box.scrollTop = box.scrollHeight;
        })
        .catch(e => console.error(e));
}

// ----- DM polling (for DM badge and unread) -----
function checkDirectMessages(){
    fetch('/api/direct-messages')
        .then(r => r.json())
        .then(data => {
            const badge = document.getElementById('dmBadge');
            const unreadCount = data.unread ? data.unread.length : 0;
            if(unreadCount > 0){
                badge.style.display = 'inline';
                badge.textContent = unreadCount;
            } else {
                badge.style.display = 'none';
            }
            document.querySelectorAll('.dm-user-item').forEach(item => {
                const userId = item.getAttribute('data-userid');
                let count = 0;
                if(data.conversations){
                    const conv = data.conversations.find(c => c.user_id == userId);
                    if(conv) count = conv.unread_count || 0;
                }
                const existing = item.querySelector('.unread-badge');
                if(existing) existing.remove();
                if(count > 0){
                    const b = document.createElement('span');
                    b.className = 'unread-badge';
                    b.textContent = count;
                    item.appendChild(b);
                }
            });
            if(data.unread && data.unread.length > 0){
                data.unread.forEach(msg => {
                    showToast('New Message', `${msg.sender_full_name}: ${msg.content.substring(0,60)}${msg.content.length>60?'...':''}`);
                });
            }
        })
        .catch(e => console.error(e));
}

// ----- Toast function -----
function showToast(title, message){
    const container = document.getElementById('toastContainer');
    const toast = document.createElement('div');
    toast.className = 'toast';
    const time = new Date().toLocaleTimeString();
    toast.innerHTML = `<div class="toast-title">${title}</div><div class="toast-message">${message}</div><div class="toast-time">${time}</div>`;
    container.appendChild(toast);
    setTimeout(() => {
        if(toast.parentNode){
            toast.style.opacity = '0';
            toast.style.transition = 'opacity .3s';
            setTimeout(() => { if(toast.parentNode) toast.remove(); }, 300);
        }
    }, 5000);
    toast.onclick = function(){
        this.style.opacity = '0';
        setTimeout(() => { if(this.parentNode) this.remove(); }, 300);
    };
}

function scrollDMChat(){
    const container = document.getElementById('dmChatContainer');
    if(container) container.scrollTop = container.scrollHeight;
}

// ----- Start polling -----
setInterval(pollForumChatEngine, 3000);
setInterval(checkDirectMessages, 3000);
setInterval(fetchNotifications, 5000);

pollForumChatEngine();
setTimeout(checkDirectMessages, 1000);
setTimeout(fetchNotifications, 1500);
setTimeout(scrollDMChat, 100);
</script>
</body>
</html>
"""

ADMIN_DASHBOARD_TEMPLATE = """
<!DOCTYPE html>
<html>
<head><title>Admin Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;background:#0f111a;color:#fff;margin:0;padding:20px}
.wrapper{max-width:1200px;margin:0 auto}
.header{border-bottom:2px solid #4f46e5;padding-bottom:15px;margin-bottom:25px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
.header h1{margin:0;font-size:1.8rem;color:#38bdf8}
.header .sub{color:#94a3b8;font-size:.9rem}
.logout-btn{background:#ef4444;color:#fff;border:none;padding:10px 20px;border-radius:8px;font-weight:600;cursor:pointer;text-decoration:none;transition:background .2s}
.logout-btn:hover{background:#dc2626}
.section-box{background:#1e2235;border:1px solid rgba(255,255,255,0.06);border-radius:12px;padding:20px;margin-bottom:24px;overflow-x:auto}
.section-box h2{margin-top:0;font-size:1.2rem;color:#cbd5e0}
table{width:100%;border-collapse:collapse;font-size:.9rem}
th,td{padding:10px 12px;text-align:left;border-bottom:1px solid rgba(255,255,255,0.06)}
th{background:rgba(79,70,229,0.1);color:#94a3b8;font-weight:600;text-transform:uppercase;font-size:.75rem;letter-spacing:.5px}
td{color:#e2e8f0}
.badge{display:inline-block;padding:2px 8px;border-radius:12px;font-size:.7rem;font-weight:600;text-transform:uppercase}
.badge-admin{background:#ef4444;color:#fff}
.badge-lecturer{background:#3b82f6;color:#fff}
.badge-rep{background:#f59e0b;color:#1e293b}
.badge-student{background:#10b981;color:#fff}
.action-btn{background:transparent;border:1px solid #4f46e5;color:#4f46e5;padding:4px 12px;border-radius:6px;cursor:pointer;font-size:.8rem;transition:all .2s;text-decoration:none}
.action-btn:hover{background:#4f46e5;color:#fff}
.action-btn.danger{border-color:#ef4444;color:#ef4444}
.action-btn.danger:hover{background:#ef4444;color:#fff}
.form-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px;margin-top:12px}
.form-grid input,.form-grid select{background:#0f111a;border:1px solid rgba(255,255,255,0.1);color:#fff;padding:10px 12px;border-radius:8px;font-size:.9rem;width:100%}
.form-grid input:focus,.form-grid select:focus{border-color:#4f46e5;outline:none}
.form-grid button{background:#4f46e5;color:#fff;border:none;padding:10px;border-radius:8px;font-weight:600;cursor:pointer;transition:background .2s}
.form-grid button:hover{background:#4338ca}
.flash-message{background:rgba(79,70,229,0.15);color:#a5b4fc;padding:12px;border-radius:8px;margin-bottom:16px;border-left:4px solid #4f46e5}
.flash-message.danger{background:rgba(239,68,68,0.15);color:#fca5a5;border-left-color:#ef4444}
.flash-message.success{background:rgba(16,185,129,0.15);color:#6ee7b7;border-left-color:#10b981}
.password-copy{cursor:pointer;color:#38bdf8}
.password-copy:hover{text-decoration:underline}
.level-tag{background:#2d3748;padding:2px 8px;border-radius:4px;font-size:.75rem}
.change-pwd-form{display:inline-flex;gap:6px;align-items:center}
.change-pwd-form input{background:#0f111a;border:1px solid rgba(255,255,255,0.2);color:#fff;padding:4px 8px;border-radius:4px;width:100px;font-size:.8rem}
.change-pwd-form input:focus{border-color:#4f46e5;outline:none}
.change-pwd-form button{background:#10b981;color:#fff;border:none;padding:4px 10px;border-radius:4px;cursor:pointer;font-size:.8rem}
.change-pwd-form button:hover{background:#059669}
@media(max-width:600px){.form-grid{grid-template-columns:1fr}table{font-size:.75rem}th,td{padding:6px}.change-pwd-form{flex-wrap:wrap}}
</style>
</head>
<body>
<div class="wrapper">
<div class="header"><div><h1>Admin Dashboard</h1><div class="sub">Manage users, view credentials, verify schedules</div></div><a href="/logout" class="logout-btn">Logout</a></div>
{% with messages = get_flashed_messages(with_categories=true) %}{% if messages %}<div class="flash-message {% if messages[0][0]=='danger' %}danger{% elif messages[0][0]=='success' %}success{% endif %}">{{ messages[0][1] }}</div>{% endif %}{% endwith %}
<div class="section-box"><h2>Create New User (Lecturer or Class Rep)</h2>
<form action="/admin/create_user" method="POST" class="form-grid">
<input type="text" name="full_name" placeholder="Full Name" required>
<input type="text" name="matric_number" placeholder="Matric Number" required>
<input type="email" name="email" placeholder="Email" required>
<select name="role" required><option value="lecturer">Lecturer</option><option value="rep">Class Rep</option></select>
<select name="faculty" required><option value="Science">Science</option><option value="Engineering">Engineering</option><option value="Arts">Arts</option></select>
<select name="department" required><option value="Computer Science">Computer Science</option><option value="Microbiology">Microbiology</option><option value="Biochemistry">Biochemistry</option><option value="Mechanical Eng">Mechanical Eng</option><option value="Electrical Eng">Electrical Eng</option><option value="Civil Eng">Civil Eng</option></select>
<select name="level" id="levelSelect"><option value="">-- Level (for Rep only) --</option><option value="100">100</option><option value="200">200</option><option value="300">300</option><option value="400">400</option><option value="500">500</option></select>
<input type="password" name="password" placeholder="Password" required>
<button type="submit">Create User</button>
</form><small style="color:#94a3b8;">For Class Rep, select a level. For Lecturer, leave level empty.</small></div>

<div class="section-box"><h2>Pending Schedule Verifications</h2>{% if pending_schedules %}<table><thead><tr><th>Course</th><th>Dept</th><th>Level</th><th>Day</th><th>Time</th><th>Venue</th><th>Creator</th><th>Action</th></tr></thead><tbody>{% for row in pending_schedules %}<tr><td>{{ row['course_code'] }}</td><td>{{ row['department'] }}</td><td><span class="level-tag">{{ row['level'] }}</span></td><td>{{ row['day_of_week'] }}</td><td>{{ row['start_time'] }} - {{ row['end_time'] }}</td><td>{{ row['venue'] }}</td><td>ID: {{ row['creator_id'] }}</td><td><a href="/timetable/verify/{{ row['schedule_id'] }}/approve" class="action-btn">Approve</a> <a href="/timetable/verify/{{ row['schedule_id'] }}/reject" class="action-btn danger">Reject</a></td></tr>{% endfor %}</tbody></table>{% else %}<p style="color:#94a3b8;">No pending schedules.</p>{% endif %}</div>

<div class="section-box"><h2>All Users (with Login Credentials)</h2><table><thead><tr><th>#</th><th>Full Name</th><th>Matric</th><th>Email</th><th>Role</th><th>Dept</th><th>Level</th><th>Password</th><th>Change Password</th><th>Action</th></tr></thead><tbody>{% for u in users %}<tr><td>{{ u['user_id'] }}</td><td>{{ u['full_name'] }}</td><td>{{ u['matric_number'] }}</td><td>{{ u['email'] }}</td><td><span class="badge badge-{{ u['role'] }}">{{ u['role'].upper() }}</span></td><td>{{ u['department'] }}</td><td>{% if u['level'] %}{{ u['level'] }}{% else %}—{% endif %}</td><td><span class="password-copy" onclick="copyPassword('{{ u['plain_password'] }}')" title="Click to copy">{{ u['plain_password'] or 'N/A' }}</span></td>
<td>
{% if u['role'] != 'admin' %}
<form action="/admin/change_password/{{ u['user_id'] }}" method="POST" class="change-pwd-form">
<input type="password" name="new_password" placeholder="New pwd" required>
<button type="submit">Update</button>
</form>
{% else %}
<span style="color:#64748b;">—</span>
{% endif %}
</td>
<td>{% if u['role'] != 'admin' %}<form action="/admin/remove_user/{{ u['user_id'] }}" method="POST" style="display:inline;"><button type="submit" class="action-btn danger" onclick="return confirm('Delete this user?')">Delete</button></form>{% else %}<span style="color:#64748b;">Immutable</span>{% endif %}</td></tr>{% endfor %}</tbody></table></div></div>
<script>
function copyPassword(pwd){if(!pwd)return;navigator.clipboard.writeText(pwd).then(()=>{alert('Password copied: '+pwd);}).catch(()=>{const t=document.createElement('textarea');t.value=pwd;document.body.appendChild(t);t.select();document.execCommand('copy');document.body.removeChild(t);alert('Password copied: '+pwd);});}
document.addEventListener('DOMContentLoaded',function(){const roleSelect=document.querySelector('select[name="role"]');const levelSelect=document.getElementById('levelSelect');function toggleLevel(){if(roleSelect.value==='rep'){levelSelect.style.display='block';levelSelect.required=true;}else{levelSelect.style.display='none';levelSelect.required=false;}}roleSelect.addEventListener('change',toggleLevel);toggleLevel();});
</script>
</body>
</html>
"""

# ---------- RUN (for local testing) ----------
if __name__ == "__main__":
    # For local testing (not used on Render)
    app.run(host="0.0.0.0", port=5000, debug=False)