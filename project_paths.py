"""A checkout owns its data. For frozen builds use Windows/<program>/<program>.exe."""
from pathlib import Path
import sys

PROJECT = (Path(sys.executable).resolve().parents[2] if getattr(sys, "frozen", False)
           else Path(__file__).resolve().parent)
