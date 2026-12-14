#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sci-data-clean : reproducible scientific data-cleaning engine
---------------------------------------------------------------
Deterministic, standard-library-only engine for the "科研数据清洗与处理"
challenge. It reads the runtime case ( /input/case.json + task.md ),
applies five categories of cleaning with per-record change logs, builds a
field-level quality report whose numbers are DERIVED FROM the result table
(never hand-written), and emits a contract-adaptive result.json.

Design rules (from the official workorder / Organizer revision2):
  * Read the actual data + dictionary + per-metric unit/QC rules; do not
    assume source content from labels.
  * Do NOT infer population statistics. Do NOT impute missing/invalid
    source values. Mark, preserve and explain instead of silently filling.
  * Every action must be reversible / logged, so a third party can replay
    and check field by field.

Usage:
  python clean_pipeline.py --input /input/case.json \
      [--task /input/task.md] [--out /app/output/<case_id>] \
      [--config <dir>/config] [--dry-run]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation

MAX_DEPTH = 12
MAX_NODES = 20000


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def _read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, LookupError):
            continue
    raise IOError("cannot decode %s" % path)


def _load_json(path):
    txt, enc = _read_text(path)
    return json.loads(txt), enc


def _is_number(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, (int, float)):
        return True
    if isinstance(x, str):
        s = x.strip()
        if not s:
            return False
        try:
            Decimal(s.replace(",", ""))
            return True
        except InvalidOperation:
            return False
    return False


def _to_decimal(x):
    try:
        if isinstance(x, str):
            return Decimal(x.strip().replace(",", ""))
        return Decimal(str(x))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _slug(s):
    s = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "_", str(s)).strip("_")
    return s or "table"


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "sentinel_values": {
        "below_lod": ["<LOD", "<LOD.", "< lod", "<检出限", "低于检出限", "未检出", "ND", "N.D.", "<MDL", "< mdl"],
        "unmeasured": ["未检测", "未测", "未检测定", "no test", "not tested", "NA", "N/A", "n.a.", "-"],
        "entry_missing": ["", " ", "  ", "NULL", "null", "None", "nan", "NaN", "-999", "-9999", "999999", "****", "?", "未知"],
        "true_zero": ["0", "0.0", "0.00", "零", "0 μg/L"],
        "unit_like": ["mg/L", "μg/L", "ug/L", "mg/mL", "μg/mL", "ppm", "ppb", "mol/L", "mmol/L", "%", "℃", "°C"]
    },
    "unit_conversions": {
        "note": "to_base maps a source unit to a canonical base unit via factor; reversible by keeping original value+unit.",
        "families": {
            "concentration_mass": {
                "base": "mg/L",
                "factors": {"mg/L": 1.0, "μg/L": 0.001, "ug/L": 0.001, "mg/mL": 1000.0, "μg/mL": 1.0, "ppm": 1.0, "ppb": 0.001}
            },
            "concentration_molar": {
                "base": "mol/L",
                "factors": {"mol/L": 1.0, "mmol/L": 0.001, "μmol/L": 0.000001, "umol/L": 0.000001}
            }
        }
    },
    "qc_rules_template": {
        "note": "Fill from the case data dictionary / per-metric QC rules. Empty => engine uses IQR distribution diagnostic only and flags instead of deleting.",
        "fields": {}
    }
}


def load_config(config_dir):
    cfg = {
        "sentinel_values": DEFAULT_CONFIG["sentinel_values"],
        "unit_conversions": DEFAULT_CONFIG["unit_conversions"],
        "qc_rules_template": DEFAULT_CONFIG["qc_rules_template"],
    }
    if config_dir and os.path.isdir(config_dir):
        for key in cfg:
            p = os.path.join(config_dir, key + ".json")
            if os.path.isfile(p):
                try:
                    cfg[key], _ = _load_json(p)
                except Exception as e:
                    sys.stderr.write("WARN config %s failed: %s\n" % (p, e))
    return cfg


# --------------------------------------------------------------------------
# input discovery
# --------------------------------------------------------------------------
def discover_case(case):
    """Return dict with case_id, output_contract, tables, texts, raw_keys."""
    out = {
        "case_id": None,
        "output_contract": None,
        "tables": [],
        "texts": [],
        "raw_keys": [],
    }
    if isinstance(case, dict):
        out["raw_keys"] = list(case.keys())

    id_keys = ("case_id", "caseId", "id", "case", "sample_case", "example_id")
    if isinstance(case, dict):
        for k in id_keys:
            if k in case and isinstance(case[k], (str, int)):
                out["case_id"] = str(case[k])
                break
    if out["case_id"] is None:
        out["case_id"] = "unknown_case"

    contract_keys = ("output_contract", "outputContract", "contract", "output_schema", "result_contract", "expected_output")
    if isinstance(case, dict):
        for k in contract_keys:
            if k in case:
                out["output_contract"] = case[k]
                break

    seen = set()

    def walk(obj, depth, path):
        if depth > MAX_DEPTH or len(seen) > MAX_NODES:
            return
        oid = id(obj)
        if oid in seen:
            return
        seen.add(oid)

        if isinstance(obj, dict):
            # column-oriented table?  {col: [values], col2: [values]}
            vals = list(obj.values())
            if vals and all(isinstance(v, list) for v in vals) and len(vals) >= 1:
                n = max(len(v) for v in vals)
                if n > 0 and all(len(v) in (0, n) for v in vals):
                    rows = []
                    for i in range(n):
                        r = OrderedDict()
                        for k, v in obj.items():
                            r[str(k)] = v[i] if i < len(v) else None
                        rows.append(r)
                    out["tables"].append({"name": path or "table", "rows": rows, "source": path})
                    return
            for k, v in obj.items():
                walk(v, depth + 1, path + "/" + str(k))
            return

        if isinstance(obj, list):
            # row-oriented table?  [ {..}, {..}, ... ]
            if obj and all(isinstance(x, dict) for x in obj):
                out["tables"].append({"name": path or "table", "rows": obj, "source": path})
                return
            for i, v in enumerate(obj):
                walk(v, depth + 1, path + "/[%d]" % i)
            return

        if isinstance(obj, str):
            s = obj.strip()
            # csv / tsv block embedded as text
            if ("\n" in s or "," in s) and len(s) > 8:
                try:
                    sample = s[:4000]
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                    reader = csv.DictReader(io.StringIO(s), dialect=dialect)
                    rows = list(reader)
                    if rows and len(rows[0]) >= 1:
                        out["tables"].append({"name": path or "embedded_csv", "rows": rows, "source": path})
                        return
                except Exception:
                    pass
            rule_like = re.search(r"范围|量程|检出限|主键|单位|字典|QC|缺[失省]码|limit|range|dictionary", s, re.I)
            if (len(s) > 40 or rule_like) and re.search(r"[\u4e00-\u9fff]", s):
                out["texts"].append({"name": path, "content": s})

    walk(case, 0, "case")
    return out


def discover_files(base, out, skip_path=None):
    """Scan directory for case materials (csv/json/md/txt) not already parsed.

    skip_path: absolute path of the primary case.json, which was already parsed
    by discover_case; skipping it prevents double-counting its tables.
    """
    if not base or not os.path.isdir(base):
        return out
    skip_abs = os.path.abspath(skip_path) if skip_path else None
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            ext = fn.lower().rsplit(".", 1)[-1] if "." in fn else ""
            if ext not in ("csv", "tsv", "json", "md", "txt"):
                continue
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, base)
            if os.path.abspath(p) == skip_abs:
                continue
            try:
                if ext in ("csv", "tsv"):
                    txt, _ = _read_text(p)
                    delim = "\t" if ext == "tsv" else ","
                    rows = list(csv.DictReader(io.StringIO(txt), delimiter=delim))
                    if rows:
                        out["tables"].append({"name": rel, "rows": rows, "source": rel})
                elif ext == "json":
                    data, _ = _load_json(p)
                    if fn in ("case.json",) or "case" in fn.lower():
                        d2 = discover_case(data)
                        if d2["output_contract"] and not out["output_contract"]:
                            out["output_contract"] = d2["output_contract"]
                        for t in d2["tables"]:
                            t["source"] = rel
                            out["tables"].append(t)
                else:
                    txt, _ = _read_text(p)
                    out["texts"].append({"name": rel, "content": txt})
            except Exception as e:
                out.setdefault("warnings", []).append("skip %s: %s" % (rel, e))
    return out


# --------------------------------------------------------------------------
# rule extraction from dictionary / texts
# --------------------------------------------------------------------------
def extract_rules(texts, cfg):
    """Best-effort extraction of per-field QC bounds and unit hints from text."""
    rules = {"bounds": {}, "units": {}, "key_candidates": [], "sentinels_extra": defaultdict(set)}
    blob = "\n".join(t.get("content", "") for t in texts)

    # patterns like:  字段/指标  X  范围  0 ~ 100  mg/L
    for m in re.finditer(r"([^\s,，;；:：|]{1,20})\s*(范围|量程|物理上限|上限|下限|limit|range)\s*[:：]?\s*(-?\d+(?:\.\d+)?)\s*[~～\-至]\s*(-?\d+(?:\.\d+)?)", blob):
        field = m.group(1).strip("（）()【】")
        lo, hi = float(m.group(3)), float(m.group(4))
        rules["bounds"][field] = (min(lo, hi), max(lo, hi))

    # unit mentions near a field name
    units = set()
    for fam in cfg["unit_conversions"].get("families", {}).values():
        units.update(fam.get("factors", {}).keys())
    for u in sorted(units, key=len, reverse=True):
        for m in re.finditer(r"([^\s,，;；:：|]{1,16})\s*[\(（]?\s*" + re.escape(u) + r"\s*[\)）]?", blob):
            rules["units"].setdefault(m.group(1).strip("（）()"), u)

    for kw in ("样品编号", "样号", "sample", "sample_id", "样品ID", "受试者", "subject", "时间戳", "timestamp", "时间", "批次", "batch"):
        if kw.lower() in blob.lower():
            rules["key_candidates"].append(kw)
    return rules


def _field_kind(values):
    """infer field semantic kind from its values (ignore __semantic__ markers)."""
    nonnull = [v for v in values
               if v is not None and str(v).strip() != "" and not str(v).startswith("__")]
    if not nonnull:
        return "empty"
    numlike = sum(1 for v in nonnull if _is_number(v))
    if numlike / len(nonnull) >= 0.8:
        return "numeric"
    dateish = sum(1 for v in nonnull if re.match(r"^\d{4}[-/年]\d{1,2}[-/月]\d{1,2}", str(v)))
    if dateish / len(nonnull) >= 0.5:
        return "datetime"
    return "text"


# --------------------------------------------------------------------------
# five cleaning categories -- each returns (rows, changes, meta)
# --------------------------------------------------------------------------
def classify_sentinel(v, cfg, rules):
    """Return (category, canonical) categories: below_lod/unmeasured/entry_missing/true_zero/valid."""
    s = "" if v is None else str(v).strip()
    sv = cfg["sentinel_values"]
    # exact / normalized matching, longest first
    for cat in ("below_lod", "unmeasured", "entry_missing", "true_zero"):
        for tok in sorted(sv.get(cat, []), key=len, reverse=True):
            if s == tok or (tok and s.lower() == tok.lower()):
                if cat == "true_zero":
                    return "true_zero", 0.0
                return cat, None
    if s == "" :
        return "entry_missing", None
    if "<" in s and re.search(r"\d", s):
        return "below_lod", None
    return "valid", v


def clean_missing(rows, cols, cfg, rules, changes):
    """Mark missing semantics; NEVER impute. Returns cleaned rows + per-field stats."""
    stats = defaultdict(lambda: {"below_lod": 0, "unmeasured": 0, "entry_missing": 0, "true_zero": 0, "valid": 0})
    for i, row in enumerate(rows):
        for c in cols:
            cat, canon = classify_sentinel(row.get(c), cfg, rules)
            stats[c][cat] += 1
            if cat != "valid":
                changes.append({
                    "row": i, "column": c, "category": "missing",
                    "original": row.get(c), "cleaned": "__%s__" % cat,
                    "rule": "sentinel/%s" % cat,
                    "reason": "标记语义而非填补：不推断总体统计、不填伪值；下游按标记处理",
                    "reversible": True,
                })
                row["__clean_%s" % c] = "__%s__" % cat
            else:
                row["__clean_%s" % c] = row.get(c)
            if cat == "true_zero":
                row["__clean_%s" % c] = 0.0
    return rows, {c: dict(s) for c, s in stats.items()}


def clean_outliers(rows, cols, cfg, rules, changes, kinds):
    """Physical bounds + IQR diagnostic. FLAG/CAP (only if rule authorizes), never silent delete."""
    stats = defaultdict(lambda: {"flagged": 0, "capped": 0, "kept": 0})
    for c in cols:
        if kinds.get(c) != "numeric":
            continue
        vals = []
        for r in rows:
            d = _to_decimal(r.get("__clean_%s" % c))
            if d is not None:
                vals.append(float(d))
        lo_rule, hi_rule = rules["bounds"].get(c, (None, None))
        lo_iqr = hi_iqr = None
        if len(vals) >= 4:
            sv = sorted(vals)
            n = len(sv)
            q1 = sv[int(0.25 * (n - 1))]
            q3 = sv[int(0.75 * (n - 1))]
            iqr = q3 - q1
            lo_iqr, hi_iqr = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for i, r in enumerate(rows):
            d = _to_decimal(r.get("__clean_%s" % c))
            if d is None:
                continue
            v = float(d)
            viol_phys = (lo_rule is not None and v < lo_rule) or (hi_rule is not None and v > hi_rule)
            viol_iqr = (lo_iqr is not None and (v < lo_iqr or v > hi_iqr))
            if viol_phys or viol_iqr:
                # default FLAG; CAP only when an explicit physical rule exists
                if viol_phys and lo_rule is not None and hi_rule is not None:
                    capped = min(max(v, lo_rule), hi_rule)
                    r["__clean_%s" % c] = capped
                    stats[c]["capped"] += 1
                    changes.append({
                        "row": i, "column": c, "category": "outlier",
                        "original": r.get(c), "cleaned": capped,
                        "rule": "physical_bounds[%s,%s]" % (lo_rule, hi_rule),
                        "reason": "超出物理量程；按数据字典上下限盖帽，保留原值可回退",
                        "reversible": True,
                    })
                else:
                    stats[c]["flagged"] += 1
                    changes.append({
                        "row": i, "column": c, "category": "outlier",
                        "original": r.get(c), "cleaned": r.get("__clean_%s" % c),
                        "rule": "IQR[%.4g,%.4g]" % (lo_iqr, hi_iqr) if lo_iqr is not None else "distribution",
                        "reason": "分布诊断离群；可能是真实高值，仅标记待人工确认，不删除不掩盖",
                        "reversible": True,
                    })
            else:
                stats[c]["kept"] += 1
    return rows, dict(stats)


def _norm(v):
    s = "" if v is None else str(v).strip().lower()
    s = s.replace("μ", "u").replace("µ", "u")
    s = re.sub(r"\s+", "", s)
    return s


def clean_duplicates(rows, cols, cfg, rules, changes, kinds):
    """Dedupe by real primary key + normalized near-duplicates. Keep most complete, log merges."""
    keys = [c for c in cols if any(k.lower() in c.lower() for k in rules["key_candidates"])]
    if not keys:
        keys = [c for c in cols if kinds.get(c) == "text" and "name" in c.lower()]
    if not keys and cols:
        keys = [cols[0]]
    groups = defaultdict(list)
    for i, r in enumerate(rows):
        k = tuple(_norm(r.get(c)) for c in keys)
        groups[k].append(i)
    removed = set()
    stats = {"key_columns": keys, "groups": 0, "duplicate_rows_removed": 0}
    for k, idxs in groups.items():
        if len(idxs) < 2:
            continue
        stats["groups"] += 1
        # keep the row with most non-empty cells (most complete record)
        def completeness(i):
            return sum(1 for c in cols if str(rows[i].get(c, "")).strip() != "")
        keeper = max(idxs, key=completeness)
        for i in idxs:
            if i == keeper:
                continue
            removed.add(i)
            changes.append({
                "row": i, "column": "|".join(keys), "category": "duplicate",
                "original": {c: rows[i].get(c) for c in keys},
                "cleaned": "merged_into_row_%d" % keeper,
                "rule": "primary_key=%s; keep_most_complete" % "+".join(keys),
                "reason": "按真实主键识别重复并合并到信息最完整的一条；同批次近似写法(大小写/空格/单位)已归一化",
                "reversible": True,
            })
    kept_rows = [r for i, r in enumerate(rows) if i not in removed]
    stats["duplicate_rows_removed"] = len(removed)
    return kept_rows, stats


def clean_format_unit(rows, cols, cfg, rules, changes, kinds):
    """Parse datetime to ISO, scientific notation to Decimal string, unit conversion WITH reversible mapping."""
    stats = defaultdict(lambda: {"datetime": 0, "scientific": 0, "unit_converted": 0})
    fams = cfg["unit_conversions"].get("families", {})
    unit_to_fam = {}
    for fname, fam in fams.items():
        for u in fam.get("factors", {}):
            unit_to_fam[_norm(u)] = (fname, fam)
    for i, r in enumerate(rows):
        for c in cols:
            v = r.get("__clean_%s" % c)
            if v is None:
                continue
            if kinds.get(c) == "datetime":
                s = str(v)
                m = re.match(r"^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
                if m:
                    iso = "%04d-%02d-%02d" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
                    if iso != s:
                        r["__clean_%s" % c] = iso
                        stats[c]["datetime"] += 1
                        changes.append({
                            "row": i, "column": c, "category": "format",
                            "original": v, "cleaned": iso, "rule": "datetime->ISO8601",
                            "reason": "日期统一为 ISO8601，保留原始值；不擅自换算时区",
                            "reversible": True,
                        })
                    continue
            s = str(v).strip()
            # scientific notation
            if re.match(r"^[+-]?\d+(\.\d+)?[eE][+-]?\d+$", s):
                d = _to_decimal(s)
                if d is not None:
                    r["__clean_%s" % c] = str(d)
                    stats[c]["scientific"] += 1
                    changes.append({
                        "row": i, "column": c, "category": "format",
                        "original": v, "cleaned": str(d), "rule": "scientific->Decimal(str)",
                        "reason": "科学计数法转精确十进制字符串，不丢精度",
                        "reversible": True,
                    })
                continue
            # unit embedded in value e.g. "3.2 μg/mL"
            um = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*([\u03bcμu]?g/L|mg/L|ug/L|mg/mL|μg/mL|ppm|ppb|mol/L|mmol/L)$", s)
            if um:
                num, unit = um.group(1), um.group(2)
                hit = unit_to_fam.get(_norm(unit))
                if hit:
                    fname, fam = hit
                    factor = fam["factors"][unit]
                    base = fam["base"]
                    conv = float(Decimal(num) * Decimal(str(factor)))
                    r["__clean_%s" % c] = conv
                    r["__unit_orig_%s" % c] = unit
                    stats[c]["unit_converted"] += 1
                    changes.append({
                        "row": i, "column": c, "category": "unit",
                        "original": v, "cleaned": conv,
                        "rule": "unit %s -> %s (x%s)" % (unit, base, factor),
                        "reason": "按单位映射表换算并记录因子与原单位；可逆、不静默丢精度",
                        "reversible": True, "unit_original": unit, "unit_base": base, "factor": factor,
                    })
    return rows, dict(stats)


def materialize(rows, cols):
    """Promote __clean_* into real columns, keep raw snapshot columns."""
    out = []
    for r in rows:
        nr = OrderedDict()
        for c in cols:
            nr[c] = r.get("__clean_%s" % c, r.get(c))
        for k, v in r.items():
            if k.startswith("__unit_orig_"):
                nr[k[len("__"):]] = v
        out.append(nr)
    return out


# --------------------------------------------------------------------------
# contract adaptation
# --------------------------------------------------------------------------
def adapt_contract(contract, internal):
    """Map internal evidence onto output_contract fields when provided."""
    if not contract:
        return internal
    result = OrderedDict()
    if "case_id" in internal:
        result["case_id"] = internal["case_id"]

    def field_value(key, desc):
        text = (str(key) + " " + str(desc)).lower()
        groups = [
            (("clean", "清洗", "table", "data", "结果表", "记录"), internal["cleaned_data"]),
            (("report", "质量", "quality", "缺失率", "清单"), internal["quality_report"]),
            (("change", "日志", "log", "变更", "证据", "evidence"), internal["change_log"]),
            (("anomal", "异常", "missing", "缺失", "outlier"), internal["cleaning_actions"]),
            (("status", "状态"), internal["status"]),
            (("source", "来源", "定位"), internal["sources"]),
            (("uncertain", "不确定"), internal["uncertainty"]),
        ]
        for kws, val in groups:
            if any(k in text for k in kws):
                return val, True
        return None, False

    if isinstance(contract, dict):
        items = contract.items()
    elif isinstance(contract, list):
        items = []
        for it in contract:
            if isinstance(it, dict):
                nm = it.get("name") or it.get("field") or it.get("key")
                if nm:
                    items.append((nm, it.get("description", "")))
    else:
        items = []

    mapped = set()
    for k, v in items:
        # case_id is always filled from the real input, never overwritten
        if str(k).lower() in ("case_id", "caseid", "case", "输入案例标识"):
            result[k] = internal.get("case_id")
            mapped.add(str(k))
            continue
        desc = v if isinstance(v, str) else (v.get("description", "") if isinstance(v, dict) else "")
        val, ok = field_value(k, desc)
        result[k] = val
        if ok:
            mapped.add(k)
        else:
            internal.setdefault("uncertainty", []).append("output_contract 字段 '%s' 未能自动映射，请人工确认" % k)
    result["_evidence"] = {k: internal[k] for k in ("cleaned_data", "quality_report", "change_log", "cleaning_actions", "sources", "uncertainty") if k in internal}
    return result


# --------------------------------------------------------------------------
# report consistency self-check
# --------------------------------------------------------------------------
def consistency_check(cleaned_rows, quality_report, changes):
    """Every reported number must be recomputable from the result table + change log.

    per_field keys are 'table.field'; rows carry their table in __table and use
    the short column name. Missing cells are materialized as '__<semantic>__'.
    """
    problems = []
    n = len(cleaned_rows) if cleaned_rows else 0
    for c, rep in (quality_report.get("per_field") or {}).items():
        short = rep.get("field", c.split(".")[-1])
        table = rep.get("table")
        subset = [r for r in cleaned_rows if table is None or r.get("__table") == table]
        # a cell is "marked missing" when its materialized value is a __semantic__ token
        miss = sum(1 for r in subset
                   if isinstance(r.get(short), str) and r.get(short).startswith("__"))
        if "missing_rate" in rep:
            expected = miss / len(subset) if subset else 0.0
            if abs(float(rep["missing_rate"]) - expected) > 1e-6:
                problems.append("字段 %s missing_rate(%.6f) 与结果表(%.6f)不一致" %
                                (c, float(rep["missing_rate"]), expected))
    by_cat = defaultdict(int)
    for ch in changes:
        by_cat[ch["category"]] += 1
    return {"pass": len(problems) == 0, "problems": problems, "change_counts_by_category": dict(by_cat)}


# --------------------------------------------------------------------------
# main pipeline
# --------------------------------------------------------------------------
def run(input_path, task_path, out_dir, config_dir, dry_run=False):
    case, enc = _load_json(input_path)
    found = discover_case(case)
    if task_path and os.path.isfile(task_path):
        txt, _ = _read_text(task_path)
        found["texts"].append({"name": "task.md", "content": txt})
    case_dir = os.path.dirname(os.path.abspath(input_path))
    found = discover_files(case_dir, found, skip_path=input_path)
    cfg = load_config(config_dir)
    rules = extract_rules(found["texts"], cfg)

    case_id = found["case_id"]
    status = "ok"
    warnings = list(found.get("warnings", []))

    if not found["tables"]:
        status = "partial"
        warnings.append("未从 case.json/材料中探测到表格数据；已保留输入快照与不确定说明")

    internal = OrderedDict()
    internal["case_id"] = case_id
    internal["status"] = status
    internal["input"] = {
        "encoding": enc,
        "tables_detected": [{"name": t["name"], "rows": len(t["rows"])} for t in found["tables"]],
        "dictionary_detected": bool(found["texts"]),
        "text_materials": [t["name"] for t in found["texts"]],
        "raw_top_level_keys": found["raw_keys"],
    }
    internal["sources"] = [t["source"] or t["name"] for t in found["tables"]] + [t["name"] for t in found["texts"]]
    internal["uncertainty"] = list(warnings)

    all_rows, all_cols, changes = [], [], []
    missing_stats, outlier_stats, dup_stats, fmt_stats = {}, {}, {}, {}
    kinds = {}

    for ti, table in enumerate(found["tables"]):
        rows = [OrderedDict(r) for r in table["rows"]]
        if not rows:
            continue
        cols = list(rows[0].keys())
        # remove internal marker columns from processing set
        cols = [c for c in cols if not str(c).startswith("__")]
        for c in cols:
            kinds[c] = _field_kind([r.get(c) for r in rows])

        # Order matters: mark missing -> normalize format/unit -> RE-infer field
        # kinds on cleaned values -> then diagnose outliers -> then dedupe.
        # Otherwise a value like "3.2 mg/L" looks like text and outliers are skipped.
        rows, ms = clean_missing(rows, cols, cfg, rules, changes)
        rows, fs = clean_format_unit(rows, cols, cfg, rules, changes, kinds)
        for c in cols:
            kinds[c] = _field_kind([r.get("__clean_%s" % c) for r in rows])
        rows, os_ = clean_outliers(rows, cols, cfg, rules, changes, kinds)
        rows, ds = clean_duplicates(rows, cols, cfg, rules, changes, kinds)
        cleaned = materialize(rows, cols)

        tag = _slug(table["name"])
        all_cols.append({"table": table["name"], "columns": cols})
        for r in cleaned:
            rr = OrderedDict(r)
            rr["__table"] = table["name"]
            all_rows.append(rr)
        for c, s in ms.items():
            missing_stats["%s.%s" % (tag, c)] = s
        for c, s in os_.items():
            outlier_stats["%s.%s" % (tag, c)] = s
        for c, s in fs.items():
            fmt_stats["%s.%s" % (tag, c)] = s
        dup_stats[tag] = ds

    internal["cleaning_actions"] = {
        "missing": missing_stats,
        "outliers": outlier_stats,
        "duplicates": dup_stats,
        "format_unit": fmt_stats,
        "rules_applied": {
            "sentinel_values": cfg["sentinel_values"],
            "unit_families": cfg["unit_conversions"].get("families", {}),
            "qc_rules": rules["bounds"],
            "key_candidates": rules["key_candidates"],
        },
    }

    # field-level quality report -- EVERY number recomputed from the FINAL result
    # table (post-dedup) so the report can never disagree with the result table.
    per_field = OrderedDict()
    n = len(all_rows)
    rows_by_table = defaultdict(int)
    for r in all_rows:
        rows_by_table[r.get("__table")] += 1
    for cinfo in all_cols:
        tag = _slug(cinfo["table"])
        tname = cinfo["table"]
        trows = [r for r in all_rows if r.get("__table") == tname]
        denom = len(trows)
        for c in cinfo["columns"]:
            key = "%s.%s" % (tag, c)
            # counts derived from the final table
            miss = sum(1 for r in trows
                       if isinstance(r.get(c), str) and r.get(c).startswith("__"))
            tzero = sum(1 for r in trows
                        if isinstance(r.get(c), (int, float)) and not isinstance(r.get(c), bool)
                        and r.get(c) == 0)
            # action counts derived from the change log (same source of truth)
            col_changes = [ch for ch in changes if ch.get("column") == c]
            capped = sum(1 for ch in col_changes
                         if ch["category"] == "outlier" and "physical_bounds" in str(ch.get("rule", "")))
            flagged = sum(1 for ch in col_changes
                          if ch["category"] == "outlier" and "physical_bounds" not in str(ch.get("rule", "")))
            fmt = sum(1 for ch in col_changes if ch["category"] in ("format", "unit"))
            per_field[key] = {
                "field": c,
                "table": tname,
                "rows": denom,
                "missing_count": miss,
                "missing_rate": round(miss / denom, 6) if denom else 0.0,
                "true_zero_count": tzero,
                "outlier_flagged": flagged,
                "outlier_capped": capped,
                "duplicate_groups": dup_stats.get(tag, {}).get("groups", 0),
                "format_conversions": fmt,
            }
    internal["quality_report"] = {
        "rows_in": sum(len(t["rows"]) for t in found["tables"]),
        "rows_out": n,
        "per_field": per_field,
        "consistency": consistency_check(all_rows, {"per_field": per_field}, changes),
    }
    internal["change_log"] = changes
    internal["cleaned_data"] = {"tables": all_cols, "rows": all_rows}

    result = adapt_contract(found["output_contract"], internal)

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        def dump(name, obj):
            with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
                json.dump(obj, f, ensure_ascii=False, indent=2)
        dump("result.json", result)
        dump("change_log.json", changes)
        dump("quality_report.json", internal["quality_report"])
        dump("original_snapshot.json", {"case": case, "tables": [{"name": t["name"], "rows": t["rows"]} for t in found["tables"]]})
        # human-readable report whose numbers equal the JSON
        with open(os.path.join(out_dir, "quality_report.md"), "w", encoding="utf-8") as f:
            f.write("# 数据质量报告（数字由结果表与变更日志计算）\n\n")
            f.write("- 输入行数：%d；输出行数：%d\n" % (internal["quality_report"]["rows_in"], n))
            f.write("- 一致性自检：%s\n\n" % ("通过" if internal["quality_report"]["consistency"]["pass"] else "存在问题：" + str(internal["quality_report"]["consistency"]["problems"])))
            f.write("| 字段 | 记录数 | 缺失数(标记) | 缺失率 | 真零数 | 离群标记 | 离群盖帽 | 重复组 | 格式转换 |\n")
            f.write("|---|---|---|---|---|---|---|---|---|\n")
            for k, p in per_field.items():
                f.write("| %s | %d | %d | %.4f | %d | %d | %d | %d | %d |\n" % (
                    k, n, p["missing_count"], p["missing_rate"], p["true_zero_count"],
                    p["outlier_flagged"], p["outlier_capped"], p["duplicate_groups"], p["format_conversions"]))
        sys.stderr.write("WROTE result.json + evidence to %s\n" % out_dir)

    return result


def main():
    ap = argparse.ArgumentParser(description="reproducible scientific data-cleaning engine")
    ap.add_argument("--input", default="/input/case.json")
    ap.add_argument("--task", default="/input/task.md")
    ap.add_argument("--out", default=None)
    ap.add_argument("--config", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not os.path.isfile(args.input):
        sys.stderr.write("ERROR input not found: %s\n" % args.input)
        sys.exit(2)
    res = run(args.input, args.task, None if args.dry_run else args.out, args.config, args.dry_run)
    if args.dry_run or not args.out:
        json.dump(res, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()
