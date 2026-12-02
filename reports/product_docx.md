# 平差报告 DOCX（python-docx，不依赖 pandoc）

## 做了什么
- 用项目依赖 `python-docx` 直接生成 DOCX，不再调用或依赖 pandoc。
- 与 Markdown / HTML / PDF 同一份 `render_markdown` 正文：第 1–13 节、表格、图、闭合差、误差椭圆、复现命令；前面加封面（与 PDF 相同的工程 / 方案 / 快照字段）和带内部链接的目录。
- `ctrlnet report` 默认写出 `.docx`；网页「DOCX」按钮和 `/api/report?format=docx`、`/api/report.docx` 下载同一文件。
- 测试用 python-docx 回读关键数值与章节；云电脑上用 LibreOffice headless 转 PDF，确认可以打开，pdftotext 能读出目录和各节。

## 核对依据
- Ghilani 17.8 GNSS 工程：回读含「目录」「1. 工程概况」「12.3 闭合差检核（平差前）」「13. 复现与数据版本」；闭合差公式 `σ = √(5² + (1·9.922)²) = 11.11 mm` 与 Markdown 一致；复现命令带 `--gnss-a 5 --gnss-b 1`。
- 报告测试工程（增补方案）：回读 `1.310`（最大 mp）和 `1:81608`（最弱边），快照哈希、复现命令 `--scenario added`，至少 2 张图。
- 联合平差工程（L34 粗差，二等限差）：`+28.2`、`P3 → P4 → P6 → P5 → P3`、`--closure-grade 2` 与 Markdown 一致。
- 水准工程 API `format=docx&closure_grade=4`：回读「水准网（四等 ±20√L mm）」；CLI 默认生成 PK 文件头的 .docx。
- LibreOffice 25.2 headless 将 GNSS 报告转为 `%PDF-1.7`，pdftotext 含目录、12.3 节、11.11 mm 公式和复现命令。

## 测试
- `tests/test_docx_report.py` 4 项，加上改写后的 `test_docx_is_written_with_python_docx` 与 `test_report_docx_endpoint`；全量 pytest 1733 passed, 3 skipped, 2 xfailed。
- 审查：执行者自审加复审，没有独立的 AI 审查者。

## 遗留缺口
- DOCX 目录是带书签链接的标题列表，不是 Word 自动域；用 Word 打开后不会自动带页码，页码只在页脚。
- 代码块与表的样式是实用样式，不是出版物级排版；宽表在 A4 上可能字号偏小。
- 中文字体指定为 Noto Sans CJK SC；没有该字体的机器上由 Word / LibreOffice 回退。
- Chrome/Chromium 的 PDF 通路未改；DOCX→PDF 只作为测试里的打开检查，不是产品的 PDF 生成器。
