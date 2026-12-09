"""Keep the existing upload_to_bq command and import path."""

import sys

from bigquery_upload import upload_to_bq


if __name__ == "__main__":
    upload_to_bq.main()
else:
    sys.modules[__name__] = upload_to_bq
