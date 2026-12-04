"""企业标签：根据公司名识别「大厂实习」等可展示标签。

标签只做事实归类，不改变经历；名单可按客户情况扩展。
"""

from __future__ import annotations

import re

# 互联网/科技类大厂及常见别名；可按客户行业继续补充。
BIG_COMPANIES: tuple[str, ...] = (
    "字节跳动", "抖音", "ByteDance", "腾讯", "Tencent", "阿里巴巴", "阿里",
    "淘宝", "天猫", "蚂蚁集团", "支付宝", "百度", "美团", "京东", "网易",
    "快手", "滴滴", "小米", "华为", "微软", "Microsoft", "谷歌", "Google",
    "亚马逊", "Amazon", "拼多多", "携程", "哔哩哔哩", "B站", "小红书",
    "SHEIN", "大疆", "DJI", "商汤", "旷视", "理想汽车", "蔚来", "小鹏",
    "比亚迪", "宁德时代", "字节", "阿里云", "腾讯云", "华为云",
)


def _normalize(value: str) -> str:
    return re.sub(r"[\s·.,，。()（）\-_/]+", "", str(value or "")).lower()


def company_tag(company: str) -> str:
    """返回「大厂实习」或空字符串；只做白名单匹配，不推断。"""
    name = _normalize(company)
    if not name:
        return ""
    for alias in BIG_COMPANIES:
        normalized = _normalize(alias)
        if normalized and normalized in name:
            return "大厂实习"
    return ""


__all__ = ["BIG_COMPANIES", "company_tag"]
