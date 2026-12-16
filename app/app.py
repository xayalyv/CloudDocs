"""
CloudDocs - Cloud-Based Document Management System (SaaS layer)

Roles:
  * User  - manages only his/her own documents (other users' documents are invisible: 404)
  * Admin - sees and manages the documents of all users and the full activity log.
            The admin role can only be given on the server (scripts/make_admin.sh),
            never through the website.

Functions:
  1. Register / log in / log out           (accounts, hashed passwords)
  2. Upload documents with metadata         (title, category, description)
  3. List, search and filter documents      (by text and category)
  4. View (PDF/images/text in browser) and download documents
  5. Edit documents                          (title, category, description, replace the file)
  6. Delete documents
  7. Activity log                            (own actions; admin sees everybody)
  8. Admin panel                             (all users, all documents, all activity)

Data flow:
  browser -> nginx (HTTPS) -> this Flask app -> PostgreSQL (metadata)
                                             -> /data/documents (file contents, data disk)
"""

import hashlib
import os
import uuid
from datetime import datetime, timezone
from functools import wraps

from flask import (Flask, abort, flash, jsonify, redirect, render_template,
                   request, send_from_directory, url_for)
from flask_login import (LoginManager, UserMixin, current_user, login_required,
                         login_user, logout_user)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import func, inspect, or_, text
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------------------
# Configuration (all secrets come from environment variables, never from code)
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ["SECRET_KEY"],
    SQLALCHEMY_DATABASE_URI=os.environ["DATABASE_URL"],
    SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
    UPLOAD_DIR=os.environ.get("UPLOAD_DIR", "/data/documents"),
    MAX_CONTENT_LENGTH=int(os.environ.get("MAX_UPLOAD_MB", "10")) * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
)
# Trust X-Forwarded-* headers from exactly one proxy (nginx)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

db = SQLAlchemy(app)
csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Please log in to access this page."

ALLOWED_EXTENSIONS = {"pdf", "docx", "xlsx", "pptx", "txt", "png", "jpg", "jpeg"}
PREVIEWABLE = {"pdf", "png", "jpg", "jpeg", "txt"}
CATEGORIES = ["Contract", "Report", "Invoice", "Certificate", "Personal", "Other"]


# ---------------------------------------------------------------------------
# Database models (tables in PostgreSQL)
# ---------------------------------------------------------------------------
def utcnow():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)   # set only on the server
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)


class Document(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    owner = db.relationship("User")
    title = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text, default="")
    original_name = db.Column(db.String(255), nullable=False)   # name shown to the user
    stored_name = db.Column(db.String(64), unique=True, nullable=False)  # random name on disk
    extension = db.Column(db.String(10), nullable=False)
    size_bytes = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)            # integrity checksum
    version = db.Column(db.Integer, nullable=False, default=1)   # +1 when the file is replaced
    uploaded_at = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=True)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)
    username = db.Column(db.String(50))
    action = db.Column(db.String(30), nullable=False)
    detail = db.Column(db.String(255), default="")
    ip = db.Column(db.String(45))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def audit(action, detail="", user=None):
    """Record a security-relevant event (login, upload, edit, delete...)."""
    user = user or (current_user if current_user.is_authenticated else None)
    db.session.add(AuditLog(
        user_id=user.id if user else None,
        username=user.username if user else None,
        action=action,
        detail=detail[:255],
        ip=request.remote_addr,
    ))
    db.session.commit()


def get_document_or_404(doc_id):
    """Authorization: the owner or an admin may access a document.
    For everybody else the document 'does not exist' (404)."""
    doc = db.session.get(Document, doc_id)
    if doc is None or (doc.owner_id != current_user.id and not current_user.is_admin):
        abort(404)
    return doc


def doc_label(doc):
    """Text for the activity log; marks admin actions on other users' documents."""
    label = f"doc#{doc.id} {doc.title}"
    if doc.owner_id != current_user.id:
        label += f" (owner: {doc.owner.username})"
    return label


def admin_required(view):
    """Only admins may open admin pages; everybody else gets 403 Forbidden."""
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            audit("ADMIN_DENIED", detail=request.path)
            abort(403)
        return view(*args, **kwargs)
    return wrapper


def save_upload(file):
    """Check the type, store the file under a random name and return its data."""
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        return None, ext
    data = file.read()
    stored_name = f"{uuid.uuid4().hex}.{ext}"   # random name: no path tricks, no collisions
    with open(os.path.join(app.config["UPLOAD_DIR"], stored_name), "wb") as fh:
        fh.write(data)
    return dict(original_name=os.path.basename(file.filename)[:255], stored_name=stored_name,
                extension=ext, size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest()), ext


def remove_file(stored_name):
    path = os.path.join(app.config["UPLOAD_DIR"], stored_name)
    if os.path.exists(path):
        os.remove(path)


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


app.jinja_env.filters["human_size"] = human_size


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        if not (3 <= len(username) <= 50) or not username.isalnum():
            flash("Username must be 3-50 letters/digits.", "error")
        elif len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        elif User.query.filter_by(username=username).first():
            flash("This username is already taken.", "error")
        else:
            # New accounts are always normal users (is_admin=False)
            user = User(username=username, password_hash=generate_password_hash(password))
            db.session.add(user)
            db.session.commit()
            audit("REGISTER", user=user)
            flash("Account created. You can log in now.", "success")
            return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            login_user(user)
            audit("LOGIN_OK", user=user)
            return redirect(url_for("index"))
        # Linked to the targeted account (if it exists) so its owner sees the attempt
        audit("LOGIN_FAIL", detail=f"username={username}", user=user)
        # Same message for wrong user and wrong password (no user enumeration)
        flash("Invalid username or password.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    audit("LOGOUT")
    logout_user()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Documents (every user works only with his/her own documents)
# ---------------------------------------------------------------------------
def search_documents(query, q, category):
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Document.title.ilike(like),
                                 Document.description.ilike(like),
                                 Document.original_name.ilike(like)))
    if category in CATEGORIES:
        query = query.filter_by(category=category)
    return query.order_by(Document.uploaded_at.desc()).all()


@app.route("/")
@login_required
def index():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "")
    docs = search_documents(Document.query.filter_by(owner_id=current_user.id), q, category)
    total_size = sum(d.size_bytes for d in docs)
    return render_template("index.html", docs=docs, q=q, category=category,
                           categories=CATEGORIES, total_size=total_size)


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        file = request.files.get("file")
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "")
        description = request.form.get("description", "").strip()

        if not file or file.filename == "":
            flash("Please choose a file.", "error")
            return render_template("upload.html", categories=CATEGORIES), 400
        if not title or category not in CATEGORIES:
            flash("Title and category are required.", "error")
            return render_template("upload.html", categories=CATEGORIES), 400
        info, ext = save_upload(file)
        if info is None:
            audit("UPLOAD_REJECTED", detail=f"type .{ext}: {file.filename}")
            flash(f"File type .{ext} is not allowed. Allowed: "
                  + ", ".join(sorted(ALLOWED_EXTENSIONS)), "error")
            return render_template("upload.html", categories=CATEGORIES), 400

        doc = Document(owner_id=current_user.id, title=title[:200], category=category,
                       description=description, **info)
        db.session.add(doc)
        db.session.commit()
        audit("UPLOAD", detail=f"doc#{doc.id} {doc.original_name}")
        flash(f'"{doc.title}" uploaded successfully.', "success")
        return redirect(url_for("index"))
    return render_template("upload.html", categories=CATEGORIES)


@app.route("/documents/<int:doc_id>")
@login_required
def detail(doc_id):
    doc = get_document_or_404(doc_id)
    return render_template("detail.html", doc=doc, previewable=doc.extension in PREVIEWABLE)


@app.route("/documents/<int:doc_id>/view")
@login_required
def view(doc_id):
    doc = get_document_or_404(doc_id)
    if doc.extension not in PREVIEWABLE:
        abort(404)
    audit("VIEW", detail=doc_label(doc))
    return send_from_directory(app.config["UPLOAD_DIR"], doc.stored_name,
                               as_attachment=False, download_name=doc.original_name)


@app.route("/documents/<int:doc_id>/download")
@login_required
def download(doc_id):
    doc = get_document_or_404(doc_id)
    audit("DOWNLOAD", detail=doc_label(doc))
    return send_from_directory(app.config["UPLOAD_DIR"], doc.stored_name,
                               as_attachment=True, download_name=doc.original_name)


@app.route("/documents/<int:doc_id>/edit", methods=["GET", "POST"])
@login_required
def edit(doc_id):
    doc = get_document_or_404(doc_id)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "")
        if not title or category not in CATEGORIES:
            flash("Title and category are required.", "error")
            return render_template("edit.html", doc=doc, categories=CATEGORIES), 400
        changes = []
        if title != doc.title or category != doc.category \
                or request.form.get("description", "").strip() != (doc.description or ""):
            changes.append("details")
        doc.title, doc.category = title[:200], category
        doc.description = request.form.get("description", "").strip()

        file = request.files.get("file")
        if file and file.filename:
            info, ext = save_upload(file)
            if info is None:
                db.session.rollback()
                audit("UPLOAD_REJECTED", detail=f"type .{ext}: {file.filename}")
                flash(f"File type .{ext} is not allowed.", "error")
                return render_template("edit.html", doc=doc, categories=CATEGORIES), 400
            remove_file(doc.stored_name)          # old version is removed from the disk
            for key, value in info.items():
                setattr(doc, key, value)
            doc.version = (doc.version or 1) + 1
            changes.append(f"new file v{doc.version}")
        doc.updated_at = utcnow()
        db.session.commit()
        audit("EDIT", detail=f"{doc_label(doc)}: {', '.join(changes) or 'no changes'}")
        flash(f'"{doc.title}" was updated.', "success")
        return redirect(url_for("detail", doc_id=doc.id))
    return render_template("edit.html", doc=doc, categories=CATEGORIES)


@app.route("/documents/<int:doc_id>/delete", methods=["POST"])
@login_required
def delete(doc_id):
    doc = get_document_or_404(doc_id)
    label = doc_label(doc)
    from_admin = doc.owner_id != current_user.id
    remove_file(doc.stored_name)
    title = doc.title
    db.session.delete(doc)
    db.session.commit()
    audit("DELETE", detail=label)
    flash(f'"{title}" was deleted.', "success")
    return redirect(url_for("admin_documents") if from_admin else url_for("index"))


@app.route("/activity")
@login_required
def activity():
    logs = (AuditLog.query.filter_by(user_id=current_user.id)
            .order_by(AuditLog.created_at.desc()).limit(100).all())
    return render_template("activity.html", logs=logs)


# ---------------------------------------------------------------------------
# Admin panel (only for users with is_admin = True)
# ---------------------------------------------------------------------------
@app.route("/admin")
@admin_required
def admin_documents():
    q = request.args.get("q", "").strip()
    category = request.args.get("category", "")
    owner = request.args.get("owner", "")
    query = Document.query
    if owner.isdigit():
        query = query.filter_by(owner_id=int(owner))
    docs = search_documents(query, q, category)
    stats = dict(users=User.query.count(), documents=Document.query.count(),
                 size=db.session.query(func.coalesce(func.sum(Document.size_bytes), 0)).scalar(),
                 events=AuditLog.query.count())
    return render_template("admin_documents.html", docs=docs, q=q, category=category, owner=owner,
                           categories=CATEGORIES, users=User.query.order_by(User.username).all(),
                           stats=stats)


@app.route("/admin/users")
@admin_required
def admin_users():
    rows = (db.session.query(User, func.count(Document.id), func.coalesce(func.sum(Document.size_bytes), 0))
            .outerjoin(Document, Document.owner_id == User.id)
            .group_by(User.id).order_by(User.username).all())
    last_seen = dict(db.session.query(AuditLog.user_id, func.max(AuditLog.created_at))
                     .group_by(AuditLog.user_id).all())
    return render_template("admin_users.html", rows=rows, last_seen=last_seen)


@app.route("/admin/activity")
@admin_required
def admin_activity():
    user = request.args.get("user", "")
    action = request.args.get("action", "")
    query = AuditLog.query
    if user.isdigit():
        query = query.filter_by(user_id=int(user))
    if action:
        query = query.filter_by(action=action)
    logs = query.order_by(AuditLog.created_at.desc()).limit(300).all()
    actions = [a for (a,) in db.session.query(AuditLog.action).distinct().order_by(AuditLog.action)]
    return render_template("admin_activity.html", logs=logs, user=user, action=action, actions=actions,
                           users=User.query.order_by(User.username).all())


# ---------------------------------------------------------------------------
# Health check (used by tests and monitoring) and error pages
# ---------------------------------------------------------------------------
@app.route("/health")
def health():
    try:
        db.session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    upload_ok = os.access(app.config["UPLOAD_DIR"], os.W_OK)
    status = "ok" if (db_ok and upload_ok) else "degraded"
    return jsonify(status=status, database=db_ok, storage_writable=upload_ok), \
        (200 if status == "ok" else 503)


@app.errorhandler(403)
def forbidden(e):
    return render_template("error.html", code=403, message="Access denied. This page is only for administrators."), 403


@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", code=404, message="Page or document not found."), 404


@app.errorhandler(413)
def too_large(e):
    return render_template("error.html", code=413,
                           message=f"File is too large (max {os.environ.get('MAX_UPLOAD_MB', '10')} MB)."), 413


@app.errorhandler(400)
def bad_request(e):
    return render_template("error.html", code=400,
                           message="Bad request (the form may have expired, please try again)."), 400


def upgrade_schema():
    """Add columns that were introduced after the first version, keeping all data."""
    insp = inspect(db.engine)
    user_cols = {c["name"] for c in insp.get_columns("user")}
    doc_cols = {c["name"] for c in insp.get_columns("document")}
    with db.engine.begin() as conn:
        if "is_admin" not in user_cols:
            conn.execute(text('ALTER TABLE "user" ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT FALSE'))
        if "version" not in doc_cols:
            conn.execute(text("ALTER TABLE document ADD COLUMN version INTEGER NOT NULL DEFAULT 1"))
        if "updated_at" not in doc_cols:
            conn.execute(text("ALTER TABLE document ADD COLUMN updated_at TIMESTAMP WITH TIME ZONE"))


# Create tables on startup (runs once in the Gunicorn master thanks to --preload)
with app.app_context():
    os.makedirs(app.config["UPLOAD_DIR"], exist_ok=True)
    db.create_all()
    upgrade_schema()
