"""Keep the existing raw_to_processed command and import path."""

import sys

from data_processing import raw_to_processed


if __name__ == "__main__":
    raw_to_processed.main()
else:
    sys.modules[__name__] = raw_to_processed
