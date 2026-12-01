"""Zero-trust AST Sandbox for validating, compiling, and executing Code-Only Skills.

Enforces:
  - Static AST whitelist: forbids imports, exec/eval/open, dunder attribute access,
    global/nonlocal mutations, `while` loops (prevents infinite hangs), class/async defs.
  - Restricted builtins (only pure deterministic math & container helpers).
  - Hard runtime budget check & automatic exception containment.
"""
from __future__ import annotations

import ast
import math
import time
from typing import Any, Callable

from nav_cap.harness.api_primitives import SkillApiContext


class SandboxError(ValueError):
    """Raised when a candidate skill violates static AST or runtime sandbox rules."""


_FORBIDDEN_NODES = (
    ast.Import,
    ast.ImportFrom,
    ast.While,
    ast.Try,
    ast.With,
    ast.AsyncWith,
    ast.AsyncFor,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Global,
    ast.Nonlocal,
    ast.Delete,
    ast.Yield,
    ast.YieldFrom,
    ast.Await,
    ast.Raise,
)

_FORBIDDEN_NAMES = {
    "__import__",
    "__builtins__",
    "__loader__",
    "__spec__",
    "eval",
    "exec",
    "compile",
    "open",
    "input",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "type",
    "object",
    "super",
    "breakpoint",
    "memoryview",
    "bytearray",
}

_SAFE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "len": len,
    "round": round,
    "int": int,
    "float": float,
    "bool": bool,
    "str": str,
    "any": any,
    "all": all,
    "range": range,
    "enumerate": enumerate,
    "sorted": sorted,
    "list": list,
    "tuple": tuple,
    "dict": dict,
    "set": set,
    "zip": zip,
    "True": True,
    "False": False,
    "None": None,
}

_SAFE_MATH: dict[str, Any] = {
    "pi": math.pi,
    "hypot": math.hypot,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "atan2": math.atan2,
    "fabs": math.fabs,
    "exp": math.exp,
    "log": math.log,
    "copysign": math.copysign,
    "clip": lambda x, lo, hi: lo if x < lo else (hi if x > hi else x),
}


class AstSandbox:
    """Compiles and executes pure-Python navigation skills under strict static & timing guards."""

    def __init__(self, max_exec_ms: float = 8.0) -> None:
        self.max_exec_ms = float(max_exec_ms)

    def validate_source(self, source_code: str, entry_name: str = "apply_skill") -> ast.Module:
        try:
            tree = ast.parse(source_code, mode="exec")
        except SyntaxError as exc:
            raise SandboxError(f"SyntaxError: {exc}") from exc

        has_entry = False
        for node in ast.walk(tree):
            if isinstance(node, _FORBIDDEN_NODES):
                raise SandboxError(f"Forbidden AST construct: {type(node).__name__}")
            if isinstance(node, ast.FunctionDef) and node.name == entry_name:
                has_entry = True
                if len(node.args.args) != 1:
                    raise SandboxError(f"{entry_name} must accept exactly 1 argument (api)")
            if isinstance(node, ast.Name) and node.id in _FORBIDDEN_NAMES:
                raise SandboxError(f"Forbidden identifier: {node.id}")
            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                raise SandboxError(f"Forbidden private/dunder attribute access: .{node.attr}")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "range" and node.args:
                    # Reject obviously huge static ranges
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, int) and arg.value > 256:
                            raise SandboxError("Static range exceeds safety bound (256)")

        if not has_entry:
            raise SandboxError(f"Missing required entry function `def {entry_name}(api):`")
        return tree

    def compile_skill(self, source_code: str, entry_name: str = "apply_skill") -> Callable[[SkillApiContext], bool]:
        tree = self.validate_source(source_code, entry_name=entry_name)
        code_obj = compile(tree, filename="<nav_cap_skill>", mode="exec")
        namespace: dict[str, Any] = {
            "__builtins__": _SAFE_BUILTINS,
            "math": type("SafeMath", (), _SAFE_MATH)(),
            "clip": _SAFE_MATH["clip"],
        }
        exec(code_obj, namespace)
        fn = namespace.get(entry_name)
        if not callable(fn):
            raise SandboxError(f"Entry `{entry_name}` is not callable")
        return fn  # type: ignore[return-value]

    def run_skill(
        self,
        fn: Callable[[SkillApiContext], Any],
        ctx: SkillApiContext,
    ) -> tuple[bool, float, str]:
        """Execute compiled skill safely. Returns (activated, elapsed_ms, error_msg)."""
        t0 = time.perf_counter()
        ctx.reset_step_flag()
        try:
            ret = fn(ctx)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if elapsed_ms > self.max_exec_ms:
                return False, elapsed_ms, f"Skill exceeded time budget ({elapsed_ms:.2f}ms > {self.max_exec_ms}ms)"
            activated = bool(ret) and ctx.activated
            return activated, elapsed_ms, ""
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return False, elapsed_ms, f"{type(exc).__name__}: {exc}"
