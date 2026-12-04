# 大厂 / 知名公司 Logo 资产库

这个目录用于存放客户简历里可用的企业品牌图标。程序命中公司名后，会把对应 logo 放进简历的公司行，形成参考图里那种「品牌图标 + 公司/职位」的视觉效果。

## 文件结构

- `manifest.json`：公司 key、中文名、文件名、官网域名的对应关系；
- `<key>.png`：已下载/整理的企业图标，建议 128×128 或 256×256，透明背景优先。

当前收录：

| key | 公司 | 文件 |
|---|---|---|
| bytedance | 字节跳动 | bytedance.png |
| douyin | 抖音 | douyin.png |
| bilibili | 哔哩哔哩 | bilibili.png |
| tencent | 腾讯 | tencent.png |
| alibaba | 阿里巴巴 | alibaba.png |
| baidu | 百度 | baidu.png |
| meituan | 美团 | meituan.png |
| jd | 京东 | jd.png |
| netease | 网易 | netease.png |
| kuaishou | 快手 | kuaishou.png |
| xiaomi | 小米 | xiaomi.png |
| huawei | 华为 | huawei.png |
| microsoft | 微软 | microsoft.png |
| amazon | Amazon | amazon.png |
| ctrip | 携程 | ctrip.png |
| xiaohongshu | 小红书 | xiaohongshu.png |
| dji | 大疆 | dji.png |

## 使用规则

1. 只按白名单匹配公司名，不根据职位、行业或 AI 猜测“这家公司算不算大厂”；
2. 匹配到 logo 才显示图标，匹配不到就只显示公司文字，不硬贴；
3. 图标只用于标识候选人真实任职/实习的公司，不改变经历事实；
4. 如果客户有名单外的公司，把 PNG 放进本目录，并在 `manifest.json` 和 `career_copilot/company_brand.py` 中补 key/别名；
5. 商标归各公司所有，这里仅用于简历中标识真实经历主体；对外商业分发前请确认授权。

## 替换官方 Logo

把 `manifest.json` 里对应 key 的 PNG 替换为官方/客户提供的透明背景图片即可，代码无需改。
