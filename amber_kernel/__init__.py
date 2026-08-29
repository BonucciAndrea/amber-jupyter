"""amber-jupyter -- a Jupyter kernel for the Amber columnar time-series engine."""

__version__ = "2.0.0"
__all__ = ["AmberKernel", "__version__"]


def __getattr__(name):
    # Lazily imported so that `python -m amber_kernel.install` works on a machine
    # where the engine is not yet installed -- installing the kernelspec is
    # exactly the step you take before you have one.
    if name == "AmberKernel":
        from .kernel import AmberKernel
        return AmberKernel
    raise AttributeError(name)
