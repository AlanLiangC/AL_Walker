"""Project-local vLLM compatibility shim: cleanly hides broken ABI flash_attn so vLLM uses Triton/SDPA."""
import importlib.util

_orig_find_spec = importlib.util.find_spec


def _patched_find_spec(name, package=None):
    if name == "flash_attn" or (isinstance(name, str) and name.startswith("flash_attn.")):
        return None
    return _orig_find_spec(name, package)


importlib.util.find_spec = _patched_find_spec
