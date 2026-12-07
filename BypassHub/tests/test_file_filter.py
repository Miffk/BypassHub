"""Фильтры окна выбора файла: pywebview отвергает описание с «/» и другими знаками — окно не открывается."""
import re
from pathlib import Path

import pytest

from bypasshub import i18n
from bypasshub.webapp.window import file_filter

# то же правило, что в webview.util.parse_file_type (pywebview 6.2.1)
PYWEBVIEW = r'^([\w ]+)\((\*(?:\.(?:\w+|\*))*(?:;\*(?:\.(?:\w+|\*))*)*)\)$'
SRC = Path(__file__).resolve().parent.parent / "bypasshub"
FILTERS = sorted({m for f in SRC.rglob("*.py") for m in re.findall(r'"([^"\n]*\(\*\.[^"\n]*\))"', f.read_text("utf-8"))})


@pytest.mark.parametrize("lang", ["ru", "en"])
def test_all_filters_accepted_by_pywebview(lang):
    assert len(FILTERS) >= 4, FILTERS
    i18n.set_lang(lang)
    try:
        for text in FILTERS:
            assert re.search(PYWEBVIEW, file_filter(text)), (text, file_filter(text))
    finally:
        i18n.set_lang("ru")


def test_bad_description_is_cleaned():
    assert file_filter("Конфиг AmneziaWG / WireGuard (*.conf)") == "Конфиг AmneziaWG WireGuard (*.conf)"
    assert file_filter("Ключи (*.conf; *.txt)") == "Ключи (*.conf;*.txt)"
