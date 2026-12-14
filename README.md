# 科研数据清洗与处理 Skill

Bohrium Playground 玻尔科学空间高校挑战赛 · 北京化工大学分站赛第二期

赛题：科研数据清洗与处理（challenge-a0e888fa）

一个可复跑、可核对、可回退的科研数据清洗 Skill：覆盖缺失值、异常值、重复记录、格式与单位转换、数据质量报告五类处理，先读数据字典与字段语义，再按外置规则逐字段清洗，保留原始值、规则、逐条变更日志与质量报告，保证报告数字与结果表一致。

## 结构

- SKILL.md — Skill 本体（入口，含 YAML frontmatter）
- scripts/clean_pipeline.py — 纯标准库清洗引擎
- config/ — 哨兵值/单位换算/QC 规则外置配置
- references/ — 逐字段核对清单、异常边界手册
- examples/ — 最小调用示例
- SUBMISSION.md — 提交说明（好任务/好作品/好效果）
- GITHUB_URL.txt — 本仓库公开链接

提交包本体即本仓库根目录。

