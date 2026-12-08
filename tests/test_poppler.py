"""Intérpretes de la salida de Poppler."""

from __future__ import annotations

import pytest

from bookforge.core.errors import PdfDamagedError
from bookforge.core.pdf.poppler import (
    parse_pdfimages_list,
    parse_pdfinfo,
    parse_pdftohtml_xml,
)
from factories import FIXTURES


def test_parse_pdfinfo() -> None:
    info = parse_pdfinfo((FIXTURES / "pdfinfo_word.txt").read_text(encoding="utf-8"))
    assert info.pages == 312
    assert info.title == "Microsoft Word - El ingenioso hidalgo.docx"
    assert info.author == "Miguel de Cervantes"
    assert not info.encrypted
    assert info.permissions is None
    assert info.page_width == pytest.approx(595.32)
    assert info.page_height == pytest.approx(841.92)
    assert info.pdf_version == "1.7"


def test_parse_pdfinfo_encrypted() -> None:
    info = parse_pdfinfo((FIXTURES / "pdfinfo_encrypted.txt").read_text(encoding="utf-8"))
    assert info.encrypted
    assert info.permissions is not None
    assert "copy:no" in info.permissions
    assert info.page_width == 842 and info.page_height == 595


def test_parse_pdfinfo_without_pages_is_damaged() -> None:
    with pytest.raises(PdfDamagedError):
        parse_pdfinfo("Syntax Error: Couldn't find trailer dictionary\n")


def test_parse_pdfimages_list() -> None:
    entries = parse_pdfimages_list((FIXTURES / "pdfimages_list.txt").read_text(encoding="utf-8"))
    assert [entry.page for entry in entries] == [1, 2, 2, 3, 4]
    assert [entry.kind for entry in entries] == ["image", "image", "smask", "image", "image"]
    first = entries[0]
    assert (first.width, first.height, first.x_ppi, first.y_ppi) == (1240, 1754, 150, 150)
    # 1240 px a 150 ppi = 595,2 pt; 1754 px = 841,92 pt: cubre una página A4.
    assert first.area_pt2 == pytest.approx(595.2 * 841.92)
    inline = entries[-1]
    assert (inline.x_ppi, inline.y_ppi) == (72, 72)


def test_parse_pdfimages_list_ignores_garbage() -> None:
    assert parse_pdfimages_list("") == []
    assert parse_pdfimages_list("page num\n----\nbasura\n") == []


def test_parse_pdftohtml_xml_pages_and_fonts() -> None:
    xml = (FIXTURES / "pdftohtml_visible.xml").read_text(encoding="utf-8")
    document = parse_pdftohtml_xml(xml)
    assert [page.number for page in document.pages] == [1, 2, 3]
    first = document.pages[0]
    assert first.width == 595 and first.height == 842
    assert first.lines[0].text == "Capítulo primero"
    assert first.lines[0].font_size == 28
    assert first.lines[1].font_size == 12
    assert "galgo corredor & otras cosas." in first.text
    # La fuente 1 se definió en la página 1 y se usa también en la 2.
    assert document.pages[1].lines[1].font_size == 12
    assert document.pages[2].chars == 0
    assert document.page(2) is document.pages[1]
    assert document.page(9) is None


def test_parse_pdftohtml_xml_outline_levels() -> None:
    xml = (FIXTURES / "pdftohtml_visible.xml").read_text(encoding="utf-8")
    outline = parse_pdftohtml_xml(xml).outline
    assert [(item.title, item.page, item.level) for item in outline] == [
        ("Capítulo primero", 1, 1),
        ("La aldea & el hidalgo", 1, 2),
        ("Capítulo segundo", 2, 1),
    ]


def test_parse_pdftohtml_xml_tolerates_control_characters() -> None:
    xml = (
        '<pdf2xml><page number="1" width="100" height="100">'
        '<text font="0">Hola\x01 mundo&nbsp;cruel</text></page></pdf2xml>'
    )
    document = parse_pdftohtml_xml(xml)
    assert document.pages[0].text == "Hola mundo cruel"
    assert document.outline == []
