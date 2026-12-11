"""Tests for GhostWire Sentinel MVP detection behavior."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent.allowlist import apply_allowlist, load_allowlist
from agent.baseline.approval import append_history, approve_snapshot, snapshot_hash
from agent.collectors.connections import parse_connections
from agent.detectors.anomaly import detect_anomalies
from agent.detectors.beaconing import detect_beaconing
from agent.detectors.persistence import detect_persistence
from agent.report import build_anomaly_report, build_markdown_report, build_timeline_report, top_priorities


ROOT = Path(__file__).resolve().parents[1]


def load_sample(name: str) -> dict:
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))


class DetectionTests(unittest.TestCase):
    """MVP detection tests."""

    def test_detects_baseline_drift(self) -> None:
        baseline = load_sample("baseline-snapshot.json")
        current = load_sample("current-snapshot.json")

        findings = detect_anomalies(current, baseline)

        kinds = {finding["kind"] for finding in findings}
        self.assertIn("baseline.new_cron_jobs", kinds)
        self.assertIn("baseline.new_ssh_keys", kinds)
        self.assertIn("baseline.new_services", kinds)

    def test_detects_persistence_patterns(self) -> None:
        current = load_sample("current-snapshot.json")

        findings = detect_persistence(current)

        self.assertTrue(any(finding["kind"] == "persistence.cron" for finding in findings))
        self.assertTrue(any(finding["kind"] == "persistence.service" for finding in findings))

    def test_detects_suspicious_connection_and_repetition(self) -> None:
        current = load_sample("current-snapshot.json")

        findings = detect_beaconing(current["connections"])

        self.assertTrue(any(finding["kind"] == "connection.suspicious" for finding in findings))
        self.assertTrue(any(finding["kind"] == "connection.repeated_remote" for finding in findings))

    def test_report_contains_findings_summary(self) -> None:
        baseline = load_sample("baseline-snapshot.json")
        current = load_sample("current-snapshot.json")
        findings = [
            *detect_anomalies(current, baseline),
            *detect_persistence(current),
            *detect_beaconing(current["connections"]),
        ]

        report = build_markdown_report(findings, current, baseline)

        self.assertIn("GhostWire Sentinel Incident Report", report)
        self.assertIn("Total findings", report)
        self.assertIn("Priority Queue", report)
        self.assertIn("Recommended next step", report)
        self.assertIn("New SSH key observed outside baseline", report)

    def test_report_builds_anomaly_breakdown(self) -> None:
        baseline = load_sample("baseline-snapshot.json")
        current = load_sample("current-snapshot.json")
        findings = [
            *detect_anomalies(current, baseline),
            *detect_persistence(current),
            *detect_beaconing(current["connections"]),
        ]

        report = build_anomaly_report(findings, current, baseline)
        priorities = top_priorities(findings)

        self.assertEqual("critical", priorities[0]["severity"])
        self.assertIn("Detection Breakdown", report)
        self.assertIn("baseline.new_ssh_keys", report)

    def test_allowlist_suppresses_matching_finding(self) -> None:
        baseline = load_sample("baseline-snapshot.json")
        current = load_sample("current-snapshot.json")
        findings = detect_anomalies(current, baseline)

        active, suppressed = apply_allowlist(findings, load_allowlist(ROOT / "rules/allowlist.json"))

        self.assertTrue(any(item["kind"] == "baseline.new_processes" for item in suppressed))
        self.assertFalse(any(item["kind"] == "baseline.new_processes" for item in active))

    def test_timeline_report_includes_suppressed_count(self) -> None:
        baseline = load_sample("baseline-snapshot.json")
        current = load_sample("current-snapshot.json")
        findings = [
            *detect_anomalies(current, baseline),
            *detect_persistence(current),
            *detect_beaconing(current["connections"]),
        ]
        active, suppressed = apply_allowlist(findings, load_allowlist(ROOT / "rules/allowlist.json"))

        report = build_timeline_report(active, current, baseline, suppressed)

        self.assertIn("GhostWire Sentinel Timeline Report", report)
        self.assertIn("Allow-listed findings suppressed", report)

    def test_approves_baseline_with_hash_metadata(self) -> None:
        baseline = load_sample("baseline-snapshot.json")

        approved, record = approve_snapshot(baseline, "tester", "unit test")

        self.assertEqual(record["snapshot_hash"], snapshot_hash(baseline))
        self.assertEqual("tester", approved["metadata"]["baseline_approval"]["approved_by"])

    def test_history_is_idempotent_by_snapshot_hash(self) -> None:
        baseline = load_sample("baseline-snapshot.json")
        _, record = approve_snapshot(baseline, "tester", "unit test")

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            append_history(path, record)
            history = append_history(path, record)

        self.assertEqual(1, len(history))

    def test_parses_ss_and_netstat_columns(self) -> None:
        ss = (
            "Netid State Recv-Q Send-Q Local Address:Port Peer Address:Port Process\n"
            'tcp ESTAB 0 0 10.0.0.5:51000 198.51.100.77:4444 users:(("python",pid=42,fd=3))\n'
            "udp UNCONN 0 0 10.0.0.5:68 10.0.0.1:67\n"
        )
        netstat = (
            "Active Internet connections (w/o servers)\n"
            "Proto Recv-Q Send-Q Local Address Foreign Address State PID/Program name\n"
            "tcp 0 0 10.0.0.5:51000 198.51.100.77:4444 ESTABLISHED 42/python\n"
            "udp 0 0 10.0.0.5:68 10.0.0.1:67 1/systemd\n"
        )

        ss_rows = parse_connections(ss, "ss")
        netstat_rows = parse_connections(netstat, "netstat")

        self.assertEqual(("ESTAB", "10.0.0.5:51000", "198.51.100.77:4444"), (ss_rows[0]["state"], ss_rows[0]["local"], ss_rows[0]["remote"]))
        self.assertEqual(("10.0.0.1:67", ""), (ss_rows[1]["remote"], ss_rows[1]["process"]))
        self.assertEqual(("ESTABLISHED", "198.51.100.77:4444", "42/python"), (netstat_rows[0]["state"], netstat_rows[0]["remote"], netstat_rows[0]["process"]))
        self.assertEqual(("", "10.0.0.1:67", "1/systemd"), (netstat_rows[1]["state"], netstat_rows[1]["remote"], netstat_rows[1]["process"]))

    def test_report_evidence_cannot_break_code_span(self) -> None:
        current = load_sample("current-snapshot.json")
        finding = {"kind": "persistence.process", "severity": "medium", "summary": "x", "evidence": {"args": "a` [click](http://x) `b"}}

        report = build_markdown_report([finding], current)

        self.assertIn("- Evidence: `args=a' [click](http://x) 'b`", report)


if __name__ == "__main__":
    unittest.main()
