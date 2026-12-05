from apscheduler.triggers.cron import CronTrigger

from secforce_shared.models import ScheduledJob
from chat_api.scheduler.service import build_trigger, describe_schedule


def _job(**kw):
    base = dict(name="t", domain="vulnerability", frequency="weekly", schedule={"time": "08:00", "day_of_week": "mon"}, timezone="America/New_York")
    base.update(kw)
    return ScheduledJob(**base)


def test_weekly_trigger_in_timezone():
    t = build_trigger(_job())
    assert isinstance(t, CronTrigger)
    assert str(t.timezone) == "America/New_York"
    fields = {f.name: str(f) for f in t.fields}
    assert fields["day_of_week"] == "mon" and fields["hour"] == "8" and fields["minute"] == "0"


def test_daily_monthly_hourly():
    assert {f.name: str(f) for f in build_trigger(_job(frequency="daily", schedule={"time": "06:30"})).fields}["hour"] == "6"
    assert {f.name: str(f) for f in build_trigger(_job(frequency="monthly", schedule={"time": "07:00", "day_of_month": 15})).fields}["day"] == "15"
    assert {f.name: str(f) for f in build_trigger(_job(frequency="hourly", schedule={"minute": 5})).fields}["minute"] == "5"


def test_once_in_past_has_no_trigger():
    assert build_trigger(_job(frequency="once", schedule={"run_at": "2001-01-01T00:00:00"})) is None


def test_description_is_human_readable():
    d = describe_schedule(_job())
    assert "Mon" in d and "08:00" in d and "America/New_York" in d
