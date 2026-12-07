"""Досье контакта: сбор фактов из ленты activity и генерация ИИ-сводки.

Порт идей из hegai-crm (server/src/agents/lead-brief.ts):
  * источники — только «человеческие» события (kind != 'agent'), записи агента
    не являются доказательством;
  * каждый факт обязан иметь дословную цитату из источника, иначе выбрасывается
    (проверка кодом, не моделью);
  * url считается, только если агент его реально получил;
  * «не нашёл» — нормальный результат, не ошибка.

Отличие от hegai-crm: там агент — внешний ([CC] + cron), здесь ИИ вызывается
внутри CRM через LiteLLM. Поэтому fence и safe-fetch из hegai не переносим —
внешнего текста, кроме сообщений клиента, мы не обрабатываем.
"""
import json
import logging

from ground import ground_claims, quote_in_sources

logger = logging.getLogger("crm.dossier")

# Виды событий, из которых собираются факты. 'agent' исключён намеренно:
# запись агента — это пересказ, а не первоисточник.
HUMAN_KINDS = ("note", "call", "meeting", "email", "telegram", "stage_change", "task_done")

DOSSIER_SYSTEM = """Ты — аналитик CRM. Собираешь досье по клиенту на основе ТОЛЬКО переданных источников.

Правила:
1. Каждый факт должен сопровождаться цитатой — точной фразой из источника (поле quote).
   Если подходящей цитаты нет — факт не включай.
2. Не выдумывай: нет цитаты — нет факта.
3. Категории фактов: потребность, бюджет, сроки, возражения, контакты, договорённости.
4. Пиши по-русски, кратко, по делу.

Формат ответа — строго JSON:
{
  "summary": "2-4 предложения о клиенте",
  "facts": [
    {"category": "потребность", "text": "что выяснили", "quote": "точная цитата из источника"}
  ],
  "open_questions": ["что осталось неясным"]
}"""


def _row(r):
    if r is None:
        return {}
    if isinstance(r, dict):
        return r
    try:
        return dict(r)
    except Exception:
        return {}


def collect_sources(conn, client_id: int, limit: int = 60) -> list:
    """Человеческие события клиента — источник для досье."""
    rows = conn.execute(
        f"""SELECT id, kind, title, body, created_at FROM activity
            WHERE client_id = ? AND kind IN ({','.join('?' * len(HUMAN_KINDS))})
            ORDER BY created_at DESC LIMIT ?""",
        (client_id, *HUMAN_KINDS, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = _row(r)
        out.append({
            "id": d.get("id"),
            "kind": d.get("kind"),
            "date": d.get("created_at"),
            "text": f"[{d.get('created_at')}] {d.get('title', '')} {d.get('body', '')}".strip(),
        })
    return out


def build_prompt(sources: list, client: dict) -> str:
    lines = []
    lines.append(f"Клиент: {client.get('name') or 'без имени'}")
    for k, label in (("telegram_nick", "Telegram"), ("phone", "Телефон"), ("age", "Возраст"), ("comment", "Комментарий")):
        v = client.get(k)
        if v:
            lines.append(f"{label}: {v}")
    lines.append("")
    lines.append("ИСТОЧНИКИ (события из CRM):")
    if not sources:
        lines.append("(пусто — событий нет)")
    for i, s in enumerate(sources, 1):
        lines.append(f"[{i}] {s['text']}")
    lines.append("")
    lines.append("Собери досье. Каждый факт — с дословной цитатой из источников.")
    return "\n".join(lines)


def parse_dossier(raw: str) -> dict:
    """Достаём JSON из ответа модели: иногда она оборачивает его в ```json ... ```."""
    if not raw:
        return {"summary": "", "facts": [], "open_questions": []}
    s = raw.strip()
    if s.startswith("```"):
        parts = s.split("```")
        s = parts[1] if len(parts) >= 2 else s
        if s.lower().startswith("json"):
            s = s[4:]
    s = s.strip()
    start = s.find("{")
    if start == -1:
        return {"summary": "", "facts": [], "open_questions": []}
    depth, end = 0, -1
    in_str, esc = False, False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end == -1:
        return {"summary": "", "facts": [], "open_questions": []}
    try:
        data = json.loads(s[start:end])
    except Exception as ex:
        logger.warning("dossier JSON parse failed: %s", ex)
        return {"summary": "", "facts": [], "open_questions": []}
    return {
        "summary": data.get("summary") or "",
        "facts": data.get("facts") or [],
        "open_questions": data.get("open_questions") or [],
    }


def verify(dossier: dict, sources: list) -> tuple:
    """Проверяем факты цитатами. Возвращает (verified_facts, dropped_count)."""
    src_texts = [s["text"] for s in sources]
    kept, dropped = ground_claims(dossier.get("facts") or [], src_texts)
    # цитата обязана быть, а не просто факт
    kept = [f for f in kept if (f.get("quote") or "").strip()]
    return kept, dropped


def render_dossier(dossier: dict, verified: list, dropped: int) -> str:
    """Итоговый текст для показа человеку: подтверждённое — есть, остальное — нет."""
    out = []
    if dossier.get("summary"):
        out.append(dossier["summary"].strip())
    if verified:
        out.append("")
        out.append("Факты (только подтверждённые цитатами):")
        for f in verified:
            cat = (f.get("category") or "").strip()
            text = (f.get("text") or "").strip()
            quote = (f.get("quote") or "").strip()
            out.append(f"• {cat}: {text}" + (f'  «{quote}»' if quote else ""))
    if dossier.get("open_questions"):
        out.append("")
        out.append("Непонятно:")
        for q in dossier["open_questions"]:
            out.append(f"— {q}")
    if dropped:
        out.append("")
        out.append(f"(не показано {dropped} неподтверждённых утверждений)")
    return "\n".join(out).strip()


if __name__ == "__main__":
    srcs = [{"text": "[2026-11-01] Клиент: Мне 34, живу в Москве, хочу разобраться с прокрастинацией."}]
    d = parse_dossier('''```json
    {"summary": "Хочет разобраться с прокрастинацией.",
     "facts": [{"category":"потребность","text":"Прокрастинация","quote":"хочу разобраться с прокрастинацией"},
               {"category":"бюджет","text":"Бюджет 500к","quote":"бюджет 500 тысяч"}],
     "open_questions": ["сколько готова заплатить"]}
    ```''')
    assert d["summary"].startswith("Хочет"), d
    kept, dropped = verify(d, srcs)
    assert len(kept) == 1 and dropped == 1, (kept, dropped)
    txt = render_dossier(d, kept, dropped)
    assert "не показано 1" in txt
    print("dossier OK")
