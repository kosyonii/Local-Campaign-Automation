"""Keep the existing media_extractor command and import path."""

import sys

from data_collection import media_extractor


if __name__ == "__main__":
    media_extractor.main()
else:
    sys.modules[__name__] = media_extractor
