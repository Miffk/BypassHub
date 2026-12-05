"""Английский язык: словарь webui/en.js, переключатель в Настройках, меню трея."""
import json
import re

import pytest

from bypasshub import i18n
from bypasshub.core import Core
from bypasshub.paths import Paths
from bypasshub.webapp.controller import NAV, WebApp

CYR = re.compile("[А-Яа-яЁё]")


@pytest.fixture
def app(tmp_path):
    a = WebApp(Core(Paths(tmp_path / "data")))
    a.run = lambda *x, **k: True
    yield a
    i18n.set_lang("ru")


def test_dictionary_is_valid():
    d = i18n._load()
    assert len(d) > 800
    for ru, en in d.items():
        assert CYR.search(ru), ru
        assert en.strip() and not CYR.search(en.replace("Русский", "").replace(".рф", "")), (ru, en)


def test_menu_and_page_titles_translated(app):
    d = i18n._load()
    for key, title, _ in NAV:
        assert title in d or not CYR.search(title), title
        page = app.poll(key).get("page")
        if page:
            assert page["title"] in d or not CYR.search(page["title"]), page["title"]


def test_language_switch(app):
    assert app.boot()["lang"] == "ru"
    page = app.poll("settings")["page"]
    seg = page["blocks"][0]["items"][0]
    assert seg["id"] == "app.lang" and seg["value"] == "Русский"
    res = app.act("settings", "app.lang", "English")
    assert res["lang"] == "en" and app.core.settings.get("app", "lang") == "en"
    assert app.boot()["lang"] == "en"
    assert i18n.tr("Выход") == "Exit" and i18n.tr("Профиль") == "Profile"
    assert app.act("settings", "app.lang", "Русский")["lang"] == "ru"
    assert i18n.tr("Выход") == "Выход"
    json.dumps(res, ensure_ascii=False)
