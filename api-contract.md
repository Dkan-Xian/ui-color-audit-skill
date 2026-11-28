# Python 脚本接口契约

> 本文件是 `scripts/` 下两个脚本的对外契约。改动脚本前先改这里。
> 判定阈值以 `references/color-engine.md` 为唯一真值；本文件只管**输入输出的形状**。

## 通用约定

- 纯 Python 3.9+，Windows / macOS / Linux 行为一致
- 输出统一为 **UTF-8 JSON 到 stdout**；错误写 stderr 并返回非 0
- 所有阈值可命令行覆盖，默认值取自 `references/color-engine.md`
- 脚本**只计算数值，不判定 P0–P3 等级**；分级由 Skill 规则层完成
- Windows 上没有 `python3` 命令，统一用 `python`

## `scripts/audit_palette.py`

### 输入

```json
{
  "mode": "light|dark",
  "branch": "ui|logo-ad",
  "palette": [
    {"name":"primary","oklch":[0.66,0.15,255],"hex":"#4c94ec","role":"primary","area":0.1}
  ],
  "forbidden_colors": ["#ef6661"],
  "exemptions": [{"rule":"...","reason":"..."}]
}
```

- `name` 必填；`hex` 与 `oklch` 至少给一个
- `area`（或 `weight`）：0–1 或百分数；缺失时 `area_ratio` 输出空数组，不臆造
- `role` 用于面积聚合（如 CTA 占比）
- `forbidden_colors` 命中结果写入 `meta.forbidden_hits`

### 输出（固定六字段 + meta）

```json
{
  "contrast": [{"pair":["bg","text"],"wcag":4.52,"apca":72.1}],
  "area_ratio": [{"color_name":"primary","percent":0.32}],
  "hue_count": 3,
  "lightness_delta": [{"pair":["primary","bg"],"delta_L":34.2}],
  "saturation_flag": [{"color_name":"accent","flag":"high_sat_warning","C":0.42}],
  "cross_branch_warning": null,
  "meta": {
    "thresholds_used": {"hue_merge_delta_e":10.0,"chroma_floor":0.02,
                        "sat_high":0.35,"sat_ban":0.45,"sat_low":0.22,"max_hues":3},
    "forbidden_hits": [], "missing_inputs": [],
    "apca_version":"0.1.9","wcag_version":"2.1","delta_e":"CIEDE2000"
  }
}
```

字段说明：

- `saturation_flag.flag` 取值：`high_sat_ban` / `high_sat_warning` / `low_sat_base`
- `hue_count` 按 **色相角差 ΔH ≤ 15° 同色相** 聚类计数（`--hue-tolerance` 可调）；ΔE00 只用于重复色判定
- `apca` 带符号：正数 = 深字浅底，负数 = 浅字深底
- `pair` 顺序约定为 **[背景, 前景]**，`apca` 按 `Lc(前景, 背景)` 计算
- `meta` 是附加字段，不属于固定契约，用于复现与追责

### 命令行

```bash
python scripts/audit_palette.py --palette palette.json [--branch ui] [--mode dark] [--pretty]
```

关键参数（默认已按规范取值，一般不用传）：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--hue-tolerance` | 15 | 色相角合并阈值（度） |
| `--sat-high` / `--sat-ban` / `--sat-low` | 0.35 / 0.45 / 0.22（ui） | 饱和告警线 |
| `--max-hues-ui` / `--max-hues-logo` | 3 / 6 | 色相预算 |
| `--check-forbidden` | 开 | 禁用色命中检查 |

## `scripts/extract_palette.py`

### 命令

```bash
python scripts/extract_palette.py --image ref.png --name "奶油橄榄" \
  --scene ui-web --tags 低饱和,莫兰迪 --vibe "温和" \
  [--store data/palettes.json --append]
```

### 输出

```json
{"entry": { ...符合 palette-schema.md 的完整条目... },
 "meta": {"source_image_hash":"sha256:...","cluster_params":{...},"clusters":[...]},
 "stored": "data/palettes.json"}
```

约定：

- `entry.review_status` **恒为 `candidate`**，脚本无任何路径可产出 `approved`
- 入库前查重：`primary.hex` 相同，或 ΔE00 < 3 → 拒绝写入并返回冲突说明
- `--force` 仅在 id 冲突时覆盖同名条目，**不绕过查重**
- 聚类用固定随机种子（默认 0），同图同参结果可复现

### 依赖

`audit_palette.py` 零依赖；`extract_palette.py` 需要 `pillow` + `numpy`。
