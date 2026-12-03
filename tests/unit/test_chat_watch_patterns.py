"""Шаблоны подозрительных имён и их проверка в Python."""

import re

import pytest
from app.services.chat_watch_service import (
    DEFAULT_NAME_PATTERNS,
    author_display_name,
    is_suspicious_name,
    matching_pattern,
)


@pytest.mark.parametrize(
    ("first", "last", "username"),
    [
        ("Ищу курьера", None, None),
        ("ИЩУ", "АДМИНА", None),
        ("Нужны", "курьеры", None),
        ("Требуется сотрудник", None, "shop"),
        ("Кладмен", None, None),
        ("Работа", "закладки", None),
        ("Требуются", "минёры", None),
        ("Ищу склад", None, None),
    ],
)
def test_suspicious_names_match(first, last, username):
    assert is_suspicious_name(first, last, username, DEFAULT_NAME_PATTERNS) is True


@pytest.mark.parametrize(
    ("first", "last", "username"),
    [
        ("Иван", "Петров", "ivan"),
        ("Ищу", None, None),
        ("Курьер", "Доставка", None),
        (None, None, None),
        ("Админ", None, None),
    ],
)
def test_ordinary_names_do_not_match(first, last, username):
    assert is_suspicious_name(first, last, username, DEFAULT_NAME_PATTERNS) is False


def test_default_patterns_compile_in_python():
    for pattern in DEFAULT_NAME_PATTERNS:
        re.compile(pattern, re.IGNORECASE)
    assert len(DEFAULT_NAME_PATTERNS) == 3


def test_custom_patterns_are_used():
    assert is_suspicious_name("Продам гараж", None, None, ("продам",)) is True
    assert is_suspicious_name("Ищу курьера", None, None, ("продам",)) is False
    assert is_suspicious_name("Ищу курьера", None, None, ()) is False


def test_matching_pattern_returns_first_match():
    patterns = ("продам", "кладмен", "клад")
    assert matching_pattern("Кладмен", None, None, patterns) == "кладмен"
    assert matching_pattern("Иван", None, None, patterns) is None


def test_author_display_name():
    assert author_display_name("Ищу", "курьера", "shop", 42) == "Ищу курьера @shop (id 42)"
    assert author_display_name(None, None, None, 42) == "id 42"
