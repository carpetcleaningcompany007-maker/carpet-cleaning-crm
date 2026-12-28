"""Links to add a UK appointment to a customer's calendar."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo


def customer_calendar_links(day, clock, business, address, end_clock=""):
    try:
        start = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("Europe/London"))
        end = None
        if end_clock:
            end = datetime.strptime(f"{day} {end_clock}", "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("Europe/London"))
            if end <= start:
                end = None
        assumed = end is None
        end = end or start + timedelta(hours=1)
        title = f"Cleaning appointment with {business}"
        desc = "Arrival time is approximate. Please contact us if anything changes."
        start_utc = start.astimezone(timezone.utc)
        end_utc = end.astimezone(timezone.utc)
        google = "https://calendar.google.com/calendar/render?" + urlencode({"action": "TEMPLATE", "text": title, "dates": start_utc.strftime("%Y%m%dT%H%M%SZ") + "/" + end_utc.strftime("%Y%m%dT%H%M%SZ"), "details": desc, "location": address})
        outlook = "https://outlook.live.com/calendar/0/deeplink/compose?" + urlencode({"path": "/calendar/action/compose", "rru": "addevent", "subject": title, "startdt": start_utc.isoformat().replace("+00:00", "Z"), "enddt": end_utc.isoformat().replace("+00:00", "Z"), "body": desc, "location": address})
        return {"google": google, "outlook": outlook, "assumed_duration": assumed}
    except (TypeError, ValueError):
        return None
