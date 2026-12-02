#!/usr/bin/env python3
"""On this day: which items were taken on today's date in past years (the gallery's On this day view).

Pure functions over the date the gallery already shows for each item (gallery.load_sidecar: the sidecar's
date when it has one, so a fix-dates or Fix date correction wins, else the date guessed from the file name,
folder or file time), as "YYYY-MM-DD HH:MM". The gallery calls matches() from App.matches, so the view
hides flagged, quarantined, erased, trashed and gone items exactly as every other view does.

Rules (docs/gallery.md, "On this day"):
- "Today" is the local date of the machine the gallery runs on (datetime.date.today()), the same clock the
  page's own times use; an item's date is its wall-clock time as taken, with no zone conversion.
- Past years only: an item from this year (or a later, wrong year) is left out.
- Feb 29: in a leap year it shows on Feb 29 only. In other years there is no Feb 29, so those items show on
  Feb 28, with that day's own items.
- The value of the filter (`day=` on /api/list) is "today" or a date "YYYY-MM-DD" standing in for today.

  python3 -I media_intake/on_this_day.py [YYYY-MM-DD]   (prints the day it would show, and its year cut)
"""
import calendar
import datetime
import re
import sys

DAY = re.compile(r"(\d{4})-(\d\d)-(\d\d)")


def today():
    """The local date (the gallery machine's time zone)."""
    return datetime.date.today()


def target(value, now=None):
    """The date the view stands on: "today" (or empty) is now (default: today()); "YYYY-MM-DD" is that date.
    Anything else raises ValueError."""
    v = (value or "today").strip()
    if v == "today":
        return now or today()
    m = DAY.fullmatch(v)
    if not m:
        raise ValueError("day: today or YYYY-MM-DD")
    return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))  # ValueError on a date that isn't


def month_days(day):
    """The (month, day) pairs that show on `day`: its own, plus (2, 29) on Feb 28 of a year with no Feb 29."""
    out = {(day.month, day.day)}
    if (day.month, day.day) == (2, 28) and not calendar.isleap(day.year):
        out.add((2, 29))
    return out


def matches(date, day):
    """True when an item dated `date` ("YYYY-MM-DD..." as the gallery keeps it) shows on `day`: the same month
    and day (month_days) in an earlier year."""
    m = DAY.match(date or "")
    if not m:
        return False
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return y < day.year and (mo, d) in month_days(day)


def by_year(dates, day):
    """{year: [date, ...]} of the dates that show on `day`, newest year first, each year's dates newest first:
    the view's groups (the page heads each group with its year)."""
    out = {}
    for s in sorted((s for s in dates if matches(s, day)), reverse=True):
        out.setdefault(int(s[:4]), []).append(s)
    return out


if __name__ == "__main__":
    d = target(sys.argv[1] if len(sys.argv) > 1 else "today")
    days = ", ".join(f"{m:02d}-{x:02d}" for m, x in sorted(month_days(d)))
    print(f"{d.isoformat()}: items dated {days} in years before {d.year}")
