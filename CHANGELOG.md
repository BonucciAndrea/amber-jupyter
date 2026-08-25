# Changelog

## 1.9.6 — first release

A Jupyter kernel for Amber, with a zero-copy handoff to Python cells in the same process.

Tracks Amber engine release 1.9.6, which added the `libamber.so` dynamic C API
this package is built on. Everything here lives outside the engine repository and
reaches it only through that documented seam.

- **One process.** Amber cells and `%%python` cells share an interpreter, so
  `A.trades["px"]` is a NumPy view of the engine's buffer rather than a
  serialisation of it.
- **Rich HTML grids** with per-column Amber type tags, keyed-result marking, a
  row cap that reports the true count, and theme-aware colours.
- **`%ast` / `%disasm` / `%trace`** — the engine's own introspection, with its
  C-level output captured properly (the file descriptor, not `sys.stdout`).
- **Completion from the live namespace**, including columns of tables that were
  created two cells ago.
- 18 tests, driven over ZMQ against a real kernel process.

### Licence

GNU AGPLv3, matching the engine.
