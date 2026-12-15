import os
from datetime import datetime, timezone
import exchange_calendars as calendars


def check_close(date):
    now = datetime.now(timezone.utc)
    calendar = calendars.get_calendar("XNYS")
    session = calendar.date_to_session(now.date(), direction="previous")
    if calendar.session_close(session) > now:
        session = calendar.previous_session(session)
    expected = str(session.date())
    print("expected_close", expected, "vendor_close", date, "quality UNVERIFIED")
    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and session.date() != now.date():
        raise ValueError("No new closed session today, suppress duplicate upload")
    if date != expected:
        raise ValueError(f"Blocked stale or future artifact: {date} vs {expected}")
