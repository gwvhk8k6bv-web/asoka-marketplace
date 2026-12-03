import os
import json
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

# Поля характеристик, которые показываются в зависимости от категории.
SPEC_FIELDS = {
    "Женская одежда": [("size", "Размер", "Например, S / M / L"), ("brand", "Бренд", "Например, Zara"), ("color", "Цвет", "Например, чёрный"), ("material", "Материал", "Например, хлопок"), ("season", "Сезон", "Например, демисезон")],
    "Мужская одежда": [("size", "Размер", "Например, M / L / XL"), ("brand", "Бренд", "Например, Nike"), ("color", "Цвет", "Например, серый"), ("material", "Материал", "Например, хлопок"), ("season", "Сезон", "Например, зимний")],
    "Детская одежда": [("size", "Размер / возраст", "Например, 122 / 7 лет"), ("brand", "Бренд", "Производитель"), ("color", "Цвет", "Цвет вещи"), ("season", "Сезон", "Например, летний")],
    "Обувь": [("size", "Размер обуви", "Например, стан 42"), ("brand", "Бренд", "Производитель"), ("color", "Цвет", "Цвет обуви"), ("material", "Материал", "Например, кожа"), ("season", "Сезон", "Например, зимний")],
    "Сумки и аксессуары": [("brand", "Бренд", "Производитель"), ("color", "Цвет", "Цвет изделия"), ("material", "Материал", "Материал изделия")],
    "Электроника": [("brand", "Бренд", "Например, Apple"), ("model", "Модель", "Например, iPhone 15"), ("memory", "Память", "Например, 128 ГБ"), ("color", "Цвет", "Цвет устройства"), ("condition_extra", "Состояние аккумулятора / комплект", "Например, 92%, коробка")],
    "Компьютеры и техника": [("brand", "Производитель", "Например, ASUS"), ("model", "Модель", "Модель устройства"), ("processor", "Процессор", "Например, Intel Core i5"), ("ram", "Оперативная память", "Например, 16 ГБ"), ("storage", "Накопитель", "Например, SSD 512 ГБ"), ("graphics", "Видеокарта", "Модель видеокарты")],
    "Дом и интерьер": [("kind", "Тип предмета", "Например, диван"), ("material", "Материал", "Материал"), ("color", "Цвет", "Цвет"), ("dimensions", "Размеры", "Например, 200 × 90 см")],
    "Спорт и отдых": [("brand", "Бренд", "Производитель"), ("kind", "Тип товара", "Например, велосипед"), ("size", "Размер", "Если применимо"), ("material", "Материал", "Материал")],
    "Красота и уход": [("brand", "Бренд", "Производитель"), ("kind", "Тип средства", "Например, уходовая косметика"), ("volume", "Объём", "Например, 50 мл"), ("expiry", "Срок годности", "Если применимо")],
    "Хобби и творчество": [("brand", "Бренд", "Производитель"), ("kind", "Вид товара", "Например, набор для рисования"), ("material", "Материал", "Материал")],
    "Книги и учебники": [("author", "Автор", "Имя автора"), ("title_extra", "Название / издание", "Название книги"), ("language", "Язык", "Например, русский"), ("year", "Год издания", "Например, 2024")],
    "Игры и приставки": [("platform", "Платформа", "Например, PlayStation 5"), ("brand", "Бренд", "Производитель"), ("model", "Модель / название", "Название"), ("storage", "Память", "Например, 1 ТБ")],
    "Детские товары": [("kind", "Тип товара", "Например, коляска"), ("brand", "Бренд", "Производитель"), ("age", "Возраст", "Например, от 3 лет"), ("material", "Материал", "Материал")],
    "Автотовары": [("kind", "Тип запчасти / товара", "Например, диски"), ("brand", "Марка автомобиля", "Например, Toyota"), ("model", "Модель", "Например, Camry"), ("year", "Год", "Например, 2018"), ("compatibility", "Совместимость", "Подходящие модели")],
    "Инструменты": [("brand", "Бренд", "Производитель"), ("kind", "Тип инструмента", "Например, шуруповёрт"), ("power", "Мощность", "Например, 800 Вт"), ("kit", "Комплектация", "Что входит в комплект")],
    "Другое": [("brand", "Бренд", "Если есть"), ("condition_extra", "Особенности", "Ключевые характеристики")],
}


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
    add_column(conn, "items", "specs TEXT DEFAULT '{}'")
    add_column(conn, "users", "display_name TEXT DEFAULT ''")
    add_column(conn, "users", "avatar TEXT DEFAULT ''")
    add_column(conn, "users", "bio TEXT DEFAULT ''")
    add_column(conn, "users", "is_verified INTEGER DEFAULT 0")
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
    conn.execute("""CREATE TABLE IF NOT EXISTS seller_reviews(
        id INTEGER PRIMARY KEY,
        seller_id INTEGER NOT NULL,
        reviewer_id INTEGER NOT NULL,
        rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
        body TEXT NOT NULL DEFAULT '',
        created INTEGER NOT NULL,
        updated INTEGER NOT NULL,
        UNIQUE(seller_id, reviewer_id),
        FOREIGN KEY(seller_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY(reviewer_id) REFERENCES users(id) ON DELETE CASCADE)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_seller_reviews_seller ON seller_reviews(seller_id, created DESC)")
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
    # Первый администратор получает стартовый значок Asoka; остальные выдаются из админки.
    if not conn.execute("SELECT COUNT(*) FROM users WHERE is_verified=1").fetchone()[0]:
        conn.execute("UPDATE users SET is_verified=1 WHERE id=(SELECT MIN(id) FROM users WHERE is_admin=1)")
    conn.commit()
    conn.close()


# Gunicorn imports wsgi:app; initialize DB even when __main__ is not run.
init_db()


def current_user():
    uid = session.get("uid")
    if not uid:
        return None
    return db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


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
<link rel="icon" type="image/svg+xml" href="{{ url_for('asoka_icon') }}"><link rel="apple-touch-icon" type="image/svg+xml" href="{{ url_for('asoka_icon') }}">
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
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.mobile-card{background:#fff;border:1px solid #edf2ee;border-radius:19px;overflow:hidden;box-shadow:0 7px 22px rgba(13,72,48,.07);position:relative;min-width:0;display:block;animation:fadeUp .35s ease both;animation-delay:calc(min(var(--i),12)*35ms)}.mobile-card .imgbox{height:210px;position:relative;background:linear-gradient(135deg,#e1f7eb,#f7fffa);overflow:hidden}.mobile-card img,.mobile-card .ph{width:100%;height:100%;object-fit:cover;display:flex;align-items:center;justify-content:center}.mobile-card .ph{font-size:54px}.mobile-fav{position:absolute;right:11px;top:11px;width:39px;height:39px;border-radius:50%;background:#ffffff55;backdrop-filter:blur(8px);color:white;display:grid;place-items:center;font-size:31px;line-height:1;text-shadow:0 1px 5px #0005}.mobile-card .t{padding:12px 13px 15px}.mobile-card .price{font-size:21px;font-weight:900;letter-spacing:-.6px;color:#0c3f2e}.mobile-card .card-title{font-size:15px;line-height:1.32;margin:7px 0 11px;min-height:39px;font-weight:550}.mobile-card .card-meta{display:flex;align-items:center;gap:6px;flex-wrap:wrap;color:#89958f;font-size:12px}.size-chip{background:#e8f8ee;color:#176044;border-radius:7px;padding:4px 7px;font-size:11px;font-weight:750}.promo{position:absolute;z-index:2;top:10px;left:10px;background:#d2f6df;color:#075b3d;border-radius:9px;padding:5px 9px;font-size:11px;font-weight:800}.badge{display:none}
.empty-state{grid-column:1/-1;padding:30px 0;color:var(--ink);font-size:19px;line-height:1.45;max-width:390px}.site-footer{display:none}.bottom-nav{display:none}
form.box,.item,.panel{background:rgba(255,255,255,.96);border:1px solid #e8f0ea;padding:24px;border-radius:22px;box-shadow:var(--shadow)}form.box{max-width:650px;margin:0 auto}.form-heading{margin:0 0 5px;font-size:25px}.form-subtitle{color:var(--muted);margin:0 0 22px;font-size:14px}.field-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.field{margin-bottom:14px}.field label{display:block;font-size:13px;font-weight:750;margin:0 0 5px 2px}.field small{color:var(--muted);display:block;margin:3px 2px}.field.full{grid-column:1/-1}input,select,textarea{padding:12px 14px;width:100%;border:1.5px solid #dceae1;border-radius:12px;background:#fff;color:var(--ink)}input:focus,select:focus,textarea:focus{outline:0;border-color:var(--green);box-shadow:0 0 0 4px #0b9b6b17}textarea{resize:vertical;min-height:125px}button,.btn{background:var(--grad);color:#fff;border:0;padding:11px 18px;border-radius:12px;text-decoration:none;display:inline-block;font-weight:750}.btn.red{background:linear-gradient(135deg,#ff6868,#df477e)}.btn.gold{background:linear-gradient(135deg,#ffb84d,#ff8a45)}.btn.gray{background:#8d9a92}.flash{background:#fff4d9;border:1px solid #f5e3b8;padding:12px 14px;border-radius:12px;margin-bottom:14px}.item{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(280px,.95fr);gap:28px}.item-photo{width:100%;height:430px;object-fit:cover;border-radius:17px;background:#f2f8f4}.item-info h1{font-size:30px;margin:12px 0}.item-price{font-size:30px;font-weight:900;margin:8px 0 14px}.detail-box{background:#f7fbf8;border:1px solid #e8f0ea;border-radius:15px;padding:15px 17px;margin:13px 0}.detail-box h3{font-size:13px;color:#718078;margin:0 0 8px}.detail-box p{margin:0;white-space:pre-wrap;line-height:1.6}.contact-box{background:#edfaf2;border:1px solid #d7f0e1;border-radius:15px;padding:15px;margin-top:18px}.stats{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}.stat{flex:1;min-width:140px;background:#fff;border-radius:14px;padding:14px 18px;box-shadow:var(--shadow);border-left:5px solid var(--green)}.stat b{display:block;font-size:26px}.tw{overflow-x:auto}table{width:100%;border-collapse:collapse;background:#fff;border-radius:14px;overflow:hidden}th,td{padding:10px 12px;text-align:left;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}th{background:#e8f7ee}.new{color:#d6246e;font-weight:700}.done{color:#10b981}.profile-head{display:flex;align-items:center;gap:16px;margin-bottom:18px}.profile-avatar{width:78px;height:78px;border-radius:50%;object-fit:cover;background:#e1f7eb;display:grid;place-items:center;font-size:30px}
#loader{position:fixed;inset:0;opacity:0;pointer-events:none;z-index:99}#loader.on{opacity:1;pointer-events:auto;background:#ffffff66;backdrop-filter:blur(2px);transition:opacity .2s .15s}#loader .bar{position:absolute;top:0;left:0;right:0;height:3px;overflow:hidden}#loader .bar i{display:block;height:100%;width:50%;background:var(--grad);animation:bar 1s infinite ease-in-out}
@keyframes fadeIn{from{opacity:0;transform:translateY(7px)}to{opacity:1;transform:none}}@keyframes fadeUp{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}@keyframes bar{from{transform:translateX(-100%)}to{transform:translateX(200%)}}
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
.mobile-card .imgbox img{width:100%;height:100%;object-fit:cover;display:block}
.mobile-card .t{padding:9px 10px 11px}
.mobile-card .price{font-size:18px;line-height:1.2;letter-spacing:-.35px}
.mobile-card .card-title{font-size:13px;line-height:1.3;margin:5px 0 7px;min-height:34px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.mobile-card .card-meta{font-size:10px;gap:4px}
.mobile-fav{width:32px;height:32px;right:7px;top:7px;font-size:23px}
.mobile-card .promo{top:7px;left:7px;padding:4px 7px;font-size:10px}
@media(max-width:759px){.grid{gap:9px}.mobile-card .imgbox{height:auto;aspect-ratio:1/1;max-height:168px}.mobile-card .price{font-size:17px}.mobile-card .card-title{font-size:12px;min-height:31px}.mobile-card .t{padding:8px 9px 10px}}
@media(min-width:760px){.grid{grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.mobile-card .imgbox{height:auto;aspect-ratio:1/1;max-height:210px}}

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

/* Profile polish and official verification mark */
.verified-badge{display:inline-grid;place-items:center;vertical-align:middle;width:21px;height:21px;border-radius:50%;background:#1688ed;color:#fff;font-size:14px;font-weight:900;box-shadow:0 0 0 2px var(--paper);margin-left:4px}
.profile-bio{margin:8px 0 0;color:var(--muted);line-height:1.55;white-space:pre-wrap;overflow-wrap:anywhere}
.profile-head{align-items:center}
.profile-head>div{min-width:0}
.profile-head b{display:flex;align-items:center;gap:4px;flex-wrap:wrap}
.spec-list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 18px}.spec-row{display:flex;flex-direction:column;gap:4px;padding:9px 0;border-bottom:1px solid var(--line)}.spec-row span{font-size:12px;color:var(--muted)}.spec-row b{font-size:14px;overflow-wrap:anywhere}@media(max-width:600px){.spec-list{grid-template-columns:1fr}}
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


/* ASOKA BRAND MARK — clean standalone emerald A */
.brand-mark{background:transparent!important;border:0!important;box-shadow:none!important;border-radius:0!important;width:64px!important;height:64px!important}
.brand-mark svg{display:block;width:100%!important;height:100%!important;fill:none;stroke:none;filter:drop-shadow(0 5px 12px rgba(13,201,133,.24))}
.brand{gap:12px!important}
@media(max-width:759px){.brand-mark{width:62px!important;height:62px!important}}

/* DESKTOP MARKETPLACE LAYOUT */
.desktop-sidebar,.desktop-top-search,.desktop-hero{display:none}
@media(min-width:1100px){
 body{background:#080f0d;color:#eef8f2;padding-left:276px;min-height:100vh;background-image:radial-gradient(circle at 75% 5%,rgba(0,125,83,.12),transparent 30%)}
 body:before,body:after{display:none}
 .desktop-sidebar{display:flex;position:fixed;z-index:20;left:0;top:0;bottom:0;width:276px;padding:118px 18px 22px;flex-direction:column;gap:7px;background:linear-gradient(180deg,#0b1713,#09110e 80%);border-right:1px solid #1b3027;box-shadow:8px 0 32px rgba(0,0,0,.16)}
 .desktop-sidebar:before{content:'Asoka';position:absolute;top:29px;left:29px;font-size:32px;font-weight:900;letter-spacing:-1.5px;color:#f2fff8;padding-left:48px}
 .desktop-sidebar:after{content:'A';position:absolute;top:22px;left:25px;width:40px;height:46px;display:grid;place-items:center;font-size:43px;line-height:1;font-weight:950;color:#16c784;text-shadow:0 0 20px #10bd7b55}
 .side-link{height:56px;display:flex;align-items:center;gap:15px;padding:0 15px;border-radius:13px;color:#c0d0c7;font-size:15px;font-weight:650;transition:.18s}
 .side-link:hover,.side-link.active{background:linear-gradient(100deg,#063c2b,#0c3024);color:#eafff3;box-shadow:inset 0 0 0 1px #087d55}
 .side-ico{width:24px;text-align:center;font-size:23px;color:#c3d4ca}
 .sidebar-divider{height:1px;background:#23382e;margin:12px 4px}
 .side-sell{margin:2px 3px;padding:15px 14px;text-align:center;border-radius:13px;background:linear-gradient(110deg,#087a55,#0cb878);color:white;font-weight:800;box-shadow:0 8px 22px #079b6830}
 .sidebar-premium{margin-top:auto;min-height:175px;padding:16px 14px 14px;border:1px solid #176a4c;border-radius:18px;background:radial-gradient(circle at 50% 0,#154a35,#0b1c15 72%);display:flex;flex-direction:column;align-items:center;text-align:center;gap:8px;color:#eafaf1}
 .premium-crown{font-size:31px;color:#ffd45e;text-shadow:0 0 16px #f4c54b66}.sidebar-premium b{font-size:17px;color:#ffc43d}.sidebar-premium span{font-size:12px;color:#c0d1c7}.sidebar-premium a{padding:9px 18px;border-radius:10px;background:#075e40;color:#eafff3;font-size:12px;font-weight:800}
 .site-header{height:100px;max-width:none;margin:0;padding:16px 42px;border-bottom:1px solid #1a2c24;background:rgba(8,15,13,.88);backdrop-filter:blur(16px);gap:22px}
 .site-header .brand{display:none}.desktop-top-search{display:flex;align-items:center;gap:13px;height:58px;max-width:760px;flex:1;margin:0;padding:0 19px;border:1px solid #2a3a32;border-radius:15px;background:#141d19;box-shadow:0 8px 25px #0002}
 .desktop-top-search svg{width:24px;height:24px;stroke:#9eb0a5;fill:none;stroke-width:2}.desktop-top-search input{border:0!important;background:transparent!important;box-shadow:none!important;color:#effaf3!important;padding:0;font-size:17px}.desktop-top-search input::placeholder{color:#84948b}
 .header-spacer{display:none}.site-header .header-icon{width:48px;height:48px;color:#e3f5ea;border:1px solid #263a30;background:#111b16;border-radius:14px}.site-header .header-icon svg{stroke:currentColor}
 .site-header .theme-toggle{width:46px;height:46px;border:1px solid #263a30;background:#111b16;color:#e4f8eb;border-radius:14px}
 .desktop-links{gap:12px;font-size:13px;color:#d4e4da}.desktop-links>a:not(.btn){display:none}.desktop-links .btn{padding:13px 18px}
 main{max-width:1600px;margin:0 auto;padding:24px 42px 70px;min-height:calc(100vh - 100px)}
 .mobile-search{display:none}
 .desktop-hero{display:flex;position:relative;overflow:hidden;min-height:260px;margin:0 0 34px;padding:38px 54px;border:1px solid #15573d;border-radius:23px;background:radial-gradient(ellipse at 75% 40%,#0d4933 0%,transparent 42%),linear-gradient(115deg,#0c3426,#071a13 72%);box-shadow:0 18px 45px #0003}
 .hero-copy{position:relative;z-index:2;max-width:650px}.hero-kicker{font-size:11px;font-weight:850;letter-spacing:2px;color:#62dca8}.hero-copy h1{font-size:68px;line-height:1;margin:12px 0 4px;letter-spacing:-3px;color:#f4fff8}.hero-copy h2{font-size:26px;margin:0 0 12px;color:#e4f6eb}.hero-copy p{margin:0 0 18px;color:#b5cabe;font-size:14px}.hero-points{display:flex;gap:20px;flex-wrap:wrap;color:#a8ddc1;font-size:12px;font-weight:650}
 .hero-art{position:absolute;right:9%;top:0;bottom:0;width:360px;display:grid;place-items:center}.hero-orbit{position:absolute;width:300px;height:170px;border:1px solid #0a9562;border-radius:50%;transform:rotate(-18deg);box-shadow:0 0 30px #00bd7930}.hero-bag{position:relative;width:145px;height:165px;border:2px solid #13a875;border-radius:17px 17px 23px 23px;background:linear-gradient(145deg,#0c9b68,#06452f);box-shadow:0 20px 45px #0007,inset 0 0 30px #53e7ad22;transform:rotate(8deg);display:grid;place-items:center}.hero-bag b{font-size:74px;color:#5af0b4;text-shadow:0 0 25px #19e99c88}.bag-handle{position:absolute;top:-35px;width:64px;height:50px;border:5px solid #18b982;border-bottom:0;border-radius:38px 38px 0 0}.spark{position:absolute;color:#1bc98a;font-style:normal;font-size:31px}.spark-one{right:12px;top:48px}.spark-two{left:10px;bottom:45px}
 .mobile-section{margin:0 0 19px}.mobile-section h2,.section-title h2{font-size:25px;color:#f0faf4}.mobile-section>a{color:#45d99e;font-size:14px}
 .mobile-categories{max-width:none;grid-template-columns:repeat(4,minmax(0,1fr));gap:15px;margin-bottom:38px}.mobile-category{height:96px;border-radius:16px;background:linear-gradient(145deg,#14251d,#101b16);border:1px solid #263b30;color:#dff4e7;box-shadow:none;flex-direction:row;justify-content:flex-start;padding:0 23px;font-size:14px}.mobile-category svg{stroke:#5be0a8}.mobile-category .cat-icon{width:38px}
 .grid{grid-template-columns:repeat(4,minmax(0,1fr));gap:18px}.mobile-card{background:#141c18;border:1px solid #26342d;border-radius:16px;box-shadow:0 10px 24px #0003;color:#edf8f1}.mobile-card:hover{transform:translateY(-4px);border-color:#16845b;box-shadow:0 16px 30px #0005;transition:.2s}.mobile-card .imgbox{height:auto;aspect-ratio:1/1;background:#202925}.mobile-card .t{padding:13px 14px 15px}.mobile-card .price{font-size:20px;color:#f5fff8}.mobile-card .card-title{font-size:14px;min-height:37px;color:#e4eee8}.mobile-card .card-meta{color:#8fa198}.size-chip{background:#173d2d;color:#8ce5b8}.promo{background:#0d8157;color:#e9fff2}
 .section-title{margin-top:5px}.empty-state{color:#dcebe2}.flash{background:#302817;border-color:#6b542b;color:#ffe7a7}
}
@media(min-width:760px) and (max-width:1099px){.site-header{max-width:100%;padding:12px 24px}.desktop-top-search{display:flex;align-items:center;gap:10px;flex:1;max-width:520px;padding:0 12px;height:48px;border:1px solid var(--line);border-radius:13px;background:#fff}.desktop-top-search svg{width:22px;height:22px;stroke:#315b47;fill:none;stroke-width:2}.desktop-top-search input{border:0!important;background:transparent!important;box-shadow:none!important;padding:0}.site-header .brand{font-size:29px}.desktop-links{gap:10px}.desktop-links>a:not(.btn){display:none}}
@media(max-width:759px){.desktop-sidebar,.desktop-top-search,.desktop-hero{display:none!important}}
</style>
</head><body>
<div id="loader"><div class="bar"><i></i></div></div>
<aside class="desktop-sidebar" aria-label="Основная навигация">
 <a class="side-link {{ 'active' if request.endpoint=='index' else '' }}" href="{{ url_for('index') }}"><span class="side-ico">⌂</span>Главная</a>
 <a class="side-link {{ 'active' if request.endpoint=='categories' else '' }}" href="{{ url_for('categories') }}"><span class="side-ico">▦</span>Категории</a>
 <a class="side-link {{ 'active' if request.endpoint=='my_items' else '' }}" href="{{ url_for('my_items') if user else url_for('login') }}"><span class="side-ico">◇</span>Мои объявления</a>
 <a class="side-link {{ 'active' if request.endpoint=='messages' else '' }}" href="{{ url_for('messages') if user else url_for('login') }}"><span class="side-ico">✉</span>Сообщения</a>
 <a class="side-link {{ 'active' if request.endpoint=='profile' else '' }}" href="{{ url_for('profile') if user else url_for('login') }}"><span class="side-ico">♙</span>Профиль</a>
 <a class="side-link {{ 'active' if request.endpoint=='favorites' else '' }}" href="{{ url_for('favorites') if user else url_for('login') }}"><span class="side-ico">♡</span>Избранное</a>
 <a class="side-link {{ 'active' if request.endpoint=='cart' else '' }}" href="{{ url_for('cart') if user else url_for('login') }}"><span class="side-ico">▱</span>Корзина</a>
 {% if user and user.is_admin %}<a class="side-link" href="{{ url_for('admin') }}"><span class="side-ico">⚙</span>Админ-панель</a>{% endif %}
 <div class="sidebar-divider"></div>
 <a class="side-sell" href="{{ url_for('new_item') if user else url_for('login') }}">＋ Подать объявление</a>
 <div class="sidebar-premium"><div class="premium-crown">♛</div><b>Asoka Premium</b><span>Больше возможностей для тебя</span><a href="{{ url_for('profile') if user else url_for('login') }}">Подробнее</a></div>
</aside>
<header class="site-header">
<a class="brand" href="{{ url_for('index') }}"><span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 64 64" role="img"><defs><linearGradient id="asokaMarkGradient" x1="10" y1="8" x2="54" y2="58" gradientUnits="userSpaceOnUse"><stop stop-color="#65f5bd"/><stop offset=".52" stop-color="#16c784"/><stop offset="1" stop-color="#07865b"/></linearGradient></defs><path fill="url(#asokaMarkGradient)" fill-rule="evenodd" d="M26.1 8.5c2.5-5.3 9.3-5.3 11.8 0L60 54.8c1.1 2.4-.6 5.2-3.3 5.2H45.5c-1.3 0-2.5-.8-3.1-2L32 35.8 21.6 58c-.6 1.2-1.8 2-3.1 2H7.3c-2.7 0-4.4-2.8-3.3-5.2L26.1 8.5Zm5.9 14.1-8.1 18.1h16.2L32 22.6Z"/></svg></span><span>Asoka</span></a>
<form class="desktop-top-search" method="get" action="{{ url_for('index') }}"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.8" cy="10.8" r="6.8"/><path d="m16 16 5 5"/></svg><input name="q" placeholder="Поиск по объявлениям..." aria-label="Поиск по объявлениям"></form>
<span class="header-spacer"></span>
<a class="header-icon" href="{{ url_for('messages') if user else url_for('login') }}" aria-label="Сообщения"><svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6"/></svg></a>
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
<section class="desktop-hero"><div class="hero-copy"><span class="hero-kicker">МАРКЕТПЛЕЙС НОВОГО ПОКОЛЕНИЯ</span><h1>Asoka</h1><h2>Покупай. Продавай. Общайся.</h2><p>Находи интересные вещи и открывай новые возможности каждый день.</p><div class="hero-points"><span>✓ Удобный интерфейс</span><span>• Активное сообщество</span><span>• Всё в одном месте</span></div></div><div class="hero-art"><div class="hero-orbit"></div><div class="hero-bag"><span class="bag-handle"></span><b>A</b></div><i class="spark spark-one">✧</i><i class="spark spark-two">✦</i></div></section>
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
        bio = request.form.get("bio", "").strip()[:300]
        avatar = user["avatar"] or ""
        f = request.files.get("avatar")
        if f and f.filename:
            ext = f.filename.rsplit(".", 1)[-1].lower()
            if ext not in ALLOWED:
                flash("Аватар: только JPG, PNG или WebP")
                return redirect(url_for("profile"))
            avatar = f"{uuid.uuid4().hex}.{ext}"
            f.save(os.path.join(UPLOADS, avatar))
        db().execute("UPDATE users SET display_name=?, bio=?, avatar=? WHERE id=?",
                     (name, bio, avatar, user["id"]))
        db().commit()
        flash("Профиль обновлён")
        return redirect(url_for("profile"))
    return page("""<form class="box" method="post" enctype="multipart/form-data">
<h2 class="form-heading">Мой профиль</h2><p class="form-subtitle">Настройте, как вас видят покупатели.</p>
<div class="profile-head">{% if u.avatar %}<img class="profile-avatar" src="{{ url_for('uploads', name=u.avatar) }}">{% else %}<div class="profile-avatar">👤</div>{% endif %}<div><b>{{ u.display_name or 'Пользователь Asoka' }} {% if u.is_verified %}<span class="verified-badge" title="Подтверждённый профиль" aria-label="Подтверждённый профиль">✓</span>{% endif %}</b><small style="display:block;color:var(--muted)">{{ u.email }}</small></div></div>
<div class="field"><label>Имя пользователя</label><input name="display_name" maxlength="50" value="{{ u.display_name or '' }}" required></div>
<div class="field"><label>О себе</label><textarea name="bio" maxlength="300" rows="4" placeholder="Расскажите немного о себе...">{{ u.bio or '' }}</textarea><small>До 300 символов. Описание увидят посетители вашего профиля.</small></div>
<div class="field"><label>Аватар</label><input name="avatar" type="file" accept=".jpg,.jpeg,.png,.webp,image/*"><small>JPG, PNG или WebP</small></div>
<button>Сохранить профиль</button></form><div class="panel" style="max-width:650px;margin:14px auto 0"><b>Личные сообщения</b><p class="muted-note">Общайтесь с покупателями и продавцами без телефона и Telegram.</p><a class="btn" href="{{ url_for('messages') }}">Открыть сообщения</a></div>""", "Мой профиль", u=user)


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
        title = request.form.get("title", "").strip()
        price = request.form.get("price", type=int)
        cat = request.form.get("category", "")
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
            allowed_fields = {field[0] for field in SPEC_FIELDS.get(cat, [])}
            specs = {key: request.form.get("spec_" + key, "").strip()
                     for key in allowed_fields if request.form.get("spec_" + key, "").strip()}
            size = specs.get("size", request.form.get("size", "").strip())
            cur = db().execute(
                "INSERT INTO items(user_id,title,description,size,price,category,city,photo,created,specs) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (user["id"], title, request.form.get("description", "").strip(),
                 size, price, cat, CITY, photo, int(time.time()), json.dumps(specs, ensure_ascii=False)))
            item_id = cur.lastrowid
            for position, filename in enumerate(saved):
                db().execute("INSERT INTO item_photos(item_id,filename,position) VALUES(?,?,?)",
                             (item_id, filename, position))
            db().commit()
            return redirect(url_for("item", item_id=item_id))
    return page("""<form class="box listing-form" method="post" enctype="multipart/form-data">
<h2 class="form-heading">Новое объявление</h2><p class="form-subtitle">Выберите категорию — Asoka покажет подходящие характеристики товара.</p>
<div class="field-grid">
 <div class="field full"><label>Название товара</label><input name="title" maxlength="120" placeholder="Например, iPhone 15 Pro 256 ГБ" required></div>
 <div class="field"><label>Категория</label><select name="category" id="listingCategory">{% for c in cats %}<option value="{{ c }}">{{ c }}</option>{% endfor %}</select></div>
 <div class="field"><label>Цена</label><input name="price" type="number" min="0" placeholder="Цена, ₽" required></div>
 <div class="field full"><div class="spec-heading"><b>Характеристики товара</b><small>Поля меняются в зависимости от категории</small></div><div class="field-grid" id="categorySpecs"></div></div>
 <div class="field full"><label>Фотографии товара</label><input name="photos" type="file" multiple accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"><small>До 8 фото. Первое станет главным.</small></div>
 <div class="field full"><label>Описание</label><textarea name="description" rows="5" maxlength="3000" placeholder="Расскажите о состоянии, особенностях и комплектации..."></textarea></div>
</div><button type="submit">Опубликовать объявление</button></form>
<style>.spec-heading{display:flex;flex-direction:column;gap:4px;margin:5px 0 12px}.spec-heading small{color:var(--muted);font-size:12px}.spec-field{min-width:0}.spec-field label{display:block;margin-bottom:7px;font-size:13px;font-weight:700}.spec-field input{width:100%;box-sizing:border-box}.listing-form .field-grid{gap:15px}</style>
<script>
(function(){
 const fields={{ spec_fields|tojson }};
 const category=document.getElementById('listingCategory');
 const container=document.getElementById('categorySpecs');
 if(!category||!container)return;
 function render(){
  const list=fields[category.value]||[];
  container.innerHTML=list.map(function(item){
   const key=item[0],label=item[1],placeholder=item[2];
   return '<div class="field spec-field"><label for="spec_'+key+'">'+label+'</label><input id="spec_'+key+'" name="spec_'+key+'" maxlength="100" placeholder="'+placeholder.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/"/g,'&quot;')+'"></div>';
  }).join('');
 }
 category.addEventListener('change',render);render();
})();
</script>""", "Новое объявление", cats=CATEGORIES, spec_fields=SPEC_FIELDS)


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
    try:
        specs = json.loads(row["specs"] or "{}")
    except (TypeError, ValueError):
        specs = {}
    return page("""<div class="item">
<div class="gallery">{% if photos %}<img id="mainPhoto" class="gallery-main" src="{{ url_for('uploads', name=photos[0].filename) }}" alt="{{ i.title }}"><div class="thumbs">{% for ph in photos %}<button type="button" class="{{ 'active' if loop.first else '' }}" onclick="document.getElementById('mainPhoto').src=this.querySelector('img').src;document.querySelectorAll('.thumbs button').forEach(x=>x.classList.remove('active'));this.classList.add('active')"><img src="{{ url_for('uploads', name=ph.filename) }}" alt="Фото {{ loop.index }}"></button>{% endfor %}</div>{% else %}<div class="gallery-main ph">{{ cs(i.category)[1] }}</div>{% endif %}</div>
<div class="item-info"><span class="badge" style="--c:{{ cs(i.category)[0] }}">{{ cs(i.category)[1] }} {{ i.category }}</span>
<h1>{{ i.title }}</h1><div class="item-price">{{ i.price|rub }}</div><p style="color:#77758d;font-size:13px">⌖ {{ i.city }}</p>
{% if specs %}<div class="detail-box"><h3>ХАРАКТЕРИСТИКИ</h3><div class="spec-list">{% for key,value in specs.items() %}<div class="spec-row"><span>{{ spec_labels.get(key, key) }}</span><b>{{ value }}</b></div>{% endfor %}</div></div>{% elif i.size %}<div class="detail-box"><h3>РАЗМЕР</h3><p>{{ i.size }}</p></div>{% endif %}
<div class="detail-box"><h3>ОПИСАНИЕ</h3><p>{{ i.description or 'Продавец не добавил описание.' }}</p></div>
<a class="seller-row" href="{{ url_for('public_profile', user_id=i.seller_id) }}"><img class="seller-avatar" src="{{ url_for('uploads', name=i.avatar) if i.avatar else '' }}" onerror="this.style.display='none'" alt=""><div><b>{{ i.display_name or 'Продавец Asoka' }}</b><small>Открыть профиль продавца</small></div></a>
<div class="item-actions"><form method="post" action="{{ url_for('favorite_toggle', item_id=i.id) }}"><button class="btn btn-outline" type="submit">♡ В избранное</button></form><form method="post" action="{{ url_for('cart_add', item_id=i.id) }}"><button type="submit">＋ В корзину</button></form></div>
<div class="contact-box" id="contact"><b>Хотите купить эту вещь?</b><p style="margin:7px 0 12px;color:var(--muted);font-size:13px">Напишите продавцу в Asoka — обсудите состояние, доставку и оплату без обмена телефонами.</p>{% if user and user.id != i.seller_id %}<a class="btn buy-button" href="{{ url_for('start_conversation', item_id=i.id) }}">✉ Написать продавцу</a>{% elif user and user.id == i.seller_id %}<span class="muted-note">Это ваше объявление</span>{% else %}<a class="btn buy-button" href="{{ url_for('login', next=url_for('item', item_id=i.id)) }}">Войдите, чтобы написать продавцу</a>{% endif %}</div>
<hr style="border:0;border-top:1px solid #eee;margin:18px 0">
{% if user %}<form method="post" action="{{ url_for('report', item_id=i.id) }}"><b>Пожаловаться на объявление</b>
<select name="reason">{% for r in reasons %}<option>{{ r }}</option>{% endfor %}</select>
<input name="comment" maxlength="300" placeholder="Комментарий (необязательно)"><button class="btn red">Отправить жалобу</button></form>
{% else %}<p><a href="{{ url_for('login') }}">Войдите</a>, чтобы пожаловаться.</p>{% endif %}</div></div>""", row["title"], i=row, photos=photos, reasons=REPORT_REASONS, specs=specs, spec_labels={field[0]: field[1] for group in SPEC_FIELDS.values() for field in group})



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


@app.route("/user/<int:user_id>")
def public_profile(user_id):
    person = db().execute("""
        SELECT id,display_name,avatar,bio,is_verified FROM users WHERE id=?
    """, (user_id,)).fetchone()
    if not person:
        abort(404)
    listings = db().execute("""
        SELECT id,title,price,photo,city,created FROM items
        WHERE user_id=? AND active=1 ORDER BY created DESC LIMIT 40
    """, (user_id,)).fetchall()
    review_stats = db().execute("""
        SELECT COUNT(*) AS count, COALESCE(AVG(rating),0) AS average
        FROM seller_reviews WHERE seller_id=?
    """, (user_id,)).fetchone()
    reviews = db().execute("""
        SELECT r.*, u.display_name AS reviewer_name, u.avatar AS reviewer_avatar,
               u.is_verified AS reviewer_verified
        FROM seller_reviews r JOIN users u ON u.id=r.reviewer_id
        WHERE r.seller_id=? ORDER BY r.created DESC LIMIT 100
    """, (user_id,)).fetchall()
    viewer = current_user()
    my_review = None
    if viewer and viewer["id"] != user_id:
        my_review = db().execute("""
            SELECT * FROM seller_reviews WHERE seller_id=? AND reviewer_id=?
        """, (user_id, viewer["id"])).fetchone()
    return page("""
<div class="panel"><div class="user-card">
 {% if p.avatar %}<img class="user-avatar" src="{{ url_for('uploads', name=p.avatar) }}" alt="">
 {% else %}<div class="user-avatar" style="display:grid;place-items:center;font-size:32px">👤</div>{% endif %}
 <div><h1 style="margin:0 0 5px">{{ p.display_name or 'Пользователь Asoka' }} {% if p.is_verified %}<span class="verified-badge" title="Подтверждённый профиль">✓</span>{% endif %}</h1><span class="muted-note">Профиль продавца</span>{% if p.bio %}<p class="profile-bio">{{ p.bio }}</p>{% endif %}
 <div style="margin-top:8px;font-weight:700;color:var(--accent,#16b981)">★ {{ '%.1f'|format(stats.average) }} <span class="muted-note">· {{ stats.count }} {{ 'отзывов' if stats.count != 1 else 'отзыв' }}</span></div>
 </div>
</div></div>

{% if viewer and viewer.id != p.id %}
<div class="panel" style="margin-top:16px">
 <h2 style="margin-top:0">{{ 'Изменить отзыв' if my_review else 'Оставить отзыв' }}</h2>
 <form method="post" action="{{ url_for('seller_review', user_id=p.id) }}">
  <label for="review-rating">Оценка</label>
  <select id="review-rating" name="rating" required style="width:100%;padding:12px;border-radius:12px;margin:6px 0 12px">
   {% for n in range(5,0,-1) %}<option value="{{ n }}" {% if my_review and my_review.rating == n %}selected{% endif %}>{{ '★' * n }}{{ '☆' * (5-n) }} — {{ n }}/5</option>{% endfor %}
  </select>
  <label for="review-body">Комментарий</label>
  <textarea id="review-body" name="body" maxlength="1000" rows="3" placeholder="Расскажите о своём опыте общения с продавцом..." style="width:100%;box-sizing:border-box;padding:12px;border-radius:12px;margin:6px 0 12px">{{ my_review.body if my_review else '' }}</textarea>
  <button class="btn" type="submit">{{ 'Сохранить изменения' if my_review else 'Опубликовать отзыв' }}</button>
 </form>
 <small class="muted-note">Оставлять отзыв могут зарегистрированные пользователи. Сейчас отзывы не привязаны к подтверждённой покупке.</small>
</div>
{% elif not viewer %}
<p class="muted-note" style="margin:16px 0"><a href="{{ url_for('login') }}">Войдите</a>, чтобы оставить отзыв.</p>
{% endif %}

<h2 id="reviews" style="margin:24px 0 14px">Отзывы продавца ({{ stats.count }})</h2>
<div style="display:grid;gap:12px">
{% for r in reviews %}
 <div class="panel" style="padding:14px">
  <div style="display:flex;align-items:center;gap:10px">
   {% if r.reviewer_avatar %}<img src="{{ url_for('uploads', name=r.reviewer_avatar) }}" alt="" style="width:38px;height:38px;border-radius:50%;object-fit:cover">
   {% else %}<div style="width:38px;height:38px;border-radius:50%;display:grid;place-items:center;background:var(--surface-2,#dcebe3)">👤</div>{% endif %}
   <div><strong>{{ r.reviewer_name or 'Пользователь Asoka' }} {% if r.reviewer_verified %}<span class="verified-badge">✓</span>{% endif %}</strong><div class="muted-note">{{ r.updated|dt }}{% if r.updated > r.created %} · изменён{% endif %}</div></div>
   <span style="margin-left:auto;color:#e5a900;white-space:nowrap">{{ '★' * r.rating }}{{ '☆' * (5-r.rating) }}</span>
  </div>
  {% if r.body %}<p style="margin:12px 0 0;white-space:pre-wrap;overflow-wrap:anywhere">{{ r.body }}</p>{% endif %}
  {% if viewer and viewer.id == r.reviewer_id %}<small class="muted-note">Это ваш отзыв — его можно изменить выше.</small>{% endif %}
 </div>
{% else %}<p class="muted-note">Пока отзывов нет. Будьте первым, кто поделится впечатлением!</p>{% endfor %}
</div>

<h2 style="margin:24px 0 14px">Объявления пользователя</h2>
<div class="grid">
{% for item in listings %}
 <a class="mobile-card" href="{{ url_for('item', item_id=item.id) }}">
  <div class="imgbox">{% if item.photo %}<img src="{{ url_for('uploads', name=item.photo) }}" alt="">{% else %}<div class="ph">🛍️</div>{% endif %}</div>
  <div class="t"><div class="price">{{ item.price|rub }}</div><div class="card-title">{{ item.title }}</div><div class="card-meta">{{ item.city }}</div></div>
 </a>
{% else %}<p class="muted-note">У пользователя пока нет активных объявлений.</p>{% endfor %}
</div>
""", "Профиль пользователя", p=person, listings=listings, stats=review_stats,
       reviews=reviews, viewer=viewer, my_review=my_review)


@app.route("/user/<int:user_id>/review", methods=["POST"])
def seller_review(user_id):
    reviewer = current_user()
    if not reviewer:
        flash("Войдите, чтобы оставить отзыв")
        return redirect(url_for("login"))
    seller = db().execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone()
    if not seller:
        abort(404)
    if reviewer["id"] == user_id:
        flash("Нельзя оставлять отзыв самому себе")
        return redirect(url_for("public_profile", user_id=user_id))
    try:
        rating = int(request.form.get("rating", "0"))
    except (TypeError, ValueError):
        rating = 0
    body = request.form.get("body", "").strip()
    if rating < 1 or rating > 5:
        flash("Выберите оценку от 1 до 5")
        return redirect(url_for("public_profile", user_id=user_id))
    if len(body) > 1000:
        flash("Отзыв слишком длинный: максимум 1000 символов")
        return redirect(url_for("public_profile", user_id=user_id))
    now = int(time.time())
    db().execute("""
        INSERT INTO seller_reviews(seller_id,reviewer_id,rating,body,created,updated)
        VALUES(?,?,?,?,?,?)
        ON CONFLICT(seller_id,reviewer_id) DO UPDATE SET
          rating=excluded.rating, body=excluded.body, updated=excluded.updated
    """, (user_id, reviewer["id"], rating, body, now, now))
    db().commit()
    flash("Отзыв опубликован")
    return redirect(url_for("public_profile", user_id=user_id) + "#reviews")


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
    users = db().execute("SELECT id,email,contact,display_name,is_admin,is_verified FROM users ORDER BY id DESC LIMIT 100").fetchall()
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
<div class="tw"><table><tr><th>ID</th><th>Аккаунт</th><th>Контакт</th><th>Роль</th><th>Значок</th><th>Действия</th></tr>
{% for u in users %}<tr><td>{{ u.id }}</td><td>{{ u.display_name or 'Без имени' }}<br><small>{{ u.email }}</small></td>
<td>{{ u.contact }}</td><td>{{ 'Администратор' if u.is_admin else 'Пользователь' }}</td>
<td>{{ '✓ Подтверждён' if u.is_verified else '—' }}</td>
<td>{% if u.id != user.id %}<form class="inline" method="post" action="{{ url_for('admin_user_verified', user_id=u.id) }}"><button class="btn gray">{{ 'Снять значок' if u.is_verified else 'Выдать ✓' }}</button></form><form class="inline" method="post" action="{{ url_for('admin_user_role', user_id=u.id) }}"><button class="btn gray">{{ 'Снять админа' if u.is_admin else 'Сделать админом' }}</button></form>{% else %}Ваш аккаунт{% endif %}</td></tr>{% endfor %}
</table></div>
<h3 id="admin-products">Объявления (последние 100)</h3>
<div class="tw"><table><tr><th>ID</th><th>Товар</th><th>Продавец</th><th>Цена</th><th>Статус</th><th>Действие</th></tr>
{% for p in products %}<tr><td>{{ p.id }}</td><td><a href="{{ url_for('item', item_id=p.id) }}">{{ p.title }}</a><br><small>{{ p.category }}</small></td>
<td>{{ p.email }}</td><td>{{ p.price|rub }}</td><td>{{ 'Активно' if p.active else 'Снято' }}</td>
<td><form method="post" action="{{ url_for('admin_item_toggle', item_id=p.id) }}"><button class="btn gray">{{ 'Снять' if p.active else 'Восстановить' }}</button></form></td></tr>{% endfor %}
</table></div>
""", "Админ-панель", reports=reports, users=users, products=products, s=stats, show_all=show_all)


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


@app.route("/admin/user/<int:user_id>/verified", methods=["POST"])
def admin_user_verified(user_id):
    admin_required()
    target = db().execute("SELECT id,is_verified FROM users WHERE id=?", (user_id,)).fetchone()
    if not target:
        abort(404)
    db().execute("UPDATE users SET is_verified=? WHERE id=?",
                 (0 if target["is_verified"] else 1, user_id))
    db().commit()
    flash("Значок подтверждения обновлён")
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


@app.route("/asoka-icon.svg")
def asoka_icon():
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><defs><linearGradient id="g" x1="10" y1="8" x2="54" y2="58" gradientUnits="userSpaceOnUse"><stop stop-color="#65f5bd"/><stop offset=".52" stop-color="#16c784"/><stop offset="1" stop-color="#07865b"/></linearGradient></defs><path fill="url(#g)" fill-rule="evenodd" d="M26.1 8.5c2.5-5.3 9.3-5.3 11.8 0L60 54.8c1.1 2.4-.6 5.2-3.3 5.2H45.5c-1.3 0-2.5-.8-3.1-2L32 35.8 21.6 58c-.6 1.2-1.8 2-3.1 2H7.3c-2.7 0-4.4-2.8-3.3-5.2L26.1 8.5Zm5.9 14.1-8.1 18.1h16.2L32 22.6Z"/></svg>"""
    return app.response_class(svg, mimetype="image/svg+xml")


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



# ---------- Native Android API (v1) ----------
# Mobile clients authenticate with a random bearer token. Only the SHA-256
# digest is stored in SQLite; existing browser-session authentication remains unchanged.
import hashlib

def _api_token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def _api_user():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    token = header[7:].strip()
    if not token or len(token) > 256:
        return None
    row = db().execute("""
        SELECT u.* FROM api_tokens t
        JOIN users u ON u.id=t.user_id
        WHERE t.token_hash=? AND (t.expires_at=0 OR t.expires_at>?)
    """, (_api_token_hash(token), int(time.time()))).fetchone()
    return row

def _api_user_json(user):
    return {
        "id": user["id"], "email": user["email"],
        "display_name": user["display_name"] or "",
        "avatar_url": url_for("uploads", name=user["avatar"], _external=True) if user["avatar"] else "",
        "bio": user["bio"] or "", "is_verified": bool(user["is_verified"])
    }

def _api_item_json(row, favorite=False):
    photos = db().execute(
        "SELECT filename FROM item_photos WHERE item_id=? ORDER BY position,id",
        (row["id"],)
    ).fetchall()
    if not photos and row["photo"]:
        photo_names = [row["photo"]]
    else:
        photo_names = [p["filename"] for p in photos]
    try:
        specs = json.loads(row["specs"] or "{}")
    except (TypeError, ValueError):
        specs = {}
    return {
        "id": row["id"], "title": row["title"],
        "description": row["description"] or "", "price": row["price"],
        "category": row["category"], "city": row["city"],
        "created": row["created"], "photo_urls": [
            url_for("uploads", name=name, _external=True) for name in photo_names
        ],
        "photo_url": url_for("uploads", name=photo_names[0], _external=True) if photo_names else "",
        "specs": specs, "size": row["size"] or "",
        "seller": {
            "id": row["user_id"], "name": row["display_name"] or "Продавец Asoka",
            "avatar_url": url_for("uploads", name=row["avatar"], _external=True) if row["avatar"] else "",
            "verified": bool(row["is_verified"])
        },
        "is_favorite": bool(favorite)
    }

def _api_item_query(where="i.active=1", args=(), user_id=None, limit=60):
    rows = db().execute("""
        SELECT i.*, u.display_name,u.avatar,u.is_verified,
               CASE WHEN f.user_id IS NULL THEN 0 ELSE 1 END AS is_favorite
        FROM items i JOIN users u ON u.id=i.user_id
        LEFT JOIN favorites f ON f.item_id=i.id AND f.user_id=?
        WHERE """ + where + """
        ORDER BY (i.promoted_until>?) DESC, i.created DESC LIMIT ?
    """, (user_id or -1, *args, int(time.time()), limit)).fetchall()
    return [_api_item_json(r, r["is_favorite"]) for r in rows]

# Create the token table independently of the legacy schema migration. This is additive.
with sqlite3.connect(DB_PATH) as _api_conn:
    _api_conn.execute("""CREATE TABLE IF NOT EXISTS api_tokens(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
        token_hash TEXT UNIQUE NOT NULL, created INTEGER NOT NULL,
        expires_at INTEGER NOT NULL DEFAULT 0,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    _api_conn.execute("CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id)")
    _api_conn.commit()

@app.route("/api/v1/health", methods=["GET"])
def api_v1_health():
    return jsonify(ok=True, service="Asoka Marketplace API", version=1)

@app.route("/api/v1/categories", methods=["GET"])
def api_v1_categories():
    return jsonify(categories=CATEGORIES)

@app.route("/api/v1/items", methods=["GET"])
def api_v1_items():
    q = request.args.get("q", "").strip()[:100]
    cat = request.args.get("category", "").strip()
    pmin = request.args.get("price_min", type=int)
    pmax = request.args.get("price_max", type=int)
    try:
        limit = min(100, max(1, int(request.args.get("limit", 60))))
    except (TypeError, ValueError):
        limit = 60
    where, args = ["i.active=1"], []
    if q:
        where.append("(i.title LIKE ? OR i.description LIKE ?)")
        args.extend([f"%{q}%", f"%{q}%"])
    if cat and cat in CATEGORIES:
        where.append("i.category=?")
        args.append(cat)
    if pmin is not None:
        where.append("i.price>=?")
        args.append(max(0, pmin))
    if pmax is not None:
        where.append("i.price<=?")
        args.append(max(0, pmax))
    user = _api_user()
    return jsonify(items=_api_item_query(" AND ".join(where), tuple(args),
                                         user["id"] if user else None, limit))

@app.route("/api/v1/items/<int:item_id>", methods=["GET"])
def api_v1_item_detail(item_id):
    row = db().execute("""
        SELECT i.*,u.display_name,u.avatar,u.is_verified
        FROM items i JOIN users u ON u.id=i.user_id
        WHERE i.id=? AND i.active=1
    """, (item_id,)).fetchone()
    if not row:
        return jsonify(error="Объявление не найдено"), 404
    user = _api_user()
    fav = False
    if user:
        fav = bool(db().execute(
            "SELECT 1 FROM favorites WHERE user_id=? AND item_id=?",
            (user["id"], item_id)).fetchone())
    return jsonify(item=_api_item_json(row, fav))

@app.route("/api/v1/register", methods=["POST"])
def api_v1_register():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()[:254]
    password = str(data.get("password", ""))
    display_name = str(data.get("display_name", "")).strip()[:50]
    if not email or "@" not in email or len(password) < 8 or not display_name:
        return jsonify(error="Укажите имя, корректную почту и пароль не короче 8 символов"), 400
    first = db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    try:
        cur = db().execute(
            "INSERT INTO users(email,password,contact,is_admin,display_name) VALUES(?,?,?,?,?)",
            (email, generate_password_hash(password), "",
             int(first or email == os.environ.get("ADMIN_EMAIL", "").strip().lower()),
             display_name))
        db().commit()
        user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        return jsonify(error="Такая почта уже зарегистрирована"), 409
    token = secrets.token_urlsafe(40)
    db().execute("INSERT INTO api_tokens(user_id,token_hash,created) VALUES(?,?,?)",
                 (user_id, _api_token_hash(token), int(time.time())))
    db().commit()
    user = db().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return jsonify(token=token, user=_api_user_json(user)), 201

@app.route("/api/v1/login", methods=["POST"])
def api_v1_login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    user = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not user or not check_password_hash(user["password"], password):
        return jsonify(error="Неверная почта или пароль"), 401
    token = secrets.token_urlsafe(40)
    db().execute("INSERT INTO api_tokens(user_id,token_hash,created) VALUES(?,?,?)",
                 (user["id"], _api_token_hash(token), int(time.time())))
    db().commit()
    return jsonify(token=token, user=_api_user_json(user))

@app.route("/api/v1/logout", methods=["POST"])
def api_v1_logout():
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        db().execute("DELETE FROM api_tokens WHERE token_hash=?",
                     (_api_token_hash(header[7:].strip()),))
        db().commit()
    return jsonify(ok=True)

@app.route("/api/v1/me", methods=["GET"])
def api_v1_me():
    user = _api_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    return jsonify(user=_api_user_json(user))

@app.route("/api/v1/favorites", methods=["GET"])
def api_v1_favorites():
    user = _api_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    return jsonify(items=_api_item_query(
        "i.active=1 AND f.user_id=?", (user["id"],), user["id"], 100))

@app.route("/api/v1/favorites/<int:item_id>", methods=["POST", "DELETE"])
def api_v1_favorite_toggle(item_id):
    user = _api_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    exists = db().execute("SELECT 1 FROM items WHERE id=? AND active=1", (item_id,)).fetchone()
    if not exists:
        return jsonify(error="Объявление не найдено"), 404
    if request.method == "DELETE":
        db().execute("DELETE FROM favorites WHERE user_id=? AND item_id=?", (user["id"], item_id))
        active = False
    else:
        db().execute("INSERT OR IGNORE INTO favorites(user_id,item_id,created) VALUES(?,?,?)",
                     (user["id"], item_id, int(time.time())))
        active = True
    db().commit()
    return jsonify(ok=True, is_favorite=active)

@app.route("/api/v1/cart", methods=["GET"])
def api_v1_cart():
    user = _api_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    rows = db().execute("""
        SELECT i.*,u.display_name,u.avatar,u.is_verified,c.quantity,
               CASE WHEN f.user_id IS NULL THEN 0 ELSE 1 END AS is_favorite
        FROM cart_items c JOIN items i ON i.id=c.item_id
        JOIN users u ON u.id=i.user_id
        LEFT JOIN favorites f ON f.item_id=i.id AND f.user_id=?
        WHERE c.user_id=? AND i.active=1 ORDER BY c.created DESC
    """, (user["id"], user["id"])).fetchall()
    return jsonify(items=[dict(_api_item_json(r, r["is_favorite"]), quantity=r["quantity"]) for r in rows])

@app.route("/api/v1/cart/<int:item_id>", methods=["POST", "DELETE"])
def api_v1_cart_item(item_id):
    user = _api_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    if not db().execute("SELECT 1 FROM items WHERE id=? AND active=1", (item_id,)).fetchone():
        return jsonify(error="Объявление не найдено"), 404
    if request.method == "DELETE":
        db().execute("DELETE FROM cart_items WHERE user_id=? AND item_id=?", (user["id"], item_id))
    else:
        db().execute("""INSERT INTO cart_items(user_id,item_id,quantity,created) VALUES(?,?,1,?)
            ON CONFLICT(user_id,item_id) DO UPDATE SET quantity=quantity+1""",
            (user["id"], item_id, int(time.time())))
    db().commit()
    return jsonify(ok=True)

@app.route("/api/v1/listings", methods=["POST"])
def api_v1_create_listing():
    user = _api_user()
    if not user:
        return jsonify(error="Требуется вход"), 401
    data = request.get_json(silent=True) or {}
    title = str(data.get("title", "")).strip()[:120]
    description = str(data.get("description", "")).strip()[:3000]
    category = str(data.get("category", "")).strip()
    try:
        price = int(data.get("price"))
    except (TypeError, ValueError):
        price = -1
    if not title or price < 0 or category not in CATEGORIES:
        return jsonify(error="Проверьте название, цену и категорию"), 400
    specs = data.get("specs", {})
    if not isinstance(specs, dict):
        specs = {}
    allowed = {f[0] for f in SPEC_FIELDS.get(category, [])}
    specs = {str(k): str(v).strip()[:100] for k, v in specs.items()
             if k in allowed and str(v).strip()}
    size = specs.get("size", "")
    cur = db().execute(
        "INSERT INTO items(user_id,title,description,size,price,category,city,photo,created,specs) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (user["id"], title, description, size, price, category, CITY, None,
         int(time.time()), json.dumps(specs, ensure_ascii=False)))
    db().commit()
    return jsonify(ok=True, item_id=cur.lastrowid,
                   item_url=url_for("item", item_id=cur.lastrowid, _external=True)), 201


if __name__ == "__main__":
    port = 5000
    print("\nНа этом компьютере:        http://127.0.0.1:%d" % port)
    print("Друзьям в вашей Wi-Fi сети: http://%s:%d\n" % (lan_ip(), port))
    # host=0.0.0.0 открывает сайт для устройств в вашей сети.
    # debug=False обязательно: в режиме отладки любой в сети мог бы выполнить код на вашем ПК.
    app.run(host="0.0.0.0", port=port, debug=False)
