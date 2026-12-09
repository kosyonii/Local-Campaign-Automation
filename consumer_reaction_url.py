"""Keep the existing consumer_reaction_url command and import path."""

import sys

from data_collection import consumer_reaction_url


if __name__ == "__main__":
    consumer_reaction_url.main()
else:
    sys.modules[__name__] = consumer_reaction_url
