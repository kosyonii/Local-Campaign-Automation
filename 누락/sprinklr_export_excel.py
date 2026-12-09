"""Keep the previous missing-cases command and output location."""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from missing_cases.sprinklr_export_excel import main

    main()
