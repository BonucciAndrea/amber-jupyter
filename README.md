# amber-jupyter

**A Jupyter kernel for the [Amber](https://github.com/BonucciAndrea/amber) columnar time-series engine — with a zero-copy handoff to Python in the same process.**

```
[1]  gentq 10000000
[2]  select vwap:wavg[sz;px], n:#px by sym from trades
[3]  %%python
     import numpy as np
     px = A.trades["px"]                                # NumPy view
     px.ctypes.data == A.raw("trades").column(2).handle()
     # True
```

`A.trades["px"]` is not a copy, not a serialisation, not a round-trip through a
Parquet file. It is the memory the engine allocated when it built the column, and
it stays valid for exactly as long as the array does.

![](https://img.shields.io/badge/kernel-amber-orange) ![](https://img.shields.io/badge/licence-AGPLv3-blue)

---

## Install

Work inside a virtual environment — the kernelspec pins the interpreter it was
installed from (see below), so keeping that interpreter isolated is what makes
the pin mean something.

```bash
python -m venv .venv
. .venv/bin/activate               # Windows: .venv\Scripts\activate
pip install amber-jupyter          # pulls in `amber` (the engine) and ipykernel
python -m amber_kernel.install --sys-prefix
jupyter lab
```

Then pick **Amber** in the launcher.

The `amber` wheel bundles `libamber.so` and the engine's standard-library `.k`
modules, so the engine boots with no further configuration. If you instead point
at a separate engine build — an editable checkout, a distro package — set
`AMBER_HOME` to the directory that contains `amber.k` before launching, and the
kernel loads the standard library from there.

`--sys-prefix` is the flag to use inside a virtualenv or conda env. A user-level
kernelspec points at whichever interpreter installed it, so a notebook opened
from a *different* environment silently starts the wrong Python, imports a
different (or no) `amber`, and fails in a way that has nothing to do with
anything you typed. The spec pins `sys.executable`, so the kernel always starts
the interpreter it was installed from.

`python -m amber_kernel.install --uninstall` removes it.

---

## Design

### Cells are Amber. `%%python` is the escape hatch.

The inverse — a Python kernel with an `%%amber` magic — was the other option, and
it inverts the emphasis. In a notebook about market data, the Amber *is* the
content and the Python is the tool you reach for at the edges. So Amber gets the
unmarked case, `Out` is Amber-shaped, and the rich display is a data grid rather
than a `repr`.

### One process, not two

The modular design is a Python kernel and an Amber kernel talking over a socket
or a shared file. It would be cleaner on a diagram and it throws away the only
thing worth having: at 400 million rows, **moving the data is the entire cost**,
and any design that moves it has already lost.

So there is one process, one engine, one heap, and the boundary between Amber and
Python is a pointer. `%%python` cells run in the same interpreter that hosts the
engine; `A.trades["px"]` goes through the buffer protocol, which pins the Amber
refcount for as long as the NumPy array exists.

The return trip copies — Amber stores a 32-byte object header immediately before
every payload, so it cannot adopt a foreign allocation. That asymmetry matches
where the volume is: results are large, parameters are small.

---

## The `A` namespace

Inside a `%%python` cell:

| | |
|---|---|
| `A.trades` | the global, converted — a `Table` whose numeric columns are NumPy **views** |
| `A.raw("trades")` | the unconverted `Value`, for handing straight back to the engine |
| `A["signal"] = arr` | bind a global from NumPy, pandas, a list, a dict … |
| `A.q("select … from t")` | run a qSQL query from Python |
| `dir(A)` | every global currently defined |
| `am` | the whole `python-amber` module |

`A` is a live proxy, not a snapshot: the engine's namespace changes as other
cells run, and a proxy that cached would show you the notebook as of whenever it
was built.

---

## Magics

| | |
|---|---|
| `%%python` | run the cell as Python, in this process. State persists across cells. |
| `%%amber` | explicit — cells are Amber by default |
| `%%time` | wall-clock the cell |
| `%load file.k` | load a script, as `\l` does at the REPL |
| `%ast EXPR` | the parse tree, as the engine's `\ast` prints it |
| `%disasm EXPR` | the compiled bytecode, as `\disasm` prints it |
| `%trace EXPR` | phase timings and the scratch arena's high-water mark |

The three introspection magics print from C straight to file descriptor 1, so
capturing them needs the **descriptor** redirected, not `sys.stdout` rebound —
the C side never looks at Python's stdout object. There is a test for that,
because it is the kind of thing that works in development and silently prints
into the terminal in production.

---

## Rendering

Amber's own table formatter (`amfmt`, the one the REPL uses) is beautiful in a
terminal and wrong in a browser twice over: the ANSI colour codes render as
literal escape sequences, and a fixed-width text block cannot be scrolled or read
at 200,000 rows. So a notebook gets HTML, built to three rules:

**Show the shape, not just the values.** Every column header carries its Amber
type tag — `f` float, `j` long, `s` symbol, `t` time. That is what you need when
a query returns something unexpected, and it is what a plain grid of numbers
hides. Key columns of a `by` result are marked.

**Never render a million rows.** A notebook that tries produces a 400 MB document
that locks the browser tab. The grid caps its body at 500 rows and reports the
true count in the footer, so the cap reads as a deliberate window rather than as
the answer.

**Work with the theme.** Every colour is a `--jp-*` CSS variable with a literal
fallback, so a table rendered under the light theme stays legible when you switch
to dark without re-running the cell.

Every rich output also carries `text/plain` — the engine's own rendering, ANSI
stripped — because notebooks get exported to scripts, diffed in git, and read
over terminal clients, and in all three the HTML is useless.

Objects from other libraries render through the standard `_repr_*_` protocol, so
pandas DataFrames, Plotly figures and `IPython.display` objects all work without
this kernel knowing they exist. matplotlib is the one special case: a `Figure`'s
`_repr_html_` returns `None` unless it is an animation, and the PNG that IPython
users see comes from the separate `matplotlib_inline` shim, which only installs
itself into an IPython shell. Rather than depend on that, figures are rendered
directly — duck-typed on `savefig`, so it costs nothing when matplotlib is absent.

---

## Completion and inspection

Tab completion draws its candidates from the **live** engine namespace, not from
a static vocabulary file — so a function you defined two cells ago completes, and
so does a column of a table you just created. Shift-Tab on a name shows its type,
its count, and its current value.

---

## Try it

`examples/quickstart.ipynb` is committed **with its outputs**, executed against a
real kernel: two million synthetic trades, an as-of join against four million
quotes, one-minute OHLCV bars, the zero-copy pointer check, a NumPy round-trip,
a matplotlib chart, and the three introspection magics.

```bash
jupyter lab examples/quickstart.ipynb
```

---

## Tests

From an activated virtualenv, install the kernel editable with its test extras,
register the kernelspec, and run the suite:

```bash
pip install -e ".[dev]"
python -m amber_kernel.install --sys-prefix
python -m pytest tests -q
```

The tests spawn a real `amber` kernel, so the `amber` engine has to import in
this environment. If you built it from a separate checkout rather than the
bundled wheel, export `AMBER_HOME=/path/to/amber` first so the engine finds its
standard library.

18 tests, driven over ZMQ against a **real kernel process** rather than by
calling `do_execute` in-process. That is deliberate: most of what goes wrong with
a kernel — the kernelspec pointing at the wrong interpreter, the engine failing
to boot in a fresh process, output landing on the wrong stream, a magic
swallowing a reply — is invisible to a test that never starts a process. Because
that boot is slow, the harness correlates each reply to its request by msg_id
rather than reading the shell channel blind, so the readiness probes Jupyter
sends while the engine is still coming up cannot be mistaken for a real reply.

---

## Licence

GNU AGPLv3, matching the engine. See `LICENSE` and `NOTICE`.
