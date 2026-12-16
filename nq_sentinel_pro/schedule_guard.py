import json, os, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import exchange_calendars as xc

repo = "megancc25-ctrl/codex-investment-research-system"
workflow = "nq-sentinel-daily.yml"
name = "nq-sentinel-market-report"

def gh(*args):
    return subprocess.check_output(["gh", *args], timeout=60)

def due(now, source):
    day = (now - timedelta(hours=22, minutes=13)).date()
    print(now, source, day, flush=True)
    if not xc.get_calendar("XNYS").is_session(str(day)):
        return False
    if source == "backup-timer" and not 30 <= (now.hour * 60 + now.minute - 1320) % 1440 <= 60:
        return False
    if xc.get_calendar("XNYS").session_close(xc.get_calendar("XNYS").next_session(str(day))) <= now + timedelta(minutes=25):
        return False  # avoid collecting a later close
    data = json.loads(gh("api", f"repos/{repo}/actions/artifacts?name={name}&per_page=100"))
    for item in data["artifacts"]:
        if item["created_at"][:10] < str(day):
            break
        run = item["workflow_run"]
        if run["head_branch"] != "main":
            continue
        with tempfile.TemporaryDirectory() as tmp:
            gh("run", "download", str(run["id"]), "-R", repo, "-n", name, "-D", tmp)
            snap = json.loads((Path(tmp)/"verified_cockpit_snapshot.json").read_bytes())
        print(run["id"], snap["market_date"], snap["schema_version"], snap["snapshot_id"])
        if snap["market_date"] >= str(day):
            return False
    return True

if __name__ == "__main__":
    local = sys.argv[1:] == ["dispatch"]
    source = "backup-timer" if local else os.environ["SOURCE"]
    ready = due(datetime.now(timezone.utc), source)
    if local and ready:
        gh("workflow", "run", workflow, "-R", repo, "--ref", "main", "-f", "source=backup")
    elif not local:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("ready=" + str(ready).lower(), file=out)
