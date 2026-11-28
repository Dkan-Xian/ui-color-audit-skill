#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_palette.py — 从参考图提取候选配色方案。

契约（见 references/palette-schema.md）：
- 输出条目必须符合 Palette Schema，`review_status` 固定 "candidate"
- 禁止自动标记 approved（审核通过才允许转正，属人工/Skill 规则层职责）
- 附带 source_image_hash、cluster_params，便于复现
- 入库前查重：primary.hex 相同或色相/明度高度接近时不得新增重复条目

算法：OKLab 空间 k-means++（固定随机种子 → 结果可复现），按 ΔE 合并近似簇，
再按「彩度 × 面积」分配角色。角色是机器初提，notes 里会标明需人工复核。

依赖：Pillow、numpy（不引入其他第三方库）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from datetime import date

try:
    import numpy as np
    from PIL import Image
except ImportError as exc:  # pragma: no cover
    print(json.dumps({"error": f"缺少依赖：{exc.name}。请 pip install pillow numpy"}, ensure_ascii=False),
          file=sys.stderr)
    raise SystemExit(2)


# ---------------------------------------------------------------- 色彩换算

def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * np.power(np.clip(c, 0, 1), 1 / 2.4) - 0.055)


def rgb_to_oklab(rgb: np.ndarray) -> np.ndarray:
    """rgb: (...,3) 0-1 sRGB → oklab (...,3)"""
    lin = srgb_to_linear(rgb)
    r, g, b = lin[..., 0], lin[..., 1], lin[..., 2]
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = np.cbrt(l), np.cbrt(m), np.cbrt(s)
    return np.stack([
        0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
    ], axis=-1)


def oklab_to_rgb(lab: np.ndarray) -> np.ndarray:
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    return np.stack([
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    ], axis=-1)


def lab_to_lch(lab: np.ndarray) -> tuple[float, float, float]:
    L, a, b = float(lab[0]), float(lab[1]), float(lab[2])
    C = math.hypot(a, b)
    H = math.degrees(math.atan2(b, a)) % 360.0
    return L, C, H


def lab_to_hex(lab: np.ndarray) -> str:
    rgb = np.clip(linear_to_srgb(oklab_to_rgb(lab)), 0, 1)
    return "#" + "".join(f"{int(round(float(v) * 255)):02X}" for v in rgb)


def hex_to_lab(hex_color: str) -> np.ndarray:
    h = hex_color.lstrip("#")
    rgb = np.array([int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)])
    return rgb_to_oklab(rgb)


def delta_e_ok(lab1: np.ndarray, lab2: np.ndarray) -> float:
    """OKLab 欧氏距离 ×100（与常见 ΔE_OK 口径一致）。"""
    return float(np.linalg.norm(lab1 - lab2) * 100)


def rel_lum(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    rgb = np.array([int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)])
    r, g, b = srgb_to_linear(rgb)
    return float(0.2126 * r + 0.7152 * g + 0.0722 * b)


def wcag(a: str, b: str) -> float:
    l1, l2 = rel_lum(a), rel_lum(b)
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


# ---------------------------------------------------------------- k-means

def kmeans_pp(points: np.ndarray, k: int, rng: np.random.Generator) -> np.ndarray:
    n = len(points)
    idx = [int(rng.integers(n))]
    d2 = np.sum((points - points[idx[0]]) ** 2, axis=1)
    for _ in range(1, k):
        total = d2.sum()
        if total <= 0:
            idx.append(int(rng.integers(n)))
        else:
            probs = d2 / total
            idx.append(int(rng.choice(n, p=probs)))
        d2 = np.minimum(d2, np.sum((points - points[idx[-1]]) ** 2, axis=1))
    return points[idx].copy()


def kmeans(points: np.ndarray, k: int, iters: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    centers = kmeans_pp(points, k, rng)
    labels = np.zeros(len(points), dtype=int)
    for _ in range(iters):
        d = ((points[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        new_labels = d.argmin(axis=1)
        if np.array_equal(new_labels, labels):
            labels = new_labels
            break
        labels = new_labels
        for i in range(k):
            sel = points[labels == i]
            if len(sel):
                centers[i] = sel.mean(axis=0)
    return centers, labels


# ---------------------------------------------------------------- 提取

def extract(args) -> dict:
    img = Image.open(args.image)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img).convert("RGB")
    else:
        img = img.convert("RGB")

    # 缩小以加速（长边 max_image_side），像素统计随后按缩小图比例换算
    max_side = args.max_side
    if max(img.size) > max_side:
        ratio = max_side / max(img.size)
        img = img.resize((max(1, int(img.width * ratio)), max(1, int(img.height * ratio))),
                         Image.LANCZOS)

    arr = np.asarray(img, dtype=np.float64) / 255.0
    flat = arr.reshape(-1, 3)
    lab = rgb_to_oklab(flat)

    # 过滤极浅 / 极深（背景纸白、纯黑底噪）；阈值可关
    L = lab[:, 0]
    keep = np.ones(len(lab), dtype=bool)
    if args.drop_light < 1.0:
        keep &= L <= args.drop_light
    if args.drop_dark > 0.0:
        keep &= L >= args.drop_dark
    kept_frac = float(keep.mean())
    pts = lab[keep]
    if len(pts) < args.k:
        pts = lab  # 过滤过狠时回退到全部像素
        kept_frac = 1.0

    # 采样加速
    if len(pts) > args.sample:
        rng = np.random.default_rng(args.seed)
        pts_s = pts[rng.choice(len(pts), args.sample, replace=False)]
    else:
        pts_s = pts

    centers, _ = kmeans(pts_s, min(args.k, len(pts_s)), args.iters, args.seed)

    # 用全量像素归属计算真实占比
    d = ((pts[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
    labels = d.argmin(axis=1)
    counts = np.bincount(labels, minlength=len(centers))
    total = counts.sum()
    clusters = []
    for i, c in enumerate(centers):
        if counts[i] == 0:
            continue
        Lc, Cc, Hc = lab_to_lch(c)
        clusters.append({
            "lab": c, "hex": lab_to_hex(c), "L": Lc, "C": Cc, "H": Hc,
            "share": float(counts[i]) / total,
        })

    # ΔE 合并：反复合并最接近且低于阈值的一对
    merged = True
    while merged and len(clusters) > 1:
        merged = False
        best, pair = None, None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                de = delta_e_ok(clusters[i]["lab"], clusters[j]["lab"])
                if de < args.delta_merge and (best is None or de < best):
                    best, pair = de, (i, j)
        if pair:
            i, j = pair
            w1, w2 = clusters[i]["share"], clusters[j]["share"]
            tot = w1 + w2
            lab_m = (clusters[i]["lab"] * w1 + clusters[j]["lab"] * w2) / tot
            Lc, Cc, Hc = lab_to_lch(lab_m)
            clusters[i] = {"lab": lab_m, "hex": lab_to_hex(lab_m), "L": Lc, "C": Cc,
                           "H": Hc, "share": tot}
            clusters.pop(j)
            merged = True

    clusters.sort(key=lambda c: c["share"], reverse=True)
    return {
        "clusters": clusters,
        "kept_frac": kept_frac,
        "size": (img.width, img.height),
        "image_hash": hashlib.sha256(open(args.image, "rb").read()).hexdigest()[:16],
    }


# ---------------------------------------------------------------- 角色分配

def assign_roles(clusters: list[dict], args) -> tuple[dict, dict, list[str]]:
    """把簇分配到 schema 的角色上。返回 (roles, extra, notes)。"""
    notes: list[str] = []
    neutral = [c for c in clusters if c["C"] < args.neutral_chroma]
    colored = [c for c in clusters if c["C"] >= args.neutral_chroma]
    colored.sort(key=lambda c: c["share"] * (0.4 + c["C"] * 3), reverse=True)

    roles: dict = {}
    extra: dict = {}

    # —— 中性色组：取彩度最低的若干，按明度排序
    if neutral:
        neutral.sort(key=lambda c: c["L"])
        bg_c = max(neutral, key=lambda c: c["share"])
        roles["neutral"] = {"bg": bg_c["hex"], "share": round(bg_c["share"], 3)}
    else:
        # 无中性色时，用面积最大的簇当背景（常见于高饱和海报）
        bg_c = max(clusters, key=lambda c: c["share"])
        roles["neutral"] = {"bg": bg_c["hex"], "share": round(bg_c["share"], 3)}
        notes.append("未检出中性色（全部簇彩度均高于阈值），背景取面积最大簇，需人工确认")

    # —— 正文色：按「与背景的 WCAG 对比度」选，而不是按明度差
    others = [c for c in clusters if c["hex"].upper() != bg_c["hex"].upper()]
    ranked = sorted(others, key=lambda c: wcag(c["hex"], bg_c["hex"]), reverse=True)
    if ranked:
        text_c = ranked[0]
        roles["neutral"]["text_primary"] = text_c["hex"]
        if len(ranked) > 1:
            roles["neutral"]["text_secondary"] = ranked[1]["hex"]
        else:
            roles["neutral"]["text_secondary"] = text_c["hex"]
        # 描边：中性色里与背景对比度最低但非背景者
        mids = [c for c in neutral if c["hex"].upper() != bg_c["hex"].upper()]
        if mids:
            border = min(mids, key=lambda c: abs(c["L"] - bg_c["L"] - 0.35))
            roles["neutral"]["border"] = border["hex"]

        ratio = wcag(text_c["hex"], bg_c["hex"])
        if ratio < args.min_text_contrast:
            notes.append(
                f"正文色 {text_c['hex']} 与背景 {bg_c['hex']} 对比度 {ratio}:1，"
                f"低于 {args.min_text_contrast}:1，需人工换色")
    else:
        roles["neutral"]["text_primary"] = bg_c["hex"]
        notes.append("画面只有单一颜色，无法给出正文色")

    # —— 品牌主色：彩色里「面积 × 彩度」最高者（排除已占用为中性角色的 hex）
    used = {v.upper() for k, v in roles.get("neutral", {}).items()
            if isinstance(v, str) and v.startswith("#")}
    colored = [c for c in colored if c["hex"].upper() not in used]
    if colored:
        roles["primary"] = {"hex": colored[0]["hex"],
                            "share": round(colored[0]["share"], 3),
                            "note": "机器初提：面积×彩度最高"}
        rest = colored[1:]
        secondaries = rest[:3]
        if secondaries:
            roles["secondary"] = [{"hex": c["hex"], "share": round(c["share"], 3)}
                                  for c in secondaries]
        tail = rest[3:]
        if tail:
            # 最小面积 × 高彩度 作点缀
            accent = min(tail, key=lambda c: c["share"])
            roles["accent"] = {"hex": accent["hex"], "share": round(accent["share"], 3),
                               "note": "机器初提：小面积"}
            remain = [c for c in tail if c is not accent]
            if remain:
                if args.branch == "ui" and len(remain) <= 4:
                    extra["segment_colors"] = [
                        {"hex": c["hex"], "note": f"分区识别色候选，占比 {c['share']:.1%}"}
                        for c in remain
                    ]
                    notes.append("存在多分区识别色，已置 cross_branch_alert")
                else:
                    notes.append(f"另有 {len(remain)} 个彩色簇未分配角色（超出 schema 上限）")
    else:
        notes.append("未检出彩色簇，primary 需人工指定")

    notes.append("语义色（success/warning/error/info）无法从图片推断，未自动填充")
    notes.append("角色为机器初提，须按 principles.md 人工复核归属与 share")
    return roles, extra, notes


# ---------------------------------------------------------------- 组装条目

def slugify(text: str, fallback: str = "palette") -> str:
    """只保留 ASCII 字母数字与连字符（schema 要求小写 slug）。"""
    out = []
    for ch in text.lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            out.append(ch)
        elif ch in "-_":
            out.append("-")
        elif ch.isspace():
            out.append("-")
    s = "".join(out).strip("-")
    while "--" in s:
        s = s.replace("--", "-")
    return s[:40] or fallback


def build_entry(res: dict, args) -> dict:
    roles, extra, notes = assign_roles(res["clusters"], args)

    branch = args.branch
    if not branch:
        ui_scenes = {"ui-web", "ui-app", "dashboard"}
        branch = "ui" if any(s in ui_scenes for s in args.scene) else "logo-ad"

    entry = {
        # slug 只允许 ASCII；中文名无法转写时回退到图片哈希，保证 id 稳定且唯一
        "id": slugify(args.slug or args.name,
                      fallback="pl-" + res["image_hash"][:6]) + "-" + date.today().strftime("%m%d"),
        "name": args.name,
        "created": date.today().isoformat(),
        "source": {
            "type": "image",
            "image_path": args.image_path_in_skill or "",
            "note": args.source_note or "",
        },
        "tags": args.tag or [],
        "scenes": args.scene or [],
        "branch": branch,
        "max_recommended_hue": 4,
        "cross_branch_alert": bool(extra.get("segment_colors")),
        "vibe": args.vibe or "",
        "roles": roles,
        "scale": {},
        "rules": "",
        "forbidden_colors": [],
        "exemptions": [],
        "review_status": "candidate",
        "audit_history": [],
        "notes": "；".join(notes),
    }
    entry["roles"].update(extra)

    meta = {
        "source_image_hash": "sha256:" + res["image_hash"],
        "cluster_params": {
            "k": args.k, "delta_merge": args.delta_merge, "iters": args.iters,
            "seed": args.seed, "max_side": args.max_side, "sample": args.sample,
            "drop_light": args.drop_light, "drop_dark": args.drop_dark,
            "neutral_chroma": args.neutral_chroma,
        },
        "kept_pixel_fraction": round(res["kept_frac"], 4),
        "analyzed_size": list(res["size"]),
        "clusters": [{"hex": c["hex"], "share": round(c["share"], 4),
                      "oklch": [round(c["L"], 3), round(c["C"], 3), round(c["H"], 1)]}
                     for c in res["clusters"]],
        "generator": "extract_palette.py",
    }
    return {"entry": entry, "meta": meta}


# ---------------------------------------------------------------- 入库

def store_append(store_path: str, entry: dict, force: bool) -> str | None:
    """追加到配色库；查重命中时返回冲突说明。"""
    if os.path.exists(store_path):
        with open(store_path, "r", encoding="utf-8") as fh:
            db = json.load(fh)
    else:
        db = {"version": 1, "palettes": []}

    if not isinstance(db.get("palettes"), list):
        raise ValueError("配色库结构异常：palettes 不是数组")

    new_primary = (entry["roles"].get("primary") or {}).get("hex")
    for old in db["palettes"]:
        old_primary = (old.get("roles", {}).get("primary") or {}).get("hex")
        if not (old_primary and new_primary):
            continue
        if old_primary.upper() == new_primary.upper():
            return f"已存在 primary 相同的条目：{old.get('id')}"
        if delta_e_ok(hex_to_lab(old_primary), hex_to_lab(new_primary)) < 3.0:
            return f"primary 与既有条目 {old.get('id')} 过于接近（ΔE_OK < 3）"

    if any(p.get("id") == entry["id"] for p in db["palettes"]):
        if not force:
            return f"id 冲突：{entry['id']} 已存在（加 --force 覆盖或换 --slug）"
        db["palettes"] = [p for p in db["palettes"] if p.get("id") != entry["id"]]

    db["palettes"].append(entry)
    with open(store_path, "w", encoding="utf-8") as fh:
        json.dump(db, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return None


# ---------------------------------------------------------------- CLI

def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description="从参考图提取候选配色方案（输出 candidate 条目）")
    ap.add_argument("--image", required=True, help="本地图片路径")
    ap.add_argument("--name", required=True, help="方案中文名")
    ap.add_argument("--slug", default=None, help="id 前缀，缺省由 name 生成")
    ap.add_argument("--scene", default="", help="适用场景，逗号分隔：ui-web,ui-app,dashboard,logo,poster,ad")
    ap.add_argument("--tags", dest="tag", default="", help="风格标签，逗号分隔")
    ap.add_argument("--vibe", default="", help="一句话气质")
    ap.add_argument("--branch", choices=["ui", "logo-ad"], default=None,
                    help="审核分支；缺省按 scene 推断")
    ap.add_argument("--source-note", default="", help="来源备注：博主/网站/项目")
    ap.add_argument("--image-path-in-skill", default="", help="参考图在 Skill 内的相对路径")
    # 聚类参数
    ap.add_argument("--k", type=int, default=8, help="聚类数（默认 8）")
    ap.add_argument("--delta-merge", type=float, default=3.0, help="ΔE_OK 合并阈值（默认 3.0）")
    ap.add_argument("--iters", type=int, default=24)
    ap.add_argument("--seed", type=int, default=0, help="随机种子（默认 0，保证可复现）")
    ap.add_argument("--max-side", type=int, default=320, help="分析前缩放长边（默认 320）")
    ap.add_argument("--sample", type=int, default=20000, help="k-means 采样像素上限")
    ap.add_argument("--drop-light", type=float, default=0.97, help="过滤 L 高于此值的极浅像素")
    ap.add_argument("--drop-dark", type=float, default=0.03, help="过滤 L 低于此值的极深像素")
    ap.add_argument("--neutral-chroma", type=float, default=0.03,
                    help="彩度低于此值视为中性色（默认 0.03）")
    ap.add_argument("--min-text-contrast", type=float, default=4.5,
                    help="正文/背景最低对比度告警线（默认 4.5）")
    # 入库
    ap.add_argument("--store", default=None, help="配色库路径，如 data/palettes.json")
    ap.add_argument("--append", action="store_true", help="追加到配色库")
    ap.add_argument("--force", action="store_true", help="id 冲突时覆盖")
    ap.add_argument("--pretty", action="store_true", default=True)
    args = ap.parse_args()

    args.scene = [s.strip() for s in args.scene.split(",") if s.strip()]
    args.tag = [t.strip() for t in args.tag.split(",") if t.strip()]

    try:
        res = extract(args)
        payload = build_entry(res, args)
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    if args.append:
        if not args.store:
            print(json.dumps({"error": "--append 需要同时给 --store"}, ensure_ascii=False),
                  file=sys.stderr)
            return 2
        conflict = store_append(args.store, payload["entry"], args.force)
        if conflict:
            print(json.dumps({"error": "查重未通过：" + conflict,
                              "entry": payload["entry"]}, ensure_ascii=False, indent=2))
            return 3
        payload["stored"] = args.store

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
