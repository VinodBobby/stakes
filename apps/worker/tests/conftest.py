import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "packages" / "execution-policy"),
)
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "packages" / "runtime-config"),
)
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "packages" / "market-signals"),
)
sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[2] / "packages" / "portfolio-rules"),
)
