"""Base plugin class for the microkernel architecture."""

from abc import ABC
from typing import Any


class Plugin(ABC):
    # Set by Kernel.register(); typed Any so plugins can index/attribute-access
    # it without tripping type checkers.
    kernel: Any = None

    @property
    def http(self):
        return self.kernel.http
