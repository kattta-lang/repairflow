"""Звірка доказів ПЗ3 та захищених гілок. Секрети не виводяться й не зберігаються."""

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "docs" / "pz3" / "results"


def run(*args):
    return subprocess.check_output(args, cwd=ROOT, encoding="utf-8").strip()


def main():
    result = {"verified_at": datetime.now(timezone.utc).isoformat(), "branch": run("git", "branch", "--show-current"),
              "checked_code_commit": run("git", "rev-parse", "HEAD")}
    protected = {"main": "f04696a6b4de2ae78f5e318aafa2c435e923d408", "feature/requests": "f04696a6b4de2ae78f5e318aafa2c435e923d408",
                 "ak/A1-migrations": "1b9e0c45d5c79fd6403447c526521c30ccd53b97", "mb/M1-migrations": "5566ce02f1025ddd1b01e8f8348252a1d4c16575"}
    for branch, expected in protected.items():
        assert run("git", "rev-parse", branch) == expected, branch + " змінено"
    result["protected_branches"] = protected
    assert not run("git", "diff", "ak/A1-migrations", "--", "services/requests/migrations/001_requests.sql")
    assert not run("git", "diff", "mb/M1-migrations", "--", "services/resources/migrations/001_resources.sql")
    changed = run("git", "diff", "origin/main", "--name-only").splitlines()
    assert not any(re.search(r"(^templates/|^services/(auth|assignment)/|/app/core/|/migrations/core/|/tests/core/|/Dockerfile$|/requirements[^/]*$|^docker-compose.yml$)", path) for path in changed)
    run("git", "merge-base", "--is-ancestor", "origin/main", "HEAD")
    run("git", "check-ignore", ".env")
    run("git", "diff", "--check")
    run("docker", "compose", "config", "--quiet")
    result["original_migrations_unchanged"] = True
    result["shared_framework_and_other_services_unchanged"] = True
    result["pytest"] = {}
    for suite, expected in {"requests": 367, "resources": 174, "auth": 106, "assignment": 100, "e2e": 17}.items():
        root = ET.parse(RESULTS / (suite + ".xml")).getroot()
        cases = root.findall(".//testcase")
        assert len(cases) == expected and not root.findall(".//failure") and not root.findall(".//error") and not root.findall(".//skipped"), suite
        result["pytest"][suite] = {"passed": len(cases), "failed": 0, "skipped": 0}
    result["pytest_total"] = sum(value["passed"] for value in result["pytest"].values())
    browser = json.loads((RESULTS / "browser-pz3.json").read_text(encoding="utf-8"))
    assert len(browser["checks"]) == 10 and all(c["passed"] for c in browser["checks"]) and not browser["errors"]
    core_log = (RESULTS / "browser-core.txt").read_text(encoding="utf-8-sig")
    assert "FAIL" not in core_log and "усі перевірки пройдено" in core_log
    result["browser"] = {"core": len(re.findall(r"^OK", core_log, re.M)), "pz3": len(browser["checks"])}
    scenarios = json.loads((RESULTS / "scenarios.json").read_text(encoding="utf-8"))
    assert {s["scenario"] for s in scenarios} == {"S1", "S2", "S3", "S4", "S5"}
    trace = (RESULTS / "correlation.log").read_text(encoding="utf-8-sig").splitlines()
    for scenario in scenarios:
        rows = [line for line in trace if scenario["correlation_id"] in line]
        assert all(any(line.startswith("rf-" + name + " ") for line in rows) for name in ("auth", "requests", "resources", "assignment"))
    result["scenarios"] = {s["scenario"]: "passed; correlation ID in all four services" for s in scenarios}
    result["runtime"] = {}
    query = "SELECT json_build_object('pending', count(*) FILTER (WHERE published_at IS NULL AND failed_at IS NULL), 'failed', count(*) FILTER (WHERE failed_at IS NOT NULL)) FROM outbox"
    for name in ("auth", "requests", "resources", "assignment"):
        details = json.loads(run("docker", "inspect", "rf-" + name))[0]
        assert details["State"]["Status"] == "running" and details["State"]["Health"]["Status"] == "healthy"
        counters = json.loads(run("docker", "exec", "rf-" + name + "-db", "psql", "-U", name + "_svc", "-d", name, "-At", "-c", query))
        assert counters == {"pending": 0, "failed": 0}, name + ": outbox не порожній"
        result["runtime"][name] = {"healthy": True, "outbox": counters}
    pdf = (ROOT / "docs" / "pz3" / "RepairFlow-PZ3.pdf").read_bytes()
    assert pdf.startswith(b"%PDF-") and b"%%EOF" in pdf[-100:]
    result["pdf"] = {"bytes": len(pdf), "pages": len(re.findall(rb"/Type\s*/Page\b", pdf))}
    (RESULTS / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"pytest": result["pytest_total"], "browser": result["browser"], "S1-S5": "passed", "pdf": result["pdf"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
