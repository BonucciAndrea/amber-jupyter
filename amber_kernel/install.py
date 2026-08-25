"""Install (or remove) the Amber kernelspec.

    python -m amber_kernel.install            # for this user
    python -m amber_kernel.install --sys-prefix   # into the active venv/conda env
    python -m amber_kernel.install --uninstall

``--sys-prefix`` is the one to use inside a virtual environment: a user-level
kernelspec points at whichever interpreter happened to install it, so a notebook
opened from a *different* environment silently starts the wrong Python, imports
a different (or no) ``amber``, and fails in a way that has nothing to do with
anything the user typed. Pinning ``sys.executable`` in the spec's argv makes the
kernel start the interpreter it was installed from, always.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile

KERNEL_NAME = "amber"

SPEC = {
    "argv": [sys.executable, "-m", "amber_kernel", "-f", "{connection_file}"],
    "display_name": "Amber",
    "language": "amber",
    "interrupt_mode": "signal",
    "metadata": {
        "debugger": False,
        "description": "The Amber columnar time-series engine, in process, "
                       "with zero-copy NumPy/Arrow interop in %%python cells.",
    },
}

# A minimal, theme-neutral logo. SVG rather than the PNG pair Jupyter also
# accepts: it stays sharp on any display, it is 700 bytes instead of two binary
# blobs, and JupyterLab has rendered kernel logo SVGs for years.
LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="Amber">
  <defs><linearGradient id="a" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#ffb300"/><stop offset="1" stop-color="#e65100"/>
  </linearGradient></defs>
  <rect width="64" height="64" rx="13" fill="url(#a)"/>
  <g fill="#3e2723">
    <rect x="14" y="34" width="6" height="16" rx="1.5"/>
    <rect x="24" y="26" width="6" height="24" rx="1.5"/>
    <rect x="34" y="18" width="6" height="32" rx="1.5"/>
    <rect x="44" y="28" width="6" height="22" rx="1.5"/>
  </g>
</svg>
"""


def _install_dir(user: bool, sys_prefix: bool, prefix: str | None) -> str:
    from jupyter_client.kernelspec import KernelSpecManager  # noqa: PLC0415
    manager = KernelSpecManager()
    with tempfile.TemporaryDirectory() as staging:
        os.chmod(staging, 0o755)
        with open(os.path.join(staging, "kernel.json"), "w", encoding="utf-8") as fh:
            json.dump(SPEC, fh, indent=2)
        with open(os.path.join(staging, "logo-svg.svg"), "w", encoding="utf-8") as fh:
            fh.write(LOGO_SVG)
        if sys_prefix:
            return manager.install_kernel_spec(staging, KERNEL_NAME,
                                               user=False, prefix=sys.prefix)
        return manager.install_kernel_spec(staging, KERNEL_NAME,
                                           user=user, prefix=prefix)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m amber_kernel.install",
                                     description="Install the Amber Jupyter kernelspec.")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--user", action="store_true", default=True,
                       help="install for the current user (default)")
    where.add_argument("--sys-prefix", action="store_true",
                       help="install into sys.prefix -- use this inside a venv or conda env")
    where.add_argument("--prefix", default=None, help="install under an explicit prefix")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)

    from jupyter_client.kernelspec import KernelSpecManager  # noqa: PLC0415

    if args.uninstall:
        try:
            spec = KernelSpecManager().get_kernel_spec(KERNEL_NAME)
        except Exception:                                          # noqa: BLE001
            print("amber-jupyter: no 'amber' kernelspec is installed")
            return 0
        shutil.rmtree(spec.resource_dir)
        print(f"amber-jupyter: removed {spec.resource_dir}")
        return 0

    user = args.user and not args.sys_prefix and not args.prefix
    path = _install_dir(user, args.sys_prefix, args.prefix)
    print(f"amber-jupyter: installed the 'Amber' kernel in {path}")
    print(f"  interpreter: {sys.executable}")
    try:
        import amber  # noqa: PLC0415
        amber.init()
        stdlib = amber.home() or "NOT LOADED -- set $AMBER_HOME"
        print(f"  engine:      {amber.version()} (stdlib: {stdlib})")
    except ImportError:
        print("  engine:      python-amber is NOT installed in this interpreter.")
        print("               Run: pip install amber")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
