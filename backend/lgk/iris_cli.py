"""Compatibility import for existing chat integrations."""
import sys
from . import model_cli

sys.modules[__name__] = model_cli
