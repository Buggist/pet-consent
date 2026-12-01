"""Geometry and annotation maths for the screenshot overlay."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QImage

from app.shot import geometry
from app.shot.annotate import Annotation, render_annotations


def test_normalize_rect_works_in_any_direction():
    assert geometry.normalize_rect(QPoint(10, 20), QPoint(40, 60)) == QRect(10, 20, 31, 41)
    assert geometry.normalize_rect(QPoint(40, 60), QPoint(10, 20)) == QRect(10, 20, 31, 41)
    assert geometry.normalize_rect(QPoint(5, 5), QPoint(5, 5)) == QRect(5, 5, 1, 1)


def test_clamp_rect_keeps_selection_inside_the_screen():
    bounds = QRect(0, 0, 100, 100)
    assert geometry.clamp_rect(QRect(-20, -20, 50, 50), bounds) == QRect(0, 0, 30, 30)
    assert geometry.clamp_rect(QRect(80, 80, 50, 50), bounds) == QRect(80, 80, 20, 20)


def test_clamp_rect_never_returns_empty():
    bounds = QRect(0, 0, 100, 100)
    out = geometry.clamp_rect(QRect(500, 500, 10, 10), bounds)
    assert not out.isEmpty()
    assert bounds.contains(out)


def test_nudge_rect_stops_at_edges():
    bounds = QRect(0, 0, 100, 100)
    sel = QRect(0, 0, 20, 20)
    assert geometry.nudge_rect(sel, -5, 0, bounds) == QRect(0, 0, 20, 20)
    assert geometry.nudge_rect(sel, 200, 200, bounds) == QRect(80, 80, 20, 20)


def test_tiny_selection_detection():
    assert geometry.is_tiny(QRect(0, 0, 3, 40))
    assert not geometry.is_tiny(QRect(0, 0, 40, 40))


def test_annotations_are_baked_into_the_image():
    image = QImage(120, 90, QImage.Format_RGB32)
    image.fill(0)
    annotations = [Annotation("rect", QPoint(10, 10), QPoint(60, 50))]
    out = render_annotations(image, annotations, QPoint(0, 0), dpr=2.0)
    # The painter is scaled, not the image: coordinates land at 2x density.
    assert out.width() == 120 and out.height() == 90
    reds = 0
    for x in range(out.width()):
        for y in range(out.height()):
            c = out.pixelColor(x, y)
            if c.red() > 180 and c.green() < 120:
                reds += 1
    assert reds > 20
    assert out.pixelColor(30, 21).red() > 180  # top edge of the scaled rect


def test_number_annotation_uses_its_number():
    image = QImage(80, 80, QImage.Format_RGB32)
    image.fill(0)
    out = render_annotations(
        image, [Annotation("number", QPoint(20, 20), QPoint(40, 40), 3)], QPoint(0, 0), 1.0
    )
    assert out.width() == 80
    white = sum(
        1
        for x in range(out.width())
        for y in range(out.height())
        if out.pixelColor(x, y).lightness() > 220
    )
    assert white > 5
