from pathlib import Path
import sys

BUILD_CINTERFORGE = Path(__file__).resolve().parent.parent
if str(BUILD_CINTERFORGE) not in sys.path:
    sys.path.insert(0, str(BUILD_CINTERFORGE))
