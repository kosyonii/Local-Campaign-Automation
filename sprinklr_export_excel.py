"""Keep the existing sprinklr_export_excel command and import path."""

import sys

from data_collection import sprinklr_export_excel


if __name__ == "__main__":
    sprinklr_export_excel.main()
else:
    sys.modules[__name__] = sprinklr_export_excel
