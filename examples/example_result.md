# 最小调用示例的示意输出（非真实案例结果）

用 `examples/minimal_case.json` 运行：

```bash
python scripts/clean_pipeline.py \
  --input examples/minimal_case.json \
  --out /tmp/demo_out \
  --config config
```

`result.json` 关键片段（**示意，不代表任何真实案例结果**）：

```json
{
  "case_id": "demo-case",
  "status": "ok",
  "cleaned_table": {
    "rows": [
      {"样品编号":"S001","浓度":3.2,"日期":"2024-01-05","检测限":"__below_lod__"},
      {"样品编号":"S002","浓度":"__entry_missing__","日期":"2024-01-06","检测限":0.05},
      {"样品编号":"S003","浓度":500.0,"日期":"2024-01-07","检测限":"__unmeasured__","_note":"1.2e3 超物理上限500，按字典盖帽"},
      {"样品编号":"S004","浓度":0.0,"日期":"2024-01-08","检测限":0.0}
    ]
  },
  "quality_report": {
    "consistency": {"pass": true, "problems": []}
  },
  "uncertainty": []
}
```

要点（示意）：

- `S001`/`s001` 近似重复（大小写）合并为一条，保留信息最完整者；
- `3.2 mg/L`→`3.2`（单位换算，因子记录可回退）；
- `-999` 标为 `__entry_missing__`、`<LOD` 标为 `__below_lod__`、`0` 保留为真零；
- `1.2e3` 超物理上限 500 → 盖帽，理由与规则在 `change_log`；
- 日期统一为 ISO8601；
- 报告 `consistency.pass=true`，缺失率等数字与结果表逐字段一致。

运行产物清单：`result.json`、`change_log.json`、`quality_report.json`、`quality_report.md`、`original_snapshot.json`。
