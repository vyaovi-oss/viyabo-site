"""
Portfolio VIYABO - viyabo.me
Site Flask avec panel admin (projets, logos clients, galerie).
Base de données : Neon (PostgreSQL) en ligne, SQLite en local.
Images : Cloudinary.
"""
import os
import re
import hmac
import secrets
import sqlite3
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-a-changer")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024  # 4 Mo max par image (limite Vercel)

DATABASE_URL = os.environ.get("DATABASE_URL", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
IS_POSTGRES = DATABASE_URL.startswith("postgres")

# ---------------------------------------------------------------- Cloudinary
CLOUDINARY_READY = False
if os.environ.get("CLOUDINARY_URL") or os.environ.get("CLOUDINARY_API_SECRET"):
    import cloudinary
    import cloudinary.uploader
    if not os.environ.get("CLOUDINARY_URL"):
        cloudinary.config(
            cloud_name=os.environ.get("CLOUDINARY_CLOUD_NAME", "kp0xx3bk"),
            api_key=os.environ.get("CLOUDINARY_API_KEY"),
            api_secret=os.environ.get("CLOUDINARY_API_SECRET"),
            secure=True,
        )
    CLOUDINARY_READY = True


def upload_image(file_storage, folder):
    """Envoie une image sur Cloudinary et renvoie son lien."""
    if not file_storage or not file_storage.filename:
        return None
    if not CLOUDINARY_READY:
        raise RuntimeError("Cloudinary n'est pas configuré (variables Render).")
    result = cloudinary.uploader.upload(
        file_storage, folder=f"viyabo/{folder}", resource_type="image")
    url = result["secure_url"]
    # Optimisation automatique (format et qualité)
    return url.replace("/upload/", "/upload/f_auto,q_auto/", 1)


# ------------------------------------------------------------ Base de données
def get_db():
    if IS_POSTGRES:
        import psycopg2
        import psycopg2.extras
        conn = psycopg2.connect(DATABASE_URL, sslmode="require")
        return conn
    conn = sqlite3.connect(os.path.join(os.path.dirname(__file__), "local.db"))
    conn.row_factory = sqlite3.Row
    return conn


def query(sql, params=(), one=False, commit=False):
    """Exécute une requête. Écrire les paramètres avec ? (converti pour Postgres)."""
    if IS_POSTGRES:
        sql = sql.replace("?", "%s")
    conn = get_db()
    try:
        if IS_POSTGRES:
            import psycopg2.extras
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        else:
            cur = conn.cursor()
        cur.execute(sql, params)
        rows = None
        if not commit:
            rows = cur.fetchall()
            rows = [dict(r) for r in rows]
        conn.commit()
        if one:
            return rows[0] if rows else None
        return rows
    finally:
        conn.close()


def init_db():
    pk = "SERIAL PRIMARY KEY" if IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"
    query(f"""CREATE TABLE IF NOT EXISTS projects (
        id {pk}, name TEXT NOT NULL, kind TEXT, via TEXT, description TEXT,
        logo_url TEXT, position INTEGER DEFAULT 0)""", commit=True)
    query(f"""CREATE TABLE IF NOT EXISTS clients (
        id {pk}, name TEXT NOT NULL, logo_url TEXT, position INTEGER DEFAULT 0)""",
          commit=True)
    query(f"""CREATE TABLE IF NOT EXISTS gallery (
        id {pk}, kind TEXT NOT NULL, url TEXT NOT NULL, caption TEXT,
        position INTEGER DEFAULT 0)""", commit=True)

    seed_and_dedupe()


SEED_PROJECTS = [
    ("Coris Bank", "Formation IA", "Viyabo Média",
     "Formation de 3 jours de l'équipe communication : IA et vidéos motion design."),
    ("Moneco", "Influence", "Influence228",
     "Marque signée avec Influence228 pour ses campagnes avec des créateurs."),
    ("Kaera Cosmétique", "Influence", "Influence228",
     "Campagne de marketing d'influence avec notre réseau de créateurs."),
    ("Orange Sénégal & Canal+", "Influence", "SENINFLUENCEURS",
     "Contenus et rapports de campagne d'influence."),
    ("Déclic Travel Sénégal", "Motion design", "Viyabo Média",
     "Vidéos motion design et visuels pour les réseaux sociaux."),
    ("Town Shop", "Motion design", "Viyabo Média",
     "Vidéos produits en motion design (téléphones, électroménager)."),
    ("CADIOR TRANSIT", "Site web", "Viyabo Média",
     "Site vitrine pour une entreprise de transit et logistique."),
    ("RH PORTAGE", "Logo", "Viyabo Média",
     "Création de l'identité visuelle et du logo."),
]
SEED_CLIENTS = ["Moneco", "Sanekh", "Aziz Niane", "Coris Bank",
                "Déclic Travel Sénégal", "Town Shop", "Kaera Cosmétique",
                "CADIOR TRANSIT", "RH PORTAGE", "SENINFLUENCEURS",
                "Serigne Dame International"]


def seed_and_dedupe():
    """Ajoute le contenu de départ une seule fois, même si plusieurs copies
    du site démarrent en même temps, et retire les doublons de départ."""
    conn = get_db()
    try:
        cur = conn.cursor()
        ph = "%s" if IS_POSTGRES else "?"
        if IS_POSTGRES:
            cur.execute("SELECT pg_advisory_xact_lock(228228)")  # verrou
        cur.execute("SELECT COUNT(*) FROM projects")
        if cur.fetchone()[0] == 0:
            for i, (n, k, v, d) in enumerate(SEED_PROJECTS):
                cur.execute("INSERT INTO projects (name, kind, via, description, position) "
                            f"VALUES ({ph}, {ph}, {ph}, {ph}, {ph})", (n, k, v, d, i))
        cur.execute("SELECT COUNT(*) FROM clients")
        if cur.fetchone()[0] == 0:
            for i, n in enumerate(SEED_CLIENTS):
                cur.execute(f"INSERT INTO clients (name, position) VALUES ({ph}, {ph})", (n, i))
        # Doublons créés au tout premier démarrage : on garde le premier
        cur.execute("""DELETE FROM projects WHERE logo_url IS NULL AND id NOT IN (
            SELECT MIN(id) FROM projects GROUP BY name, kind, via, description)""")
        cur.execute("""DELETE FROM clients WHERE logo_url IS NULL AND id NOT IN (
            SELECT MIN(id) FROM clients GROUP BY name)""")
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------- Vidéos
def video_embed(url):
    """Transforme un lien YouTube ou TikTok en lien intégrable."""
    m = re.search(r"(?:youtu\.be/|v=|shorts/|embed/)([\w-]{11})", url)
    if m:
        return f"https://www.youtube.com/embed/{m.group(1)}"
    m = re.search(r"tiktok\.com/.*/video/(\d+)", url)
    if m:
        return f"https://www.tiktok.com/embed/v2/{m.group(1)}"
    return None


app.jinja_env.globals["video_embed"] = video_embed


# ---------------------------------------------------------------- Admin
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("admin_login"))
        if request.method == "POST":
            token = request.form.get("csrf", "")
            if not hmac.compare_digest(token, session.get("csrf", "")):
                abort(400)
        return view(*args, **kwargs)
    return wrapper


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        pw = request.form.get("password", "")
        if ADMIN_PASSWORD and hmac.compare_digest(pw, ADMIN_PASSWORD):
            session.clear()
            session["admin"] = True
            return redirect(url_for("admin_home"))
        flash("Mot de passe incorrect.")
    return render_template("admin/login.html")


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_home():
    return render_template(
        "admin/dashboard.html",
        projects=query("SELECT * FROM projects ORDER BY position, id"),
        clients=query("SELECT * FROM clients ORDER BY position, id"),
        gallery=query("SELECT * FROM gallery ORDER BY position, id"),
        cloudinary_ready=CLOUDINARY_READY,
    )


def safe_upload(field, folder):
    try:
        return upload_image(request.files.get(field), folder)
    except Exception as e:  # message clair dans le panel
        flash(f"Erreur d'envoi de l'image : {e}")
        return None


@app.route("/admin/projects/add", methods=["POST"])
@admin_required
def add_project():
    f = request.form
    logo = safe_upload("logo", "projets")
    query("INSERT INTO projects (name, kind, via, description, logo_url, position) "
          "VALUES (?, ?, ?, ?, ?, ?)",
          (f["name"], f.get("kind"), f.get("via"), f.get("description"), logo,
           int(f.get("position") or 0)), commit=True)
    flash("Projet ajouté.")
    return redirect(url_for("admin_home") + "#projets")


@app.route("/admin/projects/<int:pid>/edit", methods=["POST"])
@admin_required
def edit_project(pid):
    f = request.form
    logo = safe_upload("logo", "projets")
    if logo:
        query("UPDATE projects SET logo_url=? WHERE id=?", (logo, pid), commit=True)
    query("UPDATE projects SET name=?, kind=?, via=?, description=?, position=? "
          "WHERE id=?",
          (f["name"], f.get("kind"), f.get("via"), f.get("description"),
           int(f.get("position") or 0), pid), commit=True)
    flash("Projet modifié.")
    return redirect(url_for("admin_home") + "#projets")


@app.route("/admin/clients/add", methods=["POST"])
@admin_required
def add_client():
    logo = safe_upload("logo", "clients")
    query("INSERT INTO clients (name, logo_url, position) VALUES (?, ?, ?)",
          (request.form["name"], logo, int(request.form.get("position") or 0)),
          commit=True)
    flash("Client ajouté.")
    return redirect(url_for("admin_home") + "#clients")


@app.route("/admin/clients/<int:cid>/logo", methods=["POST"])
@admin_required
def client_logo(cid):
    logo = safe_upload("logo", "clients")
    if logo:
        query("UPDATE clients SET logo_url=? WHERE id=?", (logo, cid), commit=True)
        flash("Logo mis à jour.")
    return redirect(url_for("admin_home") + "#clients")


@app.route("/admin/gallery/add", methods=["POST"])
@admin_required
def add_gallery():
    f = request.form
    caption = f.get("caption")
    if f.get("kind") == "video":
        url = f.get("video_url", "").strip()
        if not video_embed(url):
            flash("Lien vidéo non reconnu : colle un lien YouTube ou TikTok.")
            return redirect(url_for("admin_home") + "#galerie")
        query("INSERT INTO gallery (kind, url, caption) VALUES ('video', ?, ?)",
              (url, caption), commit=True)
    else:
        url = safe_upload("photo", "galerie")
        if not url:
            return redirect(url_for("admin_home") + "#galerie")
        query("INSERT INTO gallery (kind, url, caption) VALUES ('photo', ?, ?)",
              (url, caption), commit=True)
    flash("Ajouté à la galerie.")
    return redirect(url_for("admin_home") + "#galerie")


@app.route("/admin/<table>/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_item(table, item_id):
    if table not in ("projects", "clients", "gallery"):
        abort(404)
    query(f"DELETE FROM {table} WHERE id=?", (item_id,), commit=True)
    flash("Supprimé.")
    anchors = {"projects": "#projets", "clients": "#clients", "gallery": "#galerie"}
    return redirect(url_for("admin_home") + anchors[table])


# ---------------------------------------------------------------- Pages
@app.route("/")
def home():
    clients = query("SELECT * FROM clients ORDER BY position, id")
    return render_template("index.html", clients=clients, page="accueil")


@app.route("/a-propos")
def about():
    return render_template("apropos.html", page="apropos")


@app.route("/realisations")
def work():
    return render_template(
        "realisations.html", page="realisations",
        projects=query("SELECT * FROM projects ORDER BY position, id"),
        gallery=query("SELECT * FROM gallery ORDER BY position, id DESC"))


@app.route("/contact")
def contact():
    return render_template("contact.html", page="contact")


@app.errorhandler(413)
def too_large(e):
    flash("Image trop lourde : 4 Mo maximum. Réduis-la (ex : squoosh.app) puis réessaie.")
    return redirect(url_for("admin_home"))


@app.errorhandler(404)
def not_found(e):
    return render_template("404.html", page=""), 404


with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=True)
