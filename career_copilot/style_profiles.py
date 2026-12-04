"""岗位类型 → 简历样式配置。

样式依据用户提供的 8 份岗位类目细则整理，只控制版式与视觉，不控制内容事实。
生成时先按目标岗位/背景选择一个 profile，把它的 style_text 注入提示词；
导出时用同一 profile 的 layout 控制颜色、logo、标题与分隔方式。
"""

from __future__ import annotations

# 公共底线：所有岗位共用，来自 8 份细则的交集
_COMMON = (
    "白底为主，正文黑色；单栏纵向，模块左边界对齐；正文 10–10.5pt，行距 1.15–1.3；"
    "模块间距大于条目间距；模块标题全篇只用一种样式；强调只作用于数字、结论短语，"
    "不整句加粗；不使用进度条、星级、水印、渐变、阴影；一页优先，内容多再自然延展。"
)


PROFILES: dict[str, dict] = {
    "tech": {
        "name": "技术类",
        "keywords": (
            "后端", "前端", "全栈", "算法", "开发", "工程师", "架构", "数据开发",
            "Java", "Python", "Go", "C++", "AI", "Agent", "机器学习", "测试", "运维",
        ),
        "layout": {
            "accent": "#2f6fb3", "accent_soft": "#eef4fb",
            "header_align": "left", "project_labels": True, "show_logo": True,
            "body_size": 10.0, "body_leading": 13.0, "section_size": 12.0,
            "section_style": "bar", "max_pages": 0,
        },
        "rules": (
            "A4 单栏纵向，页边距统一；白底、正文纯黑，只用一种低饱和蓝色作强调色。"
            "姓名最大加粗；模块标题低饱和蓝 + 细线，正文常规字重；公司/项目名加粗，"
            "时间与职位常规字重；公司/平台标签用浅蓝/浅灰圆角底包住 Logo 与文字，"
            "Logo 保持品牌识别，标签底色浅淡克制；不放大头像，不使用双栏拥挤排版、"
            "进度条、高饱和色块；关键数字与结论加粗，全篇强调方式统一。"
        ),
    },
    "finance": {
        "name": "金融财务审计类",
        "keywords": (
            "金融", "财务", "会计", "审计", "投行", "券商", "基金", "银行",
            "风控", "CPA", "CFA", "ACCA", "量化", "投资",
        ),
        "layout": {
            "accent": "#111827", "accent_soft": "#f3f4f6",
            "header_align": "left", "project_labels": False, "show_logo": False,
            "body_size": 10.0, "body_leading": 12.0, "section_size": 11.5,
            "section_style": "rule", "max_pages": 1,
        },
        "rules": (
            "A4 单栏，严格一页；白底黑字，最多一种极浅灰用于表头/分区，"
            "不使用彩色标题、渐变、阴影、图标、插图；姓名最大加粗；"
            "模块标题黑色加粗 + 极细下划线或纯留白，二者不混用；机构名加粗，"
            "时间与职位常规字重；关键数字/交易规模/增幅只加粗数字与结论短语，"
            "不整句加粗；宁可精简内容，不压缩行距和页边距硬塞。"
        ),
    },
    "institutional": {
        "name": "体制内 / 公务员 / 事业单位",
        "keywords": (
            "公务员", "事业单位", "体制内", "选调", "国企", "基层", "编制",
            "党务", "行政", "公共管理",
        ),
        "layout": {
            "accent": "#111827", "accent_soft": "#f3f4f6",
            "header_align": "center", "project_labels": False, "show_logo": False,
            "body_size": 10.5, "body_leading": 13.0, "section_size": 11.5,
            "section_style": "rule", "max_pages": 2,
        },
        "rules": (
            "A4，页边距统一，一至两页服从招考要求；优先表格式两栏：左侧栏目标签、"
            "右侧内容区，表头极浅灰，边框 0.5 磅，不用粗黑框和彩色底；"
            "姓名居中最大加粗；栏目名称加粗独立成行，正文常规字重；"
            "照片固定右上角、证件照、尺寸统一（无照片时省略）；"
            "黑白为主，最多一种极浅灰；不使用图标、徽标、彩色标题、色块分隔。"
        ),
    },
    "consulting": {
        "name": "咨询 / 战略 / 商业分析",
        "keywords": ("咨询", "战略", "行业研究", "商业分析", "管理咨询", "咨询顾问"),
        "layout": {
            "accent": "#111827", "accent_soft": "#f3f4f6",
            "header_align": "center", "project_labels": False, "show_logo": False,
            "body_size": 10.5, "body_leading": 13.0, "section_size": 12.0,
            "section_style": "rule", "max_pages": 1,
        },
        "rules": (
            "A4 单栏，严格一页，页边距略宽、留白充足；纯黑白，最多一种低饱和灰做分隔线；"
            "姓名居中最大加粗，联系方式紧随姓名；模块之间靠留白或极细全宽下划线分隔，"
            "不用色块、图标、竖色条、卡片；模块标题全篇一种样式；"
            "机构名加粗，正文常规；关键数字/排名/百分比加粗，强调频次克制；"
            "禁止两页、密集堆砌、彩色强调和装饰性侧栏。"
        ),
    },
    "product": {
        "name": "产品 / 运营类",
        "keywords": (
            "产品经理", "产品运营", "用户运营", "增长运营", "平台运营",
            "活动运营", "运营", "增长", "商业化",
        ),
        "layout": {
            "accent": "#2563eb", "accent_soft": "#eef2ff",
            "header_align": "left", "project_labels": True, "show_logo": False,
            "body_size": 10.0, "body_leading": 12.0, "section_size": 12.0,
            "section_style": "bar", "max_pages": 1,
        },
        "rules": (
            "A4 单栏，默认一页；白底黑字，只用一种低饱和主色用于模块标题/关键数字；"
            "建立一条纵向对齐线，模块标题、时间、正文同一左起点；"
            "姓名最大加粗；模块标题加粗独立成行，三种锚点（左竖条/浅灰底/细下划线）"
            "全篇只用一种；公司名加粗，岗位与时间常规字重；"
            "关键数字与结论加粗，不整句加粗；模块间距大于条目间距，条目悬挂缩进。"
        ),
    },
    "design": {
        "name": "设计类",
        "keywords": ("设计", "UI", "UX", "交互", "视觉", "平面", "品牌", "插画", "用户体验"),
        "layout": {
            "accent": "#2f6fb3", "accent_soft": "#eef4fb",
            "header_align": "left", "project_labels": True, "show_logo": False,
            "body_size": 10.0, "body_leading": 12.5, "section_size": 12.0,
            "section_style": "bar", "max_pages": 0,
        },
        "rules": (
            "A4 单栏，页边距统一；白底、正文黑，一个低饱和主色 + 黑灰白中性色；"
            "层级靠字重、字号、留白和细线建立，不靠粗边框/重色块；"
            "姓名最大；模块标题低饱和主色 + 细线，模块前可配简洁统一线性图标，"
            "数量克制；经历标题统一三段式：时间—公司/学校—岗位/专业；"
            "全篇字体、字号、间距同一层级保持一致；禁止通篇加粗、多高饱和配色和复杂边框。"
        ),
    },
    "media": {
        "name": "传媒 / 内容创作类",
        "keywords": ("传媒", "内容", "编辑", "记者", "新媒体", "文案", "短视频", "编导", "运营内容"),
        "layout": {
            "accent": "#2563eb", "accent_soft": "#eef2ff",
            "header_align": "left", "project_labels": True, "show_logo": False,
            "body_size": 10.5, "body_leading": 13.5, "section_size": 12.0,
            "section_style": "bar", "max_pages": 0,
        },
        "rules": (
            "A4，页边距略宽；一页为主，作品多可两页，第二页集中作品列表与链接；"
            "白底、正文黑，低饱和主色仅用于模块标题/细线；"
            "姓名最大，可附极短身份标签；模块标题加粗 + 细线或左细色条，全篇一种；"
            "阅读量/播放量/涨粉/转化率等数据统一强调，只强调数值与结论，不整句加粗；"
            "模块留白明显，作品条目与经历条目不混杂；链接用可点击的强调色。"
        ),
    },
    "academic": {
        "name": "学术科研类",
        "keywords": ("学术", "科研", "博士", "硕士", "论文", "研究", "高校", "实验室", "SCI", "CV"),
        "layout": {
            "accent": "#111827", "accent_soft": "#f3f4f6",
            "header_align": "center", "project_labels": False, "show_logo": False,
            "body_size": 10.5, "body_leading": 12.6, "section_size": 12.0,
            "section_style": "rule", "max_pages": 0,
        },
        "rules": (
            "A4 单栏，页边距统一，页数按内容自然延展；纯黑白，无彩色、底纹、图标；"
            "姓名居中最大加粗，通讯信息小字号居中；模块标题加粗 + 极细下划线或纯加粗，"
            "左对齐，不用图标/色块；作者、期刊、年份等附属信息字号略小、常规字重；"
            "不放大头像、不用进度条/星级；跨页模块不截断，续页缩进一致。"
        ),
    },
}

# 关键词优先级：越具体、越影响版式的越靠前
_ORDER = ("institutional", "finance", "consulting", "academic",
          "design", "product", "media", "tech")


def _text(value) -> str:
    return str(value or "").strip()


def _matches(text: str, profile: dict) -> bool:
    return any(str(word).lower() in text for word in profile["keywords"])


def select_style_profile(jd: dict | None = None, profile_text: str = "",
                         profile_fields: dict | None = None) -> dict:
    """按岗位标题、技能、用户背景选择最接近的样式 profile。"""
    jd = jd or {}
    profile_fields = profile_fields or {}
    title_text = _text(jd.get("title")).lower()
    # 岗位标题优先：AI 应用开发即使 JD 里出现“内容”，也不应误判成传媒
    for key in _ORDER:
        profile = PROFILES[key]
        if title_text and _matches(title_text, profile):
            return {"id": key, **profile}
    haystack = " ".join([
        title_text,
        _text(jd.get("company")),
        " ".join(str(item) for item in jd.get("skills") or []),
        " ".join(str(item) for item in jd.get("requirements") or []),
        _text(profile_text),
        " ".join(str(value) for value in profile_fields.values() if isinstance(value, str)),
    ]).lower()
    for key in _ORDER:
        profile = PROFILES[key]
        if _matches(haystack, profile):
            return {"id": key, **profile}
    return {"id": "tech", **PROFILES["tech"]}


def style_to_text(profile: dict) -> str:
    """把所选 profile 转成提示词里的紧凑样式块。"""
    return (
        f"岗位样式：{profile.get('name')}（{profile.get('id')}）\n"
        f"公共底线：{_COMMON}\n"
        f"该岗位细则：{profile.get('rules')}\n"
        "只输出内容，不输出任何样式标记；版面由程序按该配置渲染。"
    )


def profile_layout(profile: dict) -> dict:
    return dict(profile.get("layout") or {})


__all__ = ["PROFILES", "select_style_profile", "style_to_text", "profile_layout"]
