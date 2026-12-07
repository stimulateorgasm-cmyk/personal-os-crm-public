"""Разовое заполнение ленты activity из существующих таблиц CRM.

Лента появилась после того, как в базе уже накопилось 5000+ контактов и вся их
история. Этот скрипт переносит её раз из telegram_messages / notes / tasks /
deals / test_results в activity, чтобы досье можно было собрать сразу.

Запуск: python3 backfill_activity.py [--dry-run]
"""
import os
import sys
import time
import uuid

import psycopg2
import psycopg2.extras

DSN = os.environ.get(
    "DATABASE_URL", "postgresql://personal_os:personal_os_pg@postgres:5432/personal_os"
)

# Порядок не важен — каждая вставка идемпотентна по dedupe_key
SOURCES = [
    # (kind, title_sql, body_sql, dedupe_prefix, table)
    ("telegram", "Сообщение ({sender})", "text", "tg", "telegram_messages"),
    ("note", "Заметка", "text", "note", "notes"),
    ("task", "Задача создана", "title", "task", "tasks"),
    ("deal", "Сделка", "title", "deal", "deals"),
    ("test", "Тест", "diagnosis", "test", "test_results"),
]


def main():
    dry = "--dry-run" in sys.argv
    conn = psycopg2.connect(DSN)
    conn.autocommit = False
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    total = 0
    for kind, title_expr, body_col, prefix, table in SOURCES:
        # sender_type → человеческое имя
        if table == "telegram_messages":
            title_expr = ("CASE sender_type WHEN 'client' THEN 'Сообщение (Клиент)' "
                          "WHEN 'personal' THEN 'Сообщение (Антон)' "
                          "WHEN 'assistant' THEN 'Сообщение (Ассистент)' "
                          "ELSE 'Сообщение' END")
            extra_where = "WHERE client_id IS NOT NULL AND COALESCE(text,'') <> ''"
        elif table == "tasks":
            extra_where = "WHERE client_id IS NOT NULL AND COALESCE(title,'') <> ''"
        elif table == "deals":
            extra_where = "WHERE client_id IS NOT NULL AND COALESCE(title,'') <> ''"
        elif table == "test_results":
            extra_where = "WHERE client_id IS NOT NULL"
        else:
            extra_where = "WHERE client_id IS NOT NULL AND COALESCE(text,'') <> ''"

        sql = f"""
            INSERT INTO activity (client_id, kind, title, body, details, author, dedupe_key, created_at)
            SELECT client_id, %s, {title_expr}, {body_col},
                   '{{}}'::jsonb, %s, %s || ':' || id::text, created_at
            FROM {table} t
            {extra_where}
            ON CONFLICT (dedupe_key) WHERE dedupe_key IS NOT NULL DO NOTHING
        """
        params = (kind, prefix, prefix)
        if dry:
            cur.execute(sql.replace("INSERT INTO activity", "SELECT 1"), params)
        else:
            cur.execute(sql, params)
        n = cur.rowcount
        total += max(n, 0)
        print(f"{table}: {n}", flush=True)
        if not dry:
            conn.commit()

    if not dry:
        conn.commit()
    cur.execute("SELECT count(*) AS c FROM activity")
    c = cur.fetchone()["c"]
    print(f"total inserted: {total}; activity now: {c}")
    conn.close()


if __name__ == "__main__":
    t0 = time.time()
    main()
    print(f"took {time.time() - t0:.1f}s")
