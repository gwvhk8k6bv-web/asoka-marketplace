import os
import secrets
import socket
import sqlite3
import time
import uuid

from flask import (Flask, abort, flash, g, redirect, render_template_string,
                   request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE, "app.db")
UPLOADS = os.path.join(BASE, "uploads")
KEY_PATH = os.path.join(BASE, "secret.key")
os.makedirs(UPLOADS, exist_ok=True)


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
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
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
    conn.execute("""CREATE TABLE IF NOT EXISTS item_photos(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL,
        filename TEXT NOT NULL, position INTEGER DEFAULT 0)""")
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
    conn.commit()
    conn.close()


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
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title or 'Asoka' }} — Asoka Marketplace</title>
<style>
:root{--p:#0b9b6b;--mint:#76e3b2;--deep:#073b2d;--ink:#172a22;--muted:#718078;--line:#e4eee8;--grad:linear-gradient(135deg,#087a55,#16b981 58%,#8be7bd)}
*{box-sizing:border-box}
body{margin:0;font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);min-height:100vh;background:radial-gradient(circle at 8% 4%,#dff8eb 0,transparent 30%),radial-gradient(circle at 92% 18%,#e7f8ef 0,transparent 27%),#f5faf7;position:relative;overflow-x:hidden}
body:before,body:after{content:"";position:fixed;z-index:-1;pointer-events:none;border:1.5px solid #b9e8d0;opacity:.65;border-radius:38% 62% 55% 45%;width:210px;height:210px;transform:rotate(28deg);top:170px;left:-125px}
body:after{width:145px;height:145px;top:auto;left:auto;right:-75px;bottom:80px;border-color:#c5ead6;transform:rotate(-24deg)}
header{background:rgba(255,255,255,.82);backdrop-filter:blur(16px);color:var(--ink);padding:13px max(20px,calc((100% - 1120px)/2));display:flex;gap:18px;align-items:center;flex-wrap:wrap;border-bottom:1px solid #eeecf6;position:sticky;top:0;z-index:5}
header a{color:var(--ink);text-decoration:none;transition:opacity .2s}header a:hover{opacity:.72}
.logo{font-weight:900;font-size:25px;letter-spacing:-1.1px;color:#087a55}.logo-mark{display:inline-block;width:42px;height:42px;margin-right:9px;border-radius:13px;object-fit:cover;vertical-align:middle;box-shadow:0 5px 14px #087a5530}
.sp{flex:1}main{max-width:1120px;margin:30px auto;padding:0 20px;animation:fadeIn .4s ease}body.leaving main{opacity:0;transform:translateY(-6px);transition:.18s}
.hero{padding:24px 0 20px}.eyebrow{font-size:12px;font-weight:800;letter-spacing:1.5px;text-transform:uppercase;color:#8278d9}.hero h1{font-size:clamp(28px,5vw,42px);letter-spacing:-1.8px;margin:7px 0}.hero p{color:var(--muted);margin:0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(225px,1fr));gap:20px}.card{background:#fff;border:1px solid #efedf6;border-radius:21px;overflow:hidden;text-decoration:none;color:inherit;box-shadow:0 5px 18px #37305b0a;position:relative;opacity:0;animation:fadeUp .5s ease forwards;animation-delay:calc(min(var(--i),12) * 40ms);transition:transform .25s,box-shadow .25s,border-color .25s}.card:hover{transform:translateY(-6px);box-shadow:0 18px 35px #39305b18;border-color:#dcd7fa}.imgbox{overflow:hidden;height:205px;background:linear-gradient(135deg,#e1f7eb,#f7fffa)}.card img,.ph{width:100%;height:205px;object-fit:cover;display:block;transition:transform .4s}.card:hover img{transform:scale(1.055)}.ph{display:flex;align-items:center;justify-content:center;font-size:58px;background:linear-gradient(135deg,#e1f7eb,#f7fffa)}.card .t{padding:15px 16px 17px}.card-title{font-size:15px;font-weight:700;line-height:1.4;min-height:42px;margin:8px 0}.price{font-weight:850;font-size:21px;letter-spacing:-.5px}.card-meta{display:flex;align-items:center;justify-content:space-between;gap:8px;color:var(--muted);font-size:12px}.badge{display:inline-flex;align-items:center;background:color-mix(in srgb,var(--c,#6558e8) 12%,white);color:var(--c,#6558e8);border-radius:20px;padding:5px 10px;font-size:11px;font-weight:750;margin-top:8px}.size-chip{display:inline-block;background:#edf5ef;color:#466153;border-radius:8px;padding:5px 8px;font-size:11px;font-weight:700}.promo{position:absolute;top:12px;left:12px;background:linear-gradient(135deg,#ffb84d,#ff8a45);color:#fff;border-radius:20px;padding:5px 11px;font-size:11px;font-weight:800;z-index:2;box-shadow:0 4px 12px #ff9a4a55}
form.box,.item,.panel{background:rgba(255,255,255,.94);border:1px solid #efedf6;padding:24px;border-radius:22px;box-shadow:0 8px 30px #37305b0b}form.box{max-width:650px;margin:0 auto}.form-heading{margin:0 0 5px;font-size:25px;letter-spacing:-.8px}.form-subtitle{color:var(--muted);margin:0 0 22px;font-size:14px}.field-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}.field{margin-bottom:14px}.field label{display:block;font-size:13px;font-weight:750;margin:0 0 5px 2px}.field small{color:var(--muted);display:block;margin:3px 2px}.field.full{grid-column:1/-1}
input,select,textarea{font:inherit;padding:12px 14px;margin:0;width:100%;border:1.5px solid #dceae1;border-radius:12px;background:#fff;transition:border .2s,box-shadow .2s;color:var(--ink)}input:focus,select:focus,textarea:focus{outline:0;border-color:var(--p);box-shadow:0 0 0 4px #0b9b6b17}textarea{resize:vertical;min-height:125px}
button,.btn{font:inherit;background:var(--grad);color:#fff;border:0;cursor:pointer;padding:11px 18px;border-radius:12px;text-decoration:none;display:inline-block;font-weight:750;transition:transform .2s,filter .2s,box-shadow .2s}button:hover,.btn:hover{transform:translateY(-2px);filter:brightness(1.05);box-shadow:0 8px 18px #0b9b6b33}button:active,.btn:active{transform:translateY(0)}.btn.red{background:linear-gradient(135deg,#ff6868,#df477e)}.btn.gold{background:linear-gradient(135deg,#ffb84d,#ff8a45)}.btn.gray{background:#8d89a8}header .btn{color:#fff;padding:9px 15px}.header-avatar{width:34px;height:34px;object-fit:cover;border-radius:50%;vertical-align:middle;border:2px solid #c9efda}.header-name{font-size:13px;font-weight:750}.filters{display:flex;gap:9px;flex-wrap:wrap;margin:0 0 22px;padding:13px;background:#ffffffc9;border:1px solid #efedf6;border-radius:16px}.filters input,.filters select{width:auto;flex:1;min-width:130px}.flash{background:#fff4d9;border:1px solid #f5e3b8;padding:12px 14px;border-radius:12px;margin-bottom:14px;animation:fadeUp .4s ease}.item{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(280px,.95fr);gap:28px}.item-photo{width:100%;height:430px;object-fit:cover;border-radius:17px;background:#f2effa}.item-info h1{font-size:30px;letter-spacing:-1px;margin:12px 0}.item-price{font-size:30px;font-weight:900;letter-spacing:-1px;margin:8px 0 14px}.detail-box{background:#faf9fd;border:1px solid #efedf6;border-radius:15px;padding:15px 17px;margin:13px 0}.detail-box h3{font-size:13px;color:#77738e;margin:0 0 8px}.detail-box p{margin:0;white-space:pre-wrap;line-height:1.6}.contact-box{background:#edfaf2;border:1px solid #d7f0e1;border-radius:15px;padding:15px;margin-top:18px}.inline{display:inline}.inline button{padding:7px 12px;font-size:14px}.stats{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}.stat{flex:1;min-width:140px;background:#fff;border-radius:14px;padding:14px 18px;box-shadow:0 2px 12px #6a5cff14;border-left:5px solid var(--p)}.stat b{display:block;font-size:26px}.tw{overflow-x:auto}table{width:100%;border-collapse:collapse;background:#fff;border-radius:14px;overflow:hidden}th,td{padding:10px 12px;text-align:left;border-bottom:1px solid #eee;vertical-align:top;font-size:14px}th{background:#e8f7ee}.new{color:#d6246e;font-weight:700}.done{color:#10b981}
@keyframes fadeIn{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}@keyframes fadeUp{from{opacity:0;transform:translateY(18px) scale(.98)}to{opacity:1;transform:none}}@keyframes spin{to{transform:rotate(360deg)}}@keyframes bar{from{transform:translateX(-100%)}to{transform:translateX(200%)}}
#loader{position:fixed;inset:0;opacity:0;pointer-events:none;z-index:99}#loader.on{opacity:1;pointer-events:auto;background:#ffffff66;backdrop-filter:blur(2px);transition:opacity .2s .25s}#loader .bar{position:absolute;top:0;left:0;right:0;height:4px;overflow:hidden}#loader .bar i{display:block;height:100%;width:50%;background:var(--grad);animation:bar 1s infinite ease-in-out}#loader .spin{position:absolute;top:50%;left:50%;width:48px;height:48px;margin:-24px;border:5px solid #d9d3ff;border-top-color:var(--pink);border-radius:50%;animation:spin .8s linear infinite}
.hero-panel{background:radial-gradient(circle at 82% 35%,#126b4d 0,transparent 33%),linear-gradient(120deg,#061d17,#0b3d2e 65%,#0b7652);color:white;border-radius:26px;padding:35px 34px;margin:6px 0 25px;position:relative;overflow:hidden;box-shadow:0 18px 42px #063c2b26}.hero-panel:after{content:"✦";position:absolute;right:9%;top:12%;font-size:70px;color:#75e5b3;opacity:.65}.hero-panel h1{font-size:clamp(30px,5vw,48px);line-height:1.05;max-width:620px;margin:12px 0;letter-spacing:-1.8px}.hero-panel p{color:#d2f3e2;max-width:560px}.hero-actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:22px}.hero-actions .secondary{background:#ffffff16;border:1px solid #ffffff50}.section-title{display:flex;align-items:end;justify-content:space-between;gap:12px;margin:24px 0 14px}.section-title h2{margin:0;letter-spacing:-.7px}.category-row{display:flex;gap:9px;overflow-x:auto;padding:3px 0 14px}.category-pill{white-space:nowrap;text-decoration:none;color:#315b47;background:#fff;border:1px solid #e1eee5;border-radius:999px;padding:9px 13px;font-size:13px;font-weight:700}.category-pill.active,.category-pill:hover{background:#dff7e9;border-color:#a9e3c2;color:#087a55}.gallery{min-width:0}.gallery-main{width:100%;height:430px;object-fit:cover;border-radius:17px;background:#edf7f0}.thumbs{display:flex;gap:8px;flex-wrap:wrap;margin-top:9px}.thumbs button{padding:0;border:2px solid transparent;background:none;border-radius:10px;overflow:hidden;width:65px;height:65px}.thumbs button.active{border-color:#0b9b6b}.thumbs img{width:100%;height:100%;object-fit:cover}.buy-button{display:block;text-align:center;width:100%;font-size:16px;padding:14px 18px;margin:16px 0 8px;background:linear-gradient(135deg,#087a55,#16b981)}.seller-row{display:flex;align-items:center;gap:11px;margin:16px 0}.seller-avatar{width:45px;height:45px;border-radius:50%;object-fit:cover;background:#dff7e9;display:grid;place-items:center;font-size:19px}.seller-row small{display:block;color:var(--muted);margin-top:3px}.profile-head{display:flex;align-items:center;gap:16px;margin-bottom:18px}.profile-avatar{width:78px;height:78px;border-radius:50%;object-fit:cover;background:#e1f7eb;display:grid;place-items:center;font-size:30px}
@media(max-width:700px){.hero-panel{padding:27px 22px}.hero-panel:after{right:5%;top:8%;font-size:46px}.gallery-main{height:310px}.profile-head{align-items:flex-start}main{margin:20px auto}.item{grid-template-columns:1fr;gap:16px}.item-photo{height:300px}.field-grid{grid-template-columns:1fr}.field.full{grid-column:auto}.filters input,.filters select{min-width:100%}.grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.imgbox,.card img,.ph{height:155px}.card .t{padding:12px}.price{font-size:18px}.card-title{font-size:13px;min-height:36px}}
@media(max-width:380px){.grid{grid-template-columns:1fr}}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}.card{opacity:1}}

.desktop-links{display:flex;gap:18px;align-items:center}.bottom-nav{display:none}
.mobile-search,.mobile-categories,.mobile-section{display:none}
.mobile-card{display:none}
@media(max-width:700px){
 body{background:radial-gradient(circle at 8% 4%,#e0f8e9 0,transparent 34%),radial-gradient(circle at 95% 22%,#e9f9ef 0,transparent 30%),#f5faf7;padding-bottom:100px}
 header{padding:13px 18px;gap:12px;flex-wrap:nowrap;min-height:76px;background:#f8fffbeb;border-bottom:0}
 header .logo{font-size:25px;white-space:nowrap}header .sp{flex:1}header .desktop-links{display:none}
 header .header-tools{display:flex;gap:17px;align-items:center}header .header-tools a{display:inline-flex;font-size:23px;color:#073b2d;text-decoration:none}
 main{margin:10px auto 24px;padding:0 17px;max-width:100%}.hero-panel{display:none}
 .mobile-search{display:flex;align-items:center;gap:9px;background:#fff;border-radius:19px;padding:0 14px;margin:8px 0 25px;box-shadow:0 4px 16px #163c2b10;border:1px solid #edf4ef}
 .mobile-search input{border:0!important;box-shadow:none!important;padding:15px 3px!important;background:transparent!important;min-width:0}
 .mobile-search button{background:transparent;color:#073b2d;padding:8px;font-size:20px;box-shadow:none}
 .mobile-section{display:flex;align-items:center;justify-content:space-between;margin:22px 0 12px}.mobile-section h2{margin:0;font-size:22px;letter-spacing:-.6px}.mobile-section a{color:#07965f;text-decoration:none;font-weight:700}
 .mobile-categories{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px;margin:10px 0 30px}
 .mobile-category{min-width:0;text-align:center;text-decoration:none;color:#073b2d;background:#dcf6e5;border-radius:21px;padding:13px 3px;font-size:11px;font-weight:750}.mobile-category .cat-icon{display:block;font-size:25px;margin-bottom:5px}
 .grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.card{display:none}.mobile-card{display:block;background:#fff;border:1px solid #e8f1eb;border-radius:17px;overflow:hidden;text-decoration:none;color:inherit;box-shadow:0 5px 18px #183e2b0d;position:relative}
 .mobile-card .imgbox,.mobile-card img,.mobile-card .ph{height:170px}.mobile-card .imgbox{position:relative}.mobile-card .t{padding:10px 11px 12px}.mobile-card .price{font-size:18px}.mobile-card .card-title{font-size:13px;min-height:36px;margin:5px 0}.mobile-card .badge{display:none}.mobile-card .card-meta{font-size:11px}
 .mobile-fav{position:absolute;right:9px;top:9px;border:0;border-radius:50%;width:35px;height:35px;padding:0;background:#ffffffa8;color:#fff;font-size:21px;display:grid;place-items:center;z-index:2;backdrop-filter:blur(8px)}
 .filters{display:none}.category-row,.section-title:not(.mobile-section){display:none}
 .bottom-nav{position:fixed;left:0;right:0;bottom:0;z-index:20;display:grid;grid-template-columns:repeat(5,1fr);align-items:end;padding:9px 7px max(12px,env(safe-area-inset-bottom));background:#fffffff0;border-top:1px solid #e5eee8;border-radius:23px 23px 0 0;box-shadow:0 -6px 25px #143b2910;backdrop-filter:blur(18px)}
 .bottom-nav a{display:flex;flex-direction:column;align-items:center;gap:3px;text-decoration:none;color:#66766d;font-size:10px;font-weight:650;min-width:0}.bottom-nav .nav-icon{font-size:23px;line-height:1.2}.bottom-nav a.active{color:#07965f}.bottom-nav .sell{width:53px;height:53px;border-radius:50%;margin-top:-25px;background:linear-gradient(135deg,#12bd70,#07834f);color:#fff;display:grid;place-items:center;font-size:30px;box-shadow:0 6px 16px #0b9b6b40}
 .item{padding:16px;border-radius:20px}.gallery-main{height:310px}.item-info h1{font-size:25px}form.box,.panel{padding:19px;border-radius:20px}
}

</style></head><body>
<div id="loader"><div class="bar"><i></i></div><div class="spin"></div></div>
<header><a class="logo" href="{{ url_for('index') }}"><img class="logo-mark" src="{{ url_for('static', filename='asoka-icon.png') }}" alt="Asoka">Asoka</a><span class="sp"></span>
<div class="header-tools"><a href="{{ url_for('my_items') if user else url_for('login') }}" aria-label="Уведомления">♧</a><a href="{{ url_for('profile') if user else url_for('login') }}" aria-label="Настройки">⚙</a></div>
<div class="desktop-links"><a href="{{ url_for('index') }}">Главная</a>{% if user %}<a href="{{ url_for('my_items') }}">Мои объявления</a><a href="{{ url_for('profile') }}">Профиль</a>{% if user.is_admin %}<a href="{{ url_for('admin') }}">Админка</a>{% endif %}<a class="btn" href="{{ url_for('new_item') }}">+ Подать</a><a href="{{ url_for('logout') }}">Выйти</a>{% else %}<a href="{{ url_for('login') }}">Войти</a><a class="btn" href="{{ url_for('register') }}">Регистрация</a>{% endif %}</div>
</header><main>
{% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}
{{ content|safe }}</main><nav class="bottom-nav" aria-label="Основная навигация"><a class="active" href="{{ url_for('index') }}"><span class="nav-icon">⌂</span>Главная</a><a href="{{ url_for('login') if not user else url_for('my_items') }}"><span class="nav-icon">♡</span>Избранное</a><a href="{{ url_for('new_item') if user else url_for('login') }}"><span class="sell">＋</span>Продать</a><a href="{{ url_for('login') }}"><span class="nav-icon">🛒</span>Корзина</a><a href="{{ url_for('profile') if user else url_for('login') }}"><span class="nav-icon">♙</span>Профиль</a></nav>
<script>
var L=document.getElementById('loader');
document.addEventListener('click',function(e){
 var a=e.target.closest('a');
 if(!a||!a.href||a.target||e.ctrlKey||e.metaKey||e.shiftKey)return;
 if(a.origin!==location.origin||(a.getAttribute('href')||'').charAt(0)==='#')return;
 e.preventDefault();document.body.classList.add('leaving');L.classList.add('on');
 setTimeout(function(){location.href=a.href},180);
});
document.addEventListener('submit',function(){L.classList.add('on')});
window.addEventListener('pageshow',function(){
 L.classList.remove('on');document.body.classList.remove('leaving')});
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
    return page("""<section class="hero-panel"><div class="eyebrow" style="color:#8ce8ba">ASOKA MARKETPLACE</div><h1>Находи то, что<br>тебе по душе.</h1><p>Покупай, продавай и открывай классные вещи рядом с собой.</p><div class="hero-actions"><a class="btn" href="#catalog">Перейти к покупкам →</a><a class="btn secondary" href="{{ url_for('new_item') if user else url_for('register') }}">Разместить объявление</a></div></section>
<form class="mobile-search" method="get"><span style="font-size:21px">⌕</span><input name="q" placeholder="Поиск товаров..." value="{{ q }}"><button aria-label="Найти">⚙</button></form>
<div class="mobile-section"><h2>Категории</h2><a href="#all-categories">Все →</a></div><div class="mobile-categories"><a class="mobile-category" href="{{ url_for('index', cat='Мужская одежда') }}"><span class="cat-icon">👕</span>Одежда</a><a class="mobile-category" href="{{ url_for('index', cat='Электроника') }}"><span class="cat-icon">▣</span>Техника</a><a class="mobile-category" href="{{ url_for('index', cat='Дом и интерьер') }}"><span class="cat-icon">⌂</span>Для дома</a><a class="mobile-category" href="{{ url_for('index', cat='Игры и приставки') }}"><span class="cat-icon">🎮</span>Игры</a></div>
<div class="section-title"><h2>Категории</h2></div><div class="category-row" id="all-categories"><a class="category-pill {{ 'active' if not cat else '' }}" href="{{ url_for('index') }}">✦ Все</a>{% for c in cats %}<a class="category-pill {{ 'active' if c==cat else '' }}" href="{{ url_for('index', cat=c) }}">{{ cs(c)[1] }} {{ c }}</a>{% endfor %}</div>
<form class="filters" method="get"><input name="q" placeholder="⌕  Найти товар..." value="{{ q }}"><select name="cat"><option value="">Все категории</option>{% for c in cats %}<option {{ 'selected' if c==cat }}>{{ c }}</option>{% endfor %}</select><input name="pmin" type="number" placeholder="Цена от, ₽" value="{{ pmin if pmin is not none else '' }}"><input name="pmax" type="number" placeholder="Цена до, ₽" value="{{ pmax if pmax is not none else '' }}"><button>Найти</button></form>
<div class="mobile-section" id="catalog"><h2>Популярные товары</h2><a href="#catalog">Все →</a></div><div class="section-title"><h2>Свежие находки</h2><span style="color:var(--muted);font-size:13px">{{ items|length }} товаров</span></div><div class="grid">
{% for i in items %}<a class="card" style="--i:{{ loop.index0 }};--c:{{ cs(i.category)[0] }}" href="{{ url_for('item', item_id=i.id) }}">{% if i.promoted_until > now %}<span class="promo">✦ В топе</span>{% endif %}<div class="imgbox">{% if i.photo %}<img src="{{ url_for('uploads', name=i.photo) }}" loading="lazy" alt="{{ i.title }}">{% else %}<div class="ph">{{ cs(i.category)[1] }}</div>{% endif %}</div><div class="t"><div class="price">{{ i.price|rub }}</div><div class="card-title">{{ i.title }}</div><div class="card-meta"><span>{{ i.city }}</span>{% if i.size %}<span class="size-chip">Размер {{ i.size }}</span>{% endif %}</div><span class="badge" style="--c:{{ cs(i.category)[0] }}">{{ i.category }}</span></div></a>
<a class="mobile-card" style="--i:{{ loop.index0 }}" href="{{ url_for('item', item_id=i.id) }}">{% if i.promoted_until > now %}<span class="promo">✦ В топе</span>{% endif %}<div class="imgbox">{% if i.photo %}<img src="{{ url_for('uploads', name=i.photo) }}" loading="lazy" alt="{{ i.title }}">{% else %}<div class="ph">{{ cs(i.category)[1] }}</div>{% endif %}<span class="mobile-fav">♡</span></div><div class="t"><div class="price">{{ i.price|rub }}</div><div class="card-title">{{ i.title }}</div><div class="card-meta"><span>◷ {{ i.created|dt }}</span>{% if i.size %}<span class="size-chip">{{ i.size }}</span>{% endif %}</div></div></a>
{% else %}<p>Пока объявлений нет. Станьте первым, кто разместит находку!</p>{% endfor %}</div>""", items=items, q=q, cat=cat, pmin=pmin, pmax=pmax, cats=CATEGORIES, now=int(time.time()))


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        pw = request.form["password"]
        contact = request.form["contact"].strip()
        display_name = request.form.get("display_name", "").strip()[:50]
        if not email or len(pw) < 6 or not contact or not display_name:
            flash("Заполните все поля, пароль — от 6 символов")
        else:
            first = db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
            try:
                cur = db().execute(
                    "INSERT INTO users(email,password,contact,is_admin,display_name) "
                    "VALUES(?,?,?,?,?)",
                    (email, generate_password_hash(pw), contact, int(first), display_name))
                db().commit()
                session["uid"] = cur.lastrowid
                return redirect(url_for("index"))
            except sqlite3.IntegrityError:
                flash("Такая почта уже зарегистрирована")
    return page("""<form class="box" method="post"><h2 class="form-heading">Создать аккаунт</h2><p class="form-subtitle">Добро пожаловать в Asoka.</p>
<div class="field"><label>Имя пользователя</label><input name="display_name" maxlength="50" placeholder="Как к вам обращаться" required></div>
<div class="field"><label>Электронная почта</label><input name="email" type="email" placeholder="Почта" required></div>
<div class="field"><label>Пароль</label><input name="password" type="password" placeholder="Не менее 6 символов" required></div>
<div class="field"><label>Контакт для покупателей</label><input name="contact" placeholder="Телефон или @telegram" required></div>
<button>Создать аккаунт</button></form>""", "Регистрация")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = db().execute("SELECT * FROM users WHERE email=?",
                         (request.form["email"].strip().lower(),)).fetchone()
        if u and check_password_hash(u["password"], request.form["password"]):
            session["uid"] = u["id"]
            return redirect(url_for("index"))
        flash("Неверная почта или пароль")
    return page("""<form class="box" method="post"><h2>Вход</h2>
<input name="email" type="email" placeholder="Почта" required>
<input name="password" type="password" placeholder="Пароль" required>
<button>Войти</button></form>""", "Вход")


@app.route("/profile", methods=["GET", "POST"])
def profile():
    user = current_user()
    if not user:
        return redirect(url_for("login"))
    if request.method == "POST":
        name = request.form.get("display_name", "").strip()[:50]
        contact = request.form.get("contact", "").strip()[:120]
        if not name or not contact:
            flash("Укажите имя и контакт для связи")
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
        db().execute("UPDATE users SET display_name=?, contact=?, avatar=? WHERE id=?",
                     (name, contact, avatar, user["id"]))
        db().commit()
        flash("Профиль обновлён")
        return redirect(url_for("profile"))
    return page("""<form class="box" method="post" enctype="multipart/form-data">
<h2 class="form-heading">Мой профиль</h2><p class="form-subtitle">Настройте, как вас видят покупатели.</p>
<div class="profile-head">{% if u.avatar %}<img class="profile-avatar" src="{{ url_for('uploads', name=u.avatar) }}">{% else %}<div class="profile-avatar">👤</div>{% endif %}<div><b>{{ u.display_name or 'Пользователь Asoka' }}</b><small style="display:block;color:var(--muted)">{{ u.email }}</small></div></div>
<div class="field"><label>Имя пользователя</label><input name="display_name" maxlength="50" value="{{ u.display_name or '' }}" required></div>
<div class="field"><label>Контакт для покупателей</label><input name="contact" maxlength="120" value="{{ u.contact }}" required></div>
<div class="field"><label>Аватар</label><input name="avatar" type="file" accept=".jpg,.jpeg,.png,.webp,image/*"><small>JPG, PNG или WebP</small></div>
<button>Сохранить профиль</button></form>""", "Мой профиль", u=user)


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
        "SELECT items.*, users.contact, users.display_name, users.avatar, users.id AS seller_id "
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
<div class="seller-row"><img class="seller-avatar" src="{{ url_for('uploads', name=i.avatar) if i.avatar else '' }}" onerror="this.style.display='none'" alt=""><div><b>{{ i.display_name or 'Продавец Asoka' }}</b><small>Продавец на Asoka</small></div></div>
<div class="contact-box" id="contact"><b>Готовы забрать эту вещь?</b><p style="margin:7px 0 0;color:var(--muted);font-size:13px">Нажмите, чтобы связаться с продавцом и договориться о покупке.</p><a class="btn buy-button" href="{{ contact_url(i.contact) }}" target="_blank" rel="noopener">Купить / связаться с продавцом →</a><p style="font-size:12px;color:var(--muted);margin:7px 0 0">Контакт продавца: {{ i.contact }}</p></div>
<hr style="border:0;border-top:1px solid #eee;margin:18px 0">
{% if user %}<form method="post" action="{{ url_for('report', item_id=i.id) }}"><b>Пожаловаться на объявление</b>
<select name="reason">{% for r in reasons %}<option>{{ r }}</option>{% endfor %}</select>
<input name="comment" maxlength="300" placeholder="Комментарий (необязательно)"><button class="btn red">Отправить жалобу</button></form>
{% else %}<p><a href="{{ url_for('login') }}">Войдите</a>, чтобы пожаловаться.</p>{% endif %}</div></div>""", row["title"], i=row, photos=photos, reasons=REPORT_REASONS)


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
    stats = dict(
        users=db().execute("SELECT COUNT(*) FROM users").fetchone()[0],
        items=db().execute("SELECT COUNT(*) FROM items WHERE active=1").fetchone()[0],
        new_reports=db().execute(
            "SELECT COUNT(*) FROM reports WHERE status='new'").fetchone()[0])
    return page("""<h2>🛡️ Админ-панель</h2>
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
</table></div>""", "Админ-панель", reports=reports, s=stats, show_all=show_all)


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
    init_db()
    port = 5000
    print("\nНа этом компьютере:        http://127.0.0.1:%d" % port)
    print("Друзьям в вашей Wi-Fi сети: http://%s:%d\n" % (lan_ip(), port))
    # host=0.0.0.0 открывает сайт для устройств в вашей сети.
    # debug=False обязательно: в режиме отладки любой в сети мог бы выполнить код на вашем ПК.
    app.run(host="0.0.0.0", port=port, debug=False)
