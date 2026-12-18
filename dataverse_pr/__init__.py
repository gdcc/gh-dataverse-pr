"""gh dataverse-pr: run a Dataverse pull request's CI-built containers locally."""
from pathlib import Path


def _version() -> str:
    # gh installs extensions as a git clone, so version.txt (kept by release-please) sits beside the package
    try:
        return (Path(__file__).resolve().parent.parent / "version.txt").read_text().strip()
    except OSError:
        return "unknown"


__version__ = _version()
