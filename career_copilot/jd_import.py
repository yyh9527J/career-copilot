"""手动导入 JD：用户粘贴招聘软件里的岗位正文，系统结构化后参与匹配与生成。

不依赖 BOSS/智联的私有接口，也不抓登录态页面；用户只需复制岗位职责/要求。
"""

from __future__ import annotations

import re

from career_copilot.config import Settings
from career_copilot.jd import clean_job_title, parse_jd


def _first_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip(" -•·\t")
        if len(line) >= 2:
            return line
    return ""


def import_jd(text: str, title: str = "", company: str = "", llm=None,
              settings: Settings | None = None) -> dict:
    """把粘贴文本转成标准 JD 结构；字段为空时从正文兜底。"""
    text = (text or "").strip()
    if len(text) < 20:
        raise ValueError("JD 正文太短，至少粘贴岗位职责和要求")
    settings = settings or Settings()
    parsed = parse_jd(text[:settings.max_analyze_chars], llm, settings)
    parsed["title"] = clean_job_title((title or parsed.get("title") or _first_line(text))[:80])
    parsed["company"] = str(company or parsed.get("company") or "").strip()[:80]
    if not parsed["title"]:
        parsed["title"] = "手动导入岗位"
    parsed["raw_text"] = text[:12000]
    parsed["source"] = "imported"
    parsed["url"] = ""
    # 正文中的“公司：xxx”常见于复制粘贴，作为兜底
    if not parsed["company"]:
        match = re.search(r"(?:公司|企业)\s*[：:]\s*([^\n]{2,40})", text)
        if match:
            parsed["company"] = match.group(1).strip()
    return parsed


__all__ = ["import_jd"]
