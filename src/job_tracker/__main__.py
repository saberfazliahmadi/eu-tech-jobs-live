"""Allow ``python -m job_tracker`` to run the daily sync pipeline."""

from job_tracker.main import main

raise SystemExit(main())
