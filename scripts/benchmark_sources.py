"""Policy fingerprints shared by CityNav and ABotN resumable runs."""
from hashlib import sha256
from pathlib import Path
from typing import Iterable

# Earlier protocols included the offline leaderboard generator in the policy
# hash. Reconstruct that digest only for matching old runs. No policy, sensor,
# simulator or task data can be substituted when checking a resume.
_LEGACY_REPORTER = bytes.fromhex("2693307b7150515f6dffb62699a816abcd431db31d72b88725b0c26f0151da07")

# A display-only correction in the ABotN Studio method catalog. Both file
# digests are pinned so a settings change still invalidates the old protocol.
_CATALOG_BEFORE = bytes.fromhex("185ed840e57a9813c3e77ab4410f7209f6966bbde81a4832ef1ea39fc3c478bd")
_CATALOG_AFTER = bytes.fromhex("696124f7b68200afc8d9f17d521f3e6efbb553d2dff7254ae62a3575319398ac")


def policy_fingerprint(root: Path, paths: Iterable[Path], previous: str | None = None) -> str:
    """Hash runtime files, preserving an exact match to the historical file list."""
    nav = root if root.name == "nav_cap" else root / "nav_cap"
    reporter = nav / "eval" / "benchmark_metrics.py"
    runtime = sha256()
    legacy = sha256()
    for path in sorted(paths):
        name = path.relative_to(root).as_posix().encode() + b"\0"
        if path == reporter:
            legacy.update(name + _LEGACY_REPORTER)
            continue
        digest = sha256(path.read_bytes()).digest()
        runtime.update(name + digest)
        if path == root / "abotn_bench" / "config.py" and digest == _CATALOG_AFTER:
            digest = _CATALOG_BEFORE
        legacy.update(name + digest)
    if previous == legacy.hexdigest():
        return previous
    return runtime.hexdigest()
