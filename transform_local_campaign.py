"""Keep the existing transform_local_campaign command and import path."""

import sys

from data_processing import transform_local_campaign


if __name__ == "__main__":
    transform_local_campaign.main()
else:
    sys.modules[__name__] = transform_local_campaign
