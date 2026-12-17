"""Both frozen programs share the album's read-only local models."""
from pathlib import Path
import sys

ASSETS = Path(__file__).resolve().parent / "assets"
if getattr(sys, "frozen", False) and Path(sys.executable).stem == "拾光手机连接":
    ASSETS = Path(sys.executable).resolve().parents[1] / "拾光相册" / "_internal" / "assets"
