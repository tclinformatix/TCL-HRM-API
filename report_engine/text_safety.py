"""
Make arbitrary text safe to hand to ReportLab.

Two independent hazards, both of which fail *silently* and so corrupt a report
without anyone noticing:

1. **Glyph coverage.** A font can only draw the characters it has glyphs for.
   ReportLab's built-in Type 1 fonts (Helvetica et al.) use WinAnsiEncoding,
   whose repertoire is effectively cp1252; anything outside it is dropped — it
   does not raise, it does not render a box, it simply is not there. That is how
   ``Opening + Receipts − Issues`` (U+2212 MINUS SIGN) prints as
   ``Opening + Receipts  Issues``, quietly inverting the meaning of a formula
   printed on a financial report.

2. **Markup.** A ``Paragraph`` parses its text as mini-HTML, so a bare ``&`` in a
   company or employee name ("Rahman & Sons") raises a parse error mid-render.

HRM differs from ERP here in one way that matters enormously: **employee names
are Bangla**. Filtering everything down to cp1252 — which is what the ERP copy
of this module does, because every ERP report is Latin-only — would blank out
half the names on a payroll report. So the glyph filter is *font-aware*: text
that will be drawn in the registered Unicode font (Kalpurush, ``BanglaFont``) is
checked against that font's real cmap, and only text headed for a built-in font
falls back to the cp1252 repertoire.

Every string that reaches a ReportLab flowable in the report engine — cell
values, section headers, info-block keys and values, the document sub-header,
notes — goes through :func:`pdf_safe` or :func:`escape_markup`.
"""

import os
import unicodedata

from django.conf import settings
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

#: Name the rest of the engine uses for the Bangla-capable TrueType face. This
#: matches the name the legacy payroll reports already register, so registering
#: it here is idempotent with them regardless of which imports first.
UNICODE_FONT = 'BanglaFont'

#: ``settings.BASE_DIR`` is how the rest of the codebase locates this font, but
#: it is only defined by the concrete settings modules (``settings.dev`` et al.)
#: — walking up from this file works regardless of which one is loaded.
_REPO_ROOT = getattr(settings, 'BASE_DIR', None) or os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))
UNICODE_FONT_PATH = os.path.join(str(_REPO_ROOT), 'utils', 'fonts', 'Kalpurush.ttf')

#: Characters WinAnsi cannot encode that carry meaning worth preserving.
#: Only non-cp1252 characters belong here — en/em dash, curly quotes, bullet,
#: ellipsis, ±, ×, ÷, ° and € are all encodable and must be left alone.
#: Note that several of these (arrows, ticks, bullets) are missing from
#: Kalpurush too, so the table earns its keep on the Unicode path as well.
SUBSTITUTIONS = {
    # Dashes and slashes that look like ASCII but are not
    '−': '-',      # MINUS SIGN
    '‐': '-',      # HYPHEN
    '‑': '-',      # NON-BREAKING HYPHEN
    '‒': '-',      # FIGURE DASH
    '⁃': '-',      # HYPHEN BULLET
    '⁄': '/',      # FRACTION SLASH
    '∕': '/',      # DIVISION SLASH
    # Spacing
    ' ': ' ',      # NO-BREAK SPACE (encodable, but breaks layout badly)
    ' ': ' ',      # FIGURE SPACE
    ' ': ' ',      # THIN SPACE
    ' ': ' ',      # HAIR SPACE
    ' ': ' ',      # NARROW NO-BREAK SPACE
    '​': '',       # ZERO WIDTH SPACE
    '⁠': '',       # WORD JOINER
    '﻿': '',       # ZERO WIDTH NO-BREAK SPACE / BOM
    # Comparison and arithmetic, common in report notes
    '≤': '<=',
    '≥': '>=',
    '≠': '!=',
    '≈': '~',
    '≡': '=',
    '√': 'sqrt',
    '∑': 'Sum',
    'Δ': 'Delta',
    '∆': 'Delta',
    # Arrows, used in flow descriptions ("PENDING -> APPROVED")
    '→': '->',
    '←': '<-',
    '↔': '<->',
    '⇒': '=>',
    '⇔': '<=>',
    # Marks that turn up in status columns
    '✓': 'Yes',
    '✔': 'Yes',
    '✗': 'No',
    '✘': 'No',
}

_TRANSLATION = str.maketrans(
    {key: value for key, value in SUBSTITUTIONS.items() if len(key) == 1})

_REPLACEMENT = '?'

#: ``{font_name: frozenset_of_codepoints}``. Reading a font's cmap is cheap but
#: not free, and ``pdf_safe`` runs once per cell on tables of thousands of rows.
_COVERAGE_CACHE = {}


def register_unicode_font():
    """
    Register Kalpurush as ``BanglaFont``, once per process.

    Safe to call repeatedly and safe to call when some other module already
    registered the same name — ReportLab keeps a single global registry, so the
    second registration is simply redundant rather than harmful.
    """
    if UNICODE_FONT in pdfmetrics.getRegisteredFontNames():
        return True
    if not os.path.exists(UNICODE_FONT_PATH):
        return False
    try:
        pdfmetrics.registerFont(TTFont(UNICODE_FONT, UNICODE_FONT_PATH))
    except Exception:
        # A missing or corrupt font must degrade the *text* of a report, never
        # take the whole render down — callers fall back to the cp1252 path.
        return False
    return True


register_unicode_font()


def _coverage(font_name):
    """The set of codepoints ``font_name`` can actually draw, or None if unknown."""
    if font_name in _COVERAGE_CACHE:
        return _COVERAGE_CACHE[font_name]
    coverage = None
    try:
        face = pdfmetrics.getFont(font_name).face
        char_to_glyph = getattr(face, 'charToGlyph', None)
        if char_to_glyph:
            coverage = frozenset(char_to_glyph.keys())
    except Exception:
        coverage = None
    _COVERAGE_CACHE[font_name] = coverage
    return coverage


def _encodable(text):
    """True when every character survives WinAnsiEncoding (cp1252 repertoire)."""
    try:
        text.encode('cp1252')
    except (UnicodeEncodeError, UnicodeDecodeError):
        return False
    return True


#: Characters that carry layout meaning rather than a glyph. A font's cmap has
#: no entry for a newline or a tab, so a naive coverage check degrades them to
#: '?' — which is how "The Management\nAcme Ltd" printed as "The Management?Acme
#: Ltd". ReportLab handles these itself (a newline becomes a line break once the
#: caller converts it to <br/>), so they must always pass through.
_ALWAYS_RENDERABLE = frozenset('\n\r\t\v\f ')


def _renderable_in(text, font_name):
    """True when ``font_name`` has a glyph for every character in ``text``."""
    coverage = _coverage(font_name)
    if coverage is None:
        # Unknown font, or a built-in Type 1 face with no cmap to inspect —
        # fall back to the conservative WinAnsi assumption.
        return _encodable(text)
    return all(char in _ALWAYS_RENDERABLE or ord(char) in coverage for char in text)


def _degrade(char, renderable):
    """
    Last resort for a character with no substitution: decompose it and keep the
    part the target font can draw (so 'ā' becomes 'a', '½' becomes '1/2'). If
    nothing survives, emit a visible placeholder rather than losing the
    character silently.
    """
    kept = ''.join(
        part for part in unicodedata.normalize('NFKD', char)
        if not unicodedata.combining(part) and renderable(part)
    )
    return kept or _REPLACEMENT


def pdf_safe(value, font=None):
    """
    Return ``value`` as a string the target font can actually render.

    ``font`` is the ReportLab font name the text will be drawn in. Pass
    :data:`UNICODE_FONT` (or any registered TrueType name) for cells that may
    carry Bangla — employee names, remarks, reasons, department names — and
    leave it ``None`` for the numeric and structural cells that stay on
    Helvetica. Getting this wrong in the *safe* direction merely widens what is
    allowed through; getting it wrong the other way silently blanks names,
    which is why every text-bearing cell in the renderers is explicitly routed
    through the Unicode font.
    """
    if value is None:
        return ''
    text = str(value).translate(_TRANSLATION)

    if font:
        def renderable(part):
            return _renderable_in(part, font)
    else:
        renderable = _encodable

    if renderable(text):
        return text
    return ''.join(char if renderable(char) else _degrade(char, renderable)
                   for char in text)


def escape_markup(value, font=None):
    """:func:`pdf_safe` plus the XML escaping a ``Paragraph`` needs."""
    return (pdf_safe(value, font=font)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;'))


def needs_unicode_font(value):
    """
    True when ``value`` contains anything a built-in font would drop — i.e. the
    cell must be drawn in :data:`UNICODE_FONT` to survive. Used by the renderers
    to keep Latin-only cells on Helvetica (which kerns and hints better) while
    promoting only the cells that genuinely need Kalpurush.
    """
    if value is None:
        return False
    return not _encodable(str(value).translate(_TRANSLATION))


def unsupported_characters(value, font=UNICODE_FONT):
    """
    Diagnostic: the characters in ``value`` that would still be lost after this
    module has done its work. Used by the report-engine tests to assert the
    substitution table keeps up with the text the reports actually emit.
    """
    if value is None:
        return set()
    return {char for char in str(value)
            if not _renderable_in(char, font) and char not in SUBSTITUTIONS}
