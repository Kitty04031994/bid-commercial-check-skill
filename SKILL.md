---
name: bid-commercial-check
description: 投标文件商务内容合规检查。自动扫描已封装的PDF投标文件（600页+图像版），对照50条检查点清单逐项核查印章、信息一致性、价格、资质等。可全量扫描或单项快速检查。触发词：商务核查、标书检查、封装检查、投标文件检查、盖章检查、密封检查

Python: /cygdrive/c/Users/Zhoufan/AppData/Local/Python/bin/python.exe
---

# 投标文件商务内容合规检查

## 概述

本技能检查的是**封装后、递交前**的投标文件商务部分合规性。输入是**已打印盖章再扫描的PDF**（纯图像版），输出是结构化合规核查报告。

### 与 proposal-verify 的明确边界

| 维度 | bid-commercial-check（商务） | proposal-verify（内容） |
|------|----------------------------|----------------------|
| 输入 | 已封装扫描PDF + 招标文件DOCX | .docx 方案文件 |
| 检查对象 | 印章/密封/资质/价格/信息一致性/合规性 | 文本质量/事实/内容/格式 |
| 输出 | 合规报告（PASS/WARN/FAIL）+ 印章定位 + 数据一致性表 | 核查报告 + 批注版 + 修正版 |
| 确定性分级 | ✅自动确认 ⚠️自动预警 ❓需人工 📋线下 | 🔴严重 🟡警告 🟢建议 |
| 技术栈 | PyMuPDF + PIL + numpy + Claude Vision | pandoc + python-docx + XML |
| 规格依据 | 50条检查点清单（商务内容检查点清单.md） | 四维度核查体系 |

> 两个技能互补不重叠。商务核查确保不废标，内容核查确保质量高。

---

## 工作流程

### Phase 0：输入确认

```
1. 确认扫描PDF路径存在
2. 确认招标文件DOCX路径存在（可选，强烈推荐）
3. 确认用户需求：全量检查(50条) vs 快速检查(指定类别)
4. 确认扫描质量：页数、DPI、是否可读
5. 呈现概要："将检查 [文件名]，共 XX 页，执行 50 项检查"
```

### Phase 1：文档预处理

这是整个流程的关键技术步骤。600页纯图像PDF需要转换为结构化数据。

**Step 1.1：PDF渲染**
```bash
# 使用PyMuPDF逐页渲染（×3超采样 → 216 DPI）
python scripts/pdf_render.py "[输入PDF路径]" /tmp/bid_pages/
# 输出：/tmp/bid_pages/page_001.png ... page_600.png
```

**Step 1.2：图像分析**
```bash
# 印章检测（HSV红章检测 + 完整性评估）
python scripts/seal_detector.py /tmp/bid_pages/ /tmp/bid_seal_report.json
# 输出：每页的 has_seal、seal_grade（complete/partial/trace）、seal_types、completeness指标

python scripts/pdf_metadata.py "[输入PDF路径]" /tmp/bid_metadata.json
# 输出：页数、尺寸、DPI、空白页
```

**Step 1.3：Claude Vision OCR（分批）**
```
将图像按≤20页分批，每批调用 Claude Vision 提取文本
保留页码映射：{page_number: {text, detected_elements}}
关键：处理混合色域（前50页彩色→印章区，后续灰度→正文）
```

**Step 1.4：通知用户**
```
"预处理完成：600页 / 检测到 N 枚印章 / M 页空白 / 文本已提取"
```

### Phase 2：10项并行检查

同时启动10个子Agent（`Agent` 工具，`subagent_type: "general-purpose"`），每条消息多个 Agent 调用：

```
1. seal-checker       → 读取 references/seal-checker-prompt.md + seal_report.json + OCR文本
2. signature-checker  → 读取 references/signature-checker-prompt.md + OCR文本
3. date-checker       → 读取 references/date-checker-prompt.md + OCR文本
4. pricing-checker    → 读取 references/pricing-checker-prompt.md + OCR文本
5. certificate-checker → 读取 references/certificate-checker-prompt.md + OCR文本
6. consistency-checker → 读取 references/consistency-checker-prompt.md + OCR文本
7. cross-reference-checker → 读取 references/cross-reference-checker-prompt.md + OCR文本
8. format-compliance  → 读取 references/format-compliance-checker-prompt.md + OCR文本 + metadata
9. blank-page-checker → 读取 references/blank-page-checker-prompt.md + metadata
10. bid-bond-checker  → 读取 references/bid-bond-checker-prompt.md + OCR文本
```

**关键要求**：
- 10个Agent必须**同时**启动（单条消息中多个 Agent 工具调用）
- 每个Agent的 prompt 中内联对应 reference prompt 的完整内容
- 每个Agent只接收与其检查域相关的页面数据（Phase 1预分类可减少上下文占用）

### Phase 3：聚合输出

收集10份报告后，启动聚合Agent：

```bash
Agent(
  description: "aggregator——合并10项检查结果",
  subagent_type: "general-purpose",
  name: "aggregator",
  prompt: [读取 references/aggregator-prompt.md + 内联10份报告]
)
```

聚合输出三件套：

```
1. 商务合规核查报告.md
   ├─ 概览（页数/印章/检查覆盖率/结果统计）
   ├─ 逐项结果（✅自动确认 / ⚠️自动预警 / ❓需人工 / 📋线下）
   └─ 总体评价

2. 印章位置快照.png
   └─ 所有检测到的印章位置拼图（标注页码）

3. 数据一致性交叉表.md
   └─ 跨页数据一致性矩阵
```

---

## 10项检查体系细节

### 1. 印章检查（seal-checker）
覆盖检查点：35-38, 48
**核心前提**：本检查假设投标文件**每一页都加盖完整公章**（逐页章）后彩色扫描。

**检测原理**：
1. 对所有RGB页面直接执行HSV红章检测（不设彩色/灰度前置门禁——全页平均颜色偏差不可靠，红章面积小会被稀释）
2. HSV红色掩码在像素级操作，精确捕捉红章（即使只占页面0.2%面积）
3. 检测到红色后进行**空间分布分析**，评估印章完整性
4. 完整性分级：`complete`（完整）/ `partial`（部分）/ `trace`（微量）
5. 灰度图像文件（单通道，无RGB）才标记为不可检测

**完整性评估标准**：
- 大尺寸印章（≥50000红色像素）：检查像素量、长宽比（<4.5）、半径CV（<0.75）、填充率（>0.005）
- 小尺寸印章（3000-50000像素）：仅检查像素量和长宽比（半径CV对小印章不可靠——像素少时相对方差大，是数学假象）

**检查内容**：
- 所有公司落款处（投标函、一览表、授权书、报价表、偏离表、承诺书、声明等）是否盖好公章
- 法定代表人章/签字处是否按要求完成
- 授权代表签字处是否已完成
- 骑缝章是否已加盖（根据招标要求）
- 逐页盖章和签字核对（电子标）

> **验证结果**（600页真实投标文件）：572/572 非空白页有红章（100%），571/572 完整（99.8%）

### 2. 签字检查（signature-checker）
覆盖检查点：14-16, 37
**检查内容**：
- 法定代表人身份证明文件格式及信息正确
- 被授权人身份证信息有效
- 授权时间周期符合要求
- 需授权代表签字的各处已完成

### 3. 日期一致性（date-checker）
覆盖检查点：7, 11, 15, 18
**检查内容**：
- 投标/开标/授权等重要时间点、有效期正确
- 服务有效期与招标文件要求一致
- 资质证明文件均处于有效期内
- 社保、纳税等证明时限符合要求

### 4. 价格核算（pricing-checker）
覆盖检查点：9-13
**检查内容**：
- 报价填写内容、格式（大小写、小数位数）正确
- 开标一览表格式、金额单位、数量正确
- 报价未超出最高限价
- 分报价表格式、金额正确
- 分报价表之和与总价一致

### 5. 资质证书（certificate-checker）
覆盖检查点：18-22, 29
**检查内容**：
- 资质证明文件、证书已放全（对照招标文件资格条款、评分表）
- 均处于有效期内
- 社保、财务证明、纳税文件等符合时限和格式要求
- 审计报告含律所营业执照及执业资格证明
- 营业执照正副本均放置
- 公司关联关系文件已放置且正确

### 6. 信息一致性（consistency-checker）
覆盖检查点：1-5, 14, 16
**检查内容**：
- 项目编号、项目名称、供应商名称、联系地址等信息在所有出现位置一致
- 正副本、电子文档数量填写正确
- 全文无过往标书痕迹，无其他公司信息痕迹
- 标星商务要求已重点完成

### 7. 交叉引用（cross-reference-checker）
覆盖检查点：17, 23-25, 33
**检查内容**：
- 目录格式、页码、标题分级正确
- 各偏离表序号、内容、格式、页码正确
- 业绩表格格式准确、内容无错乱
- 业绩符合评分表要求
- 团队人员符合评分点要求

### 8. 格式合规（format-compliance）
覆盖检查点：3-4, 6, 8, 30
**检查内容**：
- 全文格式整体统一
- 全文无空白页
- 全文进行关键词搜索，确保无过往痕迹
- 各类承诺书已放全且格式正确

### 9. 空白页/缺页（blank-page-checker）
覆盖检查点：4
**检查内容**：
- 扫描文件中是否存在意外空白页
- 页码是否连续（跳号可能意味着缺页）
- 封面封底完整性

### 10. 投标保证金（bid-bond-checker）
覆盖检查点：8, 22, 40-43
**检查内容**：
- 保证金相关信息准确
- 已按招标要求缴纳（金额、形式、备注）
- 已按要求粘贴证明文件
- 正副本数量、封装份数符合要求
- 电子版文件格式正确

---

## 边缘情况处理

| 场景 | 处理方式 |
|------|---------|
| PDF是纯扫描件（无文本层） | Claude Vision 分批OCR，每批≤20页 |
| 扫描件DPI低于150 | 警告用户"扫描质量可能影响OCR精度" |
| 缺少招标文件DOCX | 降级运行，标注"受限模式：部分校验跳过" |
| 文件超过600页 | 提示用户分批处理，或增加检查Agent数量 |
| 页面无RGB通道（单通道灰度图） | 无法检测红色印章（此时才需要预警扫描质量问题） |
| 有RGB通道但无红章 | 疑似缺章，⚠️ 自动预警 |
| 印章完整性为 partial | 列出具体页码和失败指标，供人工核查 |
| 印章完整性为 trace | 微量红色，可能为污渍，自动跳过 |
| 页面方向不一致 | 渲染后检测文本方向，自动旋转校正 |
| 部分印章在页面边缘被裁切 | 检测页面边缘红色残留，标记为⚠️ |
| 骑缝章不完整 | 检测页面边缘是否有非完整印章，标记为⚠️ |

---

## 配套脚本

| 脚本 | 路径 | 用途 |
|------|------|------|
| PDF渲染 | `scripts/pdf_render.py` | PyMuPDF逐页渲染图像（×3超采样） |
| 印章检测 | `scripts/seal_detector.py` | 扫描质量验证 + HSV红色印章检测 + 逐页章完整性分析 |
| 元数据提取 | `scripts/pdf_metadata.py` | 页数/尺寸/分辨率/色域分布/空白页检测 |
| OCR提取 | Claude Vision（分批） | 每批≤20页，保留页码映射 |

### Python依赖

```bash
/cygdrive/c/Users/Zhoufan/AppData/Local/Python/bin/python.exe -m pip install PyMuPDF Pillow numpy
```

---

## Agent Team模式

当启动10个子Agent并行检查时：

| 角色 | 分工 | 参考文件 |
|------|------|---------|
| seal-checker | 印章检测与定位 | `references/seal-checker-prompt.md` |
| signature-checker | 签字完整性 | `references/signature-checker-prompt.md` |
| date-checker | 日期与有效期 | `references/date-checker-prompt.md` |
| pricing-checker | 价格核算 | `references/pricing-checker-prompt.md` |
| certificate-checker | 资质证书 | `references/certificate-checker-prompt.md` |
| consistency-checker | 信息一致性 | `references/consistency-checker-prompt.md` |
| cross-reference-checker | 交叉引用 | `references/cross-reference-checker-prompt.md` |
| format-compliance | 格式合规 | `references/format-compliance-checker-prompt.md` |
| blank-page-checker | 空白页/缺页 | `references/blank-page-checker-prompt.md` |
| bid-bond-checker | 投标保证金 | `references/bid-bond-checker-prompt.md` |
| aggregator | 合并汇总 | `references/aggregator-prompt.md` |
