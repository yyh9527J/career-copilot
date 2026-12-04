# 样式配置来源

样式上下文不再使用通用 `style.md` 细则，改为按岗位类型选择 `career_copilot/style_profiles.py` 中的 profile。

| profile | 来源文档 |
|---|---|
| `institutional` | 体制内公务员事业单位简历样式设计指导细则 |
| `finance` | 金融财务审计类简历样式设计指导细则 |
| `design` | 设计类简历样式生成指导细则 |
| `media` | 传媒内容创作类简历样式设计指导细则 |
| `tech` | 技术类简历样式生成指导方案 |
| `product` | 产品运营类简历样式设计指导细则 |
| `consulting` | 咨询战略类简历样式设计指导细则 |
| `academic` | 学术科研类简历样式设计指导细则 |

每类 profile 只提取版式、字号、字重、配色、留白、分隔、强调方式；内容写作仍由 `rules.md`、`hr_view.md`、`packaging.md` 与用户素材控制。

## 选择顺序

`institutional` → `finance` → `consulting` → `academic` → `design` → `media` → `product` → `tech`。

先匹配更具体的行业/岗位，再回退技术类。

## 与模板的关系

用户选择模板时，模板的章节顺序、配色和版式优先；岗位 profile 只作为兼容参考，不覆盖模板。
