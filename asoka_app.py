import os
import secrets
import shutil
import socket
import sqlite3
import time
import uuid

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template_string,
                   request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
# Render persistent disk: mount at /var/data; configurable via Environment.
DATA_DIR = os.environ.get("DATA_DIR", "/var/data" if os.path.isdir("/var/data") else BASE)
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.environ.get("DATABASE_PATH", os.path.join(DATA_DIR, "app.db"))
UPLOADS = os.environ.get("UPLOADS_PATH", os.path.join(DATA_DIR, "uploads"))
KEY_PATH = os.path.join(DATA_DIR, "secret.key")
os.makedirs(UPLOADS, exist_ok=True)
# One-time migration: preserve data from the old app-folder paths when a disk is mounted.
if os.path.abspath(DATA_DIR) != os.path.abspath(BASE):
    old_db = os.path.join(BASE, "app.db")
    if os.path.exists(old_db) and not os.path.exists(DB_PATH):
        shutil.copy2(old_db, DB_PATH)
    old_uploads = os.path.join(BASE, "uploads")
    if os.path.isdir(old_uploads):
        for filename in os.listdir(old_uploads):
            old_file = os.path.join(old_uploads, filename)
            new_file = os.path.join(UPLOADS, filename)
            if os.path.isfile(old_file) and not os.path.exists(new_file):
                shutil.copy2(old_file, new_file)
    old_key = os.path.join(BASE, "secret.key")
    if os.path.exists(old_key) and not os.path.exists(KEY_PATH):
        shutil.copy2(old_key, KEY_PATH)


def load_secret():
    """Секретный ключ создаётся один раз и хранится в файле secret.key."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    if not os.path.exists(KEY_PATH):
        with open(KEY_PATH, "w") as f:
            f.write(secrets.token_hex(32))
    with open(KEY_PATH) as f:
        return f.read().strip()


app = Flask(__name__)
app.secret_key = load_secret()
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024  # up to 8 photos

ALLOWED = {"jpg", "jpeg", "png", "webp"}
MAX_PHOTOS = 8
CITY = "Новосибирск"
PROMO_SECONDS = 7 * 24 * 3600
REPORT_REASONS = ["Мошенничество", "Спам", "Запрещённый товар",
                  "Неверная категория", "Другое"]
# категория: (цвет, значок)
CATEGORY_STYLE = {
    "Женская одежда": ("#e879a9", "👗"),
    "Мужская одежда": ("#159b72", "👔"),
    "Детская одежда": ("#e6a23c", "🧸"),
    "Обувь": ("#10a878", "👟"),
    "Сумки и аксессуары": ("#6b9b77", "👜"),
    "Электроника": ("#278c85", "🎧"),
    "Компьютеры и техника": ("#4d8b9b", "💻"),
    "Дом и интерьер": ("#b58a62", "🪴"),
    "Спорт и отдых": ("#3b9c78", "⚽"),
    "Красота и уход": ("#c77d9d", "🧴"),
    "Хобби и творчество": ("#8b83c6", "🎨"),
    "Книги и учебники": ("#9b805f", "📚"),
    "Игры и приставки": ("#6c83c5", "🎮"),
    "Детские товары": ("#d69b45", "🧸"),
    "Автотовары": ("#64748b", "🚗"),
    "Инструменты": ("#b7793e", "🛠️"),
    "Другое": ("#159b72", "✨"),
}
CATEGORIES = list(CATEGORY_STYLE)


@app.context_processor
def inject():
    return dict(cs=lambda c: CATEGORY_STYLE.get(c, ("#159b72", "🛍️")), contact_url=contact_url)


@app.template_filter("rub")
def rub(n):
    return f"{n:,}".replace(",", " ") + " ₽"


@app.template_filter("dt")
def dt(ts):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts or 0))


# ---------- база данных ----------
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=30)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
        g.db.execute("PRAGMA busy_timeout=30000")
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


def add_column(conn, table, col_def):
    name = col_def.split()[0]
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    if name not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_def}")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL, contact TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS items(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
        title TEXT NOT NULL, description TEXT, price INTEGER NOT NULL,
        category TEXT NOT NULL, city TEXT NOT NULL, photo TEXT,
        created INTEGER NOT NULL, promoted_until INTEGER DEFAULT 0,
        active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS reports(
        id INTEGER PRIMARY KEY, item_id INTEGER, reason TEXT, created INTEGER);
    """)
    # миграции для баз, созданных прошлой версией
    add_column(conn, "users", "is_admin INTEGER DEFAULT 0")
    add_column(conn, "reports", "reporter_id INTEGER")
    add_column(conn, "reports", "status TEXT DEFAULT 'new'")
    add_column(conn, "items", "size TEXT DEFAULT ''")
    add_column(conn, "users", "display_name TEXT DEFAULT ''")
    add_column(conn, "users", "avatar TEXT DEFAULT ''")
    add_column(conn, "users", "is_banned INTEGER DEFAULT 0")
    add_column(conn, "users", "banned_reason TEXT DEFAULT ''")
    conn.execute("""CREATE TABLE IF NOT EXISTS item_photos(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL,
        filename TEXT NOT NULL, position INTEGER DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS favorites(
        user_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
        created INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, item_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cart_items(
        user_id INTEGER NOT NULL, item_id INTEGER NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        created INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, item_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS conversations(
        id INTEGER PRIMARY KEY,
        item_id INTEGER NOT NULL,
        buyer_id INTEGER NOT NULL,
        seller_id INTEGER NOT NULL,
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL,
        UNIQUE(item_id, buyer_id, seller_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS messages(
        id INTEGER PRIMARY KEY,
        conversation_id INTEGER NOT NULL,
        sender_id INTEGER NOT NULL,
        body TEXT NOT NULL,
        created INTEGER NOT NULL,
        read_at INTEGER DEFAULT 0,
        FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)""")
    add_column(conn, "messages", "edited_at INTEGER DEFAULT 0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_buyer ON conversations(buyer_id, updated)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_conversations_seller ON conversations(seller_id, updated)")
    # Подхватываем старые одиночные фото, не дублируя их при повторном запуске.
    conn.execute("""INSERT INTO item_photos(item_id, filename, position)
        SELECT i.id, i.photo, 0 FROM items i
        WHERE COALESCE(i.photo, '') != ''
        AND NOT EXISTS (SELECT 1 FROM item_photos p WHERE p.item_id=i.id)""")
    # если админа ещё нет, им становится самый первый пользователь
    has_admin = conn.execute(
        "SELECT COUNT(*) FROM users WHERE is_admin=1").fetchone()[0]
    if not has_admin:
        conn.execute("UPDATE users SET is_admin=1 WHERE id="
                     "(SELECT MIN(id) FROM users)")
    admin_email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    if admin_email:
        conn.execute("UPDATE users SET is_admin=1 WHERE lower(email)=?", (admin_email,))
    conn.commit()
    conn.close()


# Gunicorn imports wsgi:app; initialize DB even when __main__ is not run.
init_db()


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    user = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if user and user["is_banned"]:
        session.clear()
        return None
    return user


def admin_required():
    u = current_user()
    if not u or not u["is_admin"]:
        abort(403)
    return u


# ---------- оформление ----------
LAYOUT = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#f2faf5">
<title>{{ title or 'Asoka' }} — Asoka Marketplace</title>
<link rel="icon" type="image/png" href="{{ url_for('static', filename='asoka-icon.png') }}"><link rel="apple-touch-icon" href="{{ url_for('static', filename='asoka-icon.png') }}">
<style>
:root{--green:#079b68;--green-dark:#073f30;--mint:#d9f5e5;--ink:#142d24;--muted:#75847d;--paper:#f4faf6;--line:#e4eee8;--shadow:0 10px 28px rgba(13,72,48,.08);--grad:linear-gradient(135deg,#087a55,#16b981 58%,#8be7bd)}
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;color:var(--ink);font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:radial-gradient(circle at 8% 8%,#e4f8ec 0,transparent 28%),radial-gradient(circle at 96% 60%,#eaf8f0 0,transparent 24%),var(--paper);min-height:100vh;overflow-x:hidden;padding-bottom:0}
body:before,body:after{content:"";position:fixed;z-index:-1;pointer-events:none;border:2px solid #bcebd1;opacity:.62;border-radius:48% 52% 55% 45%;width:270px;height:270px;top:185px;left:-195px;transform:rotate(25deg)}body:after{width:205px;height:205px;top:auto;left:auto;right:-145px;bottom:110px;transform:rotate(-25deg)}
a{color:inherit;text-decoration:none}button,input,select,textarea{font:inherit}button{cursor:pointer}
.site-header{height:92px;max-width:1180px;margin:auto;padding:14px 28px;display:flex;align-items:center;gap:22px;position:relative;z-index:5}
.brand{display:flex;align-items:center;gap:13px;font-size:35px;font-weight:900;letter-spacing:-1.6px;color:#087a55}.brand-mark{width:64px;height:64px;border-radius:19px;display:grid;place-items:center;background:linear-gradient(145deg,#073d2d,#09261d);border:1px solid #1b7654;box-shadow:0 8px 20px #0b9b6b22;flex:none}.brand-mark svg{width:37px;height:37px;fill:none;stroke:#48d69a;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}.header-spacer{flex:1}.header-icon{width:44px;height:44px;border:0;background:transparent;color:var(--green-dark);display:grid;place-items:center;border-radius:14px}.header-icon svg{width:27px;height:27px;stroke:currentColor;fill:none;stroke-width:2}.desktop-links{display:flex;align-items:center;gap:18px;font-size:14px;font-weight:700;color:#315b47}.desktop-links .btn{color:#fff}
main{max-width:1180px;margin:12px auto 70px;padding:0 28px;animation:fadeIn .3s ease}body.leaving main{opacity:0;transform:translateY(-5px);transition:.18s}
.mobile-search{height:66px;background:#fff;border:1px solid #edf3ee;border-radius:25px;box-shadow:var(--shadow);display:flex;align-items:center;gap:14px;padding:0 22px;margin:12px 0 42px}.mobile-search .search-symbol{font-size:0;width:24px;height:24px;flex:none}.mobile-search .search-symbol svg,.mobile-search .filter-symbol svg{width:24px;height:24px;stroke:#173e30;fill:none;stroke-width:2.5}.mobile-search input{border:0!important;outline:0!important;box-shadow:none!important;background:transparent;min-width:0;flex:1;font-size:20px;padding:0;color:var(--ink)}.mobile-search input::placeholder{color:#a1aaa5}.mobile-search button{border:0;background:transparent;padding:5px;display:grid;place-items:center}.mobile-search button svg{width:25px;height:25px;stroke:#173e30;fill:none;stroke-width:2}
.mobile-section{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 0 19px}.mobile-section h2{font-size:27px;letter-spacing:-1px;margin:0;font-weight:850}.mobile-section>a{font-weight:800;color:var(--green);font-size:17px;white-space:nowrap}
.mobile-categories{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:52px}.mobile-category{min-width:0;height:112px;border-radius:29px;background:linear-gradient(145deg,#dcf7e7,#d1f1df);display:flex;flex-direction:column;justify-content:center;align-items:center;gap:10px;color:#064432;font-weight:800;font-size:14px;box-shadow:0 5px 16px #0b9b6b08}.mobile-category .cat-icon{height:34px;display:grid;place-items:center}.mobile-category svg{width:31px;height:31px;stroke:#064432;fill:none;stroke-width:2.4}.mobile-category .cat-icon.emoji{font-size:28px}
.filters{display:none}.section-title{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 0 20px}.section-title h2{font-size:27px;letter-spacing:-1px;margin:0}.section-title span{font-size:13px;color:var(--muted)}.category-row{display:none}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.mobile-card{background:#fff;border:1px solid #edf2ee;border-radius:17px;overflow:hidden;box-shadow:0 5px 18px rgba(13,72,48,.07);position:relative;min-width:0;display:block;animation:cardEnter .42s cubic-bezier(.2,.75,.25,1) both;animation-delay:calc(min(var(--i),12)*35ms);transition:transform .22s ease,box-shadow .22s ease,border-color .22s ease} .mobile-card:active{transform:scale(.985)}.mobile-card .imgbox{height:auto;aspect-ratio:1/1;max-height:230px;position:relative;background:linear-gradient(135deg,#e1f7eb,#f7fffa);overflow:hidden;display:grid;place-items:center}.mobile-card img,.mobile-card .ph{width:100%;height:100%;object-fit:contain;object-position:center;display:flex;align-items:center;justify-content:center;padding:5px}.mobile-card .ph{font-size:54px}.mobile-fav{position:absolute;right:11px;top:11px;width:39px;height:39px;border-radius:50%;background:#ffffff55;backdrop-filter:blur(8px);color:white;display:grid;place-items:center;font-size:31px;line-height:1;text-shadow:0 1px 5px #0005}.mobile-card .t{padding:12px 13px 15px}.mobile-card .price{font-size:21px;font-weight:900;letter-spacing:-.6px;color:#0c3f2e}.mobile-card .card-title{font-size:15px;line-height:1.32;margin:7px 0 11px;min-height:39px;font-weight:550}.mobile-card .card-meta{display:flex;align-items:center;gap:6px;flex-wrap:wrap;color:#89958f;font-size:12px}.size-chip{background:#e8f8ee;color:#176044;border-radius:7px;padding:4px 7px;font-size:11px;font-weight:750}.promo{position:absolute;z-index:2;top:10px;left:10px;background:#d2f6df;color:#075b3d;border-radius:9px;padding:5px 9px;font-size:11px;font-weight:800}.badge{display:none}
.empty-state{grid-column:1/-1;padding:30px 0;color:var(--ink);font-size:19px;line-height:1.45;max-width:390px}.site-footer{display:none}.bottom-nav{display:none}
form.box,.item,.panel{background:rgba(255,255,255,.96);border:1px solid #e8f0ea;padding:24px;border-radius:22px;box-shadow:var(--shadow)}form.box{max-width:650px;margin:0 auto}.form-heading{margin:0 0 5px;font-size:25px}.form-subtitle{color:var(--muted);margin:0 0 22px;font-size:14px}.field-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.field{margin-bottom:14px}.field label{display:block;font-size:13px;font-weight:750;margin:0 0 5px 2px}.field small{color:var(--muted);display:block;margin:3px 2px}.field.full{grid-column:1/-1}input,select,textarea{padding:12px 14px;width:100%;border:1.5px solid #dceae1;border-radius:12px;background:#fff;color:var(--ink)}input:focus,select:focus,textarea:focus{outline:0;border-color:var(--green);box-shadow:0 0 0 4px #0b9b6b17}textarea{resize:vertical;min-height:125px}button,.btn{background:var(--grad);color:#fff;border:0;padding:11px 18px;border-radius:12px;text-decoration:none;display:inline-block;font-weight:750}.btn.red{background:linear-gradient(135deg,#ff6868,#df477e)}.btn.gold{background:linear-gradient(135deg,#ffb84d,#ff8a45)}.btn.gray{background:#8d9a92}.flash{background:#fff4d9;border:1px solid #f5e3b8;padding:12px 14px;border-radius:12px;margin-bottom:14px}.item{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(280px,.95fr);gap:28px}.item-photo{width:100%;height:430px;object-fit:cover;border-radius:17px;background:#f2f8f4}.item-info h1{font-size:30px;margin:12px 0}.item-price{font-size:30px;font-weight:900;margin:8px 0 14px}.detail-box{background:#f7fbf8;border:1px solid #e8f0ea;border-radius:15px;padding:15px 17px;margin:13px 0}.detail-box h3{font-size:13px;color:#718078;margin:0 0 8px}.detail-box p{margin:0;white-space:pre-wrap;line-height:1.6}.contact-box{background:#edfaf2;border:1px solid #d7f0e1;border-radius:15px;padding:15px;margin-top:18px}.stats{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}.stat{flex:1;min-width:140px;background:#fff;border-radius:14px;padding:14px 18px;box-shadow:var(--shadow);border-left:5px solid var(--green)}.stat b{display:block;font-size:26px}.tw{overflow-x:auto}table{width:100%;border-collapse:collapse;background:#fff;border-radius:14px;overflow:hidden}th,td{padding:10px 12px;text-align:left;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}th{background:#e8f7ee}.new{color:#d6246e;font-weight:700}.done{color:#10b981}.profile-head{display:flex;align-items:center;gap:16px;margin-bottom:18px}.profile-avatar{width:78px;height:78px;border-radius:50%;object-fit:cover;background:#e1f7eb;display:grid;place-items:center;font-size:30px}
#loader{position:fixed;inset:0;opacity:0;pointer-events:none;z-index:99}#loader.on{opacity:1;pointer-events:auto;background:#ffffff66;backdrop-filter:blur(2px);transition:opacity .2s .15s}#loader .bar{position:absolute;top:0;left:0;right:0;height:3px;overflow:hidden}#loader .bar i{display:block;height:100%;width:50%;background:var(--grad);animation:bar 1s infinite ease-in-out}
@keyframes fadeIn{from{opacity:0;transform:translateY(7px)}to{opacity:1;transform:none}}@keyframes fadeUp{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}@keyframes cardEnter{from{opacity:0;transform:translateY(12px) scale(.985)}to{opacity:1;transform:translateY(0) scale(1)}}@keyframes softPulse{0%,100%{box-shadow:0 0 0 0 #16b98100}50%{box-shadow:0 0 0 5px #16b98118}}@keyframes bar{from{transform:translateX(-100%)}to{transform:translateX(200%)}}
@media(min-width:760px){.site-header{border-bottom:1px solid #e8f0ea}.mobile-search{max-width:700px;margin:28px auto 42px}.mobile-categories{max-width:800px}.grid{grid-template-columns:repeat(3,minmax(0,1fr))}.mobile-card .imgbox{height:250px}.bottom-nav{display:none}.desktop-links{display:flex}}
@media(max-width:759px){body{padding-bottom:calc(100px + env(safe-area-inset-bottom))}.site-header{height:94px;padding:12px 20px;gap:12px}.brand{font-size:31px;gap:10px}.brand-mark{width:62px;height:62px;border-radius:19px}.desktop-links{display:none}.header-icon{width:42px;height:42px}.header-icon svg{width:27px;height:27px}main{padding:0 20px;margin:14px auto 30px}.mobile-search{margin:10px 0 42px;height:64px;padding:0 18px;border-radius:25px}.mobile-search input{font-size:19px}.mobile-section h2{font-size:26px}.mobile-section>a{font-size:16px}.mobile-categories{gap:10px;margin-bottom:48px}.mobile-category{height:112px;border-radius:28px;font-size:13px}.grid{gap:13px}.mobile-card .imgbox{height:clamp(145px,49vw,205px)}.mobile-card .price{font-size:20px}.mobile-card .card-title{font-size:14px}.bottom-nav{position:fixed;z-index:30;left:0;right:0;bottom:0;min-height:86px;padding:9px 10px calc(9px + env(safe-area-inset-bottom));display:grid;grid-template-columns:repeat(5,1fr);align-items:end;background:rgba(255,255,255,.91);backdrop-filter:blur(18px);border:1px solid #e5eee8;border-bottom:0;border-radius:26px 26px 0 0;box-shadow:0 -8px 28px rgba(14,72,48,.08)}.nav-item{height:62px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:5px;color:#718078;font-size:12px;font-weight:750;white-space:nowrap}.nav-item svg{width:25px;height:25px;stroke:currentColor;fill:none;stroke-width:2.2}.nav-item.active{color:var(--green)}.nav-item.sell{height:78px;margin-top:-26px}.nav-item.sell .plus{width:70px;height:70px;border-radius:50%;background:var(--grad);color:#fff;display:grid;place-items:center;font-size:44px;font-weight:300;box-shadow:0 8px 20px #0b9b6b38}.nav-item.sell span:last-child{margin-top:-2px}.item{grid-template-columns:1fr;gap:16px;padding:17px}.item-photo{height:300px}.field-grid{grid-template-columns:1fr}.field.full{grid-column:auto}.stats{gap:8px}.stat{min-width:120px}.tw{max-width:100%}}
@media(max-width:370px){main{padding:0 14px}.site-header{padding-left:14px;padding-right:14px}.brand{font-size:27px}.brand-mark{width:55px;height:55px}.mobile-categories{gap:7px}.mobile-category{font-size:11px;height:100px}.mobile-card .imgbox{height:140px}.nav-item{font-size:10px}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}

/* ASOKA 2.2 — визуальная система по утверждённому iPhone-макету */
body{background:radial-gradient(ellipse at 10% 12%,#e1f8e9 0,transparent 35%),radial-gradient(ellipse at 90% 62%,#e9f8ef 0,transparent 30%),#f4faf6;color:#123629}
body:before{width:310px;height:310px;left:-225px;top:300px;opacity:.5}body:after{width:245px;height:245px;right:-175px;bottom:180px;opacity:.5}
.site-header{height:100px;padding:12px 28px;gap:14px}.brand{font-size:37px;letter-spacing:-1.8px;gap:14px}.brand img{width:68px;height:68px;border-radius:20px;box-shadow:0 7px 22px #079b6840}.header-icon{width:46px;height:46px;border-radius:15px;color:#073f30}
.mobile-search{height:68px;border-radius:28px;margin:12px 0 42px;box-shadow:0 7px 24px #174b3010}.mobile-search input{font-size:19px}
.mobile-section h2,.section-title h2{font-size:29px;letter-spacing:-1.2px}.mobile-category{height:118px;border-radius:29px;background:linear-gradient(145deg,#dcf8e7,#d1f2df);font-size:15px}.mobile-category .cat-icon.emoji{font-size:30px}
.mobile-card{border:0;border-radius:18px;box-shadow:0 7px 24px #143f2b12}.mobile-card .imgbox{height:230px}.mobile-card .t{padding:12px 14px 15px}.mobile-card .price{font-size:22px;font-weight:900}.mobile-card .card-title{font-size:15px;line-height:1.35}.mobile-card .card-meta{font-size:12px;color:#829088}.mobile-fav{width:42px;height:42px;background:#ffffff55;color:white;border:1px solid #ffffff80;backdrop-filter:blur(8px)}
.bottom-nav{background:rgba(255,255,255,.88);border-color:#e6f0e9;box-shadow:0 -8px 30px #174b3010}.nav-item{font-size:12px}.nav-item.active{color:#079b68}.nav-item.sell .plus{background:linear-gradient(135deg,#0cbd78,#07965f);box-shadow:0 8px 22px #079b6840}
.auth-box{max-width:480px!important;padding:30px!important;border-radius:25px!important}.auth-kicker{display:block;color:#079b68;font-size:12px;font-weight:850;letter-spacing:1.5px;text-transform:uppercase;margin-bottom:8px}.auth-submit{width:100%;margin-top:5px;padding:14px 18px}.auth-switch{text-align:center;color:#718078;font-size:14px;margin:18px 0 0}.auth-switch a{color:#078b5e;font-weight:800}.cart-list{display:grid;gap:12px}.cart-row{display:flex;gap:14px;align-items:center;padding:13px;background:#fff;border-radius:18px;border:1px solid #e8f0ea}.cart-thumb{width:94px;height:94px;flex:none;border-radius:13px;background:#e5f7ec;display:grid;place-items:center;overflow:hidden;font-size:35px}.cart-thumb img{width:100%;height:100%;object-fit:cover}.cart-info{min-width:0;display:grid;gap:5px}.cart-info b{font-size:15px}.cart-info strong{font-size:18px}.cart-info small,.muted-note{color:#7b8981}.cart-total{display:flex;justify-content:space-between;align-items:center;margin-top:18px;padding:18px;background:#e3f7eb;border-radius:16px}.cart-total b{font-size:22px}
.item-actions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:12px 0}.item-actions form{margin:0}.item-actions button{width:100%;min-height:48px}.btn-outline{background:#e8f7ee;color:#087a55}
@media(max-width:759px){.site-header{height:90px;padding:10px 18px}.brand{font-size:33px;gap:11px}.brand img{width:62px;height:62px}.header-icon{width:40px;height:40px}.mobile-search{margin:10px 0 40px;height:65px}.mobile-section h2,.section-title h2{font-size:27px}.mobile-categories{gap:10px}.mobile-category{height:112px;font-size:13px}.grid{gap:12px}.mobile-card .imgbox{height:clamp(150px,48vw,205px)}.mobile-card .price{font-size:20px}.mobile-card .card-title{font-size:14px}.bottom-nav{min-height:88px;padding:8px 8px calc(8px + env(safe-area-inset-bottom))}.nav-item{font-size:11px}.nav-item.sell{height:78px}.nav-item.sell .plus{width:68px;height:68px;font-size:43px}.auth-box{padding:22px!important}.cart-thumb{width:78px;height:78px}}

/* ASOKA 2.2 — переключаемая тёмная тема */
html[data-theme="dark"]{color-scheme:dark;--green:#32d58a;--green-dark:#d9f7e8;--mint:#123b2b;--ink:#f1f7f3;--muted:#9baaa2;--paper:#090e0c;--line:#26352e;--shadow:0 12px 30px rgba(0,0,0,.28);--grad:linear-gradient(135deg,#087a55,#16b981 58%,#8be7bd)}
html[data-theme="dark"] body{background:radial-gradient(ellipse at 10% 12%,#09271b 0,transparent 35%),radial-gradient(ellipse at 90% 62%,#0b2118 0,transparent 30%),#090e0c;color:var(--ink)}
html[data-theme="dark"] body:before,html[data-theme="dark"] body:after{border-color:#155b3b;opacity:.34}
html[data-theme="dark"] .brand{color:#4ade9a}html[data-theme="dark"] .header-icon{color:#d8f6e7}html[data-theme="dark"] .desktop-links{color:#c1d5ca}
html[data-theme="dark"] .mobile-search,html[data-theme="dark"] .mobile-card,html[data-theme="dark"] form.box,html[data-theme="dark"] .item,html[data-theme="dark"] .panel,html[data-theme="dark"] .cart-row{background:#141b18;border-color:#293a31;color:#f1f7f3}
html[data-theme="dark"] .mobile-search input,html[data-theme="dark"] input,html[data-theme="dark"] select,html[data-theme="dark"] textarea{background:#101714;color:#f1f7f3;border-color:#34483c}
html[data-theme="dark"] .mobile-search input::placeholder,html[data-theme="dark"] input::placeholder,html[data-theme="dark"] textarea::placeholder{color:#87968d}
html[data-theme="dark"] .mobile-search .search-symbol svg,html[data-theme="dark"] .mobile-search .filter-symbol svg,html[data-theme="dark"] .mobile-search button svg{stroke:#d9f7e8}
html[data-theme="dark"] .mobile-category{background:linear-gradient(145deg,#173b2b,#10291f);color:#d8f6e7}html[data-theme="dark"] .mobile-category svg{stroke:#55d99b}
html[data-theme="dark"] .mobile-card .price{color:#72e4aa}html[data-theme="dark"] .mobile-card .card-meta,html[data-theme="dark"] .cart-info small,html[data-theme="dark"] .muted-note{color:#a1afa7}
html[data-theme="dark"] .size-chip,html[data-theme="dark"] .promo,html[data-theme="dark"] .btn-outline{background:#17452f;color:#8ce8b5}
html[data-theme="dark"] .bottom-nav{background:rgba(15,22,18,.92);border-color:#293a31;box-shadow:0 -8px 30px rgba(0,0,0,.35)}html[data-theme="dark"] .nav-item{color:#a9b8af}html[data-theme="dark"] .nav-item.active{color:#48d995}
html[data-theme="dark"] .detail-box{background:#111a15;border-color:#293a31}html[data-theme="dark"] .contact-box{background:#10291e;border-color:#20533a}html[data-theme="dark"] .cart-total{background:#153a29}
html[data-theme="dark"] table{background:#141b18}html[data-theme="dark"] th{background:#1b3829}html[data-theme="dark"] td{border-color:#293a31}html[data-theme="dark"] .stat{background:#141b18}
html[data-theme="dark"] .flash{background:#3a2c13;border-color:#70531e;color:#ffe7b0}html[data-theme="dark"] .auth-switch{color:#a8b7ae}html[data-theme="dark"] .auth-switch a{color:#65e5a5}html[data-theme="dark"] #loader.on{background:#080d0a99}

/* ASOKA — компактная галерея на странице объявления */
.item{min-width:0;align-items:start}
.gallery{width:100%;min-width:0;max-width:100%;overflow:hidden}
.gallery-main{display:block;width:100%;height:clamp(210px,34vw,340px);max-height:340px;object-fit:contain;background:#f0f5f1;border-radius:16px}
.gallery-main.ph{display:flex;align-items:center;justify-content:center;font-size:64px}
.thumbs{display:flex;gap:8px;max-width:100%;overflow-x:auto;padding:9px 1px 3px;scrollbar-width:thin}
.thumbs button{width:62px;height:62px;min-width:62px;padding:0;border:2px solid transparent;border-radius:10px;background:#edf5ef;overflow:hidden;display:block}
.thumbs button.active{border-color:var(--green)}
.thumbs button img{display:block;width:100%;height:100%;object-fit:cover}
.item-info{min-width:0;overflow-wrap:anywhere}
@media(max-width:759px){
 .item{display:flex;flex-direction:column;gap:12px;padding:12px;border-radius:16px}
 .gallery{width:100%}
 .gallery-main{height:clamp(190px,68vw,270px);max-height:270px;border-radius:12px}
 .thumbs button{width:54px;height:54px;min-width:54px}
 .item-info h1{font-size:22px;margin:8px 0}
 .item-price{font-size:25px;margin:6px 0 10px}
 .detail-box{padding:11px 13px;margin:9px 0;border-radius:12px}
 .contact-box{padding:12px;margin-top:12px}
}

/* ASOKA — компактный каталог в стиле маркетплейсов */
.grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;align-items:start}
.mobile-card{border:1px solid var(--line);border-radius:13px;box-shadow:0 2px 9px rgba(13,72,48,.055)}
.mobile-card .imgbox{height:auto;aspect-ratio:1/1;max-height:172px}
.mobile-card .imgbox img{width:100%;height:100%;object-fit:contain;object-position:center;display:block;padding:5px}
.mobile-card .t{padding:9px 10px 11px}
.mobile-card .price{font-size:18px;line-height:1.2;letter-spacing:-.35px}
.mobile-card .card-title{font-size:13px;line-height:1.3;margin:5px 0 7px;min-height:34px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mobile-card .card-meta{font-size:10px;gap:4px}
.mobile-fav{width:32px;height:32px;right:7px;top:7px;font-size:23px}
.mobile-card .promo{top:7px;left:7px;padding:4px 7px;font-size:10px}
@media(max-width:759px){.grid{gap:10px}.mobile-card .imgbox{height:auto;aspect-ratio:1/1;max-height:none;min-height:0}.mobile-card .imgbox img{object-fit:contain;padding:5px}.mobile-card .price{font-size:17px}.mobile-card .card-title{font-size:12px;min-height:31px}.mobile-card .t{padding:8px 9px 10px}}
@media(min-width:760px){.grid{grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}.mobile-card .imgbox{height:auto;aspect-ratio:1/1;max-height:230px}.mobile-card:hover{transform:translateY(-5px);box-shadow:0 14px 28px rgba(13,72,48,.14);border-color:#a9dfbf}}

.theme-toggle{width:42px;height:42px;border:1px solid var(--line);border-radius:14px;background:transparent;color:var(--ink);display:grid;place-items:center;font-size:21px;padding:0;flex:none}.theme-toggle:active{transform:scale(.94)}
@media(max-width:759px){.theme-toggle{width:40px;height:40px}}


/* ASOKA ICON POLISH: consistent emerald outline icon family */
.brand-mark{width:64px;height:64px;border-radius:19px;display:grid;place-items:center;background:linear-gradient(145deg,#073d2d,#09261d);border:1px solid #1b7654;box-shadow:0 8px 20px #0b9b6b22;flex:none}
.brand-mark svg{width:37px;height:37px;fill:none;stroke:#55dda4;stroke-width:2.4;stroke-linecap:round;stroke-linejoin:round}
.mobile-category .cat-icon{width:42px;height:42px;display:grid;place-items:center}
.mobile-category .cat-icon svg{width:36px;height:36px;stroke:#62dfaa;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;fill:none}
.header-icon svg{width:29px;height:29px;stroke:#d9f7e9;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round;fill:none}
@media(max-width:759px){.brand-mark{width:62px;height:62px}.brand-mark svg{width:37px;height:37px}}


/* Functional catalog filters and all categories */
.filters{display:none;margin:14px 0 24px;padding:16px;border:1px solid var(--line);border-radius:18px;background:var(--card,#fff);box-shadow:var(--shadow)}
.filters.open{display:block}
.filters form{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.filters form input,.filters form select{min-width:0}
.filters form button{grid-column:1/-1}
.all-category-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.all-category{display:flex;flex-direction:column;gap:7px;padding:16px;border:1px solid var(--line);border-radius:17px;background:rgba(255,255,255,.06)}
.all-category span{font-size:27px}.all-category b{font-size:15px}.all-category small{color:var(--muted)}
@media(min-width:760px){.all-category-grid{grid-template-columns:repeat(4,minmax(0,1fr))}}

.admin-links{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 22px}
.chat-bubble{max-width:85%;padding:10px 13px;border-radius:16px;border:1px solid var(--line)}
#admin-users,#admin-products{scroll-margin-top:20px}
/* Chat: readable contrast, avatars and editing */
.chat-list{display:grid;gap:12px;max-height:58vh;overflow:auto;padding:5px}
.chat-row{display:flex;align-items:flex-end;gap:8px;max-width:92%}
.chat-row.mine{margin-left:auto;flex-direction:row-reverse}
.chat-avatar{width:34px;height:34px;min-width:34px;border-radius:50%;object-fit:cover;background:#d9f5e5;border:1px solid var(--line)}
.chat-avatar-fallback{display:grid;place-items:center;font-size:17px}
.chat-bubble{max-width:100%;padding:10px 13px;border-radius:16px;background:var(--paper);color:var(--ink);border:1px solid var(--line);overflow-wrap:anywhere}
.chat-row.mine .chat-bubble{background:#d9f5e5;color:#123629;border-color:#b9e8cc}
.chat-meta{font-size:11px;color:#687b70;margin-bottom:4px;display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.chat-body{white-space:pre-wrap;line-height:1.4}
.chat-edit{font-size:11px;padding:3px 7px;border-radius:7px;background:transparent;color:inherit;border:1px solid currentColor}
.chat-edited{font-size:10px;opacity:.7}
.chat-compose{display:grid;gap:9px;margin-top:14px}
.chat-compose textarea{min-height:75px}
.user-card{display:flex;align-items:center;gap:14px}
.user-avatar{width:76px;height:76px;min-width:76px;object-fit:cover;border-radius:50%;background:#dff5e8;border:2px solid var(--green)}
html[data-theme="dark"] .chat-row.mine .chat-bubble{background:#d9f5e5;color:#123629;border-color:#a9dfbf}
html[data-theme="dark"] .chat-meta{color:#53695d}
html[data-theme="dark"] .chat-row:not(.mine) .chat-bubble{background:#0d1410;color:#f1f7f3;border-color:#293a31}
.mobile-card .imgbox{background:#f0f4f1}
html[data-theme="dark"] .mobile-card .imgbox{background:#0d1410}
.notification-link{position:relative}.unread-badge{position:absolute;right:2px;top:2px;min-width:17px;height:17px;padding:0 4px;border-radius:20px;background:#ef476f;color:white;font-size:10px;font-weight:900;display:grid;place-items:center;border:2px solid var(--paper)}
.unread-badge[hidden]{display:none}
#notificationToggle{font-size:13px;padding:9px 13px}
#notificationToggle.enabled{background:linear-gradient(135deg,#087a55,#16b981);animation:softPulse 2s infinite}

</style><style>

/* ASOKA HOTFIX — compact listing media and seller avatar */
.item { min-width:0 !important; }
.item .gallery {
  width:100% !important; max-width:100% !important; min-width:0 !important;
  overflow:hidden !important; order:0 !important;
}
.item .gallery > img.gallery-main {
  display:block !important; width:100% !important;
  height:180px !important; min-height:0 !important; max-height:180px !important;
  object-fit:contain !important; object-position:center !important;
  border-radius:12px !important; background:rgba(120,150,130,.10) !important;
}
.item .gallery .thumbs { display:flex !important; gap:7px !important; overflow-x:auto !important; max-width:100% !important; }
.item .gallery .thumbs button,
.item .gallery .thumbs button img {
  width:48px !important; height:48px !important; min-width:48px !important;
}
.item .item-info { order:1 !important; min-width:0 !important; }
.item .seller-row { display:flex !important; align-items:center !important; gap:10px !important; }
.item .seller-row img.seller-avatar {
  display:block !important; width:42px !important; height:42px !important;
  min-width:42px !important; max-width:42px !important;
  object-fit:cover !important; border-radius:50% !important;
  border:2px solid var(--green) !important;
}
@media(max-width:759px) {
  .item { display:flex !important; flex-direction:column !important; gap:10px !important; }
  .item .gallery > img.gallery-main {
    height:160px !important; max-height:160px !important;
  }
}

</style>
</head><body>
<div id="loader"><div class="bar"><i></i></div></div>
<header class="site-header">
<a class="brand" href="{{ url_for('index') }}"><span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 64 64"><path d="M32 9 43 20 32 31 21 20 32 9Z"/><path d="M32 33 43 44 32 55 21 44 32 33Z"/><path d="M9 32 20 21 31 32 20 43 9 32Z"/><path d="M33 32 44 21 55 32 44 43 33 32Z"/><circle cx="32" cy="32" r="5"/></svg></span><span>Asoka</span></a>
<span class="header-spacer"></span>
<a class="header-icon notification-link" href="{{ url_for('messages') if user else url_for('login') }}" aria-label="Сообщения"><svg viewBox="0 0 24 24"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/></svg><span id="unreadBadge" class="unread-badge" hidden></span></a>
<a class="header-icon" href="{{ url_for('profile') if user else url_for('login') }}" aria-label="Настройки"><svg viewBox="0 0 24 24"><path d="M12 3.2v2M12 18.8v2M3.2 12h2m13.6 0h2M5.8 5.8l1.4 1.4m9.6 9.6 1.4 1.4m0-12.4-1.4 1.4m-9.6 9.6-1.4 1.4"/><circle cx="12" cy="12" r="6.2"/><circle cx="12" cy="12" r="2.1"/></svg></a>
<button class="theme-toggle" id="themeToggle" type="button" aria-label="Переключить тему" title="Переключить тему"><span id="themeGlyph">☾</span></button>
<nav class="desktop-links"><a href="{{ url_for('index') }}">Главная</a>{% if user %}<a href="{{ url_for('messages') }}">Сообщения</a><a href="{{ url_for('my_items') }}">Мои объявления</a><a href="{{ url_for('profile') }}">Профиль</a>{% if user.is_admin %}<a href="{{ url_for('admin') }}">Админка</a>{% endif %}<a class="btn" href="{{ url_for('new_item') }}">+ Подать</a><a href="{{ url_for('logout') }}">Выйти</a>{% else %}<a href="{{ url_for('login') }}">Войти</a><a class="btn" href="{{ url_for('register') }}">Регистрация</a>{% endif %}</nav>
</header><main>
{% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}
{{ content|safe }}</main>
<nav class="bottom-nav" aria-label="Основная навигация">
<a class="nav-item {{ 'active' if request.endpoint=='index' else '' }}" href="{{ url_for('index') }}"><svg viewBox="0 0 24 24"><path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z"/></svg><span>Главная</span></a>
<a class="nav-item {{ 'active' if request.endpoint=='favorites' else '' }}" href="{{ url_for('favorites') }}"><svg viewBox="0 0 24 24"><path d="M20.8 8.8c0 5.2-8.8 11-8.8 11s-8.8-5.8-8.8-11A4.8 4.8 0 0 1 12 6a4.8 4.8 0 0 1 8.8 2.8Z"/></svg><span>Избранное</span></a>
<a class="nav-item sell" href="{{ url_for('new_item') if user else url_for('login') }}"><span class="plus">+</span><span>Продать</span></a>
<a class="nav-item {{ 'active' if request.endpoint=='cart' else '' }}" href="{{ url_for('cart') }}"><svg viewBox="0 0 24 24"><path d="M3 3h2l2.2 12.2a2 2 0 0 0 2 1.8h8.9a2 2 0 0 0 2-1.6L22 7H6M10 21a1 1 0 1 0 0-2 1 1 0 0 0 0 2ZM18 21a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"/></svg><span>Корзина</span></a>
<a class="nav-item {{ 'active' if request.endpoint in ['profile','my_items'] else '' }}" href="{{ url_for('profile') if user else url_for('login') }}"><svg viewBox="0 0 24 24"><circle cx="12" cy="7" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg><span>Профиль</span></a>
</nav>
<script>

(function(){const root=document.documentElement,key='asoka-theme',glyph=document.getElementById('themeGlyph'),meta=document.querySelector('meta[name="theme-color"]');function apply(theme){root.dataset.theme=theme;if(glyph)glyph.textContent=theme==='dark'?'☀':'☾';if(meta)meta.setAttribute('content',theme==='dark'?'#090e0c':'#f2faf5')}let saved='light';try{saved=localStorage.getItem(key)||'light'}catch(e){}apply(saved==='dark'?'dark':'light');const btn=document.getElementById('themeToggle');if(btn)btn.addEventListener('click',function(){const next=root.dataset.theme==='dark'?'light':'dark';apply(next);try{localStorage.setItem(key,next)}catch(e){}})})();

var L=document.getElementById('loader');document.addEventListener('click',function(e){var a=e.target.closest('a');if(!a||!a.href||a.target||e.ctrlKey||e.metaKey||e.shiftKey)return;if(a.origin!==location.origin||(a.getAttribute('href')||'').charAt(0)==='#')return;e.preventDefault();L.classList.add('on');setTimeout(function(){location.href=a.href},100)});document.addEventListener('submit',function(){L.classList.add('on')});window.addEventListener('pageshow',function(){L.classList.remove('on')});
(function(){
 const badge=document.getElementById('unreadBadge');
 const toggle=document.getElementById('notificationToggle');
 const status=document.getElementById('notificationStatus');
 const api={{ url_for('notifications_api')|tojson }};
 let enabled=false, audio=null, lastSeen=0, ready=false;
 try{enabled=localStorage.getItem('asoka-notify-sound')==='1'}catch(e){}
 function paint(){if(toggle){toggle.classList.toggle('enabled',enabled);toggle.textContent=enabled?'Уведомления включены':'Включить уведомления'};if(status)status.textContent=enabled?'Звук включён. Разрешение браузера: '+(('Notification' in window)?Notification.permission:'не поддерживается')+'.':'Звук выключен.'}
 function beep(){if(!enabled)return;try{const AC=window.AudioContext||window.webkitAudioContext;if(!AC)return;if(!audio)audio=new AC();if(audio.state==='suspended')audio.resume();const o=audio.createOscillator(),g=audio.createGain();o.type='sine';o.frequency.setValueAtTime(880,audio.currentTime);o.frequency.exponentialRampToValueAtTime(660,audio.currentTime+.18);g.gain.setValueAtTime(.0001,audio.currentTime);g.gain.exponentialRampToValueAtTime(.12,audio.currentTime+.025);g.gain.exponentialRampToValueAtTime(.0001,audio.currentTime+.32);o.connect(g);g.connect(audio.destination);o.start();o.stop(audio.currentTime+.34)}catch(e){}}
 if(toggle){paint();toggle.addEventListener('click',async function(){enabled=!enabled;try{localStorage.setItem('asoka-notify-sound',enabled?'1':'0')}catch(e){}if(enabled){try{if('Notification' in window && Notification.permission==='default')await Notification.requestPermission();const AC=window.AudioContext||window.webkitAudioContext;if(AC){audio=new AC();await audio.resume()}beep()}catch(e){}}paint()})}
 async function poll(){try{const r=await fetch(api,{headers:{'Accept':'application/json'}});if(!r.ok)return;const d=await r.json();if(badge){badge.hidden=!d.unread;badge.textContent=d.unread>99?'99+':String(d.unread)}if(!ready){lastSeen=d.latest_id||0;ready=true;return}if(d.latest_id>lastSeen){lastSeen=d.latest_id;if(document.visibilityState==='visible')beep();else if(enabled)beep();if('Notification' in window && Notification.permission==='granted' && d.latest){const n=new Notification(d.latest.sender+' · новое сообщение',{body:d.latest.body,tag:'asoka-'+d.latest.id});n.onclick=()=>{window.focus();location.href=d.latest.url}}}}catch(e){}}
 if(api && api!=='null'){poll();setInterval(poll,7000)}
})();
</script></body></html>"""


def contact_url(value):
    """Convert common seller contacts into a safe contact link."""
    value = (value or "").strip()
    if value.startswith("https://") or value.startswith("http://"):
        return value
    if value.startswith("@"):
        return "https://t.me/" + value[1:]
    compact = value.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")
    if compact.startswith("+") or compact.isdigit():
        return "tel:" + compact
    return "#contact"


def page(body, title="", **ctx):
    user = current_user()
    content = render_template_string(body, user=user, **ctx)
    return render_template_string(LAYOUT, content=content, title=title,
                                  user=user, city=CITY)


# ---------- страницы ----------
@app.route("/")
def index():
    q = request.args.get("q", "").strip()
    cat = request.args.get("cat", "")
    pmin = request.args.get("pmin", type=int)
    pmax = request.args.get("pmax", type=int)
    sql, args = "SELECT * FROM items WHERE active=1", []
    if q:
        sql += " AND (title LIKE ? OR description LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    if cat:
        sql += " AND category=?"
        args.append(cat)
    if pmin is not None:
        sql += " AND price>=?"
        args.append(pmin)
    if pmax is not None:
        sql += " AND price<=?"
        args.append(pmax)
    sql += " ORDER BY (promoted_until>?) DESC, created DESC LIMIT 100"
    args.append(int(time.time()))
    items = db().execute(sql, args).fetchall()
    return page("""
<form class="mobile-search" method="get" action="{{ url_for('index') }}">
 <span class="search-symbol"><svg viewBox="0 0 24 24"><circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 5 5"/></svg></span>
 <input name="q" placeholder="Поиск товаров..." value="{{ q }}" aria-label="Поиск товаров">
 <button type="button" id="filterToggle" aria-label="Показать фильтры" aria-expanded="false"><svg viewBox="0 0 24 24"><path d="M4 7h9m4 0h3M4 17h3m4 0h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg></button>
</form>
<div class="mobile-section"><h2>Категории</h2><a href="{{ url_for('categories') }}">Все →</a></div>
<div class="mobile-categories">
 <a class="mobile-category" href="{{ url_for('index', cat='Мужская одежда') }}"><span class="cat-icon"><svg viewBox="0 0 24 24"><path d="m8 4 4 2 4-2 5 3-2.5 4-2.5-1v10H8V10l-2.5 1L3 7l5-3Z"/><path d="M9 5.2c.4 1.5 1.4 2.3 3 2.3s2.6-.8 3-2.3"/></svg></span><span>Одежда</span></a>
 <a class="mobile-category" href="{{ url_for('index', cat='Электроника') }}"><span class="cat-icon"><svg viewBox="0 0 24 24"><rect x="6" y="2.8" width="12" height="18.4" rx="2.2"/><path d="M10 5.8h4M10.5 17.8h3"/></svg></span><span>Техника</span></a>
 <a class="mobile-category" href="{{ url_for('index', cat='Дом и интерьер') }}"><span class="cat-icon"><svg viewBox="0 0 24 24"><path d="m3 11 9-8 9 8v10H3z"/><path d="M9 21v-7h6v7"/></svg></span><span>Для дома</span></a>
 <a class="mobile-category" href="{{ url_for('index', cat='Игры и приставки') }}"><span class="cat-icon"><svg viewBox="0 0 24 24"><path d="M7.2 8h9.6a4 4 0 0 1 3.8 3l1 4.2a2.5 2.5 0 0 1-4.1 2.4l-2.1-1.8H8.6l-2.1 1.8a2.5 2.5 0 0 1-4.1-2.4l1-4.2a4 4 0 0 1 3.8-3Z"/><path d="M7.5 10.5v4m-2-2h4m7-1h.01m2 2h.01"/></svg></span><span>Игры</span></a>
</div>
<div class="mobile-section" id="catalog"><h2>Популярные товары</h2><a href="{{ url_for('index') }}">Все →</a></div>
<div class="grid">
{% for i in items %}
 <a class="mobile-card" style="--i:{{ loop.index0 }}" href="{{ url_for('item', item_id=i.id) }}">
  {% if i.promoted_until > now %}<span class="promo">В топе</span>{% endif %}
  <div class="imgbox">{% if i.photo %}<img src="{{ url_for('uploads', name=i.photo) }}" loading="lazy" alt="{{ i.title }}">{% else %}<div class="ph">{{ cs(i.category)[1] }}</div>{% endif %}<span class="mobile-fav" aria-hidden="true">♡</span></div>
  <div class="t"><div class="price">{{ i.price|rub }}</div><div class="card-title">{{ i.title }}</div><div class="card-meta"><span>◷ {{ i.created|dt }}</span>{% if i.size %}<span class="size-chip">Размер {{ i.size }}</span>{% endif %}</div></div>
 </a>
{% else %}<div class="empty-state">Пока объявлений нет.<br>Станьте первым, кто разместит находку!</div>{% endfor %}
</div>
<div class="filters" id="filterPanel"><form method="get"><input name="q" placeholder="Поиск товаров" value="{{ q }}"><select name="cat"><option value="">Все категории</option>{% for c in cats %}<option value="{{ c }}" {{ 'selected' if c==cat }}>{{ c }}</option>{% endfor %}</select><input name="pmin" type="number" placeholder="Цена от" value="{{ pmin if pmin is not none else '' }}"><input name="pmax" type="number" placeholder="Цена до" value="{{ pmax if pmax is not none else '' }}"><button>Применить фильтры</button></form></div>
<script>
(function(){
 const toggle=document.getElementById('filterToggle');
 const panel=document.getElementById('filterPanel');
 if(toggle && panel){
  toggle.addEventListener('click',function(){
   const opened=panel.classList.toggle('open');
   toggle.setAttribute('aria-expanded',opened?'true':'false');
   if(opened) panel.scrollIntoView({behavior:'smooth',block:'nearest'});
  });
 }
})();
</script>
""", "Главная", items=items, q=q, cat=cat, pmin=pmin, pmax=pmax,
        cats=CATEGORIES, now=int(time.time()))




@app.route("/categories")
def categories():
    return page("""
<div class="section-title"><h2>Все категории</h2><a href="{{ url_for('index') }}">На главную</a></div>
<div class="all-category-grid">
{% for c in cats %}
<a class="all-category" href="{{ url_for('index', cat=c) }}"><span>{{ cs(c)[1] }}</span><b>{{ c }}</b><small>Смотреть товары →</small></a>
{% endfor %}
</div>
""", "Все категории", cats=CATEGORIES)


@app.route("/favorites")
def favorites():
    user = current_user()
    if not user:
        return redirect(url_for("login", next=url_for("favorites")))
    items = db().execute("""SELECT i.* FROM favorites f
        JOIN items i ON i.id=f.item_id
        WHERE f.user_id=? AND i.active=1 ORDER BY f.created DESC""",
        (user["id"],)).fetchall()
    return page("""<div class="section-title"><h2>Избранное</h2><span>{{ items|length }} товаров</span></div>
<div class="grid">{% for i in items %}<a class="mobile-card" href="{{ url_for('item', item_id=i.id) }}">
<div class="imgbox">{% if i.photo %}<img src="{{ url_for('uploads', name=i.photo) }}" alt="{{ i.title }}">{% else %}<div class="ph">{{ cs(i.category)[1] }}</div>{% endif %}</div>
<div class="t"><div class="price">{{ i.price|rub }}</div><div class="card-title">{{ i.title }}</div><div class="card-meta">{{ i.created|dt }}</div></div></a>
{% else %}<div class="empty-state">Пока ничего не добавлено.<br>Нажимайте на сердечко у понравившихся товаров.</div>{% endfor %}</div>""", "Избранное", items=items)


@app.route("/cart")
def cart():
    user = current_user()
    if not user:
        return redirect(url_for("login", next=url_for("cart")))
    items = db().execute("""SELECT i.*, c.quantity FROM cart_items c
        JOIN items i ON i.id=c.item_id
        WHERE c.user_id=? AND i.active=1 ORDER BY c.created DESC""",
        (user["id"],)).fetchall()
    total = sum(i["price"] * i["quantity"] for i in items)
    return page("""<div class="section-title"><h2>Корзина</h2><span>{{ items|length }} товаров</span></div>
<div class="cart-list">{% for i in items %}<div class="cart-row">
<a class="cart-thumb" href="{{ url_for('item', item_id=i.id) }}">{% if i.photo %}<img src="{{ url_for('uploads', name=i.photo) }}" alt="{{ i.title }}">{% else %}{{ cs(i.category)[1] }}{% endif %}</a>
<div class="cart-info"><b>{{ i.title }}</b><strong>{{ i.price|rub }}</strong><small>Количество: {{ i.quantity }}</small>
<form method="post" action="{{ url_for('cart_remove', item_id=i.id) }}"><button class="btn gray" type="submit">Убрать</button></form></div></div>
{% else %}<div class="empty-state">Корзина пока пуста.<br>Добавьте сюда товары, которые хотите купить.</div>{% endfor %}</div>
{% if items %}<div class="cart-total"><span>Итого</span><b>{{ total|rub }}</b></div><p class="muted-note">Покупка и оплата согласовываются напрямую с продавцом.</p>{% endif %}""", "Корзина", items=items, total=total)


@app.route("/favorite/<int:item_id>", methods=["POST"])
def favorite_toggle(item_id):
    user = current_user()
    if not user:
        return redirect(url_for("login", next=request.referrer or url_for("index")))
    if not db().execute("SELECT 1 FROM items WHERE id=? AND active=1", (item_id,)).fetchone():
        abort(404)
    exists = db().execute("SELECT 1 FROM favorites WHERE user_id=? AND item_id=?", (user["id"], item_id)).fetchone()
    if exists:
        db().execute("DELETE FROM favorites WHERE user_id=? AND item_id=?", (user["id"], item_id))
        flash("Убрано из избранного")
    else:
        db().execute("INSERT OR IGNORE INTO favorites(user_id,item_id,created) VALUES(?,?,?)", (user["id"], item_id, int(time.time())))
        flash("Добавлено в избранное")
    db().commit()
    return redirect(request.referrer or url_for("index"))


@app.route("/cart/add/<int:item_id>", methods=["POST"])
def cart_add(item_id):
    user = current_user()
    if not user:
        return redirect(url_for("login", next=url_for("item", item_id=item_id)))
    if not db().execute("SELECT 1 FROM items WHERE id=? AND active=1", (item_id,)).fetchone():
        abort(404)
    db().execute("""INSERT INTO cart_items(user_id,item_id,quantity,created) VALUES(?,?,1,?)
        ON CONFLICT(user_id,item_id) DO UPDATE SET quantity=quantity+1""",
        (user["id"], item_id, int(time.time())))
    db().commit()
    flash("Товар добавлен в корзину")
    return redirect(url_for("cart"))


@app.route("/cart/remove/<int:item_id>", methods=["POST"])
def cart_remove(item_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    db().execute("DELETE FROM cart_items WHERE user_id=? AND item_id=?", (user["id"], item_id))
    db().commit()
    flash("Товар удалён из корзины")
    return redirect(url_for("cart"))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        pw = request.form["password"]
        display_name = request.form.get("display_name", "").strip()[:50]
        if not email or len(pw) < 8 or not display_name:
            flash("Укажите имя и почту. Пароль — не менее 8 символов")
        else:
            first = db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            try:
                cur = db().execute(
                    "INSERT INTO users(email,password,contact,is_admin,display_name) "
                    "VALUES(?,?,?,?,?)",
                    (email, generate_password_hash(pw), "",
                     int(first or email == os.environ.get("ADMIN_EMAIL", "").strip().lower()),
                     display_name))
                db().commit()
                session["uid"] = cur.lastrowid
                return redirect(url_for("index"))
            except sqlite3.IntegrityError:
                flash("Такая почта уже зарегистрирована")
    return page("""<form class="box" method="post"><h2 class="form-heading">Создать аккаунт</h2><p class="form-subtitle">Добро пожаловать в Asoka.</p>
<div class="field"><label>Имя пользователя</label><input name="display_name" maxlength="50" placeholder="Как к вам обращаться" required></div>
<div class="field"><label>Электронная почта</label><input name="email" type="email" placeholder="Почта" required></div>
<div class="field"><label>Пароль</label><input name="password" type="password" minlength="8" placeholder="Не менее 8 символов" autocomplete="new-password" required></div>
<p class="muted-note" style="font-size:13px">Телефон и Telegram не нужны — покупатели смогут написать вам прямо здесь, в Asoka.</p>
<button class="auth-submit">Создать аккаунт</button><p class="auth-switch">Уже есть аккаунт? <a href="{{ url_for('login') }}">Войти</a></p></form>""", "Регистрация")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("SELECT * FROM users WHERE email=?",
                         (request.form["email"].strip().lower(),)).fetchone()
        if u and check_password_hash(u["password"], request.form["password"]):
            if u["is_banned"]:
                flash("Аккаунт заблокирован администрацией Asoka. Обратитесь в поддержку.")
                return page("<form class=\"box auth-box\"><h2>Аккаунт заблокирован</h2><p>Вход временно недоступен. Если считаете это ошибкой, свяжитесь с администрацией.</p><a class=\"btn\" href=\"/\">На главную</a></form>", "Аккаунт заблокирован")
            session["uid"] = u["id"]
            target = request.args.get("next", "")
            return redirect(target if target.startswith("/") and not target.startswith("//") else url_for("index"))
        flash("Неверная почта или пароль")
    return page("""<form class="box auth-box" method="post"><span class="auth-kicker">С возвращением</span><h2 class="form-heading">Войти в Asoka</h2><p class="form-subtitle">Продолжите искать интересные находки.</p>
<div class="field"><label>Электронная почта</label><input name="email" type="email" placeholder="you@example.com" autocomplete="email" required></div>
<div class="field"><label>Пароль</label><input name="password" type="password" placeholder="Ваш пароль" autocomplete="current-password" required></div>
<button class="auth-submit">Войти</button><p class="auth-switch">Ещё нет аккаунта? <a href="{{ url_for('register') }}">Зарегистрироваться</a></p></form>""", "Вход")


@app.route("/profile", methods=["GET", "POST"])
def profile():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if request.method == "POST":
        name = request.form.get("display_name", "").strip()[:50]
        if not name:
            flash("Укажите имя пользователя")
            return redirect(url_for("profile"))
        avatar = user["avatar"] or ""
        f = request.files.get("avatar")
        if f and f.filename:
            ext = f.filename.rsplit(".", 1)[-1].lower()
            if ext not in ALLOWED:
                flash("Аватар: только JPG, PNG или WebP")
                return redirect(url_for("profile"))
            avatar = f"{uuid.uuid4().hex}.{ext}"
            f.save(os.path.join(UPLOADS, avatar))
        db().execute("UPDATE users SET display_name=?, avatar=? WHERE id=?",
                     (name, avatar, user["id"]))
        db().commit()
        flash("Профиль обновлён")
        return redirect(url_for("profile"))
    return page("""<form class="box" method="post" enctype="multipart/form-data">
<h2 class="form-heading">Мой профиль</h2><p class="form-subtitle">Настройте, как вас видят покупатели.</p>
<div class="profile-head">{% if u.avatar %}<img class="profile-avatar" src="{{ url_for('uploads', name=u.avatar) }}">{% else %}<div class="profile-avatar">👤</div>{% endif %}<div><b>{{ u.display_name or 'Пользователь Asoka' }}</b><small style="display:block;color:var(--muted)">{{ u.email }}</small></div></div>
<div class="field"><label>Имя пользователя</label><input name="display_name" maxlength="50" value="{{ u.display_name or '' }}" required></div>
<div class="field"><label>Аватар</label><input name="avatar" type="file" accept=".jpg,.jpeg,.png,.webp,image/*"><small>JPG, PNG или WebP</small></div>
<button>Сохранить профиль</button></form><div class="panel" style="max-width:650px;margin:14px auto 0"><b>Личные сообщения</b><p class="muted-note">Общайтесь с покупателями и продавцами без телефона и Telegram.</p><a class="btn" href="{{ url_for('messages') }}">Открыть сообщения</a><hr style="border:0;border-top:1px solid var(--line);margin:18px 0"><b>Уведомления</b><p class="muted-note">Включите звук и уведомления браузера о новых сообщениях. Сайт должен быть открыт.</p><button class="btn" type="button" id="notificationToggle">Включить уведомления</button><small id="notificationStatus" class="muted-note" style="display:block;margin-top:8px"></small></div>""", "Мой профиль", u=user)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/new", methods=["GET", "POST"])
def new_item():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if request.method == "POST":
        title = request.form["title"].strip()
        price = request.form.get("price", type=int)
        cat = request.form["category"]
        if not title or price is None or price < 0 or cat not in CATEGORIES:
            flash("Проверьте название, цену и категорию")
        else:
            uploaded = [f for f in request.files.getlist("photos") if f and f.filename]
            if len(uploaded) > MAX_PHOTOS:
                flash(f"Можно добавить не более {MAX_PHOTOS} фотографий")
                return redirect(url_for("new_item"))
            saved = []
            for f in uploaded:
                ext = f.filename.rsplit(".", 1)[-1].lower()
                if ext not in ALLOWED:
                    flash("Фото: только JPG, PNG или WebP")
                    return redirect(url_for("new_item"))
                filename = f"{uuid.uuid4().hex}.{ext}"
                f.save(os.path.join(UPLOADS, filename))
                saved.append(filename)
            photo = saved[0] if saved else None
            cur = db().execute(
                "INSERT INTO items(user_id,title,description,size,price,category,"
                "city,photo,created) VALUES(?,?,?,?,?,?,?,?,?)",
                (user["id"], title, request.form.get("description", "").strip(),
                 request.form.get("size", "").strip(), price, cat, CITY, photo, int(time.time())))
            item_id = cur.lastrowid
            for position, filename in enumerate(saved):
                db().execute("INSERT INTO item_photos(item_id,filename,position) VALUES(?,?,?)",
                             (item_id, filename, position))
            db().commit()
            return redirect(url_for("item", item_id=item_id))
    return page("""<form class="box" method="post" enctype="multipart/form-data">
<h2 class="form-heading">Новое объявление</h2><p class="form-subtitle">Расскажите о вещи — покупатели найдут её на Asoka.</p>
<div class="field-grid">
 <div class="field full"><label>Название товара</label><input name="title" placeholder="Например, куртка Polo Ralph Lauren" required></div>
 <div class="field"><label>Категория</label><select name="category">{% for c in cats %}<option>{{ c }}</option>{% endfor %}</select></div>
 <div class="field"><label>Цена</label><input name="price" type="number" min="0" placeholder="Цена, ₽" required></div>
 <div class="field"><label>Размер</label><input name="size" maxlength="40" placeholder="Например, M / 42 / 靴"></div>
 <div class="field full"><label>Фотографии товара</label><input name="photos" type="file" multiple accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"><small>До 8 фото. Первое станет главным.</small></div>
 <div class="field full"><label>Описание</label><textarea name="description" rows="5" placeholder="Состояние, бренд, особенности и другая важная информация..."></textarea></div>
</div><button type="submit">Опубликовать объявление</button></form>""", "Новое объявление", cats=CATEGORIES)


@app.route("/item/<int:item_id>")
def item(item_id):
    row = db().execute(
        "SELECT items.*, users.display_name, users.avatar, users.id AS seller_id "
        "FROM items JOIN users ON users.id=items.user_id WHERE items.id=? AND active=1",
        (item_id,)).fetchone()
    if not row:
        abort(404)
    photos = db().execute("SELECT filename FROM item_photos WHERE item_id=? ORDER BY position,id", (item_id,)).fetchall()
    if not photos and row["photo"]:
        photos = [{"filename": row["photo"]}]
    return page("""<div class="item">
<div class="gallery">{% if photos %}<img id="mainPhoto" class="gallery-main" src="{{ url_for('uploads', name=photos[0].filename) }}" alt="{{ i.title }}"><div class="thumbs">{% for ph in photos %}<button type="button" class="{{ 'active' if loop.first else '' }}" onclick="document.getElementById('mainPhoto').src=this.querySelector('img').src;document.querySelectorAll('.thumbs button').forEach(x=>x.classList.remove('active'));this.classList.add('active')"><img src="{{ url_for('uploads', name=ph.filename) }}" alt="Фото {{ loop.index }}"></button>{% endfor %}</div>{% else %}<div class="gallery-main ph">{{ cs(i.category)[1] }}</div>{% endif %}</div>
<div class="item-info"><span class="badge" style="--c:{{ cs(i.category)[0] }}">{{ cs(i.category)[1] }} {{ i.category }}</span>
<h1>{{ i.title }}</h1><div class="item-price">{{ i.price|rub }}</div><p style="color:#77758d;font-size:13px">⌖ {{ i.city }}</p>
<div class="detail-box"><h3>РАЗМЕР</h3><p>{{ i.size or 'Не указан продавцом' }}</p></div>
<div class="detail-box"><h3>ОПИСАНИЕ</h3><p>{{ i.description or 'Продавец не добавил описание.' }}</p></div>
<a class="seller-row" href="{{ url_for('public_profile', user_id=i.seller_id) }}"><img class="seller-avatar" src="{{ url_for('uploads', name=i.avatar) if i.avatar else '' }}" onerror="this.style.display='none'" alt=""><div><b>{{ i.display_name or 'Продавец Asoka' }}</b><small>Открыть профиль продавца</small></div></a>
<div class="item-actions"><form method="post" action="{{ url_for('favorite_toggle', item_id=i.id) }}"><button class="btn btn-outline" type="submit">♡ В избранное</button></form><form method="post" action="{{ url_for('cart_add', item_id=i.id) }}"><button type="submit">＋ В корзину</button></form></div>
<div class="contact-box" id="contact"><b>Хотите купить эту вещь?</b><p style="margin:7px 0 12px;color:var(--muted);font-size:13px">Напишите продавцу в Asoka — обсудите состояние, доставку и оплату без обмена телефонами.</p>{% if user and user.id != i.seller_id %}<a class="btn buy-button" href="{{ url_for('start_conversation', item_id=i.id) }}">✉ Написать продавцу</a>{% elif user and user.id == i.seller_id %}<span class="muted-note">Это ваше объявление</span>{% else %}<a class="btn buy-button" href="{{ url_for('login', next=url_for('item', item_id=i.id)) }}">Войдите, чтобы написать продавцу</a>{% endif %}</div>
<hr style="border:0;border-top:1px solid #eee;margin:18px 0">
{% if user %}<form method="post" action="{{ url_for('report', item_id=i.id) }}"><b>Пожаловаться на объявление</b>
<select name="reason">{% for r in reasons %}<option>{{ r }}</option>{% endfor %}</select>
<input name="comment" maxlength="300" placeholder="Комментарий (необязательно)"><button class="btn red">Отправить жалобу</button></form>
{% else %}<p><a href="{{ url_for('login') }}">Войдите</a>, чтобы пожаловаться.</p>{% endif %}</div></div>""", row["title"], i=row, photos=photos, reasons=REPORT_REASONS)



@app.route("/messages")
def messages():
    user = current_user()
    if not user:
        return redirect(url_for("login", next=url_for("messages")))
    rows = db().execute("""
        SELECT c.id, c.updated, i.title, i.id AS item_id,
               other.id AS other_id, other.display_name AS other_name, other.avatar AS other_avatar,
               (SELECT body FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_body,
               (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id
                    AND m.sender_id!=? AND m.read_at=0) AS unread
        FROM conversations c JOIN items i ON i.id=c.item_id
        JOIN users other ON other.id=CASE WHEN c.buyer_id=? THEN c.seller_id ELSE c.buyer_id END
        WHERE c.buyer_id=? OR c.seller_id=? ORDER BY c.updated DESC
    """, (user["id"], user["id"], user["id"], user["id"])).fetchall()
    return page("""
<h1 style="margin:0 0 18px">Сообщения</h1>
<p class="muted-note">Переписка с покупателями и продавцами — прямо внутри Asoka.</p>
<div class="cart-list">
{% for c in rows %}
<a class="cart-row" href="{{ url_for('conversation', conversation_id=c.id) }}">
 <div class="cart-thumb" style="width:54px;height:54px;border-radius:50%">
  {% if c.other_avatar %}<img src="{{ url_for('uploads', name=c.other_avatar) }}" alt="">{% else %}👤{% endif %}
 </div>
 <div class="cart-info" style="flex:1">
  <b>{{ c.other_name or 'Пользователь Asoka' }} {% if c.unread %}<span class="size-chip">{{ c.unread }} новых</span>{% endif %}</b>
  <strong style="font-size:14px">{{ c.title }}</strong><small>{{ c.last_body or 'Начните переписку' }}</small>
 </div><small>{{ c.updated|dt }}</small>
</a>
{% else %}
<div class="panel"><b>Пока нет сообщений</b><p class="muted-note">Откройте понравившееся объявление и нажмите «Написать продавцу».</p><a class="btn" href="{{ url_for('index') }}">Найти товары</a></div>
{% endfor %}
</div>
""", "Сообщения", rows=rows)


@app.route("/message/start/<int:item_id>")
def start_conversation(item_id):
    user = current_user()
    if not user:
        return redirect(url_for("login", next=url_for("item", item_id=item_id)))
    item = db().execute("SELECT id,user_id FROM items WHERE id=? AND active=1", (item_id,)).fetchone()
    if not item:
        abort(404)
    if item["user_id"] == user["id"]:
        flash("Нельзя написать самому себе")
        return redirect(url_for("item", item_id=item_id))
    now = int(time.time())
    db().execute("INSERT OR IGNORE INTO conversations(item_id,buyer_id,seller_id,created,updated) VALUES(?,?,?,?,?)",
                 (item_id, user["id"], item["user_id"], now, now))
    db().commit()
    conv = db().execute("SELECT id FROM conversations WHERE item_id=? AND buyer_id=? AND seller_id=?",
                        (item_id, user["id"], item["user_id"])).fetchone()
    return redirect(url_for("conversation", conversation_id=conv["id"]))


def conversation_for_user(conversation_id, user_id):
    return db().execute("""
        SELECT c.*, i.title, i.id AS item_id,
               buyer.display_name AS buyer_name, buyer.avatar AS buyer_avatar,
               seller.display_name AS seller_name, seller.avatar AS seller_avatar
        FROM conversations c JOIN items i ON i.id=c.item_id
        JOIN users buyer ON buyer.id=c.buyer_id JOIN users seller ON seller.id=c.seller_id
        WHERE c.id=? AND (c.buyer_id=? OR c.seller_id=?)
    """, (conversation_id, user_id, user_id)).fetchone()


@app.route("/messages/<int:conversation_id>", methods=["GET", "POST"])
def conversation(conversation_id):
    user = current_user()
    if not user:
        return redirect(url_for("login", next=url_for("conversation", conversation_id=conversation_id)))
    conv = conversation_for_user(conversation_id, user["id"])
    if not conv:
        abort(404)
    if request.method == "POST":
        body = request.form.get("body", "").strip()
        if not body:
            flash("Напишите сообщение")
        elif len(body) > 3000:
            flash("Сообщение слишком длинное (максимум 3000 символов)")
        else:
            now = int(time.time())
            db().execute("INSERT INTO messages(conversation_id,sender_id,body,created) VALUES(?,?,?,?)",
                         (conversation_id, user["id"], body, now))
            db().execute("UPDATE conversations SET updated=? WHERE id=?", (now, conversation_id))
            db().commit()
            return redirect(url_for("conversation", conversation_id=conversation_id))
    db().execute("UPDATE messages SET read_at=? WHERE conversation_id=? AND sender_id!=? AND read_at=0",
                 (int(time.time()), conversation_id, user["id"]))
    db().commit()
    msgs = db().execute("""
        SELECT m.*, u.display_name AS sender_name, u.avatar AS sender_avatar
        FROM messages m JOIN users u ON u.id=m.sender_id
        WHERE m.conversation_id=? ORDER BY m.id
    """, (conversation_id,)).fetchall()
    other_id = conv["seller_id"] if user["id"] == conv["buyer_id"] else conv["buyer_id"]
    other = conv["seller_name"] if user["id"] == conv["buyer_id"] else conv["buyer_name"]
    other_avatar = conv["seller_avatar"] if user["id"] == conv["buyer_id"] else conv["buyer_avatar"]
    return page("""
<div style="display:flex;align-items:center;gap:12px;margin-bottom:16px">
 <a class="btn gray" href="{{ url_for('messages') }}">←</a>
 <a class="user-card" href="{{ url_for('public_profile', user_id=other_id) }}" style="gap:10px">
  {% if other_avatar %}<img class="chat-avatar" style="width:44px;height:44px" src="{{ url_for('uploads', name=other_avatar) }}" alt="">{% else %}<span class="chat-avatar chat-avatar-fallback" style="width:44px;height:44px">👤</span>{% endif %}
  <span><b>{{ other or 'Пользователь Asoka' }}</b><small class="muted-note" style="display:block">Объявление: {{ c.title }} · Открыть профиль</small></span>
 </a>
</div>
<div class="panel" style="padding:14px">
 <div style="display:flex;justify-content:flex-end;margin-bottom:10px"><button class="btn gray" type="button" id="notificationToggle">Включить звук уведомлений</button></div>
 <div id="chatMessages" class="chat-list" data-last-id="{{ msgs[-1].id if msgs else 0 }}">
 {% for m in msgs %}
  <div class="chat-row {{ 'mine' if m.sender_id==u.id else '' }}" data-message-id="{{ m.id }}">
   {% if m.sender_avatar %}<img class="chat-avatar" src="{{ url_for('uploads', name=m.sender_avatar) }}" alt="">{% else %}<span class="chat-avatar chat-avatar-fallback">👤</span>{% endif %}
   <div class="chat-bubble">
    <div class="chat-meta"><a href="{{ url_for('public_profile', user_id=m.sender_id) }}"><b>{{ 'Вы' if m.sender_id==u.id else (m.sender_name or 'Пользователь') }}</b></a> · {{ m.created|dt }} {% if m.edited_at %}<span class="chat-edited">изменено</span>{% endif %}</div>
    <div class="chat-body">{{ m.body }}</div>
    {% if m.sender_id==u.id %}<button class="chat-edit" type="button" data-edit-id="{{ m.id }}">Изменить</button>{% endif %}
   </div>
  </div>
 {% else %}<p class="muted-note" id="chatEmpty">Это начало переписки. Напишите первое сообщение!</p>{% endfor %}
 </div>
 <form method="post" class="chat-compose">
  <textarea name="body" rows="2" maxlength="3000" placeholder="Напишите сообщение..." required></textarea>
  <button type="submit">Отправить</button>
 </form>
</div>
<script>
(function(){
 const box=document.getElementById('chatMessages');if(!box)return;
 let lastId=Number(box.dataset.lastId||0);
 const conversationId={{ c.id }}, currentUserId={{ u.id }};
 function scrollBottom(){box.scrollTop=box.scrollHeight} scrollBottom();
 function addMessage(m){
  const existing=box.querySelector('[data-message-id="'+m.id+'"]');
  if(existing){
   const oldBody=existing.querySelector('.chat-body');if(oldBody && oldBody.textContent!==m.body)oldBody.textContent=m.body;
   if(m.edited && !existing.querySelector('.chat-edited')){const tag=document.createElement('span');tag.className='chat-edited';tag.textContent='изменено';existing.querySelector('.chat-meta').append(tag)}
   return;
  }
  const empty=document.getElementById('chatEmpty');if(empty)empty.remove();
  const row=document.createElement('div');row.className='chat-row '+(m.sender_id===currentUserId?'mine':'');row.dataset.messageId=m.id;
  const avatar=m.avatar_url?document.createElement('img'):document.createElement('span');
  avatar.className='chat-avatar'+(m.avatar_url?'':' chat-avatar-fallback');
  if(m.avatar_url){avatar.src=m.avatar_url;avatar.alt=''}else avatar.textContent='👤';
  const bubble=document.createElement('div');bubble.className='chat-bubble';
  const meta=document.createElement('div');meta.className='chat-meta';
  const profile=document.createElement('a');profile.href=m.profile_url;
  const name=document.createElement('b');name.textContent=m.sender_id===currentUserId?'Вы':(m.sender_name||'Пользователь');
  profile.appendChild(name);meta.append(profile,document.createTextNode(' · '+m.created_label));
  const body=document.createElement('div');body.className='chat-body';body.textContent=m.body;
  bubble.append(meta,body);
  if(m.sender_id===currentUserId){const edit=document.createElement('button');edit.type='button';edit.className='chat-edit';edit.dataset.editId=m.id;edit.textContent='Изменить';bubble.append(edit)}
  row.append(avatar,bubble);box.append(row);lastId=Math.max(lastId,m.id);box.dataset.lastId=lastId;scrollBottom();
 }
 async function poll(){
  try{const r=await fetch({{ url_for('messages_api', conversation_id=c.id)|tojson }}+'?after='+lastId,{headers:{'Accept':'application/json'}});
   if(!r.ok)return;const data=await r.json();data.messages.forEach(addMessage);
  }catch(e){}
 }
 setInterval(poll,2500);
 box.addEventListener('click',async function(e){
  const btn=e.target.closest('[data-edit-id]');if(!btn)return;
  const row=btn.closest('[data-message-id]'),body=row.querySelector('.chat-body');
  const next=prompt('Изменить сообщение:',body.textContent);if(next===null)return;
  if(!next.trim()){alert('Сообщение не может быть пустым');return}
  try{const r=await fetch('/messages/'+conversationId+'/edit/'+btn.dataset.editId,{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify({body:next})});
   const data=await r.json();if(!r.ok){alert(data.error||'Не удалось изменить сообщение');return}
   body.textContent=data.body;let edited=row.querySelector('.chat-edited');
   if(!edited){edited=document.createElement('span');edited.className='chat-edited';edited.textContent='изменено';row.querySelector('.chat-meta').append(edited)}
  }catch(e){alert('Ошибка соединения')}
 });
})();
</script>
""", "Переписка", c=conv, msgs=msgs, u=user, other=other,
       other_id=other_id, other_avatar=other_avatar)


@app.route("/api/messages/<int:conversation_id>")
def messages_api(conversation_id):
    user = current_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    if not conversation_for_user(conversation_id, user["id"]):
        return jsonify(error="Нет доступа"), 403
    try:
        after = max(0, int(request.args.get("after", 0)))
    except (TypeError, ValueError):
        after = 0
    rows = db().execute("""
        SELECT m.id,m.sender_id,m.body,m.created,m.edited_at,
               u.display_name AS sender_name,u.avatar AS sender_avatar
        FROM messages m JOIN users u ON u.id=m.sender_id
        WHERE m.conversation_id=? ORDER BY m.id DESC LIMIT 50
    """, (conversation_id,)).fetchall()[::-1]
    db().execute("UPDATE messages SET read_at=? WHERE conversation_id=? AND sender_id!=? AND read_at=0",
                 (int(time.time()), conversation_id, user["id"]))
    db().commit()
    return jsonify(messages=[{
        "id": r["id"], "sender_id": r["sender_id"], "body": r["body"],
        "sender_name": r["sender_name"] or "Пользователь Asoka",
        "avatar_url": url_for("uploads", name=r["sender_avatar"]) if r["sender_avatar"] else "",
        "profile_url": url_for("public_profile", user_id=r["sender_id"]),
        "created_label": time.strftime("%d.%m.%Y %H:%M", time.localtime(r["created"])),
        "edited": bool(r["edited_at"])
    } for r in rows])


@app.route("/messages/<int:conversation_id>/edit/<int:message_id>", methods=["POST"])
def edit_message(conversation_id, message_id):
    user = current_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    if not conversation_for_user(conversation_id, user["id"]):
        return jsonify(error="Нет доступа"), 403
    row = db().execute("SELECT * FROM messages WHERE id=? AND conversation_id=?",
                       (message_id, conversation_id)).fetchone()
    if not row or row["sender_id"] != user["id"]:
        return jsonify(error="Можно редактировать только свои сообщения"), 403
    if int(time.time()) - row["created"] > 24 * 3600:
        return jsonify(error="Сообщение можно редактировать только в течение 24 часов"), 400
    data = request.get_json(silent=True) or {}
    body = str(data.get("body", "")).strip()
    if not body:
        return jsonify(error="Сообщение не может быть пустым"), 400
    if len(body) > 3000:
        return jsonify(error="Максимум 3000 символов"), 400
    now = int(time.time())
    db().execute("UPDATE messages SET body=?, edited_at=? WHERE id=?", (body, now, message_id))
    db().execute("UPDATE conversations SET updated=? WHERE id=?", (now, conversation_id))
    db().commit()
    return jsonify(ok=True, body=body, edited_at=now)


@app.route("/api/notifications")
def notifications_api():
    user = current_user()
    if not user:
        return jsonify(unread=0, latest_id=0, latest=None)
    unread = db().execute("""SELECT COUNT(*) FROM messages m
        JOIN conversations c ON c.id=m.conversation_id
        WHERE (c.buyer_id=? OR c.seller_id=?) AND m.sender_id!=? AND m.read_at=0""",
        (user["id"], user["id"], user["id"])).fetchone()[0]
    latest = db().execute("""SELECT m.id,m.body,u.display_name,c.id AS conversation_id
        FROM messages m JOIN conversations c ON c.id=m.conversation_id
        JOIN users u ON u.id=m.sender_id
        WHERE (c.buyer_id=? OR c.seller_id=?) AND m.sender_id!=?
        ORDER BY m.id DESC LIMIT 1""",
        (user["id"], user["id"], user["id"])).fetchone()
    return jsonify(unread=unread, latest_id=latest["id"] if latest else 0,
        latest=({"id":latest["id"], "sender":latest["display_name"] or "Пользователь Asoka",
                 "body":latest["body"][:180],
                 "url":url_for("conversation", conversation_id=latest["conversation_id"])} if latest else None))


@app.route("/user/<int:user_id>")
def public_profile(user_id):
    person = db().execute("SELECT id,display_name,avatar FROM users WHERE id=?", (user_id,)).fetchone()
    if not person:
        abort(404)
    listings = db().execute("""
        SELECT id,title,price,photo,city,created FROM items
        WHERE user_id=? AND active=1 ORDER BY created DESC LIMIT 40
    """, (user_id,)).fetchall()
    return page("""
<div class="panel"><div class="user-card">
 {% if p.avatar %}<img class="user-avatar" src="{{ url_for('uploads', name=p.avatar) }}" alt="">
 {% else %}<div class="user-avatar" style="display:grid;place-items:center;font-size:32px">👤</div>{% endif %}
 <div><h1 style="margin:0 0 5px">{{ p.display_name or 'Пользователь Asoka' }}</h1><span class="muted-note">Профиль продавца</span></div>
</div></div>
<h2 style="margin:24px 0 14px">Объявления пользователя</h2>
<div class="grid">
{% for item in listings %}
 <a class="mobile-card" href="{{ url_for('item', item_id=item.id) }}">
  <div class="imgbox">{% if item.photo %}<img src="{{ url_for('uploads', name=item.photo) }}" alt="">{% else %}<div class="ph">🛍️</div>{% endif %}</div>
  <div class="t"><div class="price">{{ item.price|rub }}</div><div class="card-title">{{ item.title }}</div><div class="card-meta">{{ item.city }}</div></div>
 </a>
{% else %}<p class="muted-note">У пользователя пока нет активных объявлений.</p>{% endfor %}
</div>
""", "Профиль пользователя", p=person, listings=listings)


@app.route("/item/<int:item_id>/report", methods=["POST"])
def report(item_id):
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if not db().execute("SELECT 1 FROM items WHERE id=?", (item_id,)).fetchone():
        abort(404)
    dup = db().execute("SELECT 1 FROM reports WHERE item_id=? AND reporter_id=? "
                       "AND status='new'", (item_id, user["id"])).fetchone()
    if dup:
        flash("Вы уже отправляли жалобу на это объявление")
        return redirect(url_for("item", item_id=item_id))
    reason = request.form.get("reason", "Другое")
    if reason not in REPORT_REASONS:
        reason = "Другое"
    comment = request.form.get("comment", "").strip()[:300]
    if comment:
        reason = f"{reason}: {comment}"
    db().execute("INSERT INTO reports(item_id,reporter_id,reason,status,created) "
                 "VALUES(?,?,?,'new',?)",
                 (item_id, user["id"], reason, int(time.time())))
    db().commit()
    flash("Спасибо, жалоба отправлена на модерацию")
    return redirect(url_for("item", item_id=item_id))


@app.route("/my")
def my_items():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    items = db().execute(
        "SELECT * FROM items WHERE user_id=? AND active=1 ORDER BY created DESC",
        (user["id"],)).fetchall()
    return page("""<h2>Мои объявления</h2>
{% for i in items %}<div class="item" style="margin-bottom:12px">
<a href="{{ url_for('item', item_id=i.id) }}"><b>{{ i.title }}</b></a> — {{ i.price|rub }}
{% if i.promoted_until > now %}<span class="badge" style="--c:#ff7a00">🔥 Топ</span>{% endif %}
<div style="margin-top:10px">
<form class="inline" method="post" action="{{ url_for('promote', item_id=i.id) }}">
<button class="btn gold">Поднять в топ (7 дней)</button></form>
<form class="inline" method="post" action="{{ url_for('delete', item_id=i.id) }}">
<button class="btn red">Снять</button></form></div></div>
{% else %}<p>Объявлений пока нет.</p>{% endfor %}""",
        "Мои объявления", items=items, now=int(time.time()))


@app.route("/item/<int:item_id>/promote", methods=["POST"])
def promote(item_id):
    user = current_user()
    if not user:
        abort(403)
    # ЗДЕСЬ подключается оплата (ЮKassa, CloudPayments и т.п.).
    db().execute("UPDATE items SET promoted_until=? WHERE id=? AND user_id=?",
                 (int(time.time()) + PROMO_SECONDS, item_id, user["id"]))
    db().commit()
    flash("Объявление поднято в топ на 7 дней")
    return redirect(url_for("my_items"))


@app.route("/item/<int:item_id>/delete", methods=["POST"])
def delete(item_id):
    user = current_user()
    if not user:
        abort(403)
    db().execute("UPDATE items SET active=0 WHERE id=? AND user_id=?",
                 (item_id, user["id"]))
    db().commit()
    return redirect(url_for("my_items"))


# ---------- админ-панель ----------
@app.route("/admin")
def admin():
    admin_required()
    show_all = request.args.get("all") == "1"
    sql = """SELECT r.id, r.reason, r.status, r.created,
        i.id AS item_id, i.title, i.active,
        rep.email AS rep_email, rep.contact AS rep_contact,
        s.email AS seller_email, s.contact AS seller_contact
      FROM reports r
      LEFT JOIN items i ON i.id=r.item_id
      LEFT JOIN users rep ON rep.id=r.reporter_id
      LEFT JOIN users s ON s.id=i.user_id"""
    if not show_all:
        sql += " WHERE r.status='new'"
    sql += " ORDER BY r.created DESC LIMIT 200"
    reports = db().execute(sql).fetchall()
    users = db().execute("SELECT id,email,contact,display_name,is_admin,is_banned,banned_reason FROM users ORDER BY id DESC LIMIT 100").fetchall()
    products = db().execute("""SELECT i.id,i.title,i.price,i.category,i.active,i.created,
        u.email FROM items i JOIN users u ON u.id=i.user_id ORDER BY i.created DESC LIMIT 100""").fetchall()
    stats = dict(
        users=db().execute("SELECT COUNT(*) FROM users").fetchone()[0],
        items=db().execute("SELECT COUNT(*) FROM items WHERE active=1").fetchone()[0],
        new_reports=db().execute(
            "SELECT COUNT(*) FROM reports WHERE status='new'").fetchone()[0])
    return page("""<h2>🛡️ Админ-панель</h2>
<p>Управление пользователями, объявлениями и жалобами.</p>
<div class="admin-links"><a class="btn" href="#admin-users">Пользователи</a> <a class="btn" href="#admin-products">Объявления</a> <a class="btn" href="#admin-reports">Жалобы</a></div>
<div class="stats">
<div class="stat">Пользователей<b>{{ s.users }}</b></div>
<div class="stat">Активных объявлений<b>{{ s['items'] }}</b></div>
<div class="stat" style="border-color:#ff5c9d">Новых жалоб<b>{{ s.new_reports }}</b></div></div>
<h3>Жалобы: {{ 'все' if show_all else 'новые' }}
 — <a href="{{ url_for('admin', all=(0 if show_all else 1)) }}">
 {{ 'только новые' if show_all else 'показать все' }}</a></h3>
<div class="tw"><table>
<tr><th>Дата</th><th>Объявление</th><th>Причина</th><th>Кто пожаловался</th>
<th>Продавец</th><th>Статус / действия</th></tr>
{% for r in reports %}<tr>
<td>{{ r.created|dt }}</td>
<td>{% if r.item_id %}<a href="{{ url_for('item', item_id=r.item_id) }}">{{ r.title }}</a>
 {% if not r.active %}<br><small>(снято)</small>{% endif %}{% else %}удалено{% endif %}</td>
<td>{{ r.reason }}</td>
<td>{% if r.rep_email %}{{ r.rep_email }}<br><small>{{ r.rep_contact }}</small>
 {% else %}аноним (старая жалоба){% endif %}</td>
<td>{{ r.seller_email or '—' }}<br><small>{{ r.seller_contact or '' }}</small></td>
<td>{% if r.status == 'new' %}<span class="new">новая</span><br>
 <form class="inline" method="post" action="{{ url_for('admin_remove', report_id=r.id) }}">
 <button class="btn red">Снять объявление</button></form>
 <form class="inline" method="post" action="{{ url_for('admin_dismiss', report_id=r.id) }}">
 <button class="btn gray">Отклонить</button></form>
 {% else %}<span class="done">{{ 'объявление снято' if r.status == 'removed' else 'отклонена' }}</span>{% endif %}
</td></tr>
{% else %}<tr><td colspan="6">Жалоб нет 🎉</td></tr>{% endfor %}
</table></div>
<h3 id="admin-users">Пользователи (последние 100)</h3>
<div class="tw"><table><tr><th>ID</th><th>Аккаунт</th><th>Контакт</th><th>Роль / статус</th><th>Действия</th></tr>
{% for u in users %}<tr><td>{{ u.id }}</td><td>{{ u.display_name or 'Без имени' }}<br><small>{{ u.email }}</small></td>
<td>{{ u.contact }}</td><td>{{ 'Администратор' if u.is_admin else 'Пользователь' }}<br><b class="{{ 'new' if u.is_banned else 'done' }}">{{ 'Заблокирован' if u.is_banned else 'Активен' }}</b></td>
<td>{% if u.id != user.id %}<form method="post" action="{{ url_for('admin_user_ban', user_id=u.id) }}"><button class="btn {{ 'gray' if u.is_banned else 'red' }}">{{ 'Разблокировать' if u.is_banned else 'Заблокировать' }}</button></form><form method="post" action="{{ url_for('admin_user_role', user_id=u.id) }}"><button class="btn gray">{{ 'Снять админа' if u.is_admin else 'Сделать админом' }}</button></form>{% else %}Вы{% endif %}</td></tr>{% endfor %}
</table></div>
<h3 id="admin-products">Объявления (последние 100)</h3>
<div class="tw"><table><tr><th>ID</th><th>Товар</th><th>Продавец</th><th>Цена</th><th>Статус</th><th>Действие</th></tr>
{% for p in products %}<tr><td>{{ p.id }}</td><td><a href="{{ url_for('item', item_id=p.id) }}">{{ p.title }}</a><br><small>{{ p.category }}</small></td>
<td>{{ p.email }}</td><td>{{ p.price|rub }}</td><td>{{ 'Активно' if p.active else 'Снято' }}</td>
<td><form method="post" action="{{ url_for('admin_item_toggle', item_id=p.id) }}"><button class="btn gray">{{ 'Снять' if p.active else 'Восстановить' }}</button></form></td></tr>{% endfor %}
</table></div>
""", "Админ-панель", reports=reports, users=users, products=products, s=stats, show_all=show_all)


@app.route("/admin/user/<int:user_id>/ban", methods=["POST"])
def admin_user_ban(user_id):
    admin = admin_required()
    target = db().execute("SELECT id,is_admin,is_banned FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        abort(404)
    if target["id"] == admin["id"]:
        flash("Нельзя заблокировать собственный аккаунт")
    elif target["is_admin"]:
        flash("Сначала снимите с пользователя права администратора")
    else:
        new_state = 0 if target["is_banned"] else 1
        db().execute("UPDATE users SET is_banned=?, banned_reason=? WHERE id=?",
                     (new_state, "Блокировка администрацией Asoka" if new_state else "", user_id))
        db().commit()
        flash("Пользователь заблокирован" if new_state else "Пользователь разблокирован")
    return redirect(url_for("admin") + "#admin-users")


@app.route("/admin/user/<int:user_id>/role", methods=["POST"])
def admin_user_role(user_id):
    admin = admin_required()
    target = db().execute("SELECT id,is_admin FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        abort(404)
    if target["id"] == admin["id"]:
        flash("Нельзя менять собственную роль")
    elif target["is_admin"] and db().execute("SELECT COUNT(*) FROM users WHERE is_admin=1").fetchone()[0] <= 1:
        flash("Нельзя снять роль у последнего администратора")
    else:
        db().execute("UPDATE users SET is_admin=? WHERE id=?", (0 if target["is_admin"] else 1, user_id))
        db().commit()
        flash("Роль пользователя обновлена")
    return redirect(url_for("admin") + "#admin-users")


@app.route("/admin/item/<int:item_id>/toggle", methods=["POST"])
def admin_item_toggle(item_id):
    admin_required()
    item = db().execute("SELECT active FROM items WHERE id=?", (item_id,)).fetchone()
    if not item:
        abort(404)
    db().execute("UPDATE items SET active=? WHERE id=?", (0 if item["active"] else 1, item_id))
    db().commit()
    flash("Статус объявления изменён")
    return redirect(url_for("admin") + "#admin-products")


@app.route("/admin/report/<int:report_id>/remove", methods=["POST"])
def admin_remove(report_id):
    admin_required()
    r = db().execute("SELECT item_id FROM reports WHERE id=?", (report_id,)).fetchone()
    if r and r["item_id"]:
        db().execute("UPDATE items SET active=0 WHERE id=?", (r["item_id"],))
        db().execute("UPDATE reports SET status='removed' WHERE item_id=? "
                     "AND status='new'", (r["item_id"],))
        db().commit()
        flash("Объявление снято, связанные жалобы закрыты")
    return redirect(url_for("admin"))


@app.route("/admin/report/<int:report_id>/dismiss", methods=["POST"])
def admin_dismiss(report_id):
    admin_required()
    db().execute("UPDATE reports SET status='dismissed' WHERE id=?", (report_id,))
    db().commit()
    flash("Жалоба отклонена")
    return redirect(url_for("admin"))


@app.route("/uploads/<name>")
def uploads(name):
    return send_from_directory(UPLOADS, name)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


if __name__ == "__main__":
    port = 5000
    print("\nНа этом компьютере:        http://127.0.0.1:%d" % port)
    print("Друзьям в вашей Wi-Fi сети: http://%s:%d\n" % (lan_ip(), port))
    # host=0.0.0.0 открывает сайт для устройств в вашей сети.
    # debug=False обязательно: в режиме отладки любой в сети мог бы выполнить код на вашем ПК.
    app.run(host="0.0.0.0", port=port, debug=False)
