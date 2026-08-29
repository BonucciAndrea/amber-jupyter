"""The Amber Jupyter kernel.

Cells are Amber by default. `%%python` cells run Python **in the same process**,
which is what makes the interesting property possible:

    [1]  gentq 10000000
    [2]  vw: select vwap:wavg[sz;px] by sym from trades
    [3]  %%python
         import numpy as np
         px = A.trades["px"]                 # a NumPy view of the engine's buffer
         px.ctypes.data == A.raw("trades").column(2).handle()   # True

`A.trades["px"]` is not a copy, not a serialisation, not a round-trip through a
file. It is the same memory the engine allocated when it built the column, and it
stays valid for as long as the array does -- the buffer protocol pins the Amber
refcount.

**Why one process and not two.** The tempting design is a separate Python kernel
plus an Amber kernel, talking over a socket or a Parquet file. It would be more
modular and it would throw away the only thing worth having here: at 400 million
rows, moving the data is the whole cost, and any design that moves it has already
lost. So there is one process, one engine, one heap, and the "boundary" between
Amber and Python is a pointer.

**Why not a Python kernel with an %%amber magic.** That inverts the emphasis. In
a notebook about market data the Amber is the content and the Python is the
escape hatch, so Amber gets the unmarked case. It is also why `Out` and the
transcript are Amber-shaped, and why the rich display is a data grid rather than
a repr.

Amber - GNU AGPLv3 - see LICENSE and NOTICE.
"""

from __future__ import annotations

import os
import re
import sys
import traceback
from typing import Any

from ipykernel.kernelbase import Kernel

from . import __version__
from .formatters import error_html, render

_MAGIC = re.compile(r"^\s*%%?(\w+)([ \t]+(.*))?$")


def _flush_c_streams() -> None:
    """Flush the C runtime's stdio buffers.

    The engine's introspection commands (``\\ast``, ``\\disasm``, ``\\trace``)
    print from C through buffered ``stdout``. When fd 1 is redirected to a pipe
    or a file rather than a terminal that buffer is *fully* buffered, so without
    an explicit flush the bytes sit in the buffer and are written only once the
    redirect has been torn down -- landing on the real stdout instead of in the
    capture. Flushing while the redirect is still in place is what puts the
    output where ``_backslash`` can read it.
    """
    try:
        import ctypes  # noqa: PLC0415
        ctypes.CDLL(None).fflush(None)
    except Exception:                                          # noqa: BLE001
        pass


class AmberNamespace:
    """``A`` inside a ``%%python`` cell: attribute access to Amber globals.

    ``A.trades`` gives you a converted object (a ``Table``, whose numeric columns
    are NumPy views). ``A.raw("trades")`` gives you the unconverted ``Value`` for
    handing straight back to the engine. ``A["trades"] = frame`` binds a global.

    A thin wrapper over ``amber.get``/``amber.set`` rather than a snapshot: the
    engine's namespace changes under you as other cells run, and a proxy that
    caches would show you the state of the notebook as of whenever it was built.
    """

    __slots__ = ("_am",)

    def __init__(self, am):
        object.__setattr__(self, "_am", am)

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._am.get(name)

    def __setattr__(self, name: str, value: Any) -> None:
        self._am.set(name, value)

    def __getitem__(self, name: str):
        return self._am.get(name)

    def __setitem__(self, name: str, value: Any) -> None:
        self._am.set(name, value)

    def raw(self, name: str):
        """The unconverted ``amber.Value`` -- no conversion, nothing copied."""
        return self._am.get(name, raw=True)

    def q(self, query: str, **kw):
        """Run a qSQL query from Python."""
        return self._am.q(query, **kw)

    def eval(self, source: str, **kw):
        return self._am.eval(source, **kw)

    def __dir__(self):
        return sorted(self._am.globals_())

    def __repr__(self):
        names = self._am.globals_()
        return f"<Amber namespace: {len(names)} globals>"


class AmberKernel(Kernel):
    implementation = "amber"
    implementation_version = __version__
    language = "amber"
    language_version = "2.0.0"
    language_info = {
        "name": "amber",
        "mimetype": "text/x-amber",
        "file_extension": ".k",
        "pygments_lexer": "q",
        "codemirror_mode": "q",
    }
    banner = "Amber -- columnar time-series engine, in process, with zero-copy NumPy interop"
    help_links = [
        {"text": "Amber engine", "url": "https://github.com/BonucciAndrea/amber"},
        {"text": "python-amber", "url": "https://github.com/BonucciAndrea/python-amber"},
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        import amber as am  # noqa: PLC0415

        self.am = am
        am.init(os.environ.get("AMBER_HOME"))
        self.language_version = am.version()
        self.py_globals: dict[str, Any] = {
            "am": am,
            "amber": am,
            "A": AmberNamespace(am),
            "__name__": "__amber__",
        }
        self._execution = 0

    # ---- output helpers --------------------------------------------------

    def _stream(self, text: str, name: str = "stdout") -> None:
        if text:
            self.send_response(self.iopub_socket, "stream", {"name": name, "text": text})

    def _display(self, data: dict[str, str]) -> None:
        self.send_response(self.iopub_socket, "execute_result", {
            "execution_count": self.execution_count,
            "data": data,
            "metadata": {},
        })

    def _error(self, ename: str, evalue: str, tb: list[str]) -> dict:
        self.send_response(self.iopub_socket, "error",
                           {"ename": ename, "evalue": evalue, "traceback": tb})
        return {"status": "error", "ename": ename, "evalue": evalue,
                "traceback": tb, "execution_count": self.execution_count}

    def _ok(self) -> dict:
        return {"status": "ok", "execution_count": self.execution_count,
                "payload": [], "user_expressions": {}}

    # ---- execution -------------------------------------------------------

    def do_execute(self, code, silent, store_history=True,
                   user_expressions=None, allow_stdin=False, **kwargs):
        code = code.strip()
        if not code:
            return self._ok()

        match = _MAGIC.match(code.split("\n", 1)[0])
        if match:
            name, _, argument = match.groups()
            rest = code.split("\n", 1)[1] if "\n" in code else ""
            handler = getattr(self, f"_magic_{name}", None)
            if handler is not None:
                return handler(argument or "", rest, silent)
            # An unknown magic is a typo, not Amber: saying so beats a parse error
            # about a token the user did not think they were writing.
            return self._error("UnknownMagic", f"%{name}",
                               [f"amber: unknown magic %{name}",
                                "available: " + ", ".join(sorted(self._magics()))])

        return self._run_amber(code, silent)

    def _magics(self) -> list[str]:
        return [n[len("_magic_"):] for n in dir(self) if n.startswith("_magic_")]

    def _run_amber(self, code: str, silent: bool) -> dict:
        try:
            # Each LINE is a statement in Amber, and the last one's value is the
            # cell's result -- the same rule the REPL and script execution use, so
            # a cell behaves like the file you would paste it into.
            result = self.am.q(code) if "\n" not in code else self.am.eval(code)
        except self.am.AmberError as exc:
            text = str(exc)
            self.send_response(self.iopub_socket, "display_data",
                               {"data": {"text/html": error_html(text),
                                         "text/plain": text},
                                "metadata": {}})
            return self._error("AmberError", text.split("\n")[0], text.split("\n"))
        except Exception as exc:                                  # noqa: BLE001
            return self._error(type(exc).__name__, str(exc), traceback.format_exc().split("\n"))

        if not silent and result is not None:
            self._display(render(result))
        return self._ok()

    # ---- magics ----------------------------------------------------------

    def _magic_python(self, argument: str, body: str, silent: bool) -> dict:
        """``%%python`` -- run the cell body as Python, in this process.

        The namespace persists across cells and carries ``am`` (the python-amber
        module) and ``A`` (attribute access to Amber globals). The last
        expression's value is displayed, as in a Python kernel.
        """
        source = body if body.strip() else argument
        import ast as pyast  # noqa: PLC0415
        import contextlib  # noqa: PLC0415
        import io  # noqa: PLC0415

        out, err = io.StringIO(), io.StringIO()
        value = None
        try:
            tree = pyast.parse(source, "<amber-python>", "exec")
            last_expr = None
            if tree.body and isinstance(tree.body[-1], pyast.Expr):
                last_expr = pyast.Expression(tree.body.pop().value)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                if tree.body:
                    exec(compile(tree, "<amber-python>", "exec"), self.py_globals)
                if last_expr is not None:
                    value = eval(compile(last_expr, "<amber-python>", "eval"), self.py_globals)
        except Exception:                                          # noqa: BLE001
            self._stream(out.getvalue())
            self._stream(err.getvalue(), "stderr")
            lines = traceback.format_exc().split("\n")
            return self._error("PythonError", lines[-2] if len(lines) > 1 else "error", lines)

        self._stream(out.getvalue())
        self._stream(err.getvalue(), "stderr")
        if not silent and value is not None:
            self._display(render(value))
        return self._ok()

    def _magic_amber(self, argument: str, body: str, silent: bool) -> dict:
        """``%%amber`` -- explicit, for symmetry. Cells are Amber by default."""
        return self._run_amber(body if body.strip() else argument, silent)

    def _magic_load(self, argument: str, body: str, silent: bool) -> dict:
        """``%load file.k`` -- load a script into the engine."""
        path = argument.strip()
        try:
            self.am.load(path)
        except Exception as exc:                                   # noqa: BLE001
            return self._error("AmberError", str(exc), [str(exc)])
        self._stream(f"loaded {path}\n")
        return self._ok()

    def _magic_time(self, argument: str, body: str, silent: bool) -> dict:
        """``%%time`` -- wall-clock the cell."""
        import time  # noqa: PLC0415
        source = body if body.strip() else argument
        started = time.perf_counter()
        result = self._run_amber(source, silent)
        self._stream(f"{(time.perf_counter() - started) * 1000:.3f} ms\n")
        return result

    def _magic_trace(self, argument: str, body: str, silent: bool) -> dict:
        """``%trace EXPR`` -- the engine's own phase profiler and arena high-water
        mark, exactly as ``\\trace`` prints them at the REPL."""
        return self._backslash("trace", argument or body)

    def _magic_ast(self, argument: str, body: str, silent: bool) -> dict:
        """``%ast EXPR`` -- the parse tree, as ``\\ast`` prints it."""
        return self._backslash("ast", argument or body)

    def _magic_disasm(self, argument: str, body: str, silent: bool) -> dict:
        """``%disasm EXPR`` -- the compiled bytecode, as ``\\disasm`` prints it."""
        return self._backslash("disasm", argument or body)

    def _backslash(self, command: str, argument: str) -> dict:
        """Run a REPL backslash command and stream what it writes to stdout.

        These commands print to fd 1 from C and return nothing, so their output
        cannot be captured with contextlib.redirect_stdout -- that only rebinds
        Python's sys.stdout object and the C side never looks at it. The fd
        itself has to be redirected to a pipe, which is what this does.
        """
        import tempfile  # noqa: PLC0415

        escaped = argument.strip().replace("\\", "\\\\").replace('"', '\\"')
        with tempfile.TemporaryFile() as sink:
            saved = os.dup(1)
            try:
                os.dup2(sink.fileno(), 1)
                try:
                    self.am.eval(f'. "\\\\{command} {escaped}"')
                except Exception as exc:                           # noqa: BLE001
                    _flush_c_streams()
                    os.dup2(saved, 1)
                    return self._error("AmberError", str(exc), [str(exc)])
                # The engine buffers this output in C; flush it into the sink
                # before the redirect is restored, or it is lost to real stdout.
                _flush_c_streams()
            finally:
                os.dup2(saved, 1)
                os.close(saved)
            sink.seek(0)
            text = sink.read().decode("utf-8", "replace")
        self._stream(text)
        return self._ok()

    # ---- completion ------------------------------------------------------

    def do_complete(self, code, cursor_pos):
        """Complete Amber global names, table columns and magics.

        The candidate list comes from the engine's live namespace rather than
        from a static vocabulary file, so a function you defined two cells ago
        completes, and so does a column of a table you just created.
        """
        start = cursor_pos
        while start > 0 and (code[start - 1].isalnum() or code[start - 1] in "._`"):
            start -= 1
        prefix = code[start:cursor_pos]
        matches: list[str] = []

        if prefix.startswith("%") or code[:cursor_pos].lstrip().startswith("%"):
            matches = [f"%{m}" for m in self._magics() if f"%{m}".startswith(prefix)]
        else:
            try:
                names = self.am.globals_()
            except Exception:                                      # noqa: BLE001
                names = []
            bare = prefix.lstrip("`")
            matches = sorted(n for n in names if n.startswith(bare))
            # If the token before the cursor names a table, offer its columns too.
            head = code[:start].rstrip()
            table = head.split()[-1] if head.split() else ""
            table = table.strip("`([;")
            if table in names:
                try:
                    if self.am.eval(f"`M~@{table}"):
                        matches += [c for c in self.am.get(table).columns if c.startswith(bare)]
                except Exception:                                  # noqa: BLE001
                    pass

        return {"status": "ok", "matches": matches,
                "cursor_start": start, "cursor_end": cursor_pos, "metadata": {}}

    def do_inspect(self, code, cursor_pos, detail_level=0, omit_sections=()):
        """Shift-Tab: show what a name currently holds."""
        start = cursor_pos
        while start > 0 and (code[start - 1].isalnum() or code[start - 1] in "._"):
            start -= 1
        end = cursor_pos
        while end < len(code) and (code[end].isalnum() or code[end] in "._"):
            end += 1
        name = code[start:end]
        if not name:
            return {"status": "ok", "found": False, "data": {}, "metadata": {}}
        try:
            value = self.am.get(name, raw=True)
        except Exception:                                          # noqa: BLE001
            return {"status": "ok", "found": False, "data": {}, "metadata": {}}
        text = f"{name} : {value.type_name()} (count {value.count()})\n\n" + \
               value.format(plain=True)
        return {"status": "ok", "found": True,
                "data": {"text/plain": text}, "metadata": {}}

    def do_is_complete(self, code):
        """Amber statements are line-oriented, so a cell is complete unless a
        bracket or a string is still open."""
        depth = 0
        in_string = False
        for i, ch in enumerate(code):
            if in_string:
                if ch == '"' and (i == 0 or code[i - 1] != "\\"):
                    in_string = False
                continue
            if ch == '"':
                in_string = True
            elif ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
        if in_string or depth > 0:
            return {"status": "incomplete", "indent": "  " * max(depth, 1)}
        return {"status": "complete"}

    def do_shutdown(self, restart):
        if not restart:
            try:
                self.am.shutdown()
            except Exception:                                      # noqa: BLE001
                pass
        return {"status": "ok", "restart": restart}
