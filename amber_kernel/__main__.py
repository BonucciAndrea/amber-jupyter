"""``python -m amber_kernel -f connection.json`` -- launched by Jupyter."""
from ipykernel.kernelapp import IPKernelApp

from .kernel import AmberKernel

IPKernelApp.launch_instance(kernel_class=AmberKernel)
