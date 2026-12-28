#!/usr/bin/env python3
"""onedata-metric-linter: Zero-dependency OneData Root-Word & Multi-Fact Fan-Out Static Linter.

License: MIT
Statically checks a JSON data warehouse model & metric specification for:
  1. Undeclared column root-word tokens (`ROOT_WORD_UNKNOWN`)
  2. Cross-layer reverse or skip-layer dependencies (`LAYER_VIOLATION`, e.g. ADS -> ODS)
  3. Multi-fact direct JOIN fan-out traps (`FANOUT_DIRECT_FACT_JOIN`) lacking Drill-Across
     per-fact CTE pre-aggregation by conformed dimensions.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any

LAYER_RANK: dict[str, int] = {"ods": 0, "dim": 1, "dwd": 1, "dws": 2, "ads": 3}
BUILTIN_COLUMNS: frozenset[str] = frozenset({"dt", "hr", "etl_ts", "is_deleted"})


def infer_layer(table_name: str) -> str | None:
    prefix = table_name.strip().lower().split("_", 1)[0]
    return prefix if prefix in LAYER_RANK else None


def lint_warehouse_spec(spec: dict[str, Any]) -> dict[str, Any]:
    """Return `{"ok": bool, "issue_count": int, "issues": [...]}` for a warehouse + metric spec."""
    roots: set[str] = {str(r).strip().lower() for r in (spec.get("root_words") or []) if str(r).strip()}
    tables: list[dict[str, Any]] = list(spec.get("tables") or [])
    metrics: list[dict[str, Any]] = list(spec.get("metrics") or [])

    issues: list[dict[str, str]] = []
    fact_tables: set[str] = set()

    for tbl in tables:
        tname = str(tbl.get("name") or "").strip().lower()
        trole = str(tbl.get("role") or "").strip().lower()
        src_layer = infer_layer(tname)
        if trole == "fact" or (src_layer in {"dwd", "dws"} and trole != "dim"):
            fact_tables.add(tname)

        # 1. Check root-word compliance on declared columns
        if roots:
            for col in tbl.get("columns") or []:
                cname = str(col).strip().lower()
                if cname in BUILTIN_COLUMNS:
                    continue
                unknown = [tok for tok in cname.split("_") if tok and tok not in roots]
                if unknown:
                    issues.append({
                        "code": "ROOT_WORD_UNKNOWN",
                        "target": f"{tname}.{cname}",
                        "message": f"Column tokens {unknown} are not registered in standard root_words dictionary.",
                    })

        # 2. Check OneData 4-layer dependency discipline (no ADS -> ODS skip, no reverse DWD -> ADS)
        if src_layer is not None:
            for up in tbl.get("upstream_tables") or []:
                up_name = str(up).strip().lower()
                up_layer = infer_layer(up_name)
                if up_layer is None:
                    continue
                if LAYER_RANK[up_layer] > LAYER_RANK[src_layer]:
                    issues.append({
                        "code": "LAYER_REVERSE_REFERENCE",
                        "target": f"{tname} <- {up_name}",
                        "message": f"Lower layer {src_layer.upper()} must not depend on higher layer {up_layer.upper()}.",
                    })
                elif src_layer == "ads" and up_layer == "ods":
                    issues.append({
                        "code": "LAYER_SKIP_ODS_TO_ADS",
                        "target": f"{tname} <- {up_name}",
                        "message": "ADS mart table references raw ODS table directly; route through DWD/DWS.",
                    })

    # 3. Check metrics for multi-fact direct JOIN fan-out trap
    for m in metrics:
        mname = str(m.get("name") or "unnamed_metric").strip()
        referenced_facts = [str(f).strip().lower() for f in (m.get("fact_tables") or []) if str(f).strip()]
        strategy = str(m.get("join_strategy") or "").strip().lower()
        sql_text = str(m.get("sql") or "")

        if len(set(referenced_facts)) >= 2:
            has_cte_preagg = strategy == "drill_across_cte" or bool(re.search(r"\bWITH\b[\s\S]+\bGROUP\s+BY\b", sql_text, flags=re.I))
            if not has_cte_preagg:
                issues.append({
                    "code": "FANOUT_DIRECT_FACT_JOIN",
                    "target": mname,
                    "message": (
                        f"Metric joins multiple fact tables {sorted(set(referenced_facts))} without "
                        "per-fact CTE pre-aggregation (Drill-Across), causing Cartesian row fan-out inflation."
                    ),
                })

        # Also detect raw SQL joining two known fact tables without WITH ... GROUP BY
        if sql_text and len(fact_tables) >= 2:
            hit_facts = sorted({ft for ft in fact_tables if re.search(rf"\b{re.escape(ft)}\b", sql_text, flags=re.I)})
            if len(hit_facts) >= 2 and not re.search(r"\bWITH\b[\s\S]+\bGROUP\s+BY\b", sql_text, flags=re.I):
                if not any(it["code"] == "FANOUT_DIRECT_FACT_JOIN" and it["target"] == mname for it in issues):
                    issues.append({
                        "code": "FANOUT_DIRECT_FACT_JOIN",
                        "target": mname,
                        "message": f"SQL directly joins multiple fact tables {hit_facts} without CTE pre-aggregation.",
                    })

    return {"ok": len(issues) == 0, "issue_count": len(issues), "issues": issues}


SAMPLE_CLEAN_SPEC: dict[str, Any] = {
    "root_words": ["ord", "id", "cust", "pay", "amt", "channel", "code", "pv", "cnt", "uv", "net", "conv", "rate"],
    "tables": [
        {"name": "dwd_ord_pay_di", "role": "fact", "columns": ["dt", "ord_id", "cust_id", "channel_code", "ord_pay_amt"], "upstream_tables": ["ods_ord_raw"]},
        {"name": "dwd_channel_pv_di", "role": "fact", "columns": ["dt", "channel_code", "pv_cnt", "uv_cnt"], "upstream_tables": ["ods_traffic_raw"]},
        {"name": "ads_channel_conv_da", "role": "mart", "columns": ["dt", "channel_code", "net_pay_amt", "conv_rate"], "upstream_tables": ["dwd_ord_pay_di", "dwd_channel_pv_di"]},
    ],
    "metrics": [
        {
            "name": "channel_pay_conversion_rate",
            "fact_tables": ["dwd_ord_pay_di", "dwd_channel_pv_di"],
            "join_strategy": "drill_across_cte",
        }
    ],
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-dependency OneData Root-Word & Multi-Fact Fan-Out Static Linter")
    parser.add_argument("spec_path", nargs="?", help="Path to JSON warehouse & metric spec file")
    parser.add_argument("--self-check", action="store_true", help="Run built-in clean spec verification")
    args = parser.parse_args(argv)

    if args.self_check:
        res = lint_warehouse_spec(SAMPLE_CLEAN_SPEC)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["ok"] else 1

    if not args.spec_path:
        parser.error("Provide a spec_path JSON file or pass --self-check")

    spec = json.loads(Path(args.spec_path).read_text(encoding="utf-8"))
    res = lint_warehouse_spec(spec)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
