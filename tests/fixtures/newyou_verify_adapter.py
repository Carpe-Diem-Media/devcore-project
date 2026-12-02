#!/usr/bin/env python3
"""Exercise NewYou's unchanged, pinned ExUnit contract on synthetic tests."""

from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from tools import exunit_ci as ci


def events(mode, units, seed):
    names = [re.fullmatch(r"test/ci_exunit_(case[0-9]+)_test.exs", path)[1] for path in units]
    output = Path("tmp/events.jsonl").resolve()
    subprocess.run(["elixir", "-r", "test/support/ci_exunit_formatter.ex",
                    "tools/ci/fixtures/exunit_events.exs"],
                   env={**os.environ, "NEWYOU_CI_TEST_MODE": mode, "NEWYOU_CI_TEST_EVENTS": str(output),
                        "NEWYOU_FIXTURE_PROFILE": "pass", "NEWYOU_FIXTURE_NAMES": ",".join(names)},
                   stdout=sys.stderr, check=True)
    rows = ci.read_events(output)
    ci.observe(rows, mode, seed)
    return rows


phase = sys.argv[1]
request = json.load(sys.stdin)
evidence = Path(request["evidence"])
response = {"protocol": 1}
if phase == "describe":
    response.update(cache_paths=[], cache_inputs=["tools/exunit_ci.py"],
                    database="new_you_test", role="new_you_test", marker="newyou-disposable")
elif phase == "prepare":
    response["status"] = "prepared"
elif phase == "discover":
    units = sorted(str(path) for path in Path("test").glob("ci_exunit_case*_test.exs"))
    response["rows"] = events("discover", units, request["seed"])
    response["units"] = ci.fingerprint(units)
elif phase == "gates":
    env = {**os.environ, "PGPASSWORD": os.environ["DEVCORE_VERIFY_DB_PASSWORD"]}
    statement = ("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                 "WHERE datname=current_database()")
    marker = subprocess.check_output(["psql", "-XAtq", "-h", env["DEVCORE_VERIFY_DB_HOST"],
                                     "-p", env["DEVCORE_VERIFY_DB_PORT"], "-U", env["DEVCORE_VERIFY_DB_ROLE"],
                                     "-d", env["DEVCORE_VERIFY_DB_NAME"], "-c", statement], env=env, text=True)
    assert marker.strip() == "newyou-disposable:" + request["allocation"]
    response["status"] = "passed"
elif phase == "shard":
    response.update({key: request[key] for key in ("generation", "source", "shard", "allocation", "units")})
    response["rows"] = events("execute", request["units"], request["seed"])
    response["status"] = "executed"
elif phase == "verify":
    discover = json.loads((evidence / "discover/output.json").read_text())
    expected, _, _ = ci.observe(discover["rows"], "discover", request["seed"])
    actual = Counter()
    durations_us = {}
    for index, units in enumerate(request["shards"], 1):
        response_file = json.loads((evidence / f"shard-{index}/output.json").read_text())
        observed, times, _ = ci.observe_shard(response_file["rows"], request["seed"], expected, units, index)
        actual.update(observed)
        durations_us.update({unit: max(1, value) for unit, value in times.items()})
    ci.require(actual == expected, "incomplete independent ExUnit identity coverage")
    response.update(status="complete", source=request["source"], generation=request["generation"],
                    tests=len(actual), durations_us=durations_us)
else:
    raise AssertionError(phase)
print(json.dumps(response))
