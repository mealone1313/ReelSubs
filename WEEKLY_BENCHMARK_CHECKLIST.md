# Weekly benchmark checklist

- [ ] Run the frozen benchmark protocol for both benchmark passes.
- [ ] Verify Run A and Run B artifacts are saved under the batch folder.
- [ ] Generate the KPI scorecard:

  ```bash
  python3 generate_kpi_scorecard.py "Organized results/Reports/benchmark-v1/<batch-id>"
  ```

- [ ] Review `kpi_scorecard.json` and confirm `quality_score` and `quality_band`.
- [ ] Archive the batch results and any explanation of metric changes.
