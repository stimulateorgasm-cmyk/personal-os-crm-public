"""Grounding: факт от ИИ считается подтверждённым, только если его цитата
дословно встречается в источнике. Порт идеи из hegai-crm (server/src/agents/ground.ts).
Без этого Мира может «вспомнить» то, чего клиент не говорил.
"""
import re
import unicodedata

MIN_QUOTE = 8  # цитаты короче 8 символов не проверяем — слишком много ложных совпадений


def normalize_text(s: str) -> str:
    """Приводим текст к сравнимому виду: регистр, ё, кавычки, тире, пробелы."""
    s = unicodedata.normalize("NFKC", s or "")
    s = s.lower()
    s = s.replace("ё", "е")
    s = re.sub(r"[«»„“”\"‟]", '"', s)
    s = re.sub(r"[’‘`']", "'", s)
    s = re.sub(r"[–—−]", "-", s)
    s = s.replace("…", "...")
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def quote_in_sources(quote: str, sources) -> bool:
    """True, если нормализованная цитата (>= MIN_QUOTE) целиком есть в одном из источников."""
    q = normalize_text(quote).strip(".… ")
    if len(q) < MIN_QUOTE:
        return False
    for src in sources or []:
        if q in normalize_text(src):
            return True
    return False


def trim_url(u: str) -> str:
    return (u or "").strip().rstrip("/").split("#")[0]


def url_was_given(url: str, given) -> bool:
    """URL цитируем только если агент его реально получал (защита от выдуманных ссылок)."""
    u = trim_url(url)
    if not u:
        return False
    for g in given or []:
        if trim_url(g) == u:
            return True
    return False


def ground_claims(claims: list, sources: list) -> tuple:
    """Оставляет только подтверждённые факты. Возвращает (kept, dropped_count).
    claims — список dict с ключом 'quote'."""
    kept = [c for c in (claims or []) if quote_in_sources(c.get("quote", ""), sources)]
    return kept, len(claims or []) - len(kept)


if __name__ == "__main__":
    src = [
        "Клиент: Мне 34, живу в Москве. Хочу разобраться с прокрастинацией.",
        "note 2026-11-01: купила курс «Терапия оргазмом», оплата 12 900",
    ]
    # подтверждённая цитата
    assert quote_in_sources("Хочу разобраться с прокрастинацией.", src)
    # регистр и ё не мешают
    assert quote_in_sources("КУПИЛА КУРС «Терапия оргазмом»", src)
    # короткая цитата — не доказательство
    assert not quote_in_sources("Мне 34", src)
    # выдуманная — отбрасывается
    assert not quote_in_sources("хочет переехать в Питер", src)
    # url
    assert url_was_given("https://t.me/x/", ["https://t.me/x"])
    assert not url_was_given("https://fake.example", ["https://t.me/x"])
    kept, dropped = ground_claims(
        [{"quote": "хочу разобраться с прокрастинацией"}, {"quote": "хочет переехать"}], src)
    assert len(kept) == 1 and dropped == 1
    print("ground OK")
