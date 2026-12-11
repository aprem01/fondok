"""QA round 6 review (F5) — nothing on a deck slide runs under the readiness footer.

The footer every slide carries sits at ``FOOTER_TOP_IN`` (7.08in). The Sources &
Uses capital-stack box used to span 6.2in to 7.1in, crossing it. Locked here: the
box ends above the footer, its two text boxes end inside the box, and on every
slide no content shape (the full-bleed title background excepted) reaches the
footer's top edge.

Pure export tests — the Kimpton fixture payload, no DB, no LLM.
"""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.util import Inches

from app.export.presentation import (
    CAPITAL_STACK_BOX_BOTTOM_IN,
    CAPITAL_STACK_BOX_HEIGHT_IN,
    CAPITAL_STACK_BOX_TOP_IN,
    FOOTER_TOP_IN,
    build_pptx,
)
from tests.fixtures.kimpton_export_payload import kimpton_deal, kimpton_memo, kimpton_model

EMU_PER_IN = 914400


def _inches(emu: int) -> float:
    return round(emu / EMU_PER_IN, 4)


def _deck(tmp_path: Path):
    return Presentation(str(build_pptx(kimpton_deal(), kimpton_model(), kimpton_memo(), tmp_path / "d.pptx")))


def _footer_of(slide):
    """The one readiness footer; python-pptx hands out a fresh proxy per
    iteration, so callers compare ``shape_id``, never identity."""
    footers = [sh for sh in slide.shapes if sh.has_text_frame and "Readiness:" in sh.text_frame.text]
    assert len(footers) == 1, [sh.text_frame.text for sh in footers]
    return footers[0]


def test_constants_pin_the_box_above_the_footer() -> None:
    assert FOOTER_TOP_IN == 7.08
    assert CAPITAL_STACK_BOX_HEIGHT_IN <= 0.85
    assert abs(CAPITAL_STACK_BOX_BOTTOM_IN - (CAPITAL_STACK_BOX_TOP_IN + CAPITAL_STACK_BOX_HEIGHT_IN)) < 1e-9
    assert CAPITAL_STACK_BOX_BOTTOM_IN < FOOTER_TOP_IN


def test_sources_uses_capital_stack_box_ends_above_the_footer(tmp_path: Path) -> None:
    prs = _deck(tmp_path)
    slide = prs.slides[4]  # 5. Sources & Uses · Capital Stack
    footer = _footer_of(slide)
    assert _inches(footer.top) == FOOTER_TOP_IN
    boxes = [
        sh for sh in slide.shapes
        if sh.top == Inches(CAPITAL_STACK_BOX_TOP_IN) and sh.height == Inches(CAPITAL_STACK_BOX_HEIGHT_IN)
    ]
    assert len(boxes) == 1, "exactly one capital-stack box at the pinned geometry"
    box = boxes[0]
    box_bottom = _inches(box.top + box.height)
    assert box_bottom == CAPITAL_STACK_BOX_BOTTOM_IN
    assert box_bottom < _inches(footer.top), (box_bottom, _inches(footer.top))
    # The box's own text ends inside the box.
    inner = [
        sh for sh in slide.shapes
        if sh.has_text_frame
        and sh.shape_id != footer.shape_id
        and sh.top >= box.top
        and sh.top < box.top + box.height
    ]
    assert any("CAPITAL STACK" in sh.text_frame.text for sh in inner)
    assert any("LTC" in sh.text_frame.text for sh in inner)
    for sh in inner:
        assert _inches(sh.top + sh.height) <= box_bottom, sh.text_frame.text


def test_no_slide_content_reaches_the_footer(tmp_path: Path) -> None:
    prs = _deck(tmp_path)
    slide_h = prs.slide_height
    for i, slide in enumerate(prs.slides):
        footer = _footer_of(slide)
        assert _inches(footer.top) == FOOTER_TOP_IN, i
        for sh in slide.shapes:
            if sh.shape_id == footer.shape_id:
                continue
            if sh.top == 0 and sh.height == slide_h:
                continue  # the title slide's full-bleed background
            assert sh.top + sh.height <= footer.top, (i, getattr(sh, "name", ""), _inches(sh.top + sh.height))


def test_title_slide_caption_sits_above_the_footer_with_a_gap(tmp_path: Path) -> None:
    prs = _deck(tmp_path)
    slide = prs.slides[0]
    footer = _footer_of(slide)
    captions = [sh for sh in slide.shapes if sh.has_text_frame and "Investment Committee Memo  ·" in sh.text_frame.text]
    assert len(captions) == 1
    cap = captions[0]
    assert _inches(cap.top + cap.height) <= _inches(footer.top) - 0.05
