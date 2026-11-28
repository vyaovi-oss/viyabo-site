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
import html
import unicodedata
from datetime import date
from functools import wraps

from markupsafe import Markup

from flask import (Flask, render_template, request, redirect, url_for,
                   session, flash, abort, Response, g)

from posts_seed import SEED_POSTS
from i18n import T, SEED_PROJECTS_EN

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
    """Ouvre une nouvelle connexion (utilisée au démarrage et pour les écritures groupées)."""
    if IS_POSTGRES:
        import psycopg2
        return psycopg2.connect(DATABASE_URL, sslmode="require", connect_timeout=10,
                                keepalives=1, keepalives_idle=30)
    conn = sqlite3.connect(os.path.join(os.path.dirname(__file__), "local.db"))
    conn.row_factory = sqlite3.Row
    return conn


_shared = {"conn": None}


def _shared_conn():
    """Une seule connexion réutilisée tant que le serveur reste allumé :
    évite de refaire la connexion sécurisée à chaque requête (beaucoup plus rapide)."""
    conn = _shared["conn"]
    if conn is None or (IS_POSTGRES and conn.closed):
        conn = get_db()
        if IS_POSTGRES:
            conn.autocommit = True
        _shared["conn"] = conn
    return conn


def _drop_shared():
    try:
        if _shared["conn"] is not None:
            _shared["conn"].close()
    except Exception:
        pass
    _shared["conn"] = None


def query(sql, params=(), one=False, commit=False):
    """Exécute une requête. Écrire les paramètres avec ? (converti pour Postgres)."""
    if IS_POSTGRES:
        import psycopg2
        import psycopg2.extras
        sql = sql.replace("?", "%s")
        for attempt in (1, 2):  # si la connexion a été coupée, on reconnecte une fois
            try:
                conn = _shared_conn()
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute(sql, params or None)
                    rows = None if commit else [dict(r) for r in cur.fetchall()]
                break
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                _drop_shared()
                if attempt == 2:
                    raise
    else:
        conn = get_db()
        try:
            cur = conn.cursor()
            cur.execute(sql, params)
            rows = None if commit else [dict(r) for r in cur.fetchall()]
            conn.commit()
        finally:
            conn.close()
    if one:
        return rows[0] if rows else None
    return rows


def init_db():
    """Crée les tables et le contenu de départ, en une seule connexion."""
    pk = "SERIAL PRIMARY KEY" if IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"
    statements = [
        f"""CREATE TABLE IF NOT EXISTS projects (
            id {pk}, name TEXT NOT NULL, kind TEXT, via TEXT, description TEXT,
            logo_url TEXT, position INTEGER DEFAULT 0)""",
        f"""CREATE TABLE IF NOT EXISTS clients (
            id {pk}, name TEXT NOT NULL, logo_url TEXT, position INTEGER DEFAULT 0)""",
        f"""CREATE TABLE IF NOT EXISTS gallery (
            id {pk}, kind TEXT NOT NULL, url TEXT NOT NULL, caption TEXT,
            position INTEGER DEFAULT 0)""",
        f"""CREATE TABLE IF NOT EXISTS posts (
            id {pk}, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
            description TEXT, cover_url TEXT, content TEXT,
            published INTEGER DEFAULT 1, created_at TEXT)""",
        "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)",
    ]
    new_columns = [("projects", "kind_en", "TEXT"), ("projects", "description_en", "TEXT"),
                   ("posts", "lang", "TEXT DEFAULT 'fr'"), ("posts", "translation_slug", "TEXT")]
    conn = get_db()
    try:
        cur = conn.cursor()
        for s in statements:
            cur.execute(s)
        for table, column, definition in new_columns:
            if IS_POSTGRES:
                cur.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
            else:
                try:
                    cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                except sqlite3.OperationalError:
                    pass  # la colonne existe déjà
        conn.commit()
        seed_and_dedupe(conn)
    finally:
        conn.close()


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


def seed_and_dedupe(conn=None):
    """Ajoute le contenu de départ une seule fois, même si plusieurs copies
    du site démarrent en même temps, et retire les doublons de départ."""
    own = conn is None
    if own:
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
        for post in SEED_POSTS:
            cur.execute(f"SELECT id FROM posts WHERE slug = {ph}", (post["slug"],))
            if not cur.fetchone():
                cur.execute("INSERT INTO posts (slug, title, description, content, published, "
                            "created_at, lang, translation_slug) "
                            f"VALUES ({ph}, {ph}, {ph}, {ph}, 1, {ph}, {ph}, {ph})",
                            (post["slug"], post["title"], post["description"],
                             post["content"], post["date"], post["lang"], post["translation"]))
            else:
                cur.execute(f"UPDATE posts SET translation_slug = {ph} "
                            f"WHERE slug = {ph} AND translation_slug IS NULL",
                            (post["translation"], post["slug"]))
        cur.execute("UPDATE posts SET lang = 'fr' WHERE lang IS NULL")
        for name, (kind_en, desc_en) in SEED_PROJECTS_EN.items():
            cur.execute(f"UPDATE projects SET kind_en = {ph}, description_en = {ph} "
                        f"WHERE name = {ph} AND description_en IS NULL",
                        (kind_en, desc_en, name))
        conn.commit()
    finally:
        if own:
            conn.close()


# ---------------------------------------------------------------- Blog
def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:80] or "article"


def _inline(t):
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)

    def link(m):
        label, url = m.group(1), m.group(2)
        if not (url.startswith("http://") or url.startswith("https://") or url.startswith("/")):
            return label
        ext = ' target="_blank" rel="noopener"' if url.startswith("http") else ""
        return f'<a href="{url}"{ext}>{label}</a>'
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, t)


def render_article(text):
    """Mise en forme simple : ## titre, ### sous-titre, - liste, 1. liste,
    **gras**, *italique*, [lien](url). Le HTML tapé est neutralisé."""
    out, para, lst, lst_tag = [], [], [], None

    def flush():
        nonlocal para, lst, lst_tag
        if para:
            out.append("<p>" + _inline(" ".join(para)) + "</p>")
            para = []
        if lst:
            out.append(f"<{lst_tag}>" + "".join(f"<li>{_inline(i)}</li>" for i in lst) + f"</{lst_tag}>")
            lst, lst_tag = [], None

    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        line = html.escape(raw.strip(), quote=True)
        if not line:
            flush()
        elif line.startswith("### "):
            flush(); out.append(f"<h3>{_inline(line[4:])}</h3>")
        elif line.startswith("## "):
            flush(); out.append(f"<h2>{_inline(line[3:])}</h2>")
        elif line.startswith("- "):
            if para or lst_tag == "ol":
                flush()
            lst_tag = "ul"; lst.append(line[2:])
        elif re.match(r"^\d+\. ", line):
            if para or lst_tag == "ul":
                flush()
            lst_tag = "ol"; lst.append(re.sub(r"^\d+\. ", "", line))
        else:
            if lst:
                flush()
            para.append(line)
    flush()
    return Markup("\n".join(out))


app.jinja_env.globals["render_article"] = render_article


def reading_time(text):
    return max(1, round(len((text or "").split()) / 200))


app.jinja_env.globals["reading_time"] = reading_time


def date_fr(iso):
    mois = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
            "août", "septembre", "octobre", "novembre", "décembre"]
    try:
        y, m, d = (int(x) for x in str(iso)[:10].split("-"))
        return f"{d} {mois[m - 1]} {y}"
    except Exception:
        return iso or ""


app.jinja_env.globals["date_fr"] = date_fr


# ---------------------------------------------------------------- Vidéos
def video_embed(url):
    """Transforme un lien YouTube, TikTok, Instagram ou Facebook en lien intégrable."""
    url = (url or "").strip()
    m = re.search(r"(?:youtu\.be/|v=|shorts/|embed/)([\w-]{11})", url)
    if m:
        return f"https://www.youtube.com/embed/{m.group(1)}"
    m = re.search(r"tiktok\.com/.*/video/(\d+)", url)
    if m:
        return f"https://www.tiktok.com/embed/v2/{m.group(1)}"
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(p|reel|reels|tv)/([\w-]+)", url)
    if m:
        kind = "reel" if m.group(1) in ("reel", "reels") else m.group(1)
        return f"https://www.instagram.com/{kind}/{m.group(2)}/embed"
    if re.search(r"(facebook\.com|fb\.watch)/", url):
        from urllib.parse import quote
        return ("https://www.facebook.com/plugins/video.php?show_text=false&href="
                + quote(url, safe=""))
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
        projects=query(f"SELECT * FROM projects ORDER BY {ORDERS['projects']}"),
        clients=query(f"SELECT * FROM clients ORDER BY {ORDERS['clients']}"),
        gallery=query(f"SELECT * FROM gallery ORDER BY {ORDERS['gallery']}"),
        posts=query("SELECT * FROM posts ORDER BY created_at DESC, id DESC"),
        settings=get_settings(), companies=COMPANIES, socials_list=SOCIALS,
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
    query("INSERT INTO projects (name, kind, via, description, kind_en, description_en, "
          "logo_url, position) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
          (f["name"], f.get("kind"), f.get("via"), f.get("description"),
           f.get("kind_en"), f.get("description_en"), logo,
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
    query("UPDATE projects SET name=?, kind=?, via=?, description=?, kind_en=?, "
          "description_en=?, position=? WHERE id=?",
          (f["name"], f.get("kind"), f.get("via"), f.get("description"),
           f.get("kind_en"), f.get("description_en"),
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


COMPANIES = {"viyabo": "Viyabo Média", "influence228": "Influence228"}


def get_settings():
    return {r["key"]: r["value"] for r in query("SELECT key, value FROM settings")}


def set_setting(key, value):
    query("INSERT INTO settings (key, value) VALUES (?, ?) "
          "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value), commit=True)


@app.route("/admin/company/<company>/logo", methods=["POST"])
@admin_required
def company_logo(company):
    if company not in COMPANIES:
        abort(404)
    if request.form.get("remove"):
        query("DELETE FROM settings WHERE key=?", (f"logo_{company}",), commit=True)
        flash(f"Logo {COMPANIES[company]} retiré.")
    else:
        logo = safe_upload("logo", "entreprises")
        if logo:
            set_setting(f"logo_{company}", logo)
            flash(f"Logo {COMPANIES[company]} mis à jour.")
    return redirect(url_for("admin_home") + "#entreprises")


SOCIALS = [("linkedin", "LinkedIn"), ("instagram", "Instagram"), ("tiktok", "TikTok"),
           ("facebook", "Facebook"), ("youtube", "YouTube"), ("x", "X (Twitter)")]


@app.route("/admin/socials", methods=["POST"])
@admin_required
def save_socials():
    bad = []
    for key, label in SOCIALS:
        url = (request.form.get(key) or "").strip()
        if url and not url.startswith(("https://", "http://")):
            url = "https://" + url
        if url and not re.match(r"^https?://[^\s<>\"']+$", url):
            bad.append(label)
            continue
        if url:
            set_setting(f"social_{key}", url)
        else:
            query("DELETE FROM settings WHERE key=?", (f"social_{key}",), commit=True)
    flash("Liens non valides : " + ", ".join(bad) if bad else "Réseaux sociaux enregistrés.")
    return redirect(url_for("admin_home") + "#reseaux")


def next_position(table):
    row = query(f"SELECT MAX(position) AS m FROM {table}", one=True)
    return (row["m"] if row and row["m"] is not None else -1) + 1


@app.route("/admin/gallery/add", methods=["POST"])
@admin_required
def add_gallery():
    f = request.form
    caption = f.get("caption")
    if f.get("kind") == "video":
        url = f.get("video_url", "").strip()
        if not video_embed(url):
            flash("Lien vidéo non reconnu : colle un lien YouTube, TikTok, Instagram ou Facebook.")
            return redirect(url_for("admin_home") + "#galerie")
        query("INSERT INTO gallery (kind, url, caption, position) VALUES ('video', ?, ?, ?)",
              (url, caption, next_position("gallery")), commit=True)
    else:
        url = safe_upload("photo", "galerie")
        if not url:
            return redirect(url_for("admin_home") + "#galerie")
        query("INSERT INTO gallery (kind, url, caption, position) VALUES ('photo', ?, ?, ?)",
              (url, caption, next_position("gallery")), commit=True)
    flash("Ajouté à la galerie.")
    return redirect(url_for("admin_home") + "#galerie")


def unique_slug(base, exclude_id=None):
    slug, n = base, 2
    while True:
        row = query("SELECT id FROM posts WHERE slug=?", (slug,), one=True)
        if not row or row["id"] == exclude_id:
            return slug
        slug = f"{base}-{n}"; n += 1


def link_translation(slug, other_slug):
    """Relie deux articles (FR <-> EN) dans les deux sens."""
    other_slug = (other_slug or "").strip() or None
    query("UPDATE posts SET translation_slug=? WHERE slug=?", (other_slug, slug), commit=True)
    if other_slug:
        query("UPDATE posts SET translation_slug=? WHERE slug=?", (slug, other_slug), commit=True)


@app.route("/admin/posts/add", methods=["POST"])
@admin_required
def add_post():
    f = request.form
    slug = unique_slug(slugify(f.get("slug") or f["title"]))
    cover = safe_upload("cover", "blog")
    lang = "en" if f.get("lang") == "en" else "fr"
    query("INSERT INTO posts (slug, title, description, cover_url, content, published, "
          "created_at, lang) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
          (slug, f["title"], f.get("description"), cover, f.get("content"),
           1 if f.get("published") else 0, date.today().isoformat(), lang), commit=True)
    link_translation(slug, f.get("translation_slug"))
    flash("Article enregistré.")
    return redirect(url_for("admin_home") + "#blog")


@app.route("/admin/posts/<int:pid>/edit", methods=["POST"])
@admin_required
def edit_post(pid):
    f = request.form
    old = query("SELECT slug FROM posts WHERE id=?", (pid,), one=True)
    if not old:
        abort(404)
    slug = unique_slug(slugify(f.get("slug") or f["title"]), exclude_id=pid)
    cover = safe_upload("cover", "blog")
    if cover:
        query("UPDATE posts SET cover_url=? WHERE id=?", (cover, pid), commit=True)
    lang = "en" if f.get("lang") == "en" else "fr"
    query("UPDATE posts SET slug=?, title=?, description=?, content=?, published=?, lang=? "
          "WHERE id=?",
          (slug, f["title"], f.get("description"), f.get("content"),
           1 if f.get("published") else 0, lang, pid), commit=True)
    if slug != old["slug"]:  # garder les liens de traduction à jour
        query("UPDATE posts SET translation_slug=? WHERE translation_slug=?",
              (slug, old["slug"]), commit=True)
    link_translation(slug, f.get("translation_slug"))
    flash("Article modifié.")
    return redirect(url_for("admin_home") + "#blog")


ORDERS = {"projects": "position, id", "clients": "position, id",
          "gallery": "position, id DESC"}
ANCHORS = {"projects": "#projets", "clients": "#clients", "gallery": "#galerie",
           "posts": "#blog"}


@app.route("/admin/<table>/<int:item_id>/move/<direction>", methods=["POST"])
@admin_required
def move_item(table, item_id, direction):
    """Monte (up) ou descend (down) un élément d'une place."""
    if table not in ORDERS or direction not in ("up", "down"):
        abort(404)
    ids = [r["id"] for r in query(f"SELECT id FROM {table} ORDER BY {ORDERS[table]}")]
    if item_id in ids:
        i = ids.index(item_id)
        j = i - 1 if direction == "up" else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
            conn = get_db()
            try:
                cur = conn.cursor()
                ph = "%s" if IS_POSTGRES else "?"
                for pos, rid in enumerate(ids):
                    cur.execute(f"UPDATE {table} SET position={ph} WHERE id={ph}", (pos, rid))
                conn.commit()
            finally:
                conn.close()
    return redirect(url_for("admin_home") + ANCHORS[table])


@app.route("/admin/<table>/<int:item_id>/delete", methods=["POST"])
@admin_required
def delete_item(table, item_id):
    if table not in ("projects", "clients", "gallery", "posts"):
        abort(404)
    query(f"DELETE FROM {table} WHERE id=?", (item_id,), commit=True)
    flash("Supprimé.")
    anchors = {"projects": "#projets", "clients": "#clients", "gallery": "#galerie",
               "posts": "#blog"}
    return redirect(url_for("admin_home") + anchors[table])


# ---------------------------------------------------------------- Langues
SITE_URL = os.environ.get("SITE_URL", "https://www.viyabo.me")

PAGES = {  # nom : (adresse FR, adresse EN)
    "home": ("/", "/en"),
    "about": ("/a-propos", "/en/about"),
    "work": ("/realisations", "/en/work"),
    "blog": ("/blog", "/en/blog"),
    "contact": ("/contact", "/en/contact"),
}


@app.before_request
def detect_lang():
    p = request.path
    g.lang = "en" if (p == "/en" or p.startswith("/en/")) else "fr"
    g.alt = None


def L(name, **kw):
    """Lien vers une page dans la langue en cours."""
    return url_for(name + ("_en" if g.get("lang") == "en" else ""), **kw)


def tr(key):
    lang = g.get("lang", "fr")
    return T[lang].get(key, T["fr"].get(key, key))


def pick(row, field):
    """Champ anglais s'il existe, sinon le français."""
    if g.get("lang") == "en" and row.get(field + "_en"):
        return row[field + "_en"]
    return row.get(field)


def date_fmt(iso):
    if g.get("lang") == "en":
        months = ["January", "February", "March", "April", "May", "June", "July",
                  "August", "September", "October", "November", "December"]
        try:
            y, m, d = (int(x) for x in str(iso)[:10].split("-"))
            return f"{months[m - 1]} {d}, {y}"
        except Exception:
            return iso or ""
    return date_fr(iso)


def _asset_version():
    import hashlib
    try:
        with open(os.path.join(os.path.dirname(__file__), "static", "css", "style.css"), "rb") as fh:
            return hashlib.md5(fh.read()).hexdigest()[:8]
    except OSError:
        return "1"


ASSET_V = _asset_version()
app.jinja_env.globals["ASSET_V"] = ASSET_V


@app.context_processor
def inject_lang():
    lang = g.get("lang", "fr")
    alt = g.get("alt") or {}
    socials = {}
    if not request.path.startswith("/admin"):
        try:
            socials = {k[7:]: v for k, v in get_settings().items() if k.startswith("social_")}
        except Exception as e:
            app.logger.warning("Réseaux sociaux non chargés : %s", e)
            socials = {}
    return {"lang": lang, "_": tr, "L": L, "pick": pick, "date_fmt": date_fmt, "socials": socials,
            "alt_fr": alt.get("fr"), "alt_en": alt.get("en"), "SITE_URL": SITE_URL}


def page_alt(name):
    fr, en = PAGES[name]
    g.alt = {"fr": fr, "en": en}


def register(name, view, extra=""):
    fr, en = PAGES[name]
    app.add_url_rule(fr + extra, name, view)
    app.add_url_rule(en + extra, name + "_en", view)


# ---------------------------------------------------------------- Pages
def home():
    page_alt("home")
    clients = query(f"SELECT * FROM clients ORDER BY {ORDERS['clients']}")
    return render_template("index.html", clients=clients, page="accueil",
                           settings=get_settings())


def about():
    page_alt("about")
    return render_template("apropos.html", page="apropos")


def work():
    page_alt("work")
    return render_template(
        "realisations.html", page="realisations",
        projects=query(f"SELECT * FROM projects ORDER BY {ORDERS['projects']}"),
        gallery=query(f"SELECT * FROM gallery ORDER BY {ORDERS['gallery']}"))


def contact():
    page_alt("contact")
    return render_template("contact.html", page="contact")


def blog():
    page_alt("blog")
    posts = query("SELECT * FROM posts WHERE published=1 AND lang=? "
                  "ORDER BY created_at DESC, id DESC", (g.lang,))
    return render_template("blog.html", page="blog", posts=posts)


def post(slug):
    p = query("SELECT * FROM posts WHERE slug=?", (slug,), one=True)
    if not p or (not p["published"] and not session.get("admin")):
        abort(404)
    if (p.get("lang") or "fr") != g.lang:  # mauvaise langue : bonne adresse
        return redirect(url_for("post_en" if p.get("lang") == "en" else "post", slug=slug), 301)
    other = None
    if p.get("translation_slug"):
        other = query("SELECT slug, lang FROM posts WHERE slug=? AND published=1",
                      (p["translation_slug"],), one=True)
    fr_blog, en_blog = PAGES["blog"]
    if g.lang == "fr":
        g.alt = {"fr": f"{fr_blog}/{slug}",
                 "en": f"{en_blog}/{other['slug']}" if other else en_blog}
    else:
        g.alt = {"en": f"{en_blog}/{slug}",
                 "fr": f"{fr_blog}/{other['slug']}" if other else fr_blog}
    g.has_translation = bool(other)
    others = query("SELECT slug, title, created_at FROM posts WHERE published=1 AND id<>? "
                   "AND lang=? ORDER BY created_at DESC, id DESC LIMIT 3", (p["id"], g.lang))
    return render_template("post.html", page="blog", p=p, others=others,
                           has_translation=bool(other))


register("home", home)
register("about", about)
register("work", work)
register("contact", contact)
register("blog", blog)
app.add_url_rule("/blog/<slug>", "post", post)
app.add_url_rule("/en/blog/<slug>", "post_en", post)


@app.route("/sitemap.xml")
def sitemap():
    def entry(fr, en, d=None):
        alts = ""
        if fr and en:
            alts = (f'<xhtml:link rel="alternate" hreflang="fr" href="{SITE_URL}{fr}"/>'
                    f'<xhtml:link rel="alternate" hreflang="en" href="{SITE_URL}{en}"/>')
        lm = f"<lastmod>{d[:10]}</lastmod>" if d else ""
        out = ""
        for u in (fr, en):
            if u:
                out += f"<url><loc>{SITE_URL}{u}</loc>{lm}{alts}</url>"
        return out

    items = "".join(entry(fr, en) for fr, en in PAGES.values())
    posts = {p["slug"]: p for p in query(
        "SELECT slug, lang, translation_slug, created_at FROM posts WHERE published=1")}
    done = set()
    for slug, p in posts.items():
        if slug in done:
            continue
        twin = posts.get(p["translation_slug"]) if p["translation_slug"] else None
        fr_p = p if (p["lang"] or "fr") == "fr" else twin
        en_p = p if p["lang"] == "en" else twin
        items += entry(f"/blog/{fr_p['slug']}" if fr_p else None,
                       f"/en/blog/{en_p['slug']}" if en_p else None, p["created_at"])
        done.update(x["slug"] for x in (fr_p, en_p) if x)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
           'xmlns:xhtml="http://www.w3.org/1999/xhtml">' + items + "</urlset>")
    return Response(xml, mimetype="application/xml")


@app.route("/robots.txt")
def robots():
    txt = f"User-agent: *\nDisallow: /admin\nSitemap: {SITE_URL}/sitemap.xml\n"
    return Response(txt, mimetype="text/plain")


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
