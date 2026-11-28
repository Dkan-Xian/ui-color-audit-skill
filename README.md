# ui-color-audit-skill

UI / 品牌配色审计 Skill，遵循 Agent Skills 开放标准，可在 DSH、Claude Code、Codex、WorkBuddy 等宿主加载。

配色沉淀 + 量化审计：把优秀参考图提取成固定方案入库；对新设计按九轮流水线逐项校验，
基于 OKLCH / APCA / WCAG / ΔE00 给出**可验证的数值**，而不是审美形容词。

> **已在 Agensi 市场上架（免费）**：
> <https://www.agensi.io/skills/ui-brand-palette-audit-oklch-apca>
> — 不想手动 clone 的话，可以在那儿一键装到 Claude Code / Cursor / Codex 等 20+ agent。

## 能力

- 三种工作流：素材入库 / 正式审计 / 生成候选配色
- 双分支：`ui`（网页、APP、仪表盘）｜`logo-ad`（LOGO、海报、创意视觉）
- 量化体系：APCA 0.1.9 / WCAG 2.1 / OKLCH / CIEDE2000 / CVD 色盲
- 分级：P0(Floor) / P1·P2(Reflex) / P3(Finish)
- 动作族：`bolder` / `quieter` / `distill`
- 状态机：`candidate`（草稿）→ `approved`（人工门禁后入库）

## 目录结构

```
ui-color-audit-skill/
├── SKILL.md                       加载入口：何时用 + 流程 + 文件索引
├── references/
│   ├── color-engine.md            阈值真值源（唯一判定依据）
│   ├── principles.md              顶层色彩原则与优先级
│   ├── polish-workflow.md         九轮流水线、动作族
│   ├── rubric.md                  双分支打分表、多轴自评
│   └── palette-schema.md          色板库 JSON Schema
├── assets/
│   └── audit-report-template.md   审计报告模板
├── scripts/
│   ├── audit_palette.py           指标计算（零依赖）
│   └── extract_palette.py         图片聚类提取（需 pillow + numpy）
├── data/
│   └── palettes.json              配色库
└── api-contract.md                脚本输入输出契约
```

## 安装

**DSH / Claude Code / Codex**：把整个文件夹放进对应的 skills 目录（`~/.agents/skills/`、`~/.claude/skills/`），下次会话自动扫描。

**Agensi 市场**：在 <https://www.agensi.io/skills/ui-brand-palette-audit-oklch-apca> 一键安装（免费），不用手动放文件夹。

> 从仓库下载时，直接取 ZIP、解压后把文件夹改名为 `ui-color-audit-skill` 即可，不需要任何版本管理工具。

**Claude Code / Codex**：放到各自的 skills 目录（`~/.claude/skills/`、`~/.agents/skills/`）。

> ⚠️ 不要把本 Skill 的全部内容合并成单段 System Prompt。
> 宿主是渐进加载的：`SKILL.md` 触发时才载入，`references/*` 只在需要时读取。
> 全部合并会让数万字符常驻每一轮对话。

## 依赖

```bash
pip install pillow numpy    # 仅 extract_palette.py 需要
```

`audit_palette.py` 是纯标准库实现，零依赖。

> Windows 上没有 `python3` 命令，统一用 `python`。

## 用法

```bash
# 审计一份色板
python scripts/audit_palette.py --palette palette.json --branch ui --pretty

# 从参考图提取并入库
python scripts/extract_palette.py --image ref.png --name "奶油橄榄" \
  --scene ui-web --store data/palettes.json --append
```

## 约定

- 脚本**只计算数值，不判定等级**；P0–P3 的判定全部由 `references/color-engine.md` 定义
- 所有阈值可用命令行覆盖，默认值取自该文档
- 提取出的条目恒为 `candidate`，代码中没有任何路径能产出 `approved`
- `audit_palette.py` 的 WCAG/APCA/ΔE00 均用公开基准值校验（21.00 / 106.04 / 2.0425）

## 许可证

[MIT](LICENSE) © 2026 Dkan-Xian

可自由使用、修改、分发，包括商业用途，保留版权声明即可。
