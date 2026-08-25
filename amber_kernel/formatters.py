"""Rich rendering of Amber values in a notebook cell.

The engine already has a beautiful table formatter -- `amfmt` in amber.k, the one
the REPL uses, with box-drawing rules and a per-column colour cycle. In a
terminal it is the right answer. In a notebook it is the wrong one twice over:
the ANSI colour codes render as literal escape sequences, and a fixed-width text
block cannot be scrolled, sorted, or read at 200,000 rows.

So a notebook gets HTML instead, and the HTML is built to three rules:

**Show the shape, not just the values.** A column header carries its Amber type
(`f` float, `j` long, `s` symbol, `t` time). That is the thing you actually need
when a query returns something unexpected, and it is the thing a plain grid of
numbers hides.

**Never render a million rows.** A notebook that tries produces a 400 MB
document that locks the browser tab. This caps the body and says so, in a footer
that reports the true row count -- so the cap reads as a deliberate window, not
as the answer.

**Work with the theme, not against it.** JupyterLab has light and dark themes and
a user may switch at any time. Every colour here is a `--jp-*` CSS variable with
a literal fallback, so a table rendered in one theme stays legible in the other
without being re-run.
"""

from __future__ import annotations

from html import escape
from typing import Any

#: How many rows a grid renders before it truncates. 500 is roughly where a
#: browser stops feeling instantaneous on a wide table.
MAX_ROWS = 500

#: Amber type code -> the single-letter tag q/kdb+ users already read fluently.
TYPE_TAG = {
    1: "*", 2: "j", 3: "b", 4: "c", 5: "h", 6: "i", 7: "j", 8: "f",
    9: "C", 10: "s", 11: "M", 12: "m", 13: "i", 14: "j", 15: "f",
    16: "c", 17: "s", 26: "d", 27: "t", 28: "p",
}

_CSS = """
<style>
.amber-grid-wrap { max-height: 28em; overflow: auto; border: 1px solid var(--jp-border-color2, #d0d0d0);
                   border-radius: 4px; margin: .25em 0; }
.amber-grid { border-collapse: separate; border-spacing: 0; font: 12px/1.45
              var(--jp-code-font-family, ui-monospace, "SF Mono", Menlo, Consolas, monospace);
              width: 100%; }
.amber-grid thead th { position: sticky; top: 0; z-index: 2;
              background: var(--jp-layout-color2, #f0f0f0);
              color: var(--jp-ui-font-color1, #212121);
              text-align: left; padding: 5px 10px; white-space: nowrap;
              border-bottom: 1px solid var(--jp-border-color1, #bdbdbd); }
.amber-grid thead th .t { opacity: .5; font-weight: 400; margin-left: .5em; font-size: 10px; }
.amber-grid tbody td { padding: 3px 10px; white-space: nowrap;
              border-bottom: 1px solid var(--jp-border-color3, #ececec);
              color: var(--jp-content-font-color1, #212121); }
.amber-grid tbody tr:nth-child(even) { background: var(--jp-layout-color1, #fff); }
.amber-grid tbody tr:nth-child(odd)  { background: var(--jp-layout-color0, #fafafa); }
.amber-grid tbody tr:hover { background: var(--jp-brand-color3, #e3f2fd); }
.amber-grid td.n { text-align: right; font-variant-numeric: tabular-nums; }
.amber-grid td.s { color: var(--jp-mirror-editor-string-color, #b26b00); }
.amber-grid td.k { color: var(--jp-mirror-editor-keyword-color, #007c7c); font-weight: 600; }
.amber-grid th.idx, .amber-grid td.idx { color: var(--jp-ui-font-color3, #9e9e9e);
              background: var(--jp-layout-color2, #f0f0f0); text-align: right;
              position: sticky; left: 0; }
.amber-foot { font: 11px var(--jp-code-font-family, monospace);
              color: var(--jp-ui-font-color2, #616161); padding: 2px 2px 6px; }
.amber-foot b { color: var(--jp-ui-font-color1, #212121); font-weight: 600; }
.amber-scalar { font: 13px var(--jp-code-font-family, monospace);
              color: var(--jp-content-font-color1, #212121); }
.amber-err { font: 12px var(--jp-code-font-family, monospace); white-space: pre;
              color: var(--jp-error-color1, #d32f2f);
              border-left: 3px solid var(--jp-error-color1, #d32f2f); padding: .4em .8em; }
</style>
"""


def _fmt_cell(value: Any) -> tuple[str, str]:
    """(css class, escaped text) for one cell."""
    if isinstance(value, float):
        if value != value:
            return "n", "<span style='opacity:.45'>NaN</span>"
        return "n", escape(f"{value:,.6g}")
    if isinstance(value, (int,)) and not isinstance(value, bool):
        return "n", escape(f"{value:,}")
    if isinstance(value, bool):
        return "n", "1" if value else "0"
    if isinstance(value, (bytes, bytearray)):
        return "s", escape(value.decode("utf-8", "replace"))
    if isinstance(value, str):
        return "s", escape(value)
    return "", escape(str(value))


def table_html(table, *, max_rows: int = MAX_ROWS, title: str | None = None) -> str:
    """Render an ``amber.Table`` as a sortable, scrollable HTML grid."""
    names = table.columns
    keys = set(getattr(table, "key_columns", ()) or ())
    nrows = len(table)
    shown = min(nrows, max_rows)

    columns, tags = [], []
    for name in names:
        raw = table.column(name, raw=True)
        tags.append(TYPE_TAG.get(raw.type(), "?"))
        columns.append(table.column(name))

    head = ["<th class='idx'></th>"]
    for name, tag in zip(names, tags):
        cls = " class='k'" if name in keys else ""
        head.append(f"<th{cls}>{escape(str(name))}<span class='t'>{tag}</span></th>")

    body = []
    for r in range(shown):
        cells = [f"<td class='idx'>{r}</td>"]
        for name, column in zip(names, columns):
            cls, text = _fmt_cell(column[r])
            if name in keys:
                cls = (cls + " k").strip()
            cells.append(f"<td class='{cls}'>{text}</td>" if cls else f"<td>{text}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")

    caption = f"<b>{escape(title)}</b> &middot; " if title else ""
    footer = (f"{caption}<b>{nrows:,}</b> rows &times; <b>{len(names)}</b> cols"
              + (f" &middot; showing the first {shown:,}" if shown < nrows else ""))
    if keys:
        footer += " &middot; keyed on " + ", ".join(f"<b>{escape(k)}</b>" for k in names if k in keys)

    return (_CSS +
            "<div class='amber-grid-wrap'><table class='amber-grid'>"
            f"<thead><tr>{''.join(head)}</tr></thead>"
            f"<tbody>{''.join(body)}</tbody></table></div>"
            f"<div class='amber-foot'>{footer}</div>")


def dict_html(mapping: dict, *, max_rows: int = MAX_ROWS) -> str:
    """Render an Amber dictionary as a two-column grid."""
    items = list(mapping.items())
    shown = items[:max_rows]
    rows = []
    for key, value in shown:
        _, text = _fmt_cell(value)
        rows.append(f"<tr><td class='k'>{escape(str(key))}</td><td>{text}</td></tr>")
    footer = f"<b>{len(items):,}</b> keys" + (
        f" &middot; showing the first {len(shown):,}" if len(shown) < len(items) else "")
    return (_CSS +
            "<div class='amber-grid-wrap'><table class='amber-grid'>"
            "<thead><tr><th>key</th><th>value</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>"
            f"<div class='amber-foot'>{footer}</div>")


def vector_html(array, *, max_items: int = 100) -> str:
    """Render a vector inline: values, dtype, and length."""
    try:
        length = len(array)
    except TypeError:
        return f"<div class='amber-scalar'>{escape(str(array))}</div>"
    head = list(array[:max_items])
    text = " ".join(_fmt_cell(v)[1] for v in head)
    if length > max_items:
        text += f" <span style='opacity:.5'>… {length - max_items:,} more</span>"
    dtype = getattr(array, "dtype", type(array).__name__)
    return (_CSS + f"<div class='amber-scalar'>{text}</div>"
            f"<div class='amber-foot'><b>{length:,}</b> items &middot; {escape(str(dtype))}</div>")


def error_html(text: str) -> str:
    """Render an engine diagnostic, caret line and all, as preformatted text."""
    return _CSS + f"<div class='amber-err'>{escape(text)}</div>"


#: The ``_repr_*_`` protocol every rich Python object already implements. Honouring
#: it is what makes a matplotlib figure, a pandas DataFrame, a Plotly chart or an
#: IPython.display object render properly in a ``%%python`` cell -- without this
#: kernel knowing that any of those libraries exist.
_REPR_METHODS = (
    ("_repr_html_", "text/html", False),
    ("_repr_svg_", "image/svg+xml", False),
    ("_repr_png_", "image/png", True),
    ("_repr_jpeg_", "image/jpeg", True),
    ("_repr_markdown_", "text/markdown", False),
    ("_repr_latex_", "text/latex", False),
    ("_repr_json_", "application/json", False),
)


def _rich_repr(value) -> dict[str, str]:
    """Whatever mime types `value` can render itself as, if any."""
    data: dict[str, str] = {}
    bundle = getattr(value, "_repr_mimebundle_", None)
    if callable(bundle):
        try:
            produced = bundle()
            if isinstance(produced, tuple):
                produced = produced[0]
            if isinstance(produced, dict):
                data.update(produced)
        except Exception:                                       # noqa: BLE001
            pass
    for attr, mime, is_binary in _REPR_METHODS:
        if mime in data:
            continue
        method = getattr(value, attr, None)
        if not callable(method):
            continue
        try:
            produced = method()
        except Exception:                                       # noqa: BLE001
            continue
        if produced is None:
            continue
        if is_binary and isinstance(produced, (bytes, bytearray)):
            import base64  # noqa: PLC0415
            produced = base64.b64encode(produced).decode("ascii")
        data[mime] = produced

    # matplotlib is the one library whose rich repr is NOT on the object: a
    # Figure's `_repr_html_` returns None unless it is an animation, and the PNG
    # that IPython users see is produced by the separate `matplotlib_inline`
    # shim, which only installs itself into an IPython shell. This kernel is not
    # one. Rather than depend on that shim, render the figure directly -- duck
    # typed on `savefig`, so it costs nothing when matplotlib is not installed
    # and works for anything else that draws itself the same way.
    if not any(k.startswith("image/") for k in data) and callable(getattr(value, "savefig", None)):
        try:
            import base64  # noqa: PLC0415
            import io  # noqa: PLC0415
            buffer = io.BytesIO()
            value.savefig(buffer, format="png", dpi=110, bbox_inches="tight")
            data["image/png"] = base64.b64encode(buffer.getvalue()).decode("ascii")
        except Exception:                                       # noqa: BLE001
            pass
    return data


def render(value, *, title: str | None = None) -> dict[str, str]:
    """Build the ``data`` payload for a ``display_data`` message.

    Always includes ``text/plain``: a notebook may be exported to a script, read
    over a terminal client, or diffed in git, and in all three the HTML is
    useless. The plain form is the engine's own rendering, ANSI stripped.
    """
    import amber as am  # noqa: PLC0415

    plain = _plain(value)
    data = {"text/plain": plain}

    rich = _rich_repr(value)
    if rich and not isinstance(value, (am.Table, am.Value)):
        data.update(rich)
        return data

    if isinstance(value, am.Table):
        data["text/html"] = table_html(value, title=title)
    elif isinstance(value, dict):
        data["text/html"] = dict_html(value)
    elif isinstance(value, am.Value):
        # A value python-amber chose not to convert: a function, a projection, a
        # compiled closure. There is no grid to draw and the engine's own
        # rendering already says everything there is to say.
        pass
    elif hasattr(value, "__getitem__") and hasattr(value, "__len__") \
            and not isinstance(value, (str, bytes)):
        data["text/html"] = vector_html(value)
    return data


def _plain(value) -> str:
    import amber as am  # noqa: PLC0415
    if isinstance(value, am.Table):
        return value.value.format(plain=True)
    if isinstance(value, am.Value):
        try:
            return value.format(plain=True)
        except Exception:                                   # noqa: BLE001
            return repr(value)
    return repr(value)
