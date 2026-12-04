"""企业品牌徽标：给大厂实习加一个「图标式」的视觉标记。

不是把「大厂实习」写成文字标签，而是用品牌色的小方块 + 品牌首字/符号，
在 PDF/DOCX/网页里形成 logo 效果。名单外的公司不加，避免冒充。
"""

from __future__ import annotations

import re
from pathlib import Path

LOGO_DIR = Path(__file__).resolve().parent / "knowledge" / "company_logos"

# key -> (展示字形, 背景色, 文字色)
BRANDS: dict[str, tuple[str, str, str]] = {
    "字节跳动": ("B", "#1F2329", "#FFFFFF"),
    "抖音": ("♪", "#000000", "#FFFFFF"),
    "ByteDance": ("B", "#1F2329", "#FFFFFF"),
    "腾讯": ("T", "#0052D9", "#FFFFFF"),
    "Tencent": ("T", "#0052D9", "#FFFFFF"),
    "阿里巴巴": ("A", "#FF6A00", "#FFFFFF"),
    "阿里": ("A", "#FF6A00", "#FFFFFF"),
    "淘宝": ("淘", "#FF5000", "#FFFFFF"),
    "天猫": ("猫", "#FF0036", "#FFFFFF"),
    "蚂蚁集团": ("蚂", "#1677FF", "#FFFFFF"),
    "支付宝": ("支", "#1677FF", "#FFFFFF"),
    "百度": ("百", "#2932E1", "#FFFFFF"),
    "美团": ("美", "#FFD100", "#111827"),
    "京东": ("京", "#E1251B", "#FFFFFF"),
    "网易": ("网", "#DE071C", "#FFFFFF"),
    "快手": ("快", "#FF5000", "#FFFFFF"),
    "滴滴": ("D", "#FF7F00", "#FFFFFF"),
    "小米": ("MI", "#FF6900", "#FFFFFF"),
    "华为": ("H", "#C7000B", "#FFFFFF"),
    "微软": ("M", "#0078D4", "#FFFFFF"),
    "Microsoft": ("M", "#0078D4", "#FFFFFF"),
    "谷歌": ("G", "#4285F4", "#FFFFFF"),
    "Google": ("G", "#4285F4", "#FFFFFF"),
    "亚马逊": ("a", "#FF9900", "#111827"),
    "Amazon": ("a", "#FF9900", "#111827"),
    "拼多多": ("拼", "#E02E24", "#FFFFFF"),
    "携程": ("携", "#2577E3", "#FFFFFF"),
    "哔哩哔哩": ("B", "#00A1D6", "#FFFFFF"),
    "B站": ("B", "#00A1D6", "#FFFFFF"),
    "小红书": ("红", "#FF2442", "#FFFFFF"),
    "SHEIN": ("S", "#000000", "#FFFFFF"),
    "大疆": ("DJI", "#000000", "#FFFFFF"),
    "DJI": ("DJI", "#000000", "#FFFFFF"),
    "商汤": ("商", "#1B3A6B", "#FFFFFF"),
    "旷视": ("旷", "#1B3A6B", "#FFFFFF"),
    "理想汽车": ("理", "#00A6A6", "#FFFFFF"),
    "蔚来": ("蔚", "#00BEBE", "#FFFFFF"),
    "小鹏": ("鹏", "#00B4A0", "#FFFFFF"),
    "比亚迪": ("BYD", "#C8102E", "#FFFFFF"),
    "宁德时代": ("宁", "#1B6EC2", "#FFFFFF"),
}

_ALIASES: dict[str, str] = {
    "字节": "字节跳动",
    "阿里云": "阿里巴巴",
    "腾讯云": "腾讯",
    "华为云": "华为",
}

_ASSET_KEYS: dict[str, str] = {
    "字节跳动": "bytedance",
    "ByteDance": "bytedance",
    "抖音": "douyin",
    "哔哩哔哩": "bilibili",
    "B站": "bilibili",
    "腾讯": "tencent",
    "Tencent": "tencent",
    "阿里巴巴": "alibaba",
    "阿里": "alibaba",
    "淘宝": "alibaba",
    "天猫": "alibaba",
    "百度": "baidu",
    "美团": "meituan",
    "京东": "jd",
    "网易": "netease",
    "快手": "kuaishou",
    "小米": "xiaomi",
    "华为": "huawei",
    "微软": "microsoft",
    "Microsoft": "microsoft",
    "谷歌": "google",
    "Google": "google",
    "亚马逊": "amazon",
    "Amazon": "amazon",
    "大疆": "dji",
    "DJI": "dji",
}


def _normalize(value: str) -> str:
    return re.sub(r"[\s·.,，。()（）\-_/]+", "", str(value or "")).lower()


def _mix_with_white(color: str, factor: float) -> str:
    """factor=0 为原色，1 为白色；用于从 Logo 主色生成浅底/边框/分隔色。"""
    raw = str(color or "").strip().lstrip("#")
    if len(raw) != 6:
        raw = "1F2329"
    try:
        r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    except ValueError:
        r, g, b = 31, 35, 41
    mixed = tuple(round(channel + (255 - channel) * factor) for channel in (r, g, b))
    return "#{:02X}{:02X}{:02X}".format(*mixed)


def brand_palette(brand: dict | None, fallback: str = "#2f6fb3") -> dict:
    """浅底、边框、分隔符均由 Logo 主色派生；分隔符比底色深。"""
    primary = str((brand or {}).get("background") or fallback)
    return {
        "tag_bg": _mix_with_white(primary, 0.90),
        "tag_border": _mix_with_white(primary, 0.72),
        "separator": _mix_with_white(primary, 0.42),
    }


def _result(key: str) -> dict:
    glyph, background, foreground = BRANDS[key]
    asset_key = _ASSET_KEYS.get(key, key)
    logo = LOGO_DIR / f"{asset_key}.png"
    return {
        "glyph": glyph,
        "background": background,
        "foreground": foreground,
        "key": asset_key,
        "logo": str(logo) if logo.is_file() else "",
    }


def brand_for(company: str) -> dict | None:
    """按公司名返回品牌徽标信息；名单外返回 None。"""
    name = _normalize(company)
    if not name:
        return None
    for alias, key in _ALIASES.items():
        if _normalize(alias) in name:
            return _result(key)
    for key in BRANDS:
        if _normalize(key) in name:
            return _result(key)
    return None


__all__ = ["BRANDS", "LOGO_DIR", "brand_for", "brand_palette"]
