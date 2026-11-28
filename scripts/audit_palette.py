#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_palette.py — 配色审核的确定性计算层（只算，不判定）。

契约（见 color-engine.md，规范优先于本实现）：

输入 {
  "palette": [{"name","oklch":[L,C,H],"hex","role"}],
  "mode": "light|dark",
  "branch": "ui|logo-ad",
  "forbidden_colors": ["#xxxxxx"],
  "exemptions": [{"rule","reason"}]
}

输出（固定六字段） {
  "contrast": [{"pair":["bg","text"],"wcag":4.52,"apca":72.1}],
  "area_ratio": [{"color_name":"primary","percent":0.32}],
  "hue_count": 3,
  "lightness_delta": [{"pair":["primary","bg"],"delta_L":34.2}],
  "saturation_flag": [{"color_name":"accent","flag":"high_sat_warning","C":0.42}],
  "cross_branch_warning": null
}

设计约束：
- 纯标准库，无第三方依赖（Windows/Linux/macOS 一致）。
- 不内置任何色彩判定阈值。所有阈值通过参数注入；未注入时：
  * 依赖数据的字段输出 null / 空数组
  * meta.thresholds_used 明确记录这次用了什么
- APCA 实现为 0.1.9（W3C candidate）公式，不近似。
"""

from __future__ import annotations

import argparse
import json
import math
import sys

# ---------------------------------------------------------------- 色彩基础

def hex_to_rgb(h: str) -> tuple[float, float, float]:
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        raise ValueError(f"非法 hex: {h!r}")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


# ---------------------------------------------------------------- WCAG 2.x

def relative_luminance(hex_color: str) -> float:
    r, g, b = (srgb_to_linear(c) for c in hex_to_rgb(hex_color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def wcag_contrast(fg: str, bg: str) -> float:
    l1, l2 = relative_luminance(fg), relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------- APCA 0.1.9
# 常数取自 APCA-W3 0.1.9（SAPC），用于 -108..106 的 Lc 刻度。

_APCA = dict(
    Rco=0.2126729, Gco=0.7151522, Bco=0.0721750,
    normBG=0.56, normTXT=0.57, revTXT=0.62, revBG=0.65,
    blkThrs=0.022, blkClmp=1.414, scaleBoW=1.14, scaleWoB=1.14,
    loBoWoffset=0.027, loWoBoffset=0.027, deltaYmin=0.0005, loClip=0.1,
)


def _apca_y(hex_color: str) -> float:
    r, g, b = (c ** 2.4 for c in hex_to_rgb(hex_color))
    return _APCA["Rco"] * r + _APCA["Gco"] * g + _APCA["Bco"] * b


def apca_lc(txt: str, bg: str) -> float:
    """返回 Lc（约 -108..106）。符号表示极性：正=深字浅底，负=浅字深底。"""
    y_txt = _apca_y(txt)
    y_bg = _apca_y(bg)

    # soft clamp of near-black
    if y_txt < _APCA["blkThrs"]:
        y_txt += (_APCA["blkThrs"] - y_txt) ** _APCA["blkClmp"]
    if y_bg < _APCA["blkThrs"]:
        y_bg += (_APCA["blkThrs"] - y_bg) ** _APCA["blkClmp"]

    if abs(y_bg - y_txt) < _APCA["deltaYmin"]:
        return 0.0

    if y_bg > y_txt:  # normal polarity: dark text on light background
        sapc = (y_bg ** _APCA["normBG"] - y_txt ** _APCA["normTXT"]) * _APCA["scaleBoW"]
        out = 0.0 if sapc < _APCA["loClip"] else sapc - _APCA["loBoWoffset"]
    else:             # reverse polarity: light text on dark background
        sapc = (y_bg ** _APCA["revBG"] - y_txt ** _APCA["revTXT"]) * _APCA["scaleWoB"]
        out = 0.0 if sapc > -_APCA["loClip"] else sapc + _APCA["loWoBoffset"]

    return round(out * 100, 2)


# ---------------------------------------------------------------- OKLCH

def oklab_to_linear_srgb(L: float, a: float, b: float) -> tuple[float, float, float]:
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    return (
        +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    )


def _linear_to_srgb(v: float) -> float:
    return 12.92 * v if v <= 0.0031308 else 1.055 * (v ** (1 / 2.4)) - 0.055


def _in_gamut(rgb: tuple[float, float, float], eps: float = 1e-4) -> bool:
    return all(-eps <= c <= 1 + eps for c in rgb)



def hex_to_oklch(hex_color: str) -> tuple[float, float, float]:
    """sRGB hex -> OKLCH。用于输入只给 hex（palette-schema 的角色就只存 hex）时补齐。"""
    r, g, b = (srgb_to_linear(c) for c in hex_to_rgb(hex_color))
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = l ** (1 / 3), m ** (1 / 3), s ** (1 / 3)
    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    A = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    B = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return (L, math.hypot(A, B), math.degrees(math.atan2(B, A)) % 360.0)


def oklch_to_hex(L: float, C: float, H: float) -> str:
    """超出 sRGB 时按「降彩度、保亮度与色相」映射，再转 hex。"""
    def to_lin(c: float) -> tuple[float, float, float]:
        h = math.radians(H)
        return oklab_to_linear_srgb(L, c * math.cos(h), c * math.sin(h))

    if not _in_gamut(to_lin(C)):
        lo, hi = 0.0, C
        for _ in range(40):
            mid = (lo + hi) / 2
            if _in_gamut(to_lin(mid)):
                lo = mid
            else:
                hi = mid
        C = lo
    lin = to_lin(C)
    return "#" + "".join(
        f"{round(min(1.0, max(0.0, _linear_to_srgb(v))) * 255):02x}" for v in lin
    )


# ---------------------------------------------------------------- 色相聚类

def delta_e_00(lab1, lab2) -> float:
    """CIEDE2000 色差（规范要求的判定口径，非 OKLab 欧氏距离）。

    lab 输入为 OKLab；先近似转回 CIELAB(D65) 再用标准 CIEDE2000 公式，
    以保证与业内工具（color.js / Culori 等）的 ΔE00 可比。
    """
    def ok_to_xyz(lab):
        L, a, b = lab
        l_ = L + 0.3963377774 * a + 0.2158037573 * b
        m_ = L - 0.1055613458 * a - 0.0638541728 * b
        s_ = L - 0.0894841775 * a - 1.2914855480 * b
        l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
        x = 1.2270138511 * l - 0.5577999807 * m + 0.2812561490 * s
        y = -0.0405801784 * l + 1.1122568696 * m - 0.0716766787 * s
        z = -0.0763812845 * l - 0.4214819784 * m + 1.5861632204 * s
        return x, y, z

    def xyz_to_lab(xyz):
        ref = (0.95047, 1.00000, 1.08883)
        def f(t):
            d = 6 / 29
            return t ** (1 / 3) if t > d ** 3 else t / (3 * d * d) + 4 / 29
        fx, fy, fz = (f(xyz[i] / ref[i]) for i in range(3))
        return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)

    L1, a1, b1 = xyz_to_lab(ok_to_xyz(lab1))
    L2, a2, b2 = xyz_to_lab(ok_to_xyz(lab2))

    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cb ** 7 / (Cb ** 7 + 25 ** 7))) if Cb > 0 else 0.5
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if (a1p or b1) else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if (a2p or b2) else 0.0

    dLp = L2 - L1
    dCp = C2p - C1p
    if C1p * C2p == 0:
        dhp = 0.0
    else:
        dhp = h2p - h1p
        if dhp > 180:
            dhp -= 360
        elif dhp < -180:
            dhp += 360
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dhp / 2))

    Lbp = (L1 + L2) / 2
    Cbp = (C1p + C2p) / 2
    if C1p * C2p == 0:
        hbp = h1p + h2p
    else:
        if abs(h1p - h2p) <= 180:
            hbp = (h1p + h2p) / 2
        elif h1p + h2p < 360:
            hbp = (h1p + h2p + 360) / 2
        else:
            hbp = (h1p + h2p - 360) / 2

    T = (1 - 0.17 * math.cos(math.radians(hbp - 30))
         + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6))
         - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dth = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    Rc = 2 * math.sqrt(Cbp ** 7 / (Cbp ** 7 + 25 ** 7)) if Cbp > 0 else 0
    Sl = 1 + (0.015 * (Lbp - 50) ** 2) / math.sqrt(20 + (Lbp - 50) ** 2)
    Sc = 1 + 0.045 * Cbp
    Sh = 1 + 0.015 * Cbp * T
    Rt = -math.sin(math.radians(2 * dth)) * Rc

    return math.sqrt(
        (dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2
        + Rt * (dCp / Sc) * (dHp / Sh)
    )


def count_hues_by_angle(angles: list, tol: float) -> int:
    """按色相角差聚类：相邻角差 <= tol 视为同一色相（圆形）。

    依据 color-engine.md §2：色相判定只看角度，不看明度/彩度差。
    ΔE00 只用于「重复色」判定，不参与色相计数。
    """
    if not angles:
        return 0
    hs = sorted(a % 360.0 for a in angles)
    groups = [[hs[0]]]
    for h in hs[1:]:
        if h - groups[-1][-1] <= tol:
            groups[-1].append(h)
        else:
            groups.append([h])
    # 首尾环绕合并（0° 与 359° 属同一色相）
    if len(groups) > 1 and (groups[0][0] + 360.0 - groups[-1][-1]) <= tol:
        groups[0].extend(groups.pop())
    return len(groups)


def count_hues_by_delta_e(labs: list, threshold: float) -> int:
    """按 ΔE00 > threshold 才算独立色相来计数（规范 §2 口径）。

    单链接聚类：与任一已存在簇的代表色 ΔE00 <= threshold 即并入。
    代表色取簇内首个元素（输入顺序确定 → 结果确定）。
    """
    clusters: list[list] = []
    for lab in labs:
        placed = False
        for cl in clusters:
            if delta_e_00(lab, cl[0]) <= threshold:
                cl.append(lab)
                placed = True
                break
        if not placed:
            clusters.append([lab])
    return len(clusters)


# ---------------------------------------------------------------- 主流程

def normalize(raw: dict) -> dict:
    """接受 {palette:[...]} 或裸数组；补全 hex/oklch 双向换算。"""
    pal = raw.get("palette") if isinstance(raw, dict) else raw
    if not isinstance(pal, list) or not pal:
        raise ValueError("输入缺少非空 palette 数组")

    out = []
    for item in pal:
        if not isinstance(item, dict):
            raise ValueError("palette 条目必须是对象")
        name = str(item.get("name") or "").strip()
        if not name:
            raise ValueError("palette 条目缺少 name")

        oklch = item.get("oklch")
        hexv = item.get("hex")
        if oklch:
            if not (isinstance(oklch, (list, tuple)) and len(oklch) == 3):
                raise ValueError(f"{name}: oklch 必须是 [L,C,H]")
            L, C, H = (float(x) for x in oklch)
            # 允许 L 用 0-1 或 0-100 两种写法
            if L > 1.0:
                L = L / 100.0
            hexv = hexv or oklch_to_hex(L, C, H)
        elif hexv:
            # 只给了 hex：现场换算 OKLCH，否则色相计数与饱和度判定会全部失效
            oklch = list(hex_to_oklch(str(hexv)))
        else:
            raise ValueError(f"{name}: 需要 hex 或 oklch 之一")

        out.append({
            "name": name,
            "hex": str(hexv).lower(),
            "oklch": [float(x) for x in oklch] if oklch else None,
            "role": item.get("role"),
            # 面积：只有调用方显式给出才算数（percent 0-1 或 0-100）
            "area": item.get("area", item.get("weight")),
        })
    return {"mode": raw.get("mode"), "branch": raw.get("branch"),
            "palette": out, "exemptions": raw.get("exemptions") or []}


def area_to_fraction(v) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f > 1.0:          # 传的是百分数
        f /= 100.0
    return round(f, 4)


def _is_base_role(role) -> bool:
    """基底角色：只有它们用“低饱和基底色”这个标注才有意义。"""
    return str(role or "").strip().lower() in {"bg", "background", "base", "surface", "neutral"}


def audit(raw: dict, args) -> dict:
    data = normalize(raw)
    pal = data["palette"]
    by_name = {c["name"]: c for c in pal}

    # 1) contrast：所有无序对的 WCAG + APCA（极性由浅深关系决定，故按两向各算一次取有符号值）
    contrast = []
    for i in range(len(pal)):
        for j in range(i + 1, len(pal)):
            a, b = pal[i], pal[j]
            # pair 约定为 [背景, 前景]：APCA 是方向性的 Lc(文字, 背景)，
            # 顺序写反会让符号含义颠倒（正=深字浅底）
            lc = apca_lc(b["hex"], a["hex"])
            contrast.append({
                "pair": [a["name"], b["name"]],
                "wcag": round(wcag_contrast(a["hex"], b["hex"]), 2),
                "apca": lc,
            })

    # 2) area_ratio：只有给了 area/weight 才有值，否则为空
    area_ratio = []
    for c in pal:
        f = area_to_fraction(c["area"])
        if f is not None:
            area_ratio.append({"color_name": c["name"], "percent": f})

    branch = data["branch"]
    is_ui = branch == "ui"

    # 3) hue_count：按 color-engine.md §2 —— 色相角差 ΔH ≤ 容差视为同一色相
    hue_count = None
    hues = []
    for c in pal:
        if c["oklch"] and c["oklch"][1] >= args.chroma_floor:
            hues.append(c["oklch"][2])
    if hues:
        hue_count = count_hues_by_angle(hues, args.hue_tolerance)

    # 4) lightness_delta：所有无序对的 ΔL（OKLCH L 的百分点差）
    lightness_delta = []
    for i in range(len(pal)):
        for j in range(i + 1, len(pal)):
            a, b = pal[i], pal[j]
            if a["oklch"] and b["oklch"]:
                lightness_delta.append({
                    "pair": [a["name"], b["name"]],
                    "delta_L": round(abs(a["oklch"][0] - b["oklch"][0]) * 100, 1),
                })

    # 5) saturation_flag：阈值取自 color-engine.md §4（可被参数覆盖）
    sat_high = args.sat_high if args.sat_high is not None else (0.35 if is_ui else 0.50)
    sat_ban = args.sat_ban if args.sat_ban is not None else (0.45 if is_ui else None)
    sat_low = args.sat_low if args.sat_low is not None else (0.22 if is_ui else None)
    saturation_flag = []
    for c in pal:
        if not c["oklch"]:
            continue
        C = c["oklch"][1]
        if sat_ban is not None and C > sat_ban:
            saturation_flag.append({"color_name": c["name"],
                                    "flag": "high_sat_ban", "C": round(C, 3)})
        elif C > sat_high:
            saturation_flag.append({"color_name": c["name"],
                                    "flag": "high_sat_warning", "C": round(C, 3)})
        elif sat_low is not None and C <= sat_low and _is_base_role(c.get("role")):
            # 只标注基底角色：否则一个 UI 色板里几乎所有色都会被标成“低饱和”，失去区分度
            saturation_flag.append({"color_name": c["name"],
                                    "flag": "low_sat_base", "C": round(C, 3)})

    # 6) cross_branch_warning：色相预算取自 color-engine.md §2（ui ≤3 / logo-ad ≤6）
    budget = (args.max_hues_ui if is_ui else args.max_hues_logo)
    if budget is None:
        budget = 3 if is_ui else 6
    warning = None
    if hue_count is not None and hue_count > budget:
        warning = (f"警告：该色板色相数量 {hue_count} 超出 {branch} "
                   f"分支预算 {budget}")

    # 附加：禁用色命中（principles.md §6），放在 meta 里，不改固定六字段
    forbidden_hits = []
    if args.check_forbidden:
        fb = {str(x).strip().lower() for x in (raw.get("forbidden_colors") or [])
              if isinstance(x, str)} if isinstance(raw, dict) else set()
        for c in pal:
            if c["hex"].lower() in fb:
                forbidden_hits.append({"color_name": c["name"], "hex": c["hex"]})

    return {
        "contrast": contrast,
        "area_ratio": area_ratio,
        "hue_count": hue_count,
        "lightness_delta": lightness_delta,
        "saturation_flag": saturation_flag,
        "cross_branch_warning": warning,
        # 附加字段（非契约字段）：把这次实际使用的参数与缺失项写清，便于复现与追责
        "meta": {
            "mode": data["mode"],
            "branch": branch,
            "colors": len(pal),
            "thresholds_used": {
                "hue_tolerance_deg": args.hue_tolerance,
                "chroma_floor": args.chroma_floor,
                "sat_high": sat_high,
                "sat_ban": sat_ban,
                "sat_low": sat_low,
                "max_hues": budget,
            },
            "missing_inputs": [k for k, v in {
                "area": not area_ratio,
                "oklch": any(c["oklch"] is None for c in pal),
            }.items() if v],
            "forbidden_hits": forbidden_hits,
            "apca_version": "0.1.9",
            "wcag_version": "2.1",
            "delta_e": "CIEDE2000",
        },
    }


def main() -> int:
    # Windows 控制台默认按 GBK 解码，中文警告会乱码；强制 UTF-8 保证跨平台一致
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(
        description="配色审核的确定性计算层（只算，不判定）")
    ap.add_argument("--palette", required=True,
                    help="输入 JSON 路径，或 - 表示 stdin")
    ap.add_argument("--branch", default=None, choices=["ui", "logo-ad"],
                    help="审核分支（决定色相预算）")
    ap.add_argument("--mode", default=None, choices=["light", "dark"])
    # —— 以下阈值默认值取自 color-engine.md，可用参数覆盖 ——
    ap.add_argument("--hue-tolerance", type=float, default=15.0,
                    help="色相角差 ≤ 此值视为同一色相（规范默认 15°）")
    ap.add_argument("--chroma-floor", type=float, default=0.02,
                    help="低于此彩度视为无彩色，不计入 hue_count（默认 0.02）")
    ap.add_argument("--sat-high", type=float, default=None,
                    help="高饱和告警阈值；缺省按分支取 0.35(ui)/0.50(logo-ad)")
    ap.add_argument("--sat-ban", type=float, default=None,
                    help="超高饱和禁用阈值；缺省按分支取 0.45(ui)/无(logo-ad)")
    ap.add_argument("--sat-low", type=float, default=None,
                    help="低饱和基底提示阈值；缺省按分支取 0.22(ui)/无(logo-ad)")
    ap.add_argument("--max-hues-ui", type=int, default=None, help="ui 分支色相预算（默认 3）")
    ap.add_argument("--max-hues-logo", type=int, default=None, help="logo-ad 分支色相预算（默认 6）")
    ap.add_argument("--check-forbidden", action="store_true", default=True,
                    help="检查 forbidden_colors 命中（结果写入 meta）")
    ap.add_argument("--no-check-forbidden", dest="check_forbidden", action="store_false")
    ap.add_argument("--pretty", action="store_true", help="缩进输出")
    args = ap.parse_args()

    try:
        if args.palette == "-":
            raw = json.load(sys.stdin)
        else:
            with open(args.palette, "r", encoding="utf-8") as fh:
                raw = json.load(fh)

        if args.branch and isinstance(raw, dict):
            raw.setdefault("branch", args.branch)
        if args.mode and isinstance(raw, dict):
            raw.setdefault("mode", args.mode)

        result = audit(raw, args)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    print(json.dumps(result, ensure_ascii=False,
                     indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
