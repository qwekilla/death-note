from app import app, db
import sqlite3
import os

with app.app_context():
    possible_paths = ['instance/players_db.sqlite', 'players_db.sqlite']
    db_path = None
    for path in possible_paths:
        if os.path.exists(path):
            db_path = path
            break

    if not db_path:
        print('❌ База не найдена. Запустите python app.py')
    else:
        print(f' Найдена база: {db_path}')
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute("PRAGMA table_info(user)")
        user_columns = [row[1] for row in cursor.fetchall()]

        for col, default in [('status_message', '""'), ('status', '"online"'), ('nickname', 'NULL'),
                             ('banner', 'NULL'), ('is_admin', '0'), ('can_add_players', '1')]:
            if col not in user_columns:
                cursor.execute(
                    f'ALTER TABLE user ADD COLUMN {col} {"VARCHAR(200) DEFAULT " + default if col == "status_message" else "VARCHAR(64)" if col == "nickname" else "VARCHAR(128)" if col == "banner" else "VARCHAR(20)" if col == "status" else "BOOLEAN DEFAULT " + default}')
                print(f'✅ Поле {col} добавлено в user')

        cursor.execute("PRAGMA table_info(player)")
        player_columns = [row[1] for row in cursor.fetchall()]
        if 'comment' not in player_columns:
            cursor.execute('ALTER TABLE player ADD COLUMN comment VARCHAR(500)')
            print('✅ Поле comment добавлено в player')

        cursor.execute("UPDATE user SET is_admin = 1 WHERE username = 'qwekilla'")
        if cursor.rowcount > 0:
            print('👑 Пользователь qwekilla стал администратором!')

        conn.commit()
        conn.close()
        print('🎉 Готово! Запустите: python app.py')