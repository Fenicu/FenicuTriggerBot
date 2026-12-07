"""Шаблоны подозрительных имён: движок проверки только Postgres."""

from app.services.chat_watch_service import (
    DEFAULT_NAME_PATTERNS,
    author_display_name,
    name_text,
)


def test_default_patterns_are_three_non_empty_strings():
    assert len(DEFAULT_NAME_PATTERNS) == 3
    assert all(isinstance(p, str) and p.strip() for p in DEFAULT_NAME_PATTERNS)


def test_name_text_joins_only_present_parts():
    assert name_text("Ищу", "курьера", "shop") == "Ищу курьера shop"
    assert name_text("Ищу", None, None) == "Ищу"
    assert name_text(None, None, None) == ""


def test_author_display_name():
    assert author_display_name("Ищу", "курьера", "shop", 42) == "Ищу курьера @shop (id 42)"
    assert author_display_name(None, None, None, 42) == "id 42"
