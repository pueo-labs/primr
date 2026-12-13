"""Hash-verified pip bootstrap for the source-checkout setup wizard.

The application certificate bundle and pip's vendored trust store are separate.
Source: https://discuss.python.org/t/109576
"""

from __future__ import annotations

import re
import subprocess
import sys
from importlib import metadata

# Official Python incident notice: hash verification also protects bootstrap
# downloads made by an older pip with an affected vendored CA bundle.
PATCHED_PIP_URL = (
    "https://files.pythonhosted.org/packages/81/58/"
    "267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/"
    "pip-26.3.1-py3-none-any.whl"
    "#sha256=5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
)


def ensure_patched_installer() -> None:
    """Repair pip before any index download; failure stops the setup flow."""
    try:
        version = metadata.version("pip")
    except metadata.PackageNotFoundError:
        version = "0"
    parsed = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?", version)
    if parsed and tuple(int(part or 0) for part in parsed.groups()) >= (26, 2, 2):
        return
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--no-cache-dir", PATCHED_PIP_URL],
        check=True,
    )
