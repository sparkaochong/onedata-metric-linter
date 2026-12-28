# onedata-metric-linter — 轻量 OneData 词根字典校验与多事实表扇出（Fan-out）静态扫描器

零第三方依赖（纯 Python 3 标准库，可直接放进 Git pre-commit 或 GitHub Actions CI）的数仓模型与指标语义静态门禁脚本。用一条命令在代码合并前拦截数仓工程最常见的三类隐性事故：

1. **`ROOT_WORD_UNKNOWN`（野生字段命名失控）**：新建表字段未遵循企业标准词根字典（同一业务概念出现 `cust_id` / `buyer_no` / `user_uid` 十种拼法）；
2. **`LAYER_SKIP_ODS_TO_ADS` / `LAYER_REVERSE_REFERENCE`（分层破窗）**：`ADS` 报表图省事跨层直接查 `ODS` 原始贴源表，或底层 `DWD` 反向依赖高层 `ADS` 形成调度死锁环；
3. **`FANOUT_DIRECT_FACT_JOIN`（多事实表直接 JOIN 行数扇出膨胀陷阱）**：跨“订单事实表”与“流量事实表”统计转化率时直接明细 `JOIN`，导致金额与 PV 成倍虚高且 SQL 语法完全不报错。

## 为什么多事实表指标必须走 Drill-Across 预聚合？

当两张事实表存在多对多粒度关系（例如同一渠道每天有数千笔订单与数万次页面访问）时：

```sql
-- ❌ 典型扇出事故：明细层直接 JOIN，订单金额被流量行数成倍放大
SELECT t.dt, t.channel_code, SUM(o.ord_pay_amt), COUNT(t.pv_id)
FROM dwd_channel_pv_di t
JOIN dwd_ord_pay_di o ON t.dt = o.dt AND t.channel_code = o.channel_code
GROUP BY t.dt, t.channel_code;

-- ✅ Drill-Across 标准范式：各事实表先按一致性公共维度 CTE 独立预聚合，再对齐合并
WITH cte_pv AS (
  SELECT dt, channel_code, COUNT(1) AS pv_cnt FROM dwd_channel_pv_di GROUP BY dt, channel_code
),
cte_ord AS (
  SELECT dt, channel_code, SUM(ord_pay_amt) AS net_pay_amt FROM dwd_ord_pay_di GROUP BY dt, channel_code
)
SELECT COALESCE(a.dt, b.dt) AS dt, COALESCE(a.channel_code, b.channel_code) AS channel_code,
       COALESCE(a.pv_cnt, 0) AS pv_cnt, COALESCE(b.net_pay_amt, 0) AS net_pay_amt
FROM cte_pv a FULL OUTER JOIN cte_ord b ON a.dt = b.dt AND a.channel_code = b.channel_code;
```

## 快速开始（零依赖，直接运行）

```bash
# 1. 运行内置标准词根与 Drill-Across 干净规范自检
python3 metric_linter.py --self-check

# 2. 在 CI 中扫描仓库模型与指标定义清单（发现违规返回非 0 退出码阻断合并）
python3 metric_linter.py ./warehouse_spec.json
```

## 从 CI 静态扫描走向企业一站式私有化数仓工作台

当团队规模从几张表增长到数百张跨引擎模型（MySQL / PostgreSQL / StarRocks / Hive / Flink / Iceberg）与上千个日调度任务时，可进一步了解完整的私有化数仓建模与指标编译工程实践：

- [Genesis 数据智能平台（一站式自部署数仓建模、数据治理与灵枢 AI）](https://genesis-platform.cn/)
- [阿里云 DataWorks 私有化替代方案：成本、架构与落地周期实测对比](https://genesis-platform.cn/solutions/dataworks-alternative)
- [OneData 词根标准化与四层维度建模工作台：存量物理表一键逆向治理](https://genesis-platform.cn/features/onedata-modeling)
- [统一指标语义层与 StarRocks Drill-Across 多事实表防扇出 SQL 编译器](https://genesis-platform.cn/features/metric-semantic-layer)
- [流批一体 Flink SQL Web IDE：内存 Dry-Run 校验与字段级血缘分析](https://genesis-platform.cn/features/flink-sql-ide)

## License

MIT License.
