"""Keep the existing llm_analysis_pipeline command and import path."""

import sys

from data_processing import llm_analysis_pipeline


if __name__ == "__main__":
    llm_analysis_pipeline.main()
else:
    sys.modules[__name__] = llm_analysis_pipeline
