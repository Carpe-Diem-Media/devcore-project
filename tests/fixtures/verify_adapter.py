#!/usr/bin/env python3
"""Fixture-only application contract with independent native ExUnit discovery."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time


def command(*args, env=None):
    return subprocess.check_output(args, env=env, text=True, stderr=sys.stderr).strip()


def pg(statement):
    env = {**os.environ, "PGPASSWORD": os.environ["DEVCORE_VERIFY_DB_PASSWORD"]}
    return command("psql", "-XAtq", "-v", "ON_ERROR_STOP=1",
                   "-h", env["DEVCORE_VERIFY_DB_HOST"], "-p", env["DEVCORE_VERIFY_DB_PORT"],
                   "-U", env["DEVCORE_VERIFY_DB_ROLE"], "-d", env["DEVCORE_VERIFY_DB_NAME"],
                   "-c", statement, env=env)


def identities(files, dry):
    script = """
ExUnit.start(autorun: false)
ExUnit.configure(formatters: [FixtureFormatter], seed: 17, exclude: [])
Enum.each(Enum.take(System.argv(), length(System.argv()) - 1), &Code.require_file/1)
if List.last(System.argv()) == "discover" do
  ExUnit.configure(exclude: [:test])
end
result = ExUnit.run()
System.halt(if result.failures == 0, do: 0, else: 1)
"""
    rows = command("elixir", "-pa", "_build", "-e", script, "--", *files, "discover" if dry else "execute")
    events = [row.removeprefix("fixture:").rsplit("|", 1)
              for row in rows.splitlines() if row.startswith("fixture:")]
    assert len({name for name, _ in events}) == len(events)
    return {name: max(1, int(duration)) for name, duration in events}


phase = sys.argv[1]
request = json.load(sys.stdin)
evidence = Path(request["evidence"])
response = {"protocol": 1}
if phase == "describe":
    response.update(cache_paths=["_build"], cache_inputs=["adapter", "fixture_formatter.ex"],
                    role="new_you_test", database="new_you_test", marker="newyou-disposable")
elif phase == "prepare":
    if request["seed"] == 94:
        raise SystemExit(94)
    Path("_build").mkdir()
    command("elixirc", "-o", "_build", "fixture_formatter.ex")
    response["status"] = "prepared"
elif phase == "discover":
    files = sorted(str(path) for path in Path("test").glob("*.exs"))
    response["units"] = {path: command("git", "hash-object", path) for path in files}
    response["identities"] = sorted(identities(files, True))
    assert len(response["identities"]) == len(files)
elif phase == "gates":
    if request["seed"] == 95:
        raise SystemExit(95)
    assert pg("SELECT current_setting('server_version_num')") == "180006"
    response["status"] = "passed"
elif phase == "shard":
    marker = "newyou-disposable:" + request["allocation"]
    assert pg("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
              "WHERE datname=current_database()") == marker
    assert pg("SELECT to_regclass('fixture_records') IS NULL") == "t"
    pg("CREATE TABLE fixture_records (marker text); INSERT INTO fixture_records "
       f"VALUES ('{marker}');")
    env = {**os.environ, "PGPASSWORD": os.environ["DEVCORE_VERIFY_DB_PASSWORD"]}
    probe = """
args = ["-XAtq", "-h", System.fetch_env!("DEVCORE_VERIFY_DB_HOST"), "-p",
        System.fetch_env!("DEVCORE_VERIFY_DB_PORT"), "-U", System.fetch_env!("DEVCORE_VERIFY_DB_ROLE"),
        "-d", System.fetch_env!("DEVCORE_VERIFY_DB_NAME"), "-c", "SELECT marker FROM fixture_records"]
{marker, 0} = System.cmd("psql", args)
IO.write(marker)
"""
    assert command("elixir", "-e", probe, env=env) == marker
    response.update({key: request[key] for key in ("generation", "source", "shard", "allocation", "units")})
    observed = identities(request["units"], False)
    response["identities"] = sorted(observed)
    response["durations_us"] = {f"test/unit{name.split()[-1]}_test.exs": duration
                                for name, duration in observed.items()}
    response["status"] = "executed"
    print(os.environ["DEVCORE_VERIFY_DB_PASSWORD"], file=sys.stderr)
    if request["seed"] == 91:
        raise SystemExit(91)
    if request["seed"] in (92, 93):
        subprocess.Popen(["sleep", "180"], start_new_session=True)
        if request["seed"] == 92:
            time.sleep(180)
elif phase == "verify":
    declared = json.loads((evidence / "discover/output.json").read_text())["identities"]
    observed = []
    durations = {}
    for index, _units in enumerate(request["shards"], 1):
        shard = json.loads((evidence / f"shard-{index}/output.json").read_text())
        observed.extend(shard["identities"])
        assert set(shard["durations_us"]) == set(shard["units"])
        durations.update(shard["durations_us"])
    assert sorted(observed) == declared and len(set(observed)) == len(observed)
    response.update(status="complete", source=request["source"], generation=request["generation"],
                    durations_us=durations)
else:
    raise AssertionError(phase)
print(json.dumps(response))
