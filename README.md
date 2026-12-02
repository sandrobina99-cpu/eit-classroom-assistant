# 信息论课堂智库 (EIT Classroom Assistant)

专为 **Cover & Thomas《Elements of Information Theory》(第 2 版) 第 1、2、3、5 章总结课堂** 构建的安卓端远程问答与教材速查系统。

## 架构概览

1. **Mac 本地远程网关 (`backend/server.py`)**
   - 监听 `0.0.0.0:8765`，同时支持 **Tailscale (`100.85.48.79:8765`)**、**ZeroTier (`10.21.114.136:8765`)** 与 **同局域网 (`192.168.31.121:8765`)** 访问。
   - 实时桥接桌面端当前主对话上下文（`9f6a120f-ab94-487b-a89e-af387c8c5296`）与常驻热启动 `agy` 会话（支持多轮课堂追问与极速流式返回）。
   - 预建 260 个精确索引块（`backend/data/kb_index.json`）：包含 `mathematics-textbook-library` 技能笔记、英文原书第 1/2/3/5 章全部 124 页精确文本（严格遵循 **PDF 页 = 印刷页 + 26**）、课堂课件 PDF 与中文版勘误表。
   - 支持按页码实时渲染英文原书高清扫描页 PNG（`/api/page-image`），以及课堂板书/课件拍照上传识别。

2. **安卓原生客户端 (`dist/EIT-Classroom-Assistant.apk`)**
   - 包名：`com.antigravity.eitclassroom`（支持 Android 8.0 – Android 15+）。
   - 内置离线 **KaTeX 数学公式渲染引擎** 与 **Markdown 渲染器**，在弱网/组网环境下秒开且公式排版清晰。
   - 启动自动并发探测 Tailscale 与 ZeroTier 延迟并优选最快线路，支持一键手动切换或自定义地址。
   - 针对每个课堂问题输出固定四段式**缩减版精讲报告**：
     1. 📌 **课堂速答（核心结论与前提假设）**
     2. 📖 **原教材定位与定理依据（精确到 `EIT §节号，印刷 p.X / PDF p.Y`）**
     3. 🔍 **透彻推导与直觉拆解（补齐原书省略中间步）**
     4. ⚠️ **等号条件与课堂追问预警**
   - 支持 **课堂屏幕常亮**、**拍课件/板书提问**、**一键查看原书扫描页** 与 **系统级分享导出**。

## 常用命令

```bash
# 重建教材与技能索引
python3 backend/build_kb.py

# 启动远程网关服务（默认端口 8765）
./start_server.sh

# 重新编译并签名安卓 APK
python3 build_apk.py
```
