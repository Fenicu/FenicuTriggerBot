"""Шаблоны подозрительных имён (SUSPICIOUS_NAME_PATTERNS) и их проверка в Python."""

import re

import pytest
from app.core.config import Settings, settings
from app.services.chat_watch_service import author_display_name, is_suspicious_name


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
    assert is_suspicious_name(first, last, username) is True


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
    assert is_suspicious_name(first, last, username) is False


def test_default_patterns_compile_in_python():
    for pattern in Settings.model_fields["SUSPICIOUS_NAME_PATTERNS"].default_factory():
        re.compile(pattern, re.IGNORECASE)
    assert len(settings.SUSPICIOUS_NAME_PATTERNS) == 3


def test_custom_patterns_are_used(monkeypatch):
    monkeypatch.setattr(settings, "SUSPICIOUS_NAME_PATTERNS", ["продам"])
    assert is_suspicious_name("Продам гараж", None, None) is True
    assert is_suspicious_name("Ищу курьера", None, None) is False


def test_author_display_name():
    assert author_display_name("Ищу", "курьера", "shop", 42) == "Ищу курьера @shop (id 42)"
    assert author_display_name(None, None, None, 42) == "id 42"
