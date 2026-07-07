import os
import uuid
from datetime import datetime, timedelta
from threading import Thread
from time import sleep
from flask import Flask, render_template_string, request, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

# --- НАСТРОЙКИ ПРИЛОЖЕНИЯ ---
app = Flask(__name__)
app.config['SECRET_KEY'] = 'super_secret_key_change_me'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///players_db.sqlite'
app.config['UPLOAD_FOLDER'] = 'static/avatars'
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024  # 10MB
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs('static/logos', exist_ok=True)
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
AVAILABLE_TAGS = ["VALORANT", "League of Legends", "STALCRAFT", "Dota 2"]


# --- МОДЕЛИ БАЗЫ ДАННЫХ ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    nickname = db.Column(db.String(64), nullable=True)
    password_hash = db.Column(db.String(128), nullable=False)
    avatar = db.Column(db.String(128), default='default.png')
    banner = db.Column(db.String(128), nullable=True)
    last_seen = db.Column(db.DateTime, default=datetime.utcnow)
    status = db.Column(db.String(20), default='online')
    status_message = db.Column(db.String(200), default='')
    is_admin = db.Column(db.Boolean, default=False)
    can_add_players = db.Column(db.Boolean, default=True)
    players = db.relationship('Player', backref='owner', lazy=True)


class Player(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nickname = db.Column(db.String(64), nullable=False)
    comment = db.Column(db.String(500), nullable=True)
    game_link = db.Column(db.String(256), nullable=True)
    tags = db.Column(db.String(256), nullable=True)
    delete_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# --- ОБНОВЛЕНИЕ СТАТУСА ОНЛАЙН ---
@app.before_request
def update_last_seen():
    if current_user.is_authenticated:
        try:
            user = User.query.get(current_user.id)
            if user:
                user.last_seen = datetime.utcnow()
                db.session.commit()
        except Exception as e:
            db.session.rollback()


# --- ФОНОВЫЙ ПОТОК ДЛЯ АВТОУДАЛЕНИЯ ---
def auto_delete_expired_players():
    while True:
        with app.app_context():
            now = datetime.utcnow()
            expired_players = Player.query.filter(Player.delete_at <= now).all()
            if expired_players:
                for p in expired_players:
                    db.session.delete(p)
                db.session.commit()
            sleep(60)


# --- МАРШРУТЫ ---
@app.route('/')
@app.route('/filter/<tag>')
def index(tag=None):
    search_query = request.args.get('search', '').strip()
    query = Player.query
    if tag:
        query = query.filter(Player.tags.like(f'%{tag}%'))
    if search_query:
        query = query.join(User, Player.created_by == User.id).filter(
            db.or_(
                Player.nickname.like(f'%{search_query}%'),
                User.username.like(f'%{search_query}%'),
                User.nickname.like(f'%{search_query}%')
            )
        )
    players = query.order_by(Player.created_at.desc()).all()
    five_mins_ago = datetime.utcnow() - timedelta(minutes=5)
    online_users = User.query.filter(User.last_seen >= five_mins_ago).all()
    all_users = User.query.order_by(
        User.username).all() if current_user.is_authenticated and current_user.is_admin else online_users
    return render_template_string(HTML_TEMPLATE, players=players, online_users=online_users,
                                  all_users=all_users, tags=AVAILABLE_TAGS, current_filter=tag,
                                  search_query=search_query)


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        if User.query.filter_by(username=username).first():
            flash('Пользователь уже существует')
            return redirect(url_for('register'))
        is_admin = (username == 'qwekilla')
        new_user = User(username=username, password_hash=generate_password_hash(password),
                        is_admin=is_admin, can_add_players=True)
        db.session.add(new_user)
        db.session.commit()
        flash('Регистрация успешна! Войдите в аккаунт.' + (' Вы получили статус Администратора.' if is_admin else ''))
        return redirect(url_for('login'))
    return render_template_string(HTML_TEMPLATE, page='register')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password_hash, password):
            login_user(user)
            return redirect(url_for('index'))
        flash('Неверный логин или пароль')
    return render_template_string(HTML_TEMPLATE, page='login')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))


@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        nickname = request.form.get('nickname')
        if nickname is not None:
            current_user.nickname = nickname[:64]
            db.session.commit()
            flash('Никнейм обновлён!')
            return redirect(url_for('profile'))
        file = request.files.get('avatar')
        if file and file.filename != '':
            filename = secure_filename(f"{current_user.id}_{uuid.uuid4().hex[:6]}_{file.filename}")
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            current_user.avatar = filename
            db.session.commit()
            flash('Аватар успешно обновлен!')
            return redirect(url_for('profile'))
        banner_file = request.files.get('banner')
        if banner_file and banner_file.filename != '':
            filename = secure_filename(f"banner_{current_user.id}_{uuid.uuid4().hex[:6]}_{banner_file.filename}")
            banner_file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            current_user.banner = filename
            db.session.commit()
            flash('Баннер успешно обновлен!')
            return redirect(url_for('profile'))
        status_message = request.form.get('status_message')
        if status_message is not None:
            current_user.status_message = status_message[:200]
            db.session.commit()
            flash('Статус-сообщение обновлено!')
            return redirect(url_for('profile'))

    stats_period = request.args.get('stats_period', 'week')
    stats_start = request.args.get('stats_start', '')
    stats_end = request.args.get('stats_end', '')
    now = datetime.utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if stats_period == 'today':
        start_date, end_date = today_start, now
    elif stats_period == 'yesterday':
        start_date, end_date = today_start - timedelta(days=1), today_start
    elif stats_period == 'week':
        start_date, end_date = today_start - timedelta(days=7), now
    elif stats_period == 'month':
        start_date, end_date = today_start - timedelta(days=30), now
    elif stats_period == 'custom' and stats_start and stats_end:
        try:
            start_date = datetime.fromisoformat(stats_start)
            end_date = datetime.fromisoformat(stats_end)
            if end_date < start_date:
                start_date, end_date = end_date, start_date
            end_date = end_date.replace(hour=23, minute=59, second=59)
        except:
            start_date, end_date = today_start - timedelta(days=7), now
    else:
        start_date, end_date = today_start - timedelta(days=7), now

    user_players = Player.query.filter(
        Player.created_by == current_user.id,
        Player.created_at >= start_date,
        Player.created_at <= end_date
    ).order_by(Player.created_at.desc()).all()

    tag_counts = {}
    for player in user_players:
        if player.tags:
            for t in player.tags.split(','):
                t = t.strip()
                if t:
                    tag_counts[t] = tag_counts.get(t, 0) + 1
    sorted_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)

    stats_data = {
        'period': stats_period, 'start_date': stats_start, 'end_date': stats_end,
        'total': len(user_players), 'tags': sorted_tags, 'recent': user_players[:5],
        'start_display': start_date.strftime('%d.%m.%Y %H:%M'),
        'end_display': end_date.strftime('%d.%m.%Y %H:%M')
    }
    return render_template_string(HTML_TEMPLATE, page='profile', stats=stats_data)


@app.route('/set_status', methods=['POST'])
@login_required
def set_status():
    new_status = request.form.get('status')
    if new_status in ['online', 'dnd', 'offline']:
        current_user.status = new_status
        db.session.commit()
        flash('Статус обновлён!')
    return redirect(url_for('profile'))


@app.route('/add_player', methods=['POST'])
@login_required
def add_player():
    if not current_user.can_add_players and not current_user.is_admin:
        flash('❌ Вам запрещено добавлять игроков в базу!')
        return redirect(url_for('index'))
    nickname = request.form.get('nickname')
    comment = request.form.get('comment')
    game_link = request.form.get('game_link')
    delete_at_str = request.form.get('delete_at')
    selected_tag = request.form.get('tags')
    if not nickname or not delete_at_str:
        flash('Заполните никнейм и дату удаления')
        return redirect(url_for('index'))
    delete_at = datetime.fromisoformat(delete_at_str)
    if delete_at > datetime.now():
        flash('❌ Дата удаления не может быть в будущем!')
        return redirect(url_for('index'))
    tags_str = selected_tag if selected_tag else ""
    new_player = Player(nickname=nickname, comment=comment, game_link=game_link,
                        tags=tags_str, delete_at=delete_at, created_by=current_user.id)
    db.session.add(new_player)
    db.session.commit()
    flash('Игрок добавлен в базу')
    return redirect(url_for('index'))


@app.route('/delete_player/<int:player_id>', methods=['POST'])
@login_required
def delete_player(player_id):
    player = Player.query.get_or_404(player_id)
    if current_user.is_admin or player.created_by == current_user.id:
        db.session.delete(player)
        db.session.commit()
        flash('Игрок удален из списка')
    else:
        flash('Вы не можете удалить этого игрока')
    return redirect(url_for('index'))


@app.route('/admin/set_nickname/<int:user_id>', methods=['POST'])
@login_required
def admin_set_nickname(user_id):
    if not current_user.is_admin:
        flash(' Только администратор может это делать!')
        return redirect(url_for('index'))
    user = User.query.get_or_404(user_id)
    new_nickname = request.form.get('nickname', '').strip()
    user.nickname = new_nickname[:64] if new_nickname else None
    db.session.commit()
    flash(f'✅ Никнейм пользователя {user.username} изменён!')
    return redirect(request.referrer or url_for('index'))


@app.route('/admin/toggle_add_permission/<int:user_id>', methods=['POST'])
@login_required
def admin_toggle_add_permission(user_id):
    if not current_user.is_admin:
        flash('❌ Только администратор может это делать!')
        return redirect(url_for('index'))
    if user_id == current_user.id:
        flash('❌ Нельзя изменить свои права!')
        return redirect(request.referrer or url_for('index'))
    user = User.query.get_or_404(user_id)
    user.can_add_players = not user.can_add_players
    db.session.commit()
    flash(f"{'✅ Разрешено' if user.can_add_players else ' Запрещено'} добавлять игроков для {user.username}")
    return redirect(request.referrer or url_for('index'))


@app.route('/admin/set_role/<int:user_id>', methods=['POST'])
@login_required
def admin_set_role(user_id):
    if not current_user.is_admin:
        flash('❌ Только администратор может это делать!')
        return redirect(url_for('index'))
    if user_id == current_user.id:
        flash('❌ Нельзя изменить свою роль!')
        return redirect(request.referrer or url_for('index'))
    user = User.query.get_or_404(user_id)
    user.is_admin = not user.is_admin
    db.session.commit()
    flash(f"{'👑 Администратор' if user.is_admin else ' Пользователь'}: {user.username}")
    return redirect(request.referrer or url_for('index'))


# --- HTML / CSS / JS ШАБЛОН ---
HTML_TEMPLATE = '''
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Тетрадь Смерти</title>
<style>
:root {
    --bg: #f4f7f6; --card-bg: #ffffff; --text: #2c3e50;
    --accent: #3498db; --danger: #e74c3c; --border: #dfe6e9;
}
[data-theme="dark"] {
    --bg: #1a1a1a; --card-bg: #2d2d2d; --text: #ecf0f1;
    --accent: #8e44ad; --danger: #c0392b; --border: #444444;
}
body { font-family: 'Segoe UI', Tahoma, sans-serif; background-color: var(--bg); color: var(--text); margin: 0; padding: 20px; transition: background 0.3s, color 0.3s; }
.container { max-width: 1200px; margin: 0 auto; }
.header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; padding-bottom: 10px; border-bottom: 2px solid var(--border); }
.logo-img { height: 130px; width: auto; display: block; }
.logo-light { display: block; } .logo-dark { display: none; }
[data-theme="dark"] .logo-light { display: none !important; }
[data-theme="dark"] .logo-dark { display: block !important; }
.btn { padding: 8px 16px; border: none; border-radius: 5px; cursor: pointer; background: var(--accent); color: white; text-decoration: none; font-size: 14px; display: inline-block; }
.btn-danger { background: var(--danger); }
.card { background: var(--card-bg); padding: 20px; border-radius: 10px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); margin-bottom: 20px; }
input, select, textarea { padding: 10px; margin: 5px 0; width: 100%; box-sizing: border-box; border: 1px solid var(--border); border-radius: 5px; background: var(--card-bg); color: var(--text); font-family: inherit; }
.tag { display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px; margin: 2px; border-radius: 15px; font-size: 12px; font-weight: bold; }
.tag img { width: 16px; height: 16px; object-fit: contain; }
.tag-valorant { background: #fffff; color: #B22222; }
.tag-lol { background: #fffff; color: #20B2AA; }
.tag-stalcraft { background: #fffff; color: #FF8C00; }
.tag-dota2 { background: #fffff; color: #FF0000; }
.player-card { border-left: 4px solid var(--accent); margin-bottom: 15px; }
.delete-date { color: var(--danger); font-size: 14px; font-weight: bold; }
.tag-radio-label { cursor: pointer; display: flex; align-items: center; gap: 8px; padding: 8px 12px; border-radius: 8px; background: rgba(0,0,0,0.05); transition: all 0.2s; border: 2px solid transparent; }
[data-theme="dark"] .tag-radio-label { background: rgba(255,255,255,0.05); }
.tag-radio-label:hover { background: rgba(52,152,219,0.1); }
.tag-radio-label:has(input:checked) { border-color: var(--accent); background: rgba(52,152,219,0.15); }
.tag-radio-label img { width: 24px; height: 24px; object-fit: contain; }
.pill-btn { display: inline-flex !important; align-items: center !important; height: 40px !important; border-radius: 40px !important; padding: 4px 15px !important; text-decoration: none !important; font-size: 14px !important; cursor: pointer !important; border: none !important; transition: transform 0.1s ease, box-shadow 0.1s ease !important; white-space: nowrap !important; }
.pill-btn-primary { background: linear-gradient(145deg, #e6e6e6, #ffffff) !important; color: #2c3e50 !important; box-shadow: 0 4px 15px rgba(0,0,0,0.2), inset 0 2px 4px rgba(255,255,255,0.8) !important; }
[data-theme="dark"] .pill-btn-primary { background: linear-gradient(145deg, #2a2a2a, #1a1a1a) !important; color: #ecf0f1 !important; box-shadow: 0 4px 15px rgba(0,0,0,0.5), inset 0 2px 4px rgba(255,255,255,0.1) !important; }
.pill-btn-danger { background: linear-gradient(145deg, #e74c3c, #c0392b) !important; color: white !important; box-shadow: 0 4px 15px rgba(231,76,60,0.4) !important; }
[data-theme="dark"] .pill-btn-danger { background: linear-gradient(145deg, #c0392b, #922b21) !important; }
.pill-btn:hover { transform: scale(1.03) !important; }
.pill-btn:active { transform: scale(0.92) !important; box-shadow: 0 1px 3px rgba(0,0,0,0.2) !important; }
.theme-switcher { position: fixed; bottom: 30px; right: 30px; width: 80px; height: 40px; background: linear-gradient(145deg, #e6e6e6, #ffffff); border-radius: 40px; cursor: pointer; box-shadow: 0 4px 15px rgba(0,0,0,0.2), inset 0 2px 4px rgba(255,255,255,0.8); z-index: 1000; transition: all 0.3s ease; display: flex; align-items: center; padding: 4px; }
.theme-switcher:hover { transform: scale(1.05); }
.theme-switcher .slider { width: 32px; height: 32px; border-radius: 50%; background: linear-gradient(145deg, #ffd700, #ffaa00); box-shadow: 0 2px 8px rgba(255,170,0,0.4); transition: all 0.4s cubic-bezier(0.68,-0.55,0.265,1.55); display: flex; align-items: center; justify-content: center; }
.theme-switcher .slider::before { content: '☀️'; font-size: 18px; }
[data-theme="dark"] .theme-switcher { background: linear-gradient(145deg, #2a2a2a, #1a1a1a); box-shadow: 0 4px 15px rgba(0,0,0,0.5), inset 0 2px 4px rgba(255,255,255,0.1); }
[data-theme="dark"] .theme-switcher .slider { transform: translateX(40px); background: linear-gradient(145deg, #4a4a4a, #2a2a2a); box-shadow: 0 2px 8px rgba(0,0,0,0.6); }
[data-theme="dark"] .theme-switcher .slider::before { content: '🌙'; }
.bg-fade { position: fixed; top: 0; left: 0; width: 100%; height: 100%; object-fit: cover; z-index: -2; pointer-events: none; user-select: none; opacity: 0; transition: opacity 0.8s ease-in-out; }
.bg-fade.active { opacity: 1; }
.ryuk-bg { position: fixed; z-index: -1; pointer-events: none; user-select: none; opacity: 0; transition: opacity 1s ease-in; }
.ryuk-bg.visible { opacity: 0.4; }
[data-theme="dark"] .ryuk-bg.visible { opacity: 0.25; }
.users-trigger { position: fixed !important; right: 30px !important; top: 30px !important; width: 50px; height: 50px; background: linear-gradient(145deg, #e6e6e6, #ffffff); border-radius: 50%; cursor: pointer; box-shadow: 0 4px 15px rgba(0,0,0,0.2), inset 0 2px 4px rgba(255,255,255,0.8); z-index: 9999 !important; display: flex; align-items: center; justify-content: center; transition: all 0.3s ease; color: var(--text); }
.users-trigger:hover { transform: scale(1.1); box-shadow: 0 6px 20px rgba(0,0,0,0.3); }
[data-theme="dark"] .users-trigger { background: linear-gradient(145deg, #2a2a2a, #1a1a1a); box-shadow: 0 4px 15px rgba(0,0,0,0.5), inset 0 2px 4px rgba(255,255,255,0.1); }
.users-count { position: absolute; top: -5px; right: -5px; background: linear-gradient(145deg, #e74c3c, #c0392b); color: white; border-radius: 50%; width: 20px; height: 20px; font-size: 12px; font-weight: bold; display: flex; align-items: center; justify-content: center; }
.users-panel { position: fixed !important; right: -400px; top: 90px; width: 350px; max-height: 500px; background: var(--card-bg); border-radius: 20px 0 0 20px; box-shadow: -5px 0 30px rgba(0,0,0,0.3); z-index: 9998 !important; transition: right 0.4s cubic-bezier(0.68,-0.55,0.265,1.55); overflow: hidden; display: flex; flex-direction: column; }
.users-panel.active { right: 0; }
.users-panel-header { padding: 20px; background: linear-gradient(145deg, var(--accent), var(--accent)); color: white; display: flex; justify-content: space-between; align-items: center; }
.users-panel-header h3 { margin: 0; font-size: 18px; }
.users-close { background: rgba(255,255,255,0.2); border: none; color: white; width: 30px; height: 30px; border-radius: 50%; cursor: pointer; font-size: 16px; }
.users-list { padding: 15px; overflow-y: auto; flex: 1; }
.user-item { display: flex; align-items: center; padding: 12px; margin-bottom: 10px; background: rgba(0,0,0,0.05); border-radius: 12px; transition: all 0.2s; }
.user-admin { border: 2px solid #ffd700 !important; background: linear-gradient(135deg, rgba(255,215,0,0.05), rgba(255,215,0,0.02)) !important; }
[data-theme="dark"] .user-admin { background: linear-gradient(135deg, rgba(255,215,0,0.1), rgba(255,215,0,0.03)) !important; }
.user-item:hover { background: rgba(0,0,0,0.1); transform: translateX(-5px); }
.user-avatar-wrapper { position: relative; margin-right: 12px; }
.user-avatar { width: 45px; height: 45px; border-radius: 50%; object-fit: cover; border: 2px solid var(--border); }
.status-dot { position: absolute; bottom: 0; right: 0; width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--card-bg); }
.user-info { flex: 1; min-width: 0; }
.user-name-row { display: flex; align-items: center; gap: 4px; margin-bottom: 3px; }
.user-name { font-weight: bold; font-size: 14px; }
.admin-name { color: #ffd700 !important; font-weight: bold; text-shadow: 0 0 8px rgba(255,215,0,0.3); }
.admin-crown { font-size: 16px; margin-right: 4px; filter: drop-shadow(0 1px 2px rgba(255,215,0,0.5)); }
.user-login { font-size: 11px; color: gray; margin-bottom: 3px; }
.user-role-badge { display: inline-block; background: linear-gradient(135deg, #ffd700, #ffaa00); color: #333; font-size: 10px; font-weight: bold; padding: 2px 8px; border-radius: 10px; margin: 3px 0; text-transform: uppercase; }
.user-status { font-size: 12px; opacity: 0.8; }
.user-status-message { font-size: 12px; color: gray; font-style: italic; margin: 3px 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 200px; }
.admin-actions { display: flex; flex-direction: column; gap: 5px; margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--border); }
.admin-action-btn { background: rgba(0,0,0,0.05); border: 1px solid var(--border); border-radius: 8px; padding: 6px 10px; font-size: 11px; cursor: pointer; transition: all 0.2s; color: var(--text); font-family: inherit; text-align: left; }
.admin-action-btn:hover { background: rgba(52,152,219,0.1); border-color: var(--accent); transform: translateX(3px); }
.admin-action-btn.btn-banned { background: rgba(231,76,60,0.1); border-color: var(--danger); color: var(--danger); }
.no-users { text-align: center; padding: 30px; color: gray; font-size: 14px; }
.filter-badge { background: var(--accent); color: white; border-radius: 10px; padding: 2px 8px; font-size: 11px; margin-left: 6px; font-weight: bold; }
.filter-panel { position: fixed; left: -400px; top: 50%; transform: translateY(-50%); width: 350px; max-height: 500px; background: var(--card-bg); border-radius: 0 20px 20px 0; box-shadow: 5px 0 30px rgba(0,0,0,0.3); z-index: 1000; transition: left 0.4s cubic-bezier(0.68,-0.55,0.265,1.55); overflow: hidden; display: flex; flex-direction: column; }
.filter-panel.active { left: 0; }
.filter-panel-header { padding: 20px; background: linear-gradient(145deg, var(--accent), var(--accent)); color: white; display: flex; justify-content: space-between; align-items: center; }
.filter-panel-header h3 { margin: 0; font-size: 18px; }
.filter-close { background: rgba(255,255,255,0.2); border: none; color: white; width: 30px; height: 30px; border-radius: 50%; cursor: pointer; font-size: 16px; }
.filter-list { padding: 15px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 10px; }
.filter-search-section { padding: 5px 0 10px 0; }
.filter-search-input { flex: 1; padding: 8px 12px; border: 2px solid var(--border); border-radius: 20px; background: var(--bg); color: var(--text); font-size: 13px; font-family: inherit; outline: none; }
.filter-search-input:focus { border-color: var(--accent); }
.filter-search-btn { width: 36px; height: 36px; border-radius: 50%; border: none; background: var(--accent); color: white; cursor: pointer; font-size: 16px; display: flex; align-items: center; justify-content: center; }
.filter-clear-btn { width: 36px; height: 36px; border-radius: 50%; background: var(--danger); color: white; display: flex; align-items: center; justify-content: center; text-decoration: none; font-size: 14px; }
.filter-divider { height: 1px; background: var(--border); margin: 10px 0; }
.filter-item { display: flex; align-items: center; padding: 15px; background: rgba(0,0,0,0.05); border-radius: 12px; text-decoration: none; color: var(--text); transition: all 0.2s; border: 2px solid transparent; }
[data-theme="dark"] .filter-item { background: rgba(255,255,255,0.05); }
.filter-item:hover { background: rgba(0,0,0,0.1); transform: translateX(5px); }
.filter-item.active { border-color: var(--accent); background: rgba(52,152,219,0.1); }
.filter-logo { width: 32px; height: 32px; object-fit: contain; margin-right: 12px; }
.filter-name { font-weight: bold; font-size: 14px; }
.profile-container { max-width: 600px; margin: 0 auto; display: flex; flex-direction: column; gap: 20px; }
.profile-header-card { background: var(--card-bg); border-radius: 20px; padding: 40px 20px; text-align: center; box-shadow: 0 8px 30px rgba(0,0,0,0.1); position: relative; overflow: hidden; }
.profile-banner-wrapper { position: absolute; top: 0; left: 0; right: 0; height: 200px; overflow: hidden; border-radius: 20px 20px 0 0; cursor: pointer; transition: all 0.3s ease; }
.profile-banner-wrapper:hover { filter: brightness(0.9); }
.profile-banner-wrapper.drag-over { filter: brightness(0.7); box-shadow: inset 0 0 0 4px var(--accent); }
.profile-banner { width: 100%; height: 100%; object-fit: cover; transition: transform 0.3s ease; }
.profile-banner-wrapper:hover .profile-banner { transform: scale(1.05); }
.profile-banner-placeholder { width: 100%; height: 100%; background: linear-gradient(135deg, var(--accent), var(--accent)); opacity: 0.3; display: flex; align-items: center; justify-content: center; font-size: 18px; color: var(--text); }
.banner-overlay { position: absolute; top: 0; left: 0; right: 0; bottom: 0; border-radius: 50%; background: rgba(0,0,0,0.6); display: flex; align-items: center; justify-content: center; opacity: 0; transition: opacity 0.3s ease; pointer-events: none; }
.profile-banner-wrapper:hover .banner-overlay { opacity: 1; }
.banner-overlay-text { color: white; font-weight: bold; font-size: 16px; text-align: center; padding: 10px; }
.profile-header-card { padding-top: 220px; }
.profile-avatar-section { position: relative; z-index: 1; }
.profile-avatar-wrapper { position: relative; display: inline-block; margin-bottom: 15px; margin-top: -80px; }
.profile-avatar-large { width: 120px; height: 120px; border-radius: 50%; object-fit: cover; border: 4px solid var(--card-bg); box-shadow: 0 4px 20px rgba(0,0,0,0.2); }
.profile-status-clickable { position: absolute; bottom: 5px; right: 5px; cursor: pointer; z-index: 10; transition: transform 0.2s; }
.profile-status-clickable:hover { transform: scale(1.2); }
.profile-status-indicator { width: 28px; height: 28px; border-radius: 50%; border: 3px solid var(--card-bg); box-shadow: 0 2px 8px rgba(0,0,0,0.3); display: block; }
.profile-username { margin: 10px 0 5px; font-size: 28px; font-weight: bold; color: var(--text); }
.profile-last-seen { color: gray; font-size: 14px; margin: 0; }
.admin-role-display, .user-role-display { display: flex; align-items: center; justify-content: center; gap: 8px; margin: 10px 0; }
.admin-role-text { background: linear-gradient(135deg, #ffd700, #ffaa00); color: #333; padding: 4px 12px; border-radius: 12px; font-size: 12px; font-weight: bold; text-transform: uppercase; }
.user-role-text { background: var(--border); color: var(--text); padding: 4px 12px; border-radius: 12px; font-size: 12px; font-weight: bold; }
.nickname-input { width: 100%; max-width: 300px; padding: 10px 15px; border: 2px solid var(--border); border-radius: 20px; background: var(--bg); color: var(--text); font-size: 18px; font-weight: bold; text-align: center; transition: border-color 0.2s; box-sizing: border-box; margin: 0 auto; display: block; }
.nickname-input:focus { outline: none; border-color: var(--accent); }
.profile-card { background: var(--card-bg); border-radius: 15px; padding: 25px; box-shadow: 0 4px 15px rgba(0,0,0,0.08); }
.profile-card-header { display: flex; align-items: center; gap: 10px; margin-bottom: 20px; padding-bottom: 15px; border-bottom: 1px solid var(--border); }
.profile-card-icon { font-size: 24px; }
.profile-card-header h3 { margin: 0; font-size: 18px; color: var(--text); }
.profile-textarea { width: 100%; min-height: 80px; padding: 12px; border: 2px solid var(--border); border-radius: 10px; background: var(--bg); color: var(--text); font-family: inherit; font-size: 14px; resize: vertical; transition: border-color 0.2s; box-sizing: border-box; }
.profile-textarea:focus { outline: none; border-color: var(--accent); }
.profile-form-footer { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; }
.char-counter { color: gray; font-size: 13px; }
.status-options { display: flex; flex-direction: column; gap: 10px; }
.status-option { cursor: pointer; border: 2px solid var(--border); border-radius: 12px; padding: 12px 15px; transition: all 0.2s; display: block; }
.status-option:hover { border-color: var(--accent); transform: translateX(5px); }
.status-option.active { border-color: var(--accent); background: rgba(52,152,219,0.05); }
[data-theme="dark"] .status-option.active { background: rgba(142,68,173,0.1); }
.status-option input[type="radio"] { display: none; }
.status-option-content { display: flex; align-items: center; gap: 12px; }
.status-radio { width: 16px; height: 16px; border-radius: 50%; flex-shrink: 0; }
.status-label { font-weight: 500; color: var(--text); }
.avatar-upload-zone { border: 3px dashed var(--border); border-radius: 15px; padding: 30px; text-align: center; cursor: pointer; transition: all 0.3s ease; background: var(--bg); position: relative; overflow: hidden; }
.avatar-upload-zone:hover { border-color: var(--accent); background: rgba(52,152,219,0.05); }
.avatar-upload-zone.drag-over { border-color: var(--accent); border-style: solid; background: rgba(52,152,219,0.1); transform: scale(1.02); }
.avatar-preview-wrapper { position: relative; display: inline-block; margin-bottom: 20px; }
.avatar-preview { width: 150px; height: 150px; border-radius: 50%; object-fit: cover; border: 4px solid var(--card-bg); box-shadow: 0 4px 20px rgba(0,0,0,0.2); transition: all 0.3s ease; }
.avatar-upload-zone:hover .avatar-preview { transform: scale(1.05); opacity: 0.8; }
.avatar-overlay { position: absolute; top: 0; left: 0; right: 0; bottom: 0; border-radius: 50%; background: rgba(0,0,0,0.6); display: flex; align-items: center; justify-content: center; opacity: 0; transition: opacity 0.3s ease; }
.avatar-upload-zone:hover .avatar-overlay { opacity: 1; }
.avatar-overlay-text { color: white; font-weight: bold; font-size: 14px; text-align: center; padding: 10px; }
.upload-hints { display: flex; flex-direction: column; gap: 5px; color: gray; font-size: 13px; }
.upload-size { font-size: 11px; opacity: 0.7; }
.file-input-hidden { display: none; }
.upload-progress { margin-top: 15px; padding: 15px; background: var(--bg); border-radius: 10px; }
.progress-bar { width: 100%; height: 8px; background: var(--border); border-radius: 4px; overflow: hidden; margin-bottom: 8px; }
.progress-fill { height: 100%; background: linear-gradient(90deg, var(--accent), var(--accent)); width: 0%; transition: width 0.3s ease; border-radius: 4px; }
.progress-text { font-size: 13px; color: gray; text-align: center; display: block; }
.upload-success { animation: successPulse 0.5s ease; }
@keyframes successPulse { 0%, 100% { transform: scale(1); } 50% { transform: scale(1.05); } }
.profile-card-danger { border: 2px solid var(--danger); background: rgba(231,76,60,0.05); }
[data-theme="dark"] .profile-card-danger { background: rgba(192,57,43,0.1); }
.status-dropdown { position: fixed !important; z-index: 10001 !important; background: var(--card-bg); border-radius: 15px; box-shadow: 0 10px 40px rgba(0,0,0,0.3); padding: 10px; min-width: 220px; opacity: 0; visibility: hidden; transform: translateY(-10px); transition: all 0.3s ease; pointer-events: none; }
.status-dropdown.active { opacity: 1; visibility: visible; transform: translateY(0); pointer-events: auto; }
.status-dropdown-item { display: flex; align-items: center; gap: 12px; padding: 12px 15px; cursor: pointer; border-radius: 10px; transition: all 0.2s; border-left: 4px solid transparent; font-weight: 500; color: var(--text); }
.status-dropdown-item:hover { background: rgba(0,0,0,0.05); transform: translateX(3px); }
.status-dot-small { width: 12px; height: 12px; border-radius: 50%; flex-shrink: 0; }
.view-controls { display: flex; flex-direction: column; gap: 10px; }
.view-btn { display: inline-flex; align-items: center; gap: 6px; padding: 8px 14px; border: 2px solid var(--border); border-radius: 20px; background: var(--card-bg); color: var(--text); cursor: pointer; font-size: 13px; font-weight: 500; transition: all 0.2s ease; font-family: inherit; }
.view-btn:hover { border-color: var(--accent); background: rgba(52,152,219,0.1); transform: translateY(-1px); }
.view-btn.active { background: var(--accent); color: white; border-color: var(--accent); box-shadow: 0 2px 8px rgba(52,152,219,0.4); }
.count-select { padding: 8px 12px; border: 2px solid var(--border); border-radius: 20px; background: var(--card-bg); color: var(--text); font-size: 13px; font-weight: 500; cursor: pointer; font-family: inherit; outline: none; }
.view-default .player-card { border-left: 4px solid var(--accent); margin-bottom: 15px; }
.view-list .player-card { border-left: 4px solid var(--accent); margin-bottom: 8px; padding: 12px 20px; display: flex; flex-wrap: wrap; align-items: center; gap: 15px; }
.view-list .player-card h2 { margin: 0; font-size: 18px; min-width: 200px; }
.view-list .player-card p { margin: 0; font-size: 13px; }
.view-list .player-card .delete-date { margin-left: auto; font-size: 12px; }
.view-table .player-card { border: none; border-bottom: 1px solid var(--border); border-radius: 0; margin: 0; padding: 12px 20px; display: grid; grid-template-columns: 2fr 3fr 1.5fr 1fr 100px; gap: 15px; align-items: center; box-shadow: none; }
.view-table .player-card:first-child { border-top: 1px solid var(--border); }
.view-table .player-card h2 { margin: 0; font-size: 15px; font-weight: 600; }
.view-table .player-card p { margin: 0; font-size: 12px; }
.table-header { display: grid; grid-template-columns: 2fr 3fr 1.5fr 1fr 100px; gap: 15px; padding: 12px 20px; background: var(--accent); color: white; font-weight: bold; font-size: 13px; border-radius: 10px 10px 0 0; margin-bottom: 0; }
.table-header.hidden { display: none; }
.player-card.hidden { display: none !important; }
.items-counter { font-size: 12px; color: gray; margin-top: 10px; text-align: right; }
.stats-card { border: 2px solid var(--accent); }
.stats-periods { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 20px; }
.stats-period-btn { padding: 8px 16px; border-radius: 20px; background: var(--bg); color: var(--text); text-decoration: none; font-size: 13px; font-weight: 500; border: 2px solid var(--border); transition: all 0.2s; cursor: pointer; font-family: inherit; }
.stats-period-btn:hover { border-color: var(--accent); transform: translateY(-2px); }
.stats-period-btn.active { background: var(--accent); color: white; border-color: var(--accent); }
.stats-custom-form { background: var(--bg); padding: 15px; border-radius: 12px; margin-bottom: 20px; border: 1px solid var(--border); }
.stats-date-inputs { display: flex; gap: 15px; flex-wrap: wrap; }
.stats-date-field { flex: 1; min-width: 200px; display: flex; flex-direction: column; gap: 5px; }
.stats-date-field label { font-size: 12px; color: gray; font-weight: 500; }
.stats-date-field input { padding: 8px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--card-bg); color: var(--text); font-family: inherit; }
.stats-period-display { text-align: center; padding: 10px; background: var(--bg); border-radius: 10px; margin-bottom: 20px; font-size: 13px; }
.stats-total { text-align: center; padding: 25px 20px; background: linear-gradient(135deg, var(--accent), var(--accent)); border-radius: 15px; margin-bottom: 20px; color: white; }
.stats-total-number { font-size: 48px; font-weight: bold; line-height: 1; margin-bottom: 8px; }
.stats-total-label { font-size: 14px; opacity: 0.9; }
.stats-tags-section h4, .stats-recent-section h4 { margin: 0 0 12px 0; font-size: 14px; color: gray; text-transform: uppercase; letter-spacing: 0.5px; }
.stats-tag-row { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; padding: 10px; background: var(--bg); border-radius: 10px; }
.stats-tag-info { min-width: 140px; }
.stats-tag-bar-wrapper { flex: 1; height: 8px; background: var(--border); border-radius: 4px; overflow: hidden; }
.stats-tag-bar { height: 100%; background: linear-gradient(90deg, var(--accent), var(--accent)); border-radius: 4px; transition: width 0.5s ease; }
.stats-tag-count { font-weight: bold; font-size: 16px; min-width: 30px; text-align: right; color: var(--accent); }
.stats-empty { text-align: center; padding: 30px; color: gray; }
.stats-recent-section { margin-top: 20px; padding-top: 20px; border-top: 1px solid var(--border); }
.stats-recent-item { display: flex; align-items: center; gap: 12px; padding: 10px; margin-bottom: 8px; background: var(--bg); border-radius: 10px; transition: all 0.2s; }
.stats-recent-item:hover { transform: translateX(5px); background: rgba(52,152,219,0.1); }
.stats-recent-name { font-weight: bold; font-size: 14px; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.stats-recent-date { font-size: 12px; color: gray; white-space: nowrap; }
.stats-recent-tags { display: flex; gap: 4px; flex-wrap: wrap; }
.modal-overlay { position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: rgba(0,0,0,0.6); z-index: 10000; display: flex; align-items: center; justify-content: center; opacity: 0; visibility: hidden; transition: all 0.3s ease; }
.modal-overlay.active { opacity: 1; visibility: visible; }
.modal-content { background: var(--card-bg); border-radius: 20px; width: 90%; max-width: 400px; box-shadow: 0 20px 60px rgba(0,0,0,0.3); transform: scale(0.9); transition: transform 0.3s ease; }
.modal-overlay.active .modal-content { transform: scale(1); }
.modal-header { display: flex; justify-content: space-between; align-items: center; padding: 20px; border-bottom: 1px solid var(--border); }
.modal-header h3 { margin: 0; font-size: 18px; color: var(--text); }
.modal-close { background: none; border: none; font-size: 20px; cursor: pointer; color: var(--text); width: 30px; height: 30px; border-radius: 50%; }
.modal-close:hover { background: rgba(0,0,0,0.1); }
.modal-body { padding: 20px; }
.modal-body p { margin: 0 0 15px 0; color: var(--text); }
.modal-input { width: 100%; padding: 12px; border: 2px solid var(--border); border-radius: 10px; background: var(--bg); color: var(--text); font-size: 14px; font-family: inherit; box-sizing: border-box; }
.modal-input:focus { outline: none; border-color: var(--accent); }
@media (max-width: 768px) {
    .theme-switcher { bottom: 20px; right: 20px; width: 70px; height: 35px; }
    .theme-switcher .slider { width: 27px; height: 27px; }
    [data-theme="dark"] .theme-switcher .slider { transform: translateX(35px); }
    .ryuk-bg { width: 250px; }
    .users-panel { width: 300px; right: -300px; }
    .users-trigger { right: 20px; width: 45px; height: 45px; }
    .filter-panel { width: 300px; left: -300px; }
    .profile-container { padding: 0 10px; }
    .profile-header-card { padding-top: 170px; }
    .profile-avatar-wrapper { margin-top: -60px; }
    .profile-avatar-large { width: 100px; height: 100px; }
    .profile-username { font-size: 22px; }
    .profile-banner-wrapper { height: 150px; }
    .view-table .player-card { grid-template-columns: 1fr; gap: 8px; }
    .table-header { display: none; }
    .view-controls > div:first-child { flex-direction: column; align-items: flex-start; }
    .stats-periods { justify-content: center; }
    .stats-total-number { font-size: 36px; }
}
</style>
</head>
<body>
<img src="{{ url_for('static', filename='logos/background_white.jpg') }}" alt="" class="bg-fade bg-light active">
<img src="{{ url_for('static', filename='logos/background_black.jpg') }}" alt="" class="bg-fade bg-dark">
<img src="{{ url_for('static', filename='logos/Ryuk.webp') }}" alt="" class="ryuk-bg">

<div class="container">
    <div class="header">
        <a href="{{ url_for('index') }}" style="text-decoration: none; color: var(--text); display: flex; align-items: center;">
            <img src="{{ url_for('static', filename='logos/mainlogo_black.png') }}" alt="Тетрадь Смерти" class="logo-img logo-light">
            <img src="{{ url_for('static', filename='logos/mainlogo_white.png') }}" alt="Тетрадь Смерти" class="logo-img logo-dark">
        </a>
        <div style="display: flex; align-items: center; gap: 10px;">
            {% if current_user.is_authenticated %}
            <div class="pill-btn pill-btn-primary" id="filter-trigger" style="cursor: pointer;">
                <span style="margin-right: 6px;">🎮</span>
                <span>Фильтр</span>
                {% if current_filter or search_query %}
                <span class="filter-badge">{{ [current_filter, search_query] | select | list | length }}</span>
                {% endif %}
            </div>
            <a href="{{ url_for('profile') }}" id="profile-btn"
               onmousedown="handleProfileBtnDown(this);" onmouseup="handleProfileBtnUp(this);"
               onmouseleave="handleProfileBtnLeave(this);" ontouchstart="handleProfileBtnDown(this);"
               ontouchend="handleProfileBtnUp(this); setTimeout(()=>{handleProfileBtnLeave(this);},200);"
               style="display: inline-flex; align-items: center; height: 40px; border-radius: 40px; box-shadow: 0 4px 15px rgba(0,0,0,0.2); padding: 4px 15px; text-decoration: none; transition: transform 0.1s ease, box-shadow 0.1s ease;">
                <div id="profile-icon" style="width: 32px; height: 32px; border-radius: 50%; overflow: hidden; display: flex; align-items: center; justify-content: center; margin-right: 8px; flex-shrink: 0; background: linear-gradient(145deg, #3498db, #2980b9);">
                    <img src="{{ url_for('static', filename='avatars/' + current_user.avatar) }}" alt="{{ current_user.username }}" style="width: 32px; height: 32px; object-fit: cover; display: block;">
                </div>
                <span id="profile-text">Профиль</span>
            </a>
            <a href="{{ url_for('logout') }}" class="pill-btn pill-btn-danger">Выйти</a>
            {% else %}
            <a href="{{ url_for('login') }}" class="pill-btn pill-btn-primary">Войти</a>
            <a href="{{ url_for('register') }}" class="pill-btn pill-btn-primary">Регистрация</a>
            {% endif %}
        </div>
    </div>

    {% with messages = get_flashed_messages() %}
    {% if messages %}
    <div class="card" style="background: #f39c12; color: white; text-align: center;">
        {% for msg in messages %} {{ msg }} {% endfor %}
    </div>
    {% endif %}
    {% endwith %}

    {% if page == 'login' %}
    <div class="card" style="max-width: 400px; margin: 0 auto;">
        <h2>Вход</h2>
        <form method="POST">
            <input type="text" name="username" placeholder="Логин" required>
            <input type="password" name="password" placeholder="Пароль" required>
            <button type="submit" class="pill-btn pill-btn-primary" style="width:100%; justify-content: center;">Войти</button>
        </form>
    </div>

    {% elif page == 'register' %}
    <div class="card" style="max-width: 400px; margin: 0 auto;">
        <h2>Регистрация</h2>
        <form method="POST">
            <input type="text" name="username" placeholder="Придумайте логин" required>
            <input type="password" name="password" placeholder="Придумайте пароль" required>
            <button type="submit" class="pill-btn pill-btn-primary" style="width:100%; justify-content: center;">Зарегистрироваться</button>
        </form>
    </div>

    {% elif page == 'profile' %}
    <div class="profile-container">
        <div class="profile-header-card">
            <div class="profile-banner-wrapper" id="banner-upload-zone">
                {% if current_user.banner %}
                <img src="{{ url_for('static', filename='avatars/' + current_user.banner) }}" alt="Баннер" class="profile-banner" id="banner-preview">
                {% else %}
                <div class="profile-banner-placeholder" id="banner-preview"><span>📷 Нажми или перетащи изображение</span></div>
                {% endif %}
                <div class="banner-overlay"><span class="banner-overlay-text">📁 Нажми или перетащи для загрузки баннера</span></div>
                <form method="POST" enctype="multipart/form-data" id="banner-form" style="display: none;">
                    <input type="file" name="banner" accept="image/*" id="banner-input-hidden" required>
                </form>
            </div>
            <div class="profile-avatar-section">
                <div class="profile-avatar-wrapper">
                    <div class="profile-status-clickable" id="profile-status-trigger" title="Изменить статус">
                        {% if current_user.status == 'online' %}
                        <span class="profile-status-indicator" style="background: #2ecc71;"></span>
                        {% elif current_user.status == 'dnd' %}
                        <span class="profile-status-indicator" style="background: #e74c3c;"></span>
                        {% else %}
                        <span class="profile-status-indicator" style="background: #95a5a6;"></span>
                        {% endif %}
                    </div>
                    <img src="{{ url_for('static', filename='avatars/' + current_user.avatar) }}" alt="{{ current_user.username }}" class="profile-avatar-large">
                </div>
                <form method="POST" style="margin-bottom: 10px;">
                    <input type="text" name="nickname" value="{{ current_user.nickname or '' }}" placeholder="Введите никнейм..." maxlength="64" class="nickname-input">
                    <button type="submit" class="pill-btn pill-btn-primary" style="margin-top: 8px; font-size: 12px; padding: 4px 12px;">💾 Сохранить никнейм</button>
                </form>
                <h2 class="profile-username">{{ current_user.username }}</h2>
                {% if current_user.is_admin %}
                <div class="admin-role-display">
                    <span class="admin-crown" style="font-size: 20px;">👑</span>
                    <span class="admin-role-text">Администратор</span>
                </div>
                {% else %}
                <div class="user-role-display"><span class="user-role-text">Пользователь</span></div>
                {% endif %}
                <p class="profile-last-seen">📅 Последний визит: {{ current_user.last_seen.strftime('%d.%m.%Y в %H:%M') }}</p>
            </div>
        </div>

        <div class="profile-card">
            <div class="profile-card-header"><span class="profile-card-icon">💬</span><h3>Статус-сообщение</h3></div>
            <form method="POST" class="profile-form">
                <textarea name="status_message" placeholder="Расскажите о себе..." maxlength="200" class="profile-textarea">{{ current_user.status_message }}</textarea>
                <div class="profile-form-footer">
                    <span class="char-counter"><span id="char-count">{{ current_user.status_message|length }}</span>/200</span>
                    <button type="submit" class="pill-btn pill-btn-primary">Сохранить</button>
                </div>
            </form>
        </div>

        <div class="profile-card">
            <div class="profile-card-header"><span class="profile-card-icon">🖼️</span><h3>Баннер профиля</h3></div>
            <form method="POST" enctype="multipart/form-data" class="banner-form">
                <div class="file-upload-wrapper">
                    <input type="file" name="banner" accept="image/*" id="banner-input" class="file-input" required>
                    <label for="banner-input" class="file-upload-label"><span>📁 Выбрать изображение для баннера</span></label>
                    <span class="file-name" id="banner-file-name">Файл не выбран</span>
                </div>
                <button type="submit" class="pill-btn pill-btn-primary" style="width: 100%; margin-top: 15px; justify-content: center;">Загрузить баннер</button>
            </form>
        </div>

        <div class="profile-card">
            <div class="profile-card-header"><span class="profile-card-icon">️</span><h3>Аватар</h3></div>
            <form method="POST" enctype="multipart/form-data" id="avatar-form">
                <div class="avatar-upload-zone" id="avatar-upload-zone">
                    <div class="avatar-preview-wrapper">
                        <img src="{{ url_for('static', filename='avatars/' + current_user.avatar) }}" alt="Аватар" class="avatar-preview" id="avatar-preview">
                        <div class="avatar-overlay"><span class="avatar-overlay-text"> Нажми или перетащи</span></div>
                    </div>
                    <input type="file" name="avatar" accept="image/*" id="avatar-input-hidden" class="file-input-hidden" required>
                    <div class="upload-hints">
                        <span>📎 Перетащите изображение сюда</span>
                        <span>или нажмите для выбора</span>
                        <span class="upload-size">Макс. 10MB • JPG, PNG, WEBP</span>
                    </div>
                </div>
                <button type="submit" class="pill-btn pill-btn-primary" style="width: 100%; margin-top: 15px; justify-content: center;">💾 Сохранить аватар</button>
                <div class="upload-progress" id="upload-progress" style="display: none;">
                    <div class="progress-bar"><div class="progress-fill" id="progress-fill"></div></div>
                    <span class="progress-text" id="progress-text">Загрузка...</span>
                </div>
            </form>
        </div>

        <div class="profile-card stats-card">
            <div class="profile-card-header"><span class="profile-card-icon">📊</span><h3>Статистика добавлений</h3></div>
            <div class="stats-periods">
                <a href="{{ url_for('profile', stats_period='today') }}" class="stats-period-btn {% if stats.period == 'today' %}active{% endif %}">Сегодня</a>
                <a href="{{ url_for('profile', stats_period='yesterday') }}" class="stats-period-btn {% if stats.period == 'yesterday' %}active{% endif %}">Вчера</a>
                <a href="{{ url_for('profile', stats_period='week') }}" class="stats-period-btn {% if stats.period == 'week' %}active{% endif %}">Неделя</a>
                <a href="{{ url_for('profile', stats_period='month') }}" class="stats-period-btn {% if stats.period == 'month' %}active{% endif %}">Месяц</a>
                <button class="stats-period-btn {% if stats.period == 'custom' %}active{% endif %}" id="custom-period-btn">Свой период</button>
            </div>
            <form method="GET" action="{{ url_for('profile') }}" class="stats-custom-form" id="stats-custom-form" style="{% if stats.period != 'custom' %}display: none;{% endif %}">
                <input type="hidden" name="stats_period" value="custom">
                <div class="stats-date-inputs">
                    <div class="stats-date-field"><label>С:</label><input type="datetime-local" name="stats_start" value="{{ stats.start_date }}"></div>
                    <div class="stats-date-field"><label>По:</label><input type="datetime-local" name="stats_end" value="{{ stats.end_date }}"></div>
                </div>
                <button type="submit" class="pill-btn pill-btn-primary" style="margin-top: 10px;">Применить</button>
            </form>
            <div class="stats-period-display"> Период: <strong>{{ stats.start_display }}</strong> — <strong>{{ stats.end_display }}</strong></div>
            <div class="stats-total">
                <div class="stats-total-number">{{ stats.total }}</div>
                <div class="stats-total-label">Mogged Counter</div>
            </div>
            {% if stats.tags %}
            <div class="stats-tags-section">
                <h4>По играм:</h4>
                {% for tag_name, tag_count in stats.tags %}
                <div class="stats-tag-row">
                    <div class="stats-tag-info">
                        {% if tag_name == 'VALORANT' %}<span class="tag tag-valorant"><img src="{{ url_for('static', filename='logos/valorant.png') }}" alt="V">{{ tag_name }}</span>
                        {% elif tag_name == 'League of Legends' %}<span class="tag tag-lol"><img src="{{ url_for('static', filename='logos/lol.png') }}" alt="LoL">{{ tag_name }}</span>
                        {% elif tag_name == 'STALCRAFT' %}<span class="tag tag-stalcraft"><img src="{{ url_for('static', filename='logos/stalcraft.png') }}" alt="STALCRAFT">{{ tag_name }}</span>
                        {% elif tag_name == 'Dota 2' %}<span class="tag tag-dota2"><img src="{{ url_for('static', filename='logos/dota2.png') }}" alt="Dota 2">{{ tag_name }}</span>
                        {% else %}<span class="tag">{{ tag_name }}</span>{% endif %}
                    </div>
                    <div class="stats-tag-bar-wrapper"><div class="stats-tag-bar" style="width: {{ (tag_count / stats.total * 100) if stats.total > 0 else 0 }}%;"></div></div>
                    <div class="stats-tag-count">{{ tag_count }}</div>
                </div>
                {% endfor %}
            </div>
            {% else %}
            <div class="stats-empty"><span style="font-size: 40px;">📭</span><p>За выбранный период игроки не добавлялись</p></div>
            {% endif %}
            {% if stats.recent %}
            <div class="stats-recent-section">
                <h4>Последние добавления:</h4>
                {% for player in stats.recent %}
                <div class="stats-recent-item">
                    <div class="stats-recent-name">{{ player.nickname }}</div>
                    <div class="stats-recent-date">{{ player.created_at.strftime('%d.%m %H:%M') }}</div>
                    {% if player.tags %}
                    <div class="stats-recent-tags">
                        {% for t in player.tags.split(',') %}
                        <span class="tag tag-{{ 'valorant' if t == 'VALORANT' else 'lol' if t == 'League of Legends' else 'stalcraft' if t == 'STALCRAFT' else 'dota2' if t == 'Dota 2' else '' }}" style="font-size: 10px; padding: 2px 6px;">{{ t }}</span>
                        {% endfor %}
                    </div>
                    {% endif %}
                </div>
                {% endfor %}
            </div>
            {% endif %}
        </div>
    </div>

    <div class="status-dropdown" id="status-dropdown">
        <div class="status-dropdown-item" data-status="online" style="border-left-color: #2ecc71;"><span class="status-dot-small" style="background: #2ecc71;"></span><span>В сети</span></div>
        <div class="status-dropdown-item" data-status="dnd" style="border-left-color: #e74c3c;"><span class="status-dot-small" style="background: #e74c3c;"></span><span>Не беспокоить</span></div>
        <div class="status-dropdown-item" data-status="offline" style="border-left-color: #95a5a6;"><span class="status-dot-small" style="background: #95a5a6;"></span><span>Инкогнито.</span></div>
    </div>

    <script>
    const textarea = document.querySelector('.profile-textarea');
    const charCount = document.getElementById('char-count');
    if (textarea && charCount) { textarea.addEventListener('input', function() { charCount.textContent = this.value.length; }); }
    const bannerInput = document.getElementById('banner-input');
    const bannerFileName = document.getElementById('banner-file-name');
    if (bannerInput && bannerFileName) { bannerInput.addEventListener('change', function() { bannerFileName.textContent = this.files[0] ? this.files[0].name : 'Файл не выбран'; }); }
    const uploadZone = document.getElementById('avatar-upload-zone');
    const avatarInputHidden = document.getElementById('avatar-input-hidden');
    const avatarPreview = document.getElementById('avatar-preview');
    const avatarForm = document.getElementById('avatar-form');
    const uploadProgress = document.getElementById('upload-progress');
    const progressFill = document.getElementById('progress-fill');
    const progressText = document.getElementById('progress-text');
    let selectedFile = null;
    if (uploadZone && avatarInputHidden) {
        uploadZone.addEventListener('click', function(e) { if (e.target.tagName !== 'BUTTON') { avatarInputHidden.click(); } });
        avatarInputHidden.addEventListener('change', function(e) { const file = e.target.files[0]; if (file) handleFileSelect(file); });
        uploadZone.addEventListener('dragover', function(e) { e.preventDefault(); uploadZone.classList.add('drag-over'); });
        uploadZone.addEventListener('dragleave', function(e) { e.preventDefault(); uploadZone.classList.remove('drag-over'); });
        uploadZone.addEventListener('drop', function(e) { e.preventDefault(); uploadZone.classList.remove('drag-over'); const file = e.dataTransfer.files[0]; if (file && file.type.startsWith('image/')) { handleFileSelect(file); } else { alert('Пожалуйста, выберите изображение'); } });
        function handleFileSelect(file) {
            if (file.size > 10 * 1024 * 1024) { alert('Файл слишком большой! Максимальный размер: 10MB'); return; }
            if (!file.type.startsWith('image/')) { alert('Пожалуйста, выберите изображение'); return; }
            selectedFile = file;
            const reader = new FileReader();
            reader.onload = function(e) { avatarPreview.src = e.target.result; uploadZone.classList.add('upload-success'); setTimeout(() => uploadZone.classList.remove('upload-success'), 500); };
            reader.readAsDataURL(file);
        }
        if (avatarForm) {
            avatarForm.addEventListener('submit', function(e) {
                if (!selectedFile) { e.preventDefault(); alert('Сначала выберите изображение!'); avatarInputHidden.click(); return; }
                uploadProgress.style.display = 'block'; progressFill.style.width = '0%'; progressText.textContent = 'Загрузка...';
                let progress = 0;
                const interval = setInterval(() => { progress += 10; progressFill.style.width = progress + '%'; if (progress >= 90) clearInterval(interval); }, 100);
            });
        }
    }
    const bannerZone = document.getElementById('banner-upload-zone');
    const bannerInputHidden = document.getElementById('banner-input-hidden');
    const bannerForm = document.getElementById('banner-form');
    const bannerPreview = document.getElementById('banner-preview');
    let selectedBannerFile = null;
    if (bannerZone && bannerInputHidden) {
        bannerZone.addEventListener('click', function(e) { if (e.target.tagName !== 'BUTTON' && !e.target.closest('button')) { bannerInputHidden.click(); } });
        bannerInputHidden.addEventListener('change', function(e) { const file = e.target.files[0]; if (file) handleBannerFileSelect(file); });
        bannerZone.addEventListener('dragover', function(e) { e.preventDefault(); bannerZone.classList.add('drag-over'); });
        bannerZone.addEventListener('dragleave', function(e) { e.preventDefault(); bannerZone.classList.remove('drag-over'); });
        bannerZone.addEventListener('drop', function(e) { e.preventDefault(); bannerZone.classList.remove('drag-over'); const file = e.dataTransfer.files[0]; if (file && file.type.startsWith('image/')) { handleBannerFileSelect(file); } else { alert('Пожалуйста, выберите изображение'); } });
        function handleBannerFileSelect(file) {
            if (file.size > 10 * 1024 * 1024) { alert('Файл слишком большой! Максимальный размер: 10MB'); return; }
            if (!file.type.startsWith('image/')) { alert('Пожалуйста, выберите изображение'); return; }
            selectedBannerFile = file;
            const reader = new FileReader();
            reader.onload = function(e) {
                if (bannerPreview.tagName === 'IMG') { bannerPreview.src = e.target.result; }
                else { const img = document.createElement('img'); img.src = e.target.result; img.alt = 'Баннер'; img.className = 'profile-banner'; img.id = 'banner-preview'; bannerZone.insertBefore(img, bannerZone.firstChild); bannerPreview.remove(); }
                bannerZone.classList.add('upload-success'); setTimeout(() => bannerZone.classList.remove('upload-success'), 500);
                const formData = new FormData(); formData.append('banner', file);
                fetch("{{ url_for('profile') }}", { method: 'POST', body: formData }).then(response => { if (response.ok) { setTimeout(() => location.reload(), 500); } });
            };
            reader.readAsDataURL(file);
        }
    }
    const statusTrigger = document.getElementById('profile-status-trigger');
    const statusDropdown = document.getElementById('status-dropdown');
    if (statusTrigger && statusDropdown) {
        function positionDropdown() {
            const triggerRect = statusTrigger.getBoundingClientRect();
            const dropdownWidth = statusDropdown.offsetWidth || 220;
            const left = triggerRect.left + (triggerRect.width / 2) - (dropdownWidth / 2);
            const top = triggerRect.bottom + 10;
            const maxLeft = window.innerWidth - dropdownWidth - 10;
            const finalLeft = Math.max(10, Math.min(left, maxLeft));
            const dropdownHeight = statusDropdown.offsetHeight || 200;
            const finalTop = (top + dropdownHeight > window.innerHeight) ? triggerRect.top - dropdownHeight - 10 : top;
            statusDropdown.style.left = finalLeft + 'px'; statusDropdown.style.top = finalTop + 'px';
        }
        statusTrigger.addEventListener('click', function(e) { e.stopPropagation(); e.preventDefault(); const isActive = statusDropdown.classList.contains('active'); if (!isActive) { positionDropdown(); statusDropdown.classList.add('active'); } else { statusDropdown.classList.remove('active'); } });
        const statusItems = statusDropdown.querySelectorAll('.status-dropdown-item');
        statusItems.forEach(item => { item.addEventListener('click', function(e) { e.stopPropagation(); const newStatus = this.getAttribute('data-status'); fetch("{{ url_for('set_status') }}", { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: 'status=' + newStatus }).then(() => location.reload()); }); });
        document.addEventListener('click', function() { statusDropdown.classList.remove('active'); });
        window.addEventListener('resize', function() { if (statusDropdown.classList.contains('active')) positionDropdown(); });
    }
    const customPeriodBtn = document.getElementById('custom-period-btn');
    const customPeriodForm = document.getElementById('stats-custom-form');
    if (customPeriodBtn && customPeriodForm) { customPeriodBtn.addEventListener('click', function(e) { e.preventDefault(); customPeriodForm.style.display = customPeriodForm.style.display === 'none' ? 'block' : 'none'; }); }
    </script>

    {% else %}
    <div class="main-content" style="max-width: 800px; margin: 0 auto;">
        {% if current_user.is_authenticated %}
        <div class="card">
            <h3>Добавить игрока</h3>
            <form method="POST" action="{{ url_for('add_player') }}">
                <input type="text" name="nickname" placeholder="Никнейм игрока" required>
                <input type="text" name="comment" placeholder="Виновен в..." maxlength="500">
                <input type="url" name="game_link" placeholder="Ссылка на профиль (необязательно)">
                <label>Дата и время удаления:</label>
                <input type="datetime-local" name="delete_at" id="delete_at" required>
                <div style="margin: 15px 0;">
                    <strong>Теги игр:</strong>
                    <div style="display: flex; gap: 15px; margin-top: 10px; flex-wrap: wrap;">
                        <label class="tag-radio-label"><input type="radio" name="tags" value="VALORANT" style="width: auto; margin: 0;"><img src="{{ url_for('static', filename='logos/valorant.png') }}" alt="V"><span>VALORANT</span></label>
                        <label class="tag-radio-label"><input type="radio" name="tags" value="League of Legends" style="width: auto; margin: 0;"><img src="{{ url_for('static', filename='logos/lol.png') }}" alt="LoL"><span>League of Legends</span></label>
                        <label class="tag-radio-label"><input type="radio" name="tags" value="STALCRAFT" style="width: auto; margin: 0;"><img src="{{ url_for('static', filename='logos/stalcraft.png') }}" alt="STALCRAFT"><span>STALCRAFT</span></label>
                        <label class="tag-radio-label"><input type="radio" name="tags" value="Dota 2" style="width: auto; margin: 0;"><img src="{{ url_for('static', filename='logos/dota2.png') }}" alt="Dota 2"><span>Dota 2</span></label>
                    </div>
                </div>
                <button type="submit" class="btn">Добавить в базу</button>
            </form>
        </div>
        {% endif %}

        <div class="view-controls card" style="padding: 15px 20px; margin-bottom: 20px;">
            <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 15px;">
                <div style="display: flex; align-items: center; gap: 8px;">
                    <span style="font-weight: bold; color: var(--text);">Вид:</span>
                    <button class="view-btn active" data-view="default"><span style="font-size: 16px;">🎴</span><span>Плитки</span></button>
                    <button class="view-btn" data-view="list"><span style="font-size: 16px;">📝</span><span>Список</span></button>
                    <button class="view-btn" data-view="table"><span style="font-size: 16px;">📊</span><span>Таблица</span></button>
                </div>
                <div style="display: flex; align-items: center; gap: 8px;">
                    <span style="font-weight: bold; color: var(--text);">Показать:</span>
                    <select id="items-count" class="count-select">
                        <option value="0">Все ({{ players|length }})</option>
                        <option value="5">5</option>
                        <option value="10" selected>10</option>
                        <option value="20">20</option>
                        <option value="50">50</option>
                    </select>
                </div>
            </div>
            <h3 style="margin: 15px 0 0 0;">
                База игроков ({{ players|length }})
                {% if current_filter or search_query %}
                <span style="font-size: 14px; color: var(--accent); font-weight: normal;">
                    — фильтр:
                    {% if current_filter %}<span class="tag tag-{{ 'valorant' if current_filter == 'VALORANT' else 'lol' if current_filter == 'League of Legends' else 'stalcraft' if current_filter == 'STALCRAFT' else 'dota2' if current_filter == 'Dota 2' else '' }}" style="font-size: 11px; padding: 2px 8px;">{{ current_filter }}</span>{% endif %}
                    {% if search_query %}<span style="margin-left: 5px; background: var(--accent); color: white; padding: 2px 8px; border-radius: 10px; font-size: 11px;">🔍 "{{ search_query }}"</span>{% endif %}
                    <a href="{{ url_for('index') }}" style="color: var(--danger); margin-left: 10px;">✕ Сбросить</a>
                </span>
                {% endif %}
            </h3>
        </div>

        <div class="players-container view-default" id="players-container">
            <div class="table-header hidden" id="table-header">
                <div>Никнейм</div><div>Комментарий</div><div>Ссылка</div><div>Игра</div><div>Дата добавления</div>
            </div>
            {% for player in players %}
            <div class="card player-card" data-player-index="{{ loop.index0 }}">
                <div style="display: flex; justify-content: space-between; align-items: center;">
                    <h2 style="margin:0;">{{ player.nickname }}</h2>
                    {% if current_user.is_authenticated and (current_user.id == player.created_by or current_user.is_admin) %}
                    <form method="POST" action="{{ url_for('delete_player', player_id=player.id) }}" style="margin:0;">
                        <button type="submit" class="btn btn-danger">Удалить</button>
                    </form>
                    {% endif %}
                </div>
                {% if player.comment %}<p style="color: #e74c3c; font-weight: bold; margin: 10px 0;">⚠️ Виновен в: {{ player.comment }}</p>{% endif %}
                {% if player.game_link %}<p><a href="{{ player.game_link }}" target="_blank" style="color: var(--accent);">Ссылка на данные</a></p>{% endif %}
                <div>
                    {% if player.tags %}
                    {% for t in player.tags.split(',') %}
                    {% if t == 'VALORANT' %}<span class="tag tag-valorant"><img src="{{ url_for('static', filename='logos/valorant.png') }}" alt="V">{{ t }}</span>
                    {% elif t == 'League of Legends' %}<span class="tag tag-lol"><img src="{{ url_for('static', filename='logos/lol.png') }}" alt="LoL">{{ t }}</span>
                    {% elif t == 'STALCRAFT' %}<span class="tag tag-stalcraft"><img src="{{ url_for('static', filename='logos/stalcraft.png') }}" alt="STALCRAFT">{{ t }}</span>
                    {% elif t == 'Dota 2' %}<span class="tag tag-dota2"><img src="{{ url_for('static', filename='logos/dota2.png') }}" alt="Dota 2">{{ t }}</span>
                    {% else %}<span class="tag">{{ t }}</span>{% endif %}
                    {% endfor %}
                    {% endif %}
                </div>
                <p class="delete-date">⏳ Дата добавления: {{ player.delete_at.strftime('%d.%m.%Y %H:%M') }}</p>
                <p style="font-size: 12px; color: gray;">Добавил: {{ player.owner.nickname or player.owner.username }}</p>
            </div>
            {% else %}
            <div class="card"><p>Список игроков пуст.</p></div>
            {% endfor %}
        </div>
        <div id="items-counter" class="items-counter"></div>
    </div>
    {% endif %}
</div>

<div class="users-trigger" id="users-trigger" title="Пользователи онлайн">
    <span class="users-count">{{ online_users|length }}</span>
    <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"></path><circle cx="9" cy="7" r="4"></circle><path d="M23 21v-2a4 4 0 0 0-3-3.87"></path><path d="M16 3.13a4 4 0 0 1 0 7.75"></path></svg>
</div>

<div class="users-panel" id="users-panel">
    <div class="users-panel-header"><h3>👥 Пользователи онлайн</h3><button class="users-close" id="users-close">✕</button></div>
    <div class="users-list">
        {% for user in online_users %}
        <div class="user-item {% if user.is_admin %}user-admin{% endif %}">
            <div class="user-avatar-wrapper">
                {% if user.status == 'online' %}<span class="status-dot" style="background: #2ecc71;"></span>
                {% elif user.status == 'dnd' %}<span class="status-dot" style="background: #e74c3c;"></span>
                {% else %}<span class="status-dot" style="background: #95a5a6;"></span>{% endif %}
                <img src="{{ url_for('static', filename='avatars/' + user.avatar) }}" alt="{{ user.username }}" class="user-avatar">
            </div>
            <div class="user-info">
                <div class="user-name-row">
                    {% if user.is_admin %}<span class="admin-crown">👑</span>{% endif %}
                    <span class="user-name {% if user.is_admin %}admin-name{% endif %}">{{ user.nickname or user.username }}</span>
                </div>
                {% if user.nickname and user.nickname != user.username %}<div class="user-login">@{{ user.username }}</div>{% endif %}
                {% if user.is_admin %}<div class="user-role-badge">Администратор</div>{% endif %}
                {% if user.status_message %}<div class="user-status-message">«{{ user.status_message }}»</div>{% endif %}
                {% if user.status == 'dnd' %}<div class="user-status" style="color: #e74c3c;">Не беспокоить</div>
                {% elif user.status == 'offline' %}<div class="user-status" style="color: #95a5a6;">Не в сети</div>
                {% else %}<div class="user-status" style="color: #2ecc71;">В сети</div>{% endif %}
                {% if current_user.is_authenticated and current_user.is_admin and user.id != current_user.id %}
                <div class="admin-actions">
                    <button class="admin-action-btn" onclick="openNicknameModal({{ user.id }}, '{{ user.nickname or '' }}', '{{ user.username }}')">✏️ Никнейм</button>
                    <form method="POST" action="{{ url_for('admin_toggle_add_permission', user_id=user.id) }}" style="display: inline;"><button type="submit" class="admin-action-btn {% if not user.can_add_players %}btn-banned{% endif %}">{% if user.can_add_players %}🚫 Запретить добавлять{% else %}✅ Разрешить добавлять{% endif %}</button></form>
                    <form method="POST" action="{{ url_for('admin_set_role', user_id=user.id) }}" style="display: inline;"><button type="submit" class="admin-action-btn">{% if user.is_admin %}👤 Снять админку{% else %}👑 Сделать админом{% endif %}</button></form>
                </div>
                {% endif %}
            </div>
        </div>
        {% else %}
        <div class="no-users">Нет активных пользователей</div>
        {% endfor %}
    </div>
</div>

<div class="modal-overlay" id="nickname-modal">
    <div class="modal-content">
        <div class="modal-header"><h3>✏️ Изменить никнейм</h3><button class="modal-close" onclick="closeNicknameModal()">✕</button></div>
        <div class="modal-body">
            <p>Пользователь: <strong id="modal-username"></strong></p>
            <form method="POST" id="nickname-form">
                <input type="text" name="nickname" id="modal-nickname-input" placeholder="Новый никнейм" maxlength="64" class="modal-input">
                <button type="submit" class="pill-btn pill-btn-primary" style="width: 100%; justify-content: center; margin-top: 10px;">💾 Сохранить</button>
            </form>
        </div>
    </div>
</div>

<div class="filter-panel" id="filter-panel">
    <div class="filter-panel-header"><h3>🎮 Фильтр</h3><button class="filter-close" id="filter-close">✕</button></div>
    <div class="filter-list">
        <div class="filter-search-section">
            <label style="font-size: 12px; color: gray; margin-bottom: 5px; display: block;">🔍 Поиск по никнейму или логину:</label>
            <form method="GET" action="{{ url_for('index', tag=current_filter or '') }}" id="search-form" style="display: flex; gap: 5px;">
                <input type="text" name="search" value="{{ search_query or '' }}" placeholder="Введите никнейм..." class="filter-search-input" id="search-input">
                <button type="submit" class="filter-search-btn">🔎</button>
                {% if search_query %}<a href="{{ url_for('index', tag=current_filter or '') }}" class="filter-clear-btn" title="Очистить поиск">✕</a>{% endif %}
            </form>
        </div>
        <div class="filter-divider"></div>
        <label style="font-size: 12px; color: gray; margin-bottom: 5px; display: block;">🎮 Фильтр по игре:</label>
        <a href="{{ url_for('index', search=search_query or '') }}" class="filter-item {% if not current_filter %}active{% endif %}"><span class="filter-name"> Все игроки</span></a>
        <a href="{{ url_for('index', tag='VALORANT', search=search_query or '') }}" class="filter-item {% if current_filter == 'VALORANT' %}active{% endif %}"><img src="{{ url_for('static', filename='logos/valorant.png') }}" class="filter-logo"><span class="filter-name">VALORANT</span></a>
        <a href="{{ url_for('index', tag='League of Legends', search=search_query or '') }}" class="filter-item {% if current_filter == 'League of Legends' %}active{% endif %}"><img src="{{ url_for('static', filename='logos/lol.png') }}" class="filter-logo"><span class="filter-name">League of Legends</span></a>
        <a href="{{ url_for('index', tag='STALCRAFT', search=search_query or '') }}" class="filter-item {% if current_filter == 'STALCRAFT' %}active{% endif %}"><img src="{{ url_for('static', filename='logos/stalcraft.png') }}" class="filter-logo"><span class="filter-name">STALCRAFT</span></a>
        <a href="{{ url_for('index', tag='Dota 2', search=search_query or '') }}" class="filter-item {% if current_filter == 'Dota 2' %}active{% endif %}"><img src="{{ url_for('static', filename='logos/dota2.png') }}" class="filter-logo"><span class="filter-name">Dota 2</span></a>
    </div>
</div>

<div class="theme-switcher" id="theme-switcher" title="Переключить тему"><div class="slider"></div></div>

<script>
document.addEventListener('DOMContentLoaded', function() {
    const themeSwitcher = document.getElementById('theme-switcher');
    const savedTheme = localStorage.getItem('theme') || 'light';
    document.body.setAttribute('data-theme', savedTheme);
    function switchBackground(theme) {
        const bgLight = document.querySelector('.bg-light');
        const bgDark = document.querySelector('.bg-dark');
        if (bgLight && bgDark) {
            if (theme === 'dark') { bgLight.classList.remove('active'); bgDark.classList.add('active'); }
            else { bgDark.classList.remove('active'); bgLight.classList.add('active'); }
        }
    }
    switchBackground(savedTheme);
    if(themeSwitcher) {
        themeSwitcher.addEventListener('click', function() {
            const current = document.body.getAttribute('data-theme');
            const next = current === 'light' ? 'dark' : 'light';
            document.body.setAttribute('data-theme', next);
            localStorage.setItem('theme', next);
            switchBackground(next);
            setTimeout(updateProfileButtonTheme, 50);
        });
    }
    function handleProfileBtnDown(btn) { btn.style.transform = 'scale(0.92)'; const isDark = document.body.getAttribute('data-theme') === 'dark'; btn.style.boxShadow = isDark ? '0 1px 3px rgba(0,0,0,0.8)' : '0 1px 3px rgba(0,0,0,0.2)'; }
    function handleProfileBtnUp(btn) { btn.style.transform = 'scale(1.03)'; const isDark = document.body.getAttribute('data-theme') === 'dark'; btn.style.boxShadow = isDark ? '0 6px 20px rgba(0,0,0,0.7)' : '0 6px 20px rgba(0,0,0,0.3)'; }
    function handleProfileBtnLeave(btn) { btn.style.transform = 'scale(1)'; const isDark = document.body.getAttribute('data-theme') === 'dark'; btn.style.boxShadow = isDark ? '0 4px 15px rgba(0,0,0,0.5)' : '0 4px 15px rgba(0,0,0,0.2)'; }
    window.handleProfileBtnDown = handleProfileBtnDown;
    window.handleProfileBtnUp = handleProfileBtnUp;
    window.handleProfileBtnLeave = handleProfileBtnLeave;
    function updateProfileButtonTheme() {
        const isDark = document.body.getAttribute('data-theme') === 'dark';
        const profileBtn = document.getElementById('profile-btn');
        if (profileBtn) {
            if (isDark) { profileBtn.style.background = 'linear-gradient(145deg, #2a2a2a, #1a1a1a)'; profileBtn.style.color = '#ecf0f1'; profileBtn.style.boxShadow = '0 4px 15px rgba(0,0,0,0.5), inset 0 2px 4px rgba(255,255,255,0.1)'; }
            else { profileBtn.style.background = 'linear-gradient(145deg, #e6e6e6, #ffffff)'; profileBtn.style.color = '#2c3e50'; profileBtn.style.boxShadow = '0 4px 15px rgba(0,0,0,0.2), inset 0 2px 4px rgba(255,255,255,0.8)'; }
        }
        const profileIconContainer = document.getElementById('profile-icon');
        if (profileIconContainer) {
            if (isDark) { profileIconContainer.style.boxShadow = '0 2px 8px rgba(155,89,182,0.6)'; profileIconContainer.style.background = 'linear-gradient(145deg, #9b59b6, #8e44ad)'; }
            else { profileIconContainer.style.boxShadow = '0 2px 8px rgba(52,152,219,0.4)'; profileIconContainer.style.background = 'linear-gradient(145deg, #3498db, #2980b9)'; }
        }
    }
    updateProfileButtonTheme();
    const ryuk = document.querySelector('.ryuk-bg');
    if (ryuk) {
        const randomSize = Math.floor(Math.random() * 300) + 200;
        const randomRotation = Math.floor(Math.random() * 90) - 45;
        const randomLeft = Math.floor(Math.random() * 70);
        const randomBottom = Math.floor(Math.random() * 50);
        ryuk.style.width = randomSize + 'px'; ryuk.style.left = randomLeft + '%'; ryuk.style.bottom = randomBottom + '%'; ryuk.style.transform = 'rotate(' + randomRotation + 'deg)';
        setTimeout(() => { ryuk.classList.add('visible'); }, 100);
    }
    const deleteAtInput = document.getElementById('delete_at');
    if (deleteAtInput) {
        const now = new Date(); now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
        const maxDateTime = now.toISOString().slice(0, 16);
        deleteAtInput.setAttribute('max', maxDateTime); deleteAtInput.value = maxDateTime;
    }
    const usersTrigger = document.getElementById('users-trigger');
    const usersPanel = document.getElementById('users-panel');
    const usersClose = document.getElementById('users-close');
    if (usersTrigger && usersPanel) {
        usersTrigger.addEventListener('click', function(e) { e.stopPropagation(); usersPanel.classList.add('active'); });
        if (usersClose) { usersClose.addEventListener('click', function() { usersPanel.classList.remove('active'); }); }
        document.addEventListener('click', function(event) { if (!usersPanel.contains(event.target) && !usersTrigger.contains(event.target)) { usersPanel.classList.remove('active'); } });
    }
    const filterTrigger = document.getElementById('filter-trigger');
    const filterPanel = document.getElementById('filter-panel');
    const filterClose = document.getElementById('filter-close');
    if (filterTrigger && filterPanel) {
        filterTrigger.addEventListener('click', function(e) { e.stopPropagation(); filterPanel.classList.add('active'); });
        if (filterClose) { filterClose.addEventListener('click', function() { filterPanel.classList.remove('active'); }); }
        document.addEventListener('click', function(event) { if (!filterPanel.contains(event.target) && !filterTrigger.contains(event.target)) { filterPanel.classList.remove('active'); } });
    }
    const viewBtns = document.querySelectorAll('.view-btn');
    const playersContainer = document.getElementById('players-container');
    const tableHeader = document.getElementById('table-header');
    const itemsCountSelect = document.getElementById('items-count');
    if (viewBtns.length > 0 && playersContainer) {
        viewBtns.forEach(btn => {
            btn.addEventListener('click', function() {
                viewBtns.forEach(b => b.classList.remove('active'));
                this.classList.add('active');
                const view = this.getAttribute('data-view');
                playersContainer.className = 'players-container view-' + view;
                if (tableHeader) { if (view === 'table') { tableHeader.classList.remove('hidden'); } else { tableHeader.classList.add('hidden'); } }
                localStorage.setItem('playersView', view);
            });
        });
        const savedView = localStorage.getItem('playersView');
        if (savedView) { const targetBtn = document.querySelector('.view-btn[data-view="' + savedView + '"]'); if (targetBtn) targetBtn.click(); }
    }
    if (itemsCountSelect && playersContainer) {
        const allPlayerCards = playersContainer.querySelectorAll('.player-card');
        function updateVisibleItems() {
            const count = parseInt(itemsCountSelect.value);
            let visibleCount = 0;
            allPlayerCards.forEach((card, index) => { if (count === 0 || index < count) { card.classList.remove('hidden'); visibleCount++; } else { card.classList.add('hidden'); } });
            let counter = document.getElementById('items-counter');
            if (!counter) { counter = document.createElement('div'); counter.id = 'items-counter'; counter.className = 'items-counter'; playersContainer.after(counter); }
            if (count === 0) { counter.textContent = 'Показано: ' + visibleCount + ' из ' + allPlayerCards.length; }
            else { counter.textContent = 'Показано: ' + visibleCount + ' из ' + allPlayerCards.length + ' (лимит: ' + count + ')'; }
        }
        itemsCountSelect.addEventListener('change', updateVisibleItems);
        updateVisibleItems();
        const savedCount = localStorage.getItem('playersCount');
        if (savedCount) { itemsCountSelect.value = savedCount; updateVisibleItems(); }
        itemsCountSelect.addEventListener('change', function() { localStorage.setItem('playersCount', this.value); });
    }
    const searchInput = document.getElementById('search-input');
    const searchForm = document.getElementById('search-form');
    let searchTimeout;
    if (searchInput && searchForm) {
        searchInput.addEventListener('input', function() {
            clearTimeout(searchTimeout);
            const query = this.value.trim();
            if (!query) { searchForm.submit(); return; }
            searchTimeout = setTimeout(() => { searchForm.submit(); }, 500);
        });
        searchInput.addEventListener('keypress', function(e) { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(searchTimeout); searchForm.submit(); } });
    }
});
window.openNicknameModal = function(userId, currentNickname, username) {
    const modal = document.getElementById('nickname-modal');
    const form = document.getElementById('nickname-form');
    const usernameEl = document.getElementById('modal-username');
    const nicknameInput = document.getElementById('modal-nickname-input');
    form.action = '/admin/set_nickname/' + userId;
    usernameEl.textContent = '@' + username;
    nicknameInput.value = currentNickname;
    modal.classList.add('active');
    nicknameInput.focus();
};
window.closeNicknameModal = function() { document.getElementById('nickname-modal').classList.remove('active'); };
const nicknameModal = document.getElementById('nickname-modal');
if (nicknameModal) { nicknameModal.addEventListener('click', function(e) { if (e.target === this) { closeNicknameModal(); } }); }
</script>
</body>
</html>
'''

# Создание таблиц базы данных
with app.app_context():
    db.create_all()

if __name__ == '__main__':
    Thread(target=auto_delete_expired_players, daemon=True).start()
    app.run(debug=True)