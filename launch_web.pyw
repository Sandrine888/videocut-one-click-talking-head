"""Source checkout double-click entry; release uses the same launcher."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from videocut.launcher import main

if __name__ == "__main__":
    main()
