"""Keep the existing comment_extractor command and import path."""

import sys

from data_collection import comment_extractor


if __name__ == "__main__":
    comment_extractor.main()
else:
    sys.modules[__name__] = comment_extractor
