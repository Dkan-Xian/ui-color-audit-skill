# 配色库条目规范（Palette Schema）

配色库文件：`data/palettes.json`，是一个可迭代追加的 JSON 库。每条目描述一套已沉淀（或待审核）的固定配色方案，供后续 UI / Logo 设计对标与审核时调取。

## 顶层结构

```json
{
  "version": 1,
  "palettes": [ { ...条目 }, ... ]
}
```

## 条目字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 唯一标识，小写 slug，如 `cream-olive-01`；入库后不可改 |
| `name` | string | 方案中文名，风格化命名，如「奶油橄榄·治愈系」 |
| `created` | string | 入库日期 `YYYY-MM-DD` |
| `source.type` | string | `image`（参考图提取）/ `manual`（人工整理）/ `brand`（自有品牌定稿） |
| `source.image_path` | string | 参考图在 Skill 内的相对路径；无图则留空字符串 |
| `source.note` | string | 来源备注：博主、网站、项目等 |
| `tags` | string[] | 风格标签，建议词表见下 |
| `scenes` | string[] | 适用场景：`ui-web` 网站 / `ui-app` APP / `dashboard` 仪表盘 / `logo` 标志 / `poster` 海报物料 / `ad` 广告 |
| `branch` | string | 审核分支：`logo-ad`（Logo/海报/广告，色相克制）/ `ui`（网站/APP/仪表盘，功能层级）。缺省时按 `scenes` 推断 |
| `max_recommended_hue` | int | 该分支建议色相上限：`logo-ad` 默认 4；`ui` 品牌主辅默认 4（分区识别色另计） |
| `cross_branch_alert` | bool | 跨分支警告：`true` 表示该方案含多分区识别色或等权重并列色块，不可直接套用到另一分支 |
| `vibe` | string | 一句话气质描述，如「克制、温柔、亲近自然」 |
| `roles` | object | 色彩角色定义，见下 |
| `scale` | object | 各彩色角色的 50→900 色阶（可选；落地组件库时补齐） |
| `rules` | string | 该方案的使用禁忌与搭配约定，如「点缀色仅用于 CTA 与角标」 |
| `forbidden_colors` | string[] | 使用者明确禁用的颜色 / 色类（HEX 或色类描述）；候选与审核全程不推荐、不使用 |
| `exemptions` | object[] | 被豁免 / 推翻默认规则的记录，每条 `{ "rule": "", "reason": "" }`；无理由不予采纳 |
| `review_status` | string | `candidate` 初提待审 / `approved` 已沉淀为标准 / `deprecated` 归档停用 |
| `audit_history` | object[] | 闭环复审留痕，每条 `{ "round": 1, "date": "YYYY-MM-DD", "score": 0, "verdict": "", "open_issues": [], "passed": false }` |
| `notes` | string | 审核备注、修改记录 |

## 色彩角色（roles）

| 角色 | 键 | 数量上限 | 说明 |
| --- | --- | --- | --- |
| 品牌主色 | `primary` | 1 | 识别核心；UI 中只用于强引导、品牌触点 |
| 辅助色 | `secondary` | ≤3 | 配合主色，次级表面、卡片、标签 |
| 点缀色 | `accent` | ≤1 | 小面积高光、角标、装饰；面积最小 |
| 中性色 | `neutral` | 1 组 | 背景 `bg`、正文 `text_primary`、次要文字 `text_secondary`、描边 `border`；UI 条目可带 `share` 表示基底占比 |
| 语义色 | `semantic`（可选） | 固定 4 | `success` / `warning` / `error` / `info`，含义独立于品牌色 |
| 分区识别色 | `segment_colors`（仅 `ui` 分支） | ≤4 | 卡片 / 模块分区用色，数组 `[{ "hex": "#…", "note": "…" }]`；不计入品牌主辅色相，禁止当作通用按钮色 |

彩色角色对象：

```json
"primary": { "hex": "#73A888", "share": 0.25, "note": "品牌主色" }
```

- `hex`：大写 6 位 HEX；必填
- `share`：建议面积/使用权重 0–1；海报物料按真实面积，UI 按角色使用权重；Logo 可省略
- `note`：角色用途备注

## 标签建议词表

- 气质：`低饱和` `高饱和` `克制` `活泼` `复古` `现代` `极简` `自然` `温柔` `冷峻`
- 色系：`大地色` `奶油色` `莫兰迪` `自然绿` `暖橙` `沉静蓝` `中性灰`
- 场景补充：`电商` `生活方式` `科技` `教育` `金融`

## 迭代规则

1. 新提取的条目先标 `candidate`，经对应分支的审核量表（见 `rubric.md`）通过后转 `approved`。
2. 入库时必须标注 `branch`：Logo / 海报 / 广告走 `logo-ad`；网站 / APP / 仪表盘走 `ui`。
3. 含 ≥3 个分区识别色的 UI 条目，置 `cross_branch_alert: true`，备注「禁止直接用于 Logo/品牌 KV」。
4. 入库前查重：`primary.hex` 相同或色相/明度高度接近时，合并进既有条目，不要新增重复方案。
5. `deprecated` 条目保留在库中供历史对照，不再作为审核对标标准。
6. 每次修改条目，在 `notes` 追加日期与变更说明。

> （注：部分内容由豆包 AI 生成）