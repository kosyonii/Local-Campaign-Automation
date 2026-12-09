"""Keep the existing buzz_volume_adaptor command and import path."""

import sys

from buzz_volume import buzz_volume_adaptor


if __name__ == "__main__":
    buzz_volume_adaptor.main()
else:
    sys.modules[__name__] = buzz_volume_adaptor
