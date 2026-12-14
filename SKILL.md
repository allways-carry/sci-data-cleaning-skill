---
name: scientific-data-cleaning
description: 科研数据清洗与处理的可复跑工作流。当任务涉及科研聚合表/实验记录表的缺失值、异常值、重复记录、格式与单位转换、数据质量报告时使用该技能。它先读取数据字典与字段语义，再按外置规则逐字段清洗，保留原始值、规则、逐条变更日志与质量报告，保证报告数字与结果表一致、全过程可复跑可核对；绝不推断总体统计、绝不填补缺失或无效的源值。
---

# 科研数据清洗与处理 Skill

给出结果，也保留计算依据。本 Skill 把「科研数据清洗与处理」做成**可复跑、可核对、可回退**的流程，而不是给一段通用脚本。核心价值：每个字段的处理都有明确规则和依据，清洗结果可直接支撑下游统计，整个过程能按记录复跑、逐字段核对。

## 一、何时使用（触发条件）

- 任务是对科研数据表（聚合表转录、仪器导出表、实验记录表）做清洗/处理/质量检查；
- 需要处理缺失值、异常值、重复记录、格式与单位转换、数据质量报告中的一类或多类；
- 要求结果可复核、规则可解释、数字能对得上。

**不适用**：统计建模与假设检验、出版级图表美化、数据库运维与权限治理、实验方案设计、论文写作。遇到这些，明确说明超出本 Skill 边界，不要用清洗能力硬凑。

## 二、铁律（违反即失败）

1. **先读后做**：先读实际输入文件、数据字典、字段语义、每个指标的单位与 QC 规则、清洗工单。不要根据标签臆测源文件内容。
2. **不推断、不填补**：缺失值/无效源值只做语义标记，不填均值、不填 0、不推断总体统计。真值 0 与缺失必须区分。
3. **标记而非掩盖**：异常值默认是"标记待人工确认"，只有在数据字典给出明确物理上下限时才按界限盖帽；绝不静默删除。
4. **数字自洽**：质量报告的缺失率、异常数、重复组、转换记录必须与结果表逐字段对得上。本 Skill 的报告数字全部由最终结果表重算，自检不通过要显式报告。
5. **可逆可回退**：任何转换都保留原始值、映射/因子与变更日志；原始快照单独保存，不覆盖原文件。
6. **诚实**：材料缺失、无法判断、运行失败要分别说明；不得编造案例答案、测试成绩、运行日志或评分。

## 三、运行环境与路径契约

- 输入案例：`/input/case.json`，配套 `/input/task.md`（若存在）与同目录的材料文件（csv/tsv/json/md/txt）。
- 工作目录：`/app/work`（中间产物放这里）。
- 最终产物：`/app/output/<case_id>/`，其中必须包含 `result.json`（含 case_id 与全部 output_contract 字段）。
- Skill 本体安装位置：`/skills/weekly-skill/`；本目录即 Skill 根目录，脚本与配置用相对路径引用。

运行时契约字段以 `case.json` 中的 `output_contract` 为准。引擎会动态读取该契约并把证据映射到契约字段；未识别的字段会在 `uncertainty` 中列出并要求人工确认。

## 四、调用步骤（按顺序执行）

### 步骤 0：确认环境
读取 `/input/case.json` 与 `/input/task.md`。确认 Python 3（标准库即可，无需第三方包）。检查 `case.json` 顶层是否有 `output_contract`，记录其字段名清单。

### 步骤 1：读取语义与规则
从 `case.json` 的材料字段和同目录文件里找到：数据字典、字段语义、每指标单位与 QC 规则（物理上下限、检出限 LOD）、清洗工单、真实主键（样品编号/时间戳/受试者标识/批次）。把发现写进 `sources`。

### 步骤 2：运行清洗引擎
```bash
python <skill_dir>/scripts/clean_pipeline.py \
  --input /input/case.json \
  --task /input/task.md \
  --out /app/output/<case_id> \
  --config <skill_dir>/config
```
引擎自动完成：缺失语义分类 → 单位/格式规范化 → 重算字段类型 → 异常诊断 → 重复识别 → 生成 `result.json`、`change_log.json`、`quality_report.json`、`quality_report.md`、`original_snapshot.json`。

### 步骤 3：核对与修正（关键，不要跳过）
1. 打开 `/app/output/<case_id>/quality_report.json`，确认 `consistency.pass == true`；若为 false，按 `problems` 定位并修正配置后重跑。
2. 打开 `change_log.json`，逐条确认：缺失值的语义分类是否正确（未检测/低于检出限/录入缺失/真值 0）、异常是否该盖帽还是仅标记、去重主键是否正确、单位换算因子是否符合该指标规则。
3. 如数据字典对某字段有特殊编码（如 `-1=拒答`）或专门单位规则，**编辑 `config/` 下的 JSON 覆盖通用规则**，然后重跑步骤 2。规则外置正是为了让修正可复现。
4. 确认 `result.json` 的顶层字段覆盖了 `output_contract` 的每一项；契约中未映射的字段在 `uncertainty` 里说明并人工补齐。

### 步骤 4：整理可交付结果
- 清洗表放在 `cleaned_data.rows`，每行带 `__table` 标明来源表。
- `sources` 列出证据来源定位（数据字典位置、原始字段、QC 规则出处）。
- `uncertainty` 列出无法解释、需人工确认、材料缺失的项。
- `status` 为 `ok`/`partial`/`failed`，部分结果必须写明限制。

### 步骤 5：保留会话日志
把本次真实 Agent 会话按平台要求保存为 `.jsonl` trace，供 `playground trace validate` 与 `submit` 使用。

## 五、五类处理的具体规则

| 类别 | 做法 | 依据/边界 |
|------|------|-----------|
| 缺失值 | 用 `sentinel_values.json` 分类：`below_lod`(低于检出限/<LOD)、`unmeasured`(未检测)、`entry_missing`(-999/空格/NULL)、`true_zero`(显式 0)。前三类标记为 `__语义__`，真值 0 保留为数值 0 | 不填补、不推断；数据字典优先于通用字典 |
| 异常值 | 有物理上下限→按界限盖帽并记 `physical_bounds`；无界限→用 IQR(1.5×) 分布诊断，仅标记 | 不静默删除；离群可能是真实高值，标注意见待人工 |
| 重复记录 | 按真实主键归一化(大小写/空格/μ符号/单位写法)分组，保留信息最完整的一条，其余记 `merged_into_row_N` | 主键来自数据字典；近似重复也要识别 |
| 格式与单位 | 日期→ISO8601；科学计数法→精确 Decimal 字符串；单位按 `unit_conversions.json` 换算到基准单位 | 保留原值与原单位、记录因子，可逆；不静默换算未知单位 |
| 质量报告 | 字段级缺失率/异常数/重复组/转换数，全部由最终结果表与变更日志重算 | 数字必须与结果表一致，自检不通过即报错 |

## 六、异常处理（必须显式说明，不得静默）

- **空表/全列缺失**：`status=partial`，在 `uncertainty` 说明，不编造数据。
- **编码乱码**：按 utf-8→gbk→latin-1 顺序解码，实际使用哪种记入 `input.encoding`。
- **单位不明**：不做换算，标记 `unit_unknown` 待人工，不猜因子。
- **主键冲突**：报告冲突组，保留最完整记录并记录依据，不擅自合并不同批次。
- **文件损坏/权限不足**：`status=failed`，写明具体错误，保留已产出的部分证据。

## 七、最小调用示例（示意，非真实案例结果）

输入（示意）：
```json
{"case_id":"demo","table":[{"样品编号":"S1","浓度":"3.2 mg/L"},{"样品编号":"S2","浓度":"-999"}]}
```
调用：
```bash
python scripts/clean_pipeline.py --input demo_case.json --out demo_out --config config
```
示意输出（result.json 片段，**仅为示意，不代表真实案例结果**）：
```json
{"case_id":"demo","status":"ok","cleaned_data":{"rows":[{"样品编号":"S1","浓度":3.2},{"样品编号":"S2","浓度":"__entry_missing__"}]}}
```

## 八、资源清单

- `scripts/clean_pipeline.py`：纯标准库清洗引擎（Python 3.8+）。
- `config/sentinel_values.json`：缺失/哨兵语义字典（可覆盖）。
- `config/unit_conversions.json`：单位换算映射表（含因子与可逆说明）。
- `config/qc_rules_template.json`：字段级 QC 规则模板与诊断策略。
- `references/method.md`：方法细节与逐字段核对清单。
- `references/troubleshooting.md`：异常与边界处理手册。
- `examples/minimal_case.json`、`examples/example_result.md`：最小示例。

所有文件为 UTF-8 文本，无符号链接；修改配置即可适配新字段，无需改引擎代码。
