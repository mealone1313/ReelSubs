import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import generate_kpi_scorecard


class KPIScorecardTests(unittest.TestCase):
    def make_batch(self, root):
        batch = root / "20261122-213823"
        (batch / "run-A").mkdir(parents=True)
        (batch / "run-B").mkdir(parents=True)
        (batch / "ab_comparison.json").write_text(json.dumps({
            "validated_variants": 6,
            "failed_variants": 1,
            "total_variants": 6,
            "over_20_cps": 5,
            "under_1_second": 10,
            "over_7_seconds": 2,
            "overlaps": 1,
            "unknown_speakers": 1,
            "entries": 53,
            "run_time_seconds": 125.25,
            "reproducibility_match": True,
        }), encoding="utf-8")
        return batch

    def test_generates_complete_schema_and_reproducible_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            batch = self.make_batch(Path(tmp))
            first = generate_kpi_scorecard.generate_scorecard(batch)

            output = batch / "kpi_scorecard.json"
            generate_kpi_scorecard.write_scorecard(first, output)
            first_bytes = output.read_bytes()
            second = generate_kpi_scorecard.generate_scorecard(batch)
            generate_kpi_scorecard.write_scorecard(second, output)

            self.assertEqual(first_bytes, output.read_bytes())
            self.assertEqual(first["schema_version"], "kpi-v1")
            self.assertEqual(first["benchmark_batch"], "20261122-213823")
            self.assertEqual(first["source_issue"], 1)
            self.assertEqual(
                set(first["metrics"]),
                {
                    "validated_variants", "failure_rate", "over_20_cps_rate",
                    "under_1s_rate", "over_7s_rate", "overlap_rate",
                    "unknown_speaker_rate", "run_time_seconds",
                    "reproducibility_match", "quality_score",
                },
            )
            self.assertEqual(first["quality_band"], "green")

    def test_missing_required_metric_fails_clearly(self):
        with tempfile.TemporaryDirectory() as tmp:
            batch = self.make_batch(Path(tmp))
            (batch / "ab_comparison.json").write_text(json.dumps({
                "validated_variants": 6,
            }), encoding="utf-8")
            with self.assertRaisesRegex(
                generate_kpi_scorecard.ScorecardError,
                "Missing required KPI value: failure_rate",
            ):
                generate_kpi_scorecard.generate_scorecard(batch)

    def test_cli_writes_default_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            batch = self.make_batch(Path(tmp))
            completed = subprocess.run(
                [sys.executable, "generate_kpi_scorecard.py", str(batch)],
                cwd=Path(__file__).resolve().parent,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            output = batch / "kpi_scorecard.json"
            self.assertTrue(output.is_file())
            document = json.loads(output.read_text(encoding="utf-8"))
            self.assertIn("quality_score", document["metrics"])
            self.assertIn(document["quality_band"], ("green", "yellow", "red"))


if __name__ == "__main__":
    unittest.main()
