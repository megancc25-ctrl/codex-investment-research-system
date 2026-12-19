import hashlib
import io
import json
import os
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import exchange_calendars as xc
from quality import accepted, REVISION

repo = "megancc25-ctrl/codex-investment-research-system"
workflow = "nq-sentinel-daily.yml"
name = "nq-sentinel-market-report"
filename = "verified_cockpit_snapshot.json"


def api(path, *args):
    return subprocess.check_output(["gh", "api", f"repos/{repo}/actions/{path}", *args], timeout=60)


def before_deadline(day, instant):
    # Midnight UTC is 08:00 Beijing on the next calendar day.
    return instant.astimezone(timezone.utc).date() == date.fromisoformat(day)


def target(created, now, source, requested, cron=None):
    if source == "schedule":
        slots = {f"{minute} {hour} * * {i}": i
                 for hour, minute in [(21, 17), (22, 13), (23, 21)] for i in range(1, 6)}
        if cron not in slots:
            raise ValueError(f"ambiguous schedule slot: {cron!r}, created={created}")
        day = created.date() - timedelta(days=(created.isoweekday()-slots[cron]) % 7)
    elif source in ("backup", "manual"):
        day = date.fromisoformat(requested)
    else:
        raise ValueError(f"unknown source: {source}")
    slot = datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(hours=22, minutes=13)
    if source == "schedule":
        minute, hour = map(int, cron.split()[:2])
        slot = slot.replace(hour=hour, minute=minute)
    if source == "backup" and not 17 <= (created-slot).total_seconds()/60 < 48:
        raise ValueError("outside backup window")
    cal = xc.get_calendar("XNYS")
    if not cal.is_session(str(day)):
        print("non-session", source, day)
        return None
    if created < slot or now + timedelta(minutes=25) >= cal.session_close(cal.next_session(str(day))):
        raise ValueError(f"outside target session: {day}, created={created}, now={now}")
    return str(day)


def download(item):
    raw = api(f"artifacts/{item['id']}/zip")
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    if digest != item["digest"]:
        raise ValueError("artifact digest mismatch")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if z.namelist() != [filename]:
            return {}  # legacy multi-file exports are not published v2 snapshots
        body = z.read(filename)
    print(item["id"], digest, hashlib.sha256(body).hexdigest())
    try:
        return json.loads(body)
    except (ValueError, UnicodeError):
        return {}


def delivered(day):
    page = 1
    while True:
        items = json.loads(api(f"artifacts?name={name}&per_page=100&page={page}"))["artifacts"]
        for item in items:
            run = item["workflow_run"]
            if item["expired"] or item["created_at"][:10] < day or run["head_branch"] != "main":
                continue
            s = download(item)
            if (accepted(s, day) and s.get("commit") == run["head_sha"] and s.get("run_id") == str(run["id"])
                    and json.loads(api(f"runs/{run['id']}"))["path"] == ".github/workflows/" + workflow):
                return True
        if len(items) < 100:
            return False
        page += 1


def dispatch(now):
    log = Path(__file__).with_name("backup.jsonl")
    event = dict(source="backup", triggered_local=now.astimezone().isoformat())
    def record():
        with log.open("a", encoding="utf8") as out:
            print(json.dumps(event), file=out)
    record()
    try:
        day = target(now, now, "backup", str(now.date()))
    except ValueError as exc:
        event.update(rejected=str(exc))
        record()
        raise
    if day:
        response = json.loads(api(f"workflows/{workflow}/dispatches", "-f", "ref=main",
                                  "-f", "inputs[source]=backup", "-f", f"inputs[target_date]={day}",
                                  "-H", "X-GitHub-Api-Version: 2026-03-10"))
        run_id = response["workflow_run_id"]
        event.update(run_id=run_id, target_date=day)
        record()
        event.update(sha=json.loads(api(f"runs/{run_id}"))["head_sha"])
        record()


if __name__ == "__main__":
    now = datetime.now(timezone.utc)
    if sys.argv[1:] == ["dispatch"]:
        dispatch(now)
    else:
        source = os.environ["SOURCE"]
        created = json.loads(api("runs/" + os.environ["GITHUB_RUN_ID"]))["created_at"]
        day = target(datetime.fromisoformat(created.replace("Z", "+00:00")), now, source,
                     os.getenv("REQUESTED"), os.getenv("CRON"))
        print("created", created, "cron", os.getenv("CRON"), "target", day,
              "before_0800_bjt", bool(day and before_deadline(day, now)))
        ready = bool(day and not delivered(day))
        print(source, day, REVISION, "collect", ready)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("ready=" + str(ready).lower(), file=out)
            print("day=" + str(day), file=out)
