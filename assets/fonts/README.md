# 内置中文字体

字体文件已放入 `career_copilot/assets/fonts/NotoSansSC-Regular.ttf`，随 Python 包一起发布，
保证没有系统中文字体的云环境也能正确导出 PDF。

- 上游：https://github.com/google/fonts/tree/main/ofl/notosanssc
- 许可证：见同目录 `OFL.txt`
- 子集范围：ASCII、Latin-1、常用标点、箭头/几何符号、CJK 统一汉字、全角字符
- 用途：`career_copilot/exporters.py` 的 PDF 导出；不参与网页渲染
