#!/usr/bin/env python3
"""
EIT Classroom Assistant — Remote Gateway Server
Bridges Android APK (via Tailscale / ZeroTier / LAN) to:
1. Antigravity CLI (`agy`) warm streaming sessions with `mathematics-textbook-library` skill
2. Current Desktop Conversation context (`9f6a120f-ab94-487b-a89e-af387c8c5296`)
3. Pre-indexed Cover & Thomas *Elements of Information Theory* 2nd Ed. (Ch. 1, 2, 3, 5),
   course slides (`chapter1/2_1/2_2/3.pdf`), and Chinese errata (`信息论基础勘误.pdf`)
4. On-demand high-DPI textbook & slide page image rendering via PyMuPDF (`fitz`)
"""

import asyncio
import base64
import json
import os
import re
import subprocess
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import uvicorn

PROJECT_ROOT = Path("/Users/Admin/.gemini/antigravity/scratch/eit-classroom-assistant")
DATA_DIR = PROJECT_ROOT / "backend" / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
KB_PATH = DATA_DIR / "kb_index.json"
THREADS_PATH = DATA_DIR / "threads.json"
APK_PATH = PROJECT_ROOT / "dist" / "EIT-Classroom-Assistant.apk"
WEB_UI_DIR = PROJECT_ROOT / "android-app" / "src" / "main" / "assets" / "www"

WORKER_HOME = PROJECT_ROOT / ".worker-home"
AGY_HOME = PROJECT_ROOT / ".agy-home"
AGY_BIN = Path("/Users/Admin/.gemini/bin/agy")

DESKTOP_CONV_ID = "9f6a120f-ab94-487b-a89e-af387c8c5296"
DESKTOP_TRANSCRIPT = Path(
    f"/Users/Admin/.gemini/antigravity/brain/{DESKTOP_CONV_ID}/.system_generated/logs/transcript.jsonl"
)

EIT_EN_PDF = Path("/Users/Admin/Documents/信息论/Elements.of.Information.Theory.2nd.pdf")
EIT_ERRATA_PDF = Path("/Users/Admin/Downloads/信息论基础勘误.pdf")
SLIDES_DIR = Path("/Users/Admin/Documents/信息论")

# Bilingual terminology expansion for Cover & Thomas Ch 1, 2, 3, 5
TERM_SYNONYMS: dict[str, list[str]] = {
    "熵": ["entropy", "uncertainty", "bits", "nats"],
    "条件熵": ["conditional entropy", "joint entropy"],
    "联合熵": ["joint entropy", "chain rule"],
    "相对熵": ["relative entropy", "kullback", "leibler", "divergence"],
    "kl": ["relative entropy", "kullback", "divergence"],
    "互信息": ["mutual information", "relative entropy"],
    "链式法则": ["chain rule", "chain rules"],
    "琴生": ["jensen", "convex", "concave", "inequality"],
    "jensen": ["jensen", "convex", "strictly convex"],
    "凸": ["convex", "concave", "jensen", "log sum"],
    "对数和": ["log sum inequality", "relative entropy", "convexity"],
    "数据处理": ["data-processing", "data processing", "markov chain"],
    "马尔可夫": ["markov", "data-processing", "conditionally independent"],
    "充分统计量": ["sufficient statistic", "sufficient statistics", "fisher", "neyman"],
    "费诺": ["fano", "error probability", "estimator"],
    "fano": ["fano", "probability of error", "conditional entropy"],
    "不等式": ["inequality", "bound", "equality"],
    "等号": ["equality", "strictly", "independent", "uniform"],
    "渐近均分": ["asymptotic equipartition", "aep", "typical"],
    "aep": ["asymptotic equipartition", "typical set", "law of large numbers"],
    "典型集": ["typical set", "typical sequences", "high-probability"],
    "高概率集": ["high-probability", "smallest set", "typical set"],
    "大数定律": ["law of large numbers", "convergence in probability", "i.i.d."],
    "压缩": ["data compression", "source coding", "code length"],
    "无损": ["data compression", "uniquely decodable", "prefix"],
    "非奇异": ["nonsingular", "singular", "uniquely decodable"],
    "唯一可译": ["uniquely decodable", "mcmillan", "kraft"],
    "前缀": ["prefix code", "instantaneous", "kraft"],
    "即时码": ["instantaneous", "prefix", "tree"],
    "克拉夫特": ["kraft inequality", "mcmillan", "prefix"],
    "kraft": ["kraft", "mcmillan", "codeword lengths"],
    "麦克米伦": ["mcmillan", "uniquely decodable", "kraft"],
    "最优码": ["optimal code", "lagrange", "dyadic", "bounds on the optimal"],
    "二进": ["dyadic", "code length"],
    "冗余": ["redundancy", "bounds on the optimal", "wrong distribution"],
    "错配": ["wrong distribution", "relative entropy", "shannon code"],
    "霍夫曼": ["huffman", "optimal", "sibling", "canonical"],
    "哈夫曼": ["huffman", "optimal", "merge", "d-ary"],
    "huffman": ["huffman", "optimality", "lemma"],
    "shannon-fano": ["shannon-fano-elias", "cumulative", "midpoint"],
    "elias": ["shannon-fano-elias", "cumulative distribution"],
    "竞争最优": ["competitive optimality", "shannon code", "dyadic"],
    "硬币": ["fair coins", "discrete distributions", "expected number"],
}

SYSTEM_REPORT_DIRECTIVE = """你是【信息论第 1、2、3、5 章总结课堂实时助教】，直接对接本地 `mathematics-textbook-library` 技能库与 Cover & Thomas《Elements of Information Theory》(2nd Ed., 简称 EIT) 原书页码索引。

请严格遵守以下准则，针对课堂问题生成一份**高密度、讲透彻的缩减版课堂报告**（使用清晰的 GitHub Markdown 与标准 LaTeX 公式 `$...$` / `$$...$$`）：

### 输出报告固定结构（4 个模块，紧凑透彻，拒绝空话）
1. **📌 课堂速答（核心结论）**
   - 用 2–4 句话直接给出最精准的答案与核心公式，确保用户在课堂被点名/讨论时 10 秒内能直接抓重点作答。
   - 明确声明定理成立的前提假设（如离散有限字母表、i.i.d.、支持集包含关系、对数底数 2/bits 或 $e$/nats、$D$ 进制等）。
2. **📖 原教材定位与定理依据**
   - 必须精确标出原书出处，格式统一为：`EIT §节号，印刷 p.X / PDF p.Y`（例如 `EIT §2.10，印刷 p.37 / PDF p.63`；满足 **PDF 页 = 印刷页 + 26**）。若课堂课件有对应页也一并标注。
   - 准确复述原书对该概念/定理的标准定义与记号（如 $A_\\epsilon^{(n)}$ 的双边指数界、Kraft 树截断证明、唯一可译码的 McMillan 展开等）。
3. **🔍 透彻推导与直觉拆解**
   - 把原书省略或容易卡壳的**关键中间步骤**补齐（如 $0\\log 0=0$ 约定、$p(x)>0, q(x)=0$ 导致 $D(p\\parallel q)=+\\infty$、Jensen 不等式凸/凹方向、典型集元素个数上界 $(1-\\epsilon)$ 为何不能省但上界直接用 $1 \\ge \\sum_{A_\\epsilon^{(n)}} p(x^n)$、块编码如何把 $+1$ 冗余摊薄为 $+1/n$、$D$ 叉 Huffman 为何必须补虚符号使 $m \\equiv 1 \\pmod{D-1}$）。
   - 用一句直观的物理/编码意义把本质讲透。
4. **⚠️ 等号条件与课堂追问预警**
   - 列出 2–3 个总结课老师最常追问的**等号成立充要条件、极端情形或反例**，直接给出简短答法。

注意：
- 下方已为你预检索了匹配度最高的【技能库笔记】与【原书精确页面原文】，优先直接依据这些权威原文作答，无需重复运行耗时的全盘搜索；仅在用户上传了图片（请用 `view_file` 查看图片路径）或确需翻阅未附上的邻近页码时调用工具。
"""


def ensure_worker_home() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    (AGY_HOME / "config").mkdir(parents=True, exist_ok=True)
    WORKER_HOME.mkdir(parents=True, exist_ok=True)

    links = [
        (Path("/Users/Admin/.gemini/antigravity-cli"), AGY_HOME / "antigravity-cli"),
        (Path("/Users/Admin/.gemini/config/skills"), AGY_HOME / "config" / "skills"),
        (Path("/Users/Admin/.gemini/config/config.json"), AGY_HOME / "config" / "config.json"),
        (Path("/Users/Admin/Library"), WORKER_HOME / "Library"),
        (AGY_HOME, WORKER_HOME / ".gemini"),
    ]
    for target, link_path in links:
        if target.exists() and not link_path.exists():
            link_path.symlink_to(target)
    mcp_cfg = AGY_HOME / "config" / "mcp_config.json"
    if not mcp_cfg.exists():
        mcp_cfg.write_text('{"mcpServers":{}}\n', encoding="utf-8")


class KnowledgeBase:
    def __init__(self, kb_path: Path):
        self.kb_path = kb_path
        self.chunks: list[dict[str, Any]] = []
        self.meta: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        if self.kb_path.exists():
            data = json.loads(self.kb_path.read_text(encoding="utf-8"))
            self.meta = data.get("meta", {})
            self.chunks = data.get("chunks", [])

    def get_cheatsheets(self) -> list[dict[str, Any]]:
        wanted = [
            "skill:references/eit/chapter-01.md",
            "skill:references/eit/chapter-02.md",
            "skill:references/eit/chapter-03.md",
            "skill:references/eit/chapter-05.md",
            "skill:references/topics.md",
        ]
        by_id = {c["id"]: c for c in self.chunks}
        return [by_id[k] for k in wanted if k in by_id]

    def search(self, query: str, chapter_filter: str = "all", top_k_pages: int = 6) -> dict[str, Any]:
        q_lower = query.lower()
        tokens = set(re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", q_lower))
        # Also add 2-char Chinese bigrams for compound queries
        for zh_run in re.findall(r"[\u4e00-\u9fff]{3,}", q_lower):
            for i in range(len(zh_run) - 1):
                tokens.add(zh_run[i : i + 2])

        expanded_terms = set(tokens)
        for key, syns in TERM_SYNONYMS.items():
            if key in q_lower:
                for s in syns:
                    expanded_terms.add(s.lower())

        # Detect explicit section / problem / page numbers (e.g. 2.10, §5.6, p.37)
        sec_matches = re.findall(r"\b([1235]\.\d{1,2})\b", q_lower)
        page_matches = [int(m) for m in re.findall(r"(?:p\.?|页)\s*(\d{1,3})", q_lower)]
        inferred_chapters = set()
        if chapter_filter in ("1", "2", "3", "5"):
            inferred_chapters.add(chapter_filter)
        for sm in sec_matches:
            inferred_chapters.add(sm.split(".")[0])
        for ch_num in ("1", "2", "3", "5"):
            if f"第{ch_num}章" in q_lower or f"第 {ch_num} 章" in q_lower or f"ch{ch_num}" in q_lower or f"chapter {ch_num}" in q_lower:
                inferred_chapters.add(ch_num)

        scored_pages: list[tuple[float, dict[str, Any]]] = []
        scored_slides: list[tuple[float, dict[str, Any]]] = []
        skill_notes: list[dict[str, Any]] = []

        for chunk in self.chunks:
            src = chunk["source"]
            ch = chunk.get("chapter", "general")
            text_l = chunk["text"].lower()
            title_l = chunk["title"].lower()

            if src == "skill":
                if ch in inferred_chapters or (not inferred_chapters and ch in ("1", "2", "3", "5")):
                    skill_notes.append(chunk)
                elif any(t in text_l for t in expanded_terms) and chunk["id"] in (
                    "skill:references/eit/chapter-01.md",
                    "skill:references/eit/chapter-02.md",
                    "skill:references/eit/chapter-03.md",
                    "skill:references/eit/chapter-05.md",
                    "skill:references/topics.md",
                ):
                    skill_notes.append(chunk)
                continue

            if chapter_filter in ("1", "2", "3", "5") and ch not in (chapter_filter, "general"):
                continue

            score = 0.0
            for term in expanded_terms:
                if len(term) < 2:
                    continue
                cnt = text_l.count(term)
                if cnt > 0:
                    weight = 3.5 if " " in term or len(term) >= 5 else 1.5
                    score += weight * min(cnt, 5)
                if term in title_l:
                    score += 3.0

            for sm in sec_matches:
                if sm in text_l:
                    score += 12.0

            if chunk.get("print_page") in page_matches or chunk.get("pdf_page") in page_matches:
                score += 20.0

            if ch in inferred_chapters:
                score += 2.0

            if score > 0:
                if src == "eit_en":
                    scored_pages.append((score, chunk))
                else:
                    scored_slides.append((score, chunk))

        scored_pages.sort(key=lambda x: x[0], reverse=True)
        scored_slides.sort(key=lambda x: x[0], reverse=True)

        # Ensure default skill notes for Ch 1,2,3,5 if nothing matched specifically
        if not skill_notes:
            skill_notes = [
                c for c in self.chunks
                if c["id"] in (
                    "skill:references/eit/chapter-01.md",
                    "skill:references/eit/chapter-02.md",
                    "skill:references/eit/chapter-03.md",
                    "skill:references/eit/chapter-05.md",
                )
            ]

        # Deduplicate skill notes preserving order
        seen_ids = set()
        dedup_skills = []
        for s in skill_notes:
            if s["id"] not in seen_ids:
                seen_ids.add(s["id"])
                dedup_skills.append(s)

        top_pages = [c for _, c in scored_pages[:top_k_pages]]
        top_slides = [c for _, c in scored_slides[:3]]

        return {
            "skill_notes": dedup_skills[:5],
            "eit_pages": top_pages,
            "slides_and_errata": top_slides,
        }


def detect_network_ips() -> dict[str, Any]:
    """Detects live Tailscale (100.x), ZeroTier (10.x / 172.x feth/zt), and LAN IPs."""
    tailscale_ip = None
    zerotier_ip = None
    lan_ip = None
    all_ips = []
    try:
        out = subprocess.check_output(["ifconfig"], text=True, timeout=3)
        current_iface = ""
        for line in out.splitlines():
            if line and not line.startswith(("\t", " ")):
                current_iface = line.split(":")[0]
            m = re.search(r"\binet (\d+\.\d+\.\d+\.\d+)\b", line)
            if m:
                ip = m.group(1)
                if ip.startswith("127.") or ip.startswith("198.18."):
                    continue
                all_ips.append({"iface": current_iface, "ip": ip})
                if ip.startswith("100.") and current_iface.startswith("utun"):
                    tailscale_ip = ip
                elif current_iface.startswith(("feth", "zt")) or ip.startswith("10.21."):
                    zerotier_ip = ip
                elif ip.startswith(("192.168.", "10.", "172.")):
                    if not lan_ip:
                        lan_ip = ip
    except Exception:
        pass
    return {
        "tailscale_ip": tailscale_ip,
        "zerotier_ip": zerotier_ip,
        "lan_ip": lan_ip,
        "all_interfaces": all_ips,
    }


def read_desktop_conversation_summary() -> dict[str, Any]:
    """Reads recent user requests from the linked Desktop Antigravity conversation."""
    info = {
        "desktop_conversation_id": DESKTOP_CONV_ID,
        "connected": DESKTOP_TRANSCRIPT.exists(),
        "recent_user_requests": [],
    }
    if not DESKTOP_TRANSCRIPT.exists():
        return info
    try:
        lines = DESKTOP_TRANSCRIPT.read_text(encoding="utf-8", errors="replace").splitlines()
        reqs = []
        for ln in lines[-80:]:
            if "<USER_REQUEST>" in ln:
                m = re.search(r"<USER_REQUEST>\\n?(.*?)\\n?</USER_REQUEST>", ln)
                if not m:
                    try:
                        obj = json.loads(ln)
                        raw = json.dumps(obj, ensure_ascii=False)
                        m2 = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw, re.S)
                        if m2:
                            reqs.append(m2.group(1).strip()[:240])
                    except Exception:
                        pass
                else:
                    reqs.append(m.group(1).strip()[:240])
        info["recent_user_requests"] = reqs[-5:]
    except Exception:
        pass
    return info


class WarmAgySession:
    """Maintains a warm persistent `agy --input-format stream-json --output-format stream-json` process."""

    def __init__(self, model: str, resume_conversation_id: str | None = None):
        self.model = model
        self.conversation_id = resume_conversation_id
        self.proc: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.initialized = False

    async def ensure_started(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            return
        ensure_worker_home()
        cmd = [
            str(AGY_BIN),
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--dangerously-skip-permissions",
            "--add-dir",
            "/Users/Admin/Documents/信息论",
            "--add-dir",
            "/Users/Admin/.gemini/config/skills/mathematics-textbook-library",
        ]
        if self.model:
            cmd.extend(["--model", self.model])
        if self.conversation_id:
            cmd.extend(["--conversation", self.conversation_id])

        env = os.environ.copy()
        env["HOME"] = str(WORKER_HOME)
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(PROJECT_ROOT),
            env=env,
            limit=8 * 1024 * 1024,
        )
        self.initialized = False

    async def ask_stream(self, full_prompt: str):
        """Async generator yielding dict events: init, status, delta, tool, result, error."""
        async with self.lock:
            await self.ensure_started()
            assert self.proc and self.proc.stdin and self.proc.stdout
            payload = json.dumps(
                {"event": "user", "message": {"content": full_prompt}},
                ensure_ascii=False,
            ) + "\n"
            self.proc.stdin.write(payload.encode("utf-8"))
            await self.proc.stdin.drain()

            accumulated = []
            while True:
                line_bytes = await self.proc.stdout.readline()
                if not line_bytes:
                    err_txt = ""
                    if self.proc.stderr:
                        try:
                            err_bytes = await asyncio.wait_for(self.proc.stderr.read(4096), timeout=0.5)
                            err_txt = err_bytes.decode("utf-8", errors="replace")
                        except Exception:
                            pass
                    yield {
                        "type": "error",
                        "error": f"Agent stream closed unexpectedly. {err_txt}".strip(),
                    }
                    break

                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue

                ev_type = ev.get("event")
                if ev_type == "init":
                    cid = ev.get("conversation_id")
                    if cid:
                        self.conversation_id = cid
                    self.initialized = True
                    yield {"type": "init", "conversation_id": self.conversation_id}

                elif ev_type == "step_update":
                    su = ev.get("step_update", {})
                    cid = su.get("conversation_id")
                    if cid:
                        self.conversation_id = cid
                    step_type = su.get("step_type", "")
                    delta = su.get("text_delta", "")
                    if step_type == "agent_response" and delta:
                        accumulated.append(delta)
                        yield {"type": "delta", "text": delta}
                    elif step_type == "tool":
                        tname = su.get("tool_name") or su.get("tool_info", {}).get("name", "tool")
                        yield {"type": "tool", "tool_name": tname, "state": su.get("state", "")}

                elif ev_type == "result":
                    res = ev.get("result", {})
                    cid = res.get("conversation_id")
                    if cid:
                        self.conversation_id = cid
                    status = res.get("status", "SUCCESS")
                    final_text = res.get("response") or "".join(accumulated)
                    if status != "SUCCESS" and res.get("error"):
                        yield {"type": "error", "error": res.get("error")}
                    else:
                        yield {
                            "type": "result",
                            "conversation_id": self.conversation_id,
                            "response": final_text,
                            "duration_seconds": res.get("duration_seconds", 0),
                            "usage": res.get("usage", {}),
                        }
                    break

    async def close(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=2.0)
            except Exception:
                self.proc.kill()


class ThreadStore:
    def __init__(self, path: Path):
        self.path = path
        self.threads: dict[str, dict[str, Any]] = {}
        self.sessions: dict[str, WarmAgySession] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self.threads = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                self.threads = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.threads, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_threads(self) -> list[dict[str, Any]]:
        items = list(self.threads.values())
        items.sort(key=lambda t: t.get("updated_at", 0), reverse=True)
        return items

    def get_or_create(self, thread_id: str | None, title: str, chapter: str, model: str) -> dict[str, Any]:
        if thread_id and thread_id in self.threads:
            return self.threads[thread_id]
        tid = thread_id or str(uuid.uuid4())[:8]
        now = time.time()
        thread = {
            "id": tid,
            "title": title[:48] or "课堂新问题",
            "chapter": chapter,
            "model": model,
            "agy_conversation_id": None,
            "created_at": now,
            "updated_at": now,
            "messages": [],
        }
        self.threads[tid] = thread
        self.save()
        return thread

    async def get_session(self, thread: dict[str, Any], model: str) -> WarmAgySession:
        tid = thread["id"]
        existing = self.sessions.get(tid)
        if existing and existing.model == model:
            return existing
        if existing:
            await existing.close()
        # Keep max 3 warm sessions to conserve RAM
        if len(self.sessions) >= 3:
            oldest_tid = next(iter(self.sessions))
            await self.sessions[oldest_tid].close()
            del self.sessions[oldest_tid]
        sess = WarmAgySession(
            model=model,
            resume_conversation_id=thread.get("agy_conversation_id"),
        )
        self.sessions[tid] = sess
        return sess


KB = KnowledgeBase(KB_PATH)
STORE = ThreadStore(THREADS_PATH)


def extract_page_citations(markdown_text: str, retrieved_pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extracts cited EIT print pages so Android UI can open original scanned pages in 1 tap."""
    refs = []
    seen = set()
    # Explicit print pages mentioned in output (e.g., 印刷 p.37, p. 118, 印刷页 58)
    for m in re.finditer(r"(?:印刷\s*p\.?\s*|print\s*p\.?\s*|原书\s*p\.?\s*)(\d{1,3})", markdown_text, re.I):
        p = int(m.group(1))
        if 1 <= p <= 748 and p not in seen:
            seen.add(p)
            refs.append({
                "source": "eit_en",
                "print_page": p,
                "pdf_page": p + 26,
                "label": f"EIT 原书 p.{p} (PDF p.{p + 26})",
            })
    # Also attach top 3 retrieved EIT pages if not already present
    for rp in retrieved_pages[:3]:
        p = rp.get("print_page")
        if p and p not in seen:
            seen.add(p)
            refs.append({
                "source": "eit_en",
                "print_page": p,
                "pdf_page": rp.get("pdf_page", p + 26),
                "label": f"EIT 原书 p.{p} (PDF p.{rp.get('pdf_page', p + 26)})",
            })
    return refs[:6]


def build_turn_prompt(
    question: str,
    chapter: str,
    report_style: str,
    is_first_turn_in_thread: bool,
    retrieved: dict[str, Any],
    image_path: Path | None,
) -> str:
    parts = []
    if is_first_turn_in_thread:
        parts.append(SYSTEM_REPORT_DIRECTIVE)
        desktop_ctx = read_desktop_conversation_summary()
        if desktop_ctx.get("connected"):
            parts.append(
                f"【关联桌面端主对话 ID：`{DESKTOP_CONV_ID}`】本次课堂聚焦《Elements of Information Theory》第 1、2、3、5 章总结复习。"
            )
    else:
        parts.append(
            "请继续围绕当前课堂问题追问作答。若属于新子问题，仍保持【📌课堂速答 / 📖原教材定位 / 🔍透彻推导 / ⚠️等号与易错点】精简报告结构；若属于针对上一步某处细节的追问，请直接把该细节彻底讲透并标注对应 `EIT §节号，印刷 p.X / PDF p.Y`。"
        )

    if report_style == "ultra_brief":
        parts.append("【篇幅要求：极速速答卡片】控制在 300–500 字以内，只保留最核心公式、原书页码、关键一步推导与等号条件，适合课堂 15 秒速读。")
    elif report_style == "deep":
        parts.append("【篇幅要求：深度完整推导】完整写出每一步代数变形、不等式方向、边界检验与直观对比。")
    else:
        parts.append("【篇幅要求：标准缩减版精讲报告】结构紧凑、重点加粗、关键中间推导一步不跳，兼顾课堂速读与彻底搞懂。")

    # Attach retrieved skill notes & textbook pages
    ctx_blocks = []
    for sn in retrieved.get("skill_notes", []):
        ctx_blocks.append(f"--- [{sn['title']}] ---\n{sn['text']}")
    for ep in retrieved.get("eit_pages", []):
        ctx_blocks.append(f"--- [{ep['title']}] ---\n{ep['text'][:2200]}")
    for sl in retrieved.get("slides_and_errata", []):
        ctx_blocks.append(f"--- [{sl['title']}] ---\n{sl['text'][:1200]}")

    if ctx_blocks:
        parts.append("【预检索知识库与原书精确页面参考】\n" + "\n\n".join(ctx_blocks))

    if image_path:
        parts.append(
            f"【课堂实拍图片】用户上传了课件/板书照片，保存在本地路径：`{image_path}`。请先调用 `view_file` 查看该图片内容，识别其中的公式/题目，再结合原教材给出解答。"
        )

    ch_hint = f"（限定/优先聚焦第 {chapter} 章）" if chapter in ("1", "2", "3", "5") else "（范围：第 1、2、3、5 章）"
    parts.append(f"【课堂问题 {ch_hint}】\n{question}")
    return "\n\n".join(parts)


def render_pdf_page_png(source: str, print_page: int | None, pdf_page: int | None, slide_name: str | None) -> bytes:
    if source == "eit_en":
        target_pdf = EIT_EN_PDF
        pno = (print_page + 26) if print_page else (pdf_page or 27)
    elif source == "errata":
        target_pdf = EIT_ERRATA_PDF
        pno = pdf_page or 1
    elif source == "slides" and slide_name:
        safe_name = Path(slide_name).stem
        target_pdf = SLIDES_DIR / f"{safe_name}.pdf"
        pno = pdf_page or 1
    else:
        raise ValueError("Unsupported PDF source")

    if not target_pdf.exists():
        raise FileNotFoundError(f"PDF not found: {target_pdf}")

    doc = fitz.open(str(target_pdf))
    try:
        idx = max(0, min(len(doc) - 1, pno - 1))
        pix = doc[idx].get_pixmap(matrix=fitz.Matrix(2.0, 2.0), alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()


# ---------------- ASGI HTTP + SSE Router ----------------

CORS_HEADERS = [
    (b"access-control-allow-origin", b"*"),
    (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
    (b"access-control-allow-headers", b"Content-Type, Authorization, X-EIT-Token"),
]


async def read_body(receive) -> bytes:
    chunks = []
    while True:
        msg = await receive()
        body = msg.get("body", b"")
        if body:
            chunks.append(body)
        if not msg.get("more_body", False):
            break
    return b"".join(chunks)


async def send_json(send, data: Any, status: int = 200) -> None:
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(raw)).encode("ascii")),
        *CORS_HEADERS,
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": raw})


async def send_bytes(send, raw: bytes, content_type: str, status: int = 200, extra_headers: list[tuple[bytes, bytes]] | None = None) -> None:
    headers = [
        (b"content-type", content_type.encode("ascii")),
        (b"content-length", str(len(raw)).encode("ascii")),
        *CORS_HEADERS,
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": raw})


MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                ensure_worker_home()
                await send({"type": "lifespan.startup.complete"})
            elif msg["type"] == "lifespan.shutdown":
                for s in list(STORE.sessions.values()):
                    await s.close()
                await send({"type": "lifespan.shutdown.complete"})
                return

    if scope["type"] != "http":
        return

    method = scope["method"].upper()
    path = scope["path"]
    qs = urllib.parse.parse_qs(scope.get("query_string", b"").decode("utf-8"))

    if method == "OPTIONS":
        await send({"type": "http.response.start", "status": 204, "headers": CORS_HEADERS})
        await send({"type": "http.response.body", "body": b""})
        return

    try:
        # 1. Health & Network Discovery
        if path == "/api/health" and method == "GET":
            nets = detect_network_ips()
            desktop = read_desktop_conversation_summary()
            await send_json(send, {
                "ok": True,
                "service": "EIT Classroom Assistant Gateway",
                "port": 8765,
                "network": nets,
                "desktop_bridge": desktop,
                "kb_meta": KB.meta,
                "apk_ready": APK_PATH.exists(),
                "apk_size_bytes": APK_PATH.stat().st_size if APK_PATH.exists() else 0,
                "models": [
                    {"id": "Gemini 4 Hydrogen (Low)", "label": "⚡ 极速课堂模式 (Hydrogen Low)"},
                    {"id": "Gemini 4 Hydrogen (Medium)", "label": "🎯 均衡精讲模式 (Hydrogen Medium)"},
                    {"id": "Gemini 4 Hydrogen (High)", "label": "🧠 深度推导模式 (Hydrogen High)"},
                    {"id": "Claude Sonnet 5.5 (Medium)", "label": "📐 严谨证明模式 (Sonnet 5.5)"},
                ],
            })
            return

        # 2. Chapter 1, 2, 3, 5 Cheat Sheets & Preset High-Frequency Questions
        if path == "/api/cheatsheet" and method == "GET":
            await send_json(send, {
                "ok": True,
                "notes": KB.get_cheatsheets(),
                "presets": [
                    {"chapter": "1", "title": "两大基本极限对比", "q": "第1章中香农信息论的两个基本极限分别是什么？各自的渐近准则与信源/信道假设是什么？"},
                    {"chapter": "2", "title": "熵、KL散度与互信息关系", "q": "请结合第2章讲透 H(X)、H(X|Y)、D(p||q) 和 I(X;Y) 的关系、链式法则，以及条件减熵 H(X|Y)<=H(X) 何时取等号、为何对单个 y 可能有 H(X|Y=y)>H(X)？"},
                    {"chapter": "2", "title": "对数和不等式与凸性", "q": "第2章如何用对数和不等式证明 D(p||q) 关于 (p,q) 的联合凸性以及 H(p) 的凹性？互信息 I(X;Y) 对 p(x) 和 p(y|x) 分别是凹还是凸？"},
                    {"chapter": "2", "title": "数据处理与 Fano 不等式", "q": "请按原书 §2.8-2.10 讲透数据处理不等式、充分统计量的互信息等价刻画，以及 Fano 不等式的完整推导、弱化形式与等号成立条件。"},
                    {"chapter": "3", "title": "AEP 与典型集三大性质", "q": "请按原书第3章讲透 AEP 定理、典型集 A_epsilon^(n) 的定义与三条核心性质（概率界、总概率、元素个数上下界），以及典型集与最小高概率集 B_delta^(n) 的阶数关系。"},
                    {"chapter": "5", "title": "编码分类与 Kraft-McMillan", "q": "第5章中非奇异码、唯一可译码、前缀码的包含关系是什么？请讲透前缀码 Kraft 不等式的树证明与唯一可译码 McMillan 定理的 k 次幂展开证明。"},
                    {"chapter": "5", "title": "最优码长界与错配冗余", "q": "请推导第5章前缀码最优平均码长界 H_D(X) <= L* < H_D(X)+1，说明分块编码如何逼近熵，以及当真实分布为 p 却按 q 设计 Shannon 码时的冗余 D(p||q) 如何得来？"},
                    {"chapter": "5", "title": "Huffman 最优性与 SFE 编码", "q": "请按原书 §5.6-5.10 讲透 Huffman 编码最优性引理的证明（含 D 进制为何补零概率符号），并对比 Shannon-Fano-Elias 编码与竞争最优性。"},
                ],
            })
            return

        # 3. Direct KB Search Preview
        if path == "/api/kb/search" and method == "GET":
            q = (qs.get("q", [""])[0]).strip()
            ch = (qs.get("chapter", ["all"])[0]).strip()
            res = KB.search(q, chapter_filter=ch, top_k_pages=8) if q else {"skill_notes": [], "eit_pages": [], "slides_and_errata": []}
            await send_json(send, {"ok": True, "results": res})
            return

        # 4. Threads CRUD
        if path == "/api/threads" and method == "GET":
            await send_json(send, {"ok": True, "threads": STORE.list_threads()})
            return

        if path.startswith("/api/threads/") and method == "DELETE":
            tid = path.split("/")[-1]
            sess = STORE.sessions.pop(tid, None)
            if sess:
                await sess.close()
            if STORE.threads.pop(tid, None) is not None:
                STORE.save()
            await send_json(send, {"ok": True})
            return

        # 5. Streaming Classroom Q&A (SSE)
        if path == "/api/ask/stream" and method == "POST":
            raw_body = await read_body(receive)
            payload = json.loads(raw_body.decode("utf-8"))
            question = (payload.get("question") or "").strip()
            chapter = (payload.get("chapter") or "all").strip()
            report_style = (payload.get("style") or "standard").strip()
            model = (payload.get("model") or "Gemini 4 Hydrogen (Low)").strip()
            thread_id = payload.get("thread_id")
            image_b64 = payload.get("image_base64")

            if not question and not image_b64:
                await send_json(send, {"ok": False, "error": "问题不能为空"}, status=400)
                return
            if not question and image_b64:
                question = "请识别这张课堂课件/板书照片中的问题或推导，并严格遵循原教材第1、2、3、5章给出透彻的缩减版报告。"

            saved_image_path: Path | None = None
            if image_b64:
                if "," in image_b64:
                    image_b64 = image_b64.split(",", 1)[1]
                img_bytes = base64.b64decode(image_b64)
                img_name = f"classroom_{int(time.time() * 1000)}.jpg"
                saved_image_path = UPLOADS_DIR / img_name
                saved_image_path.write_bytes(img_bytes)

            thread = STORE.get_or_create(thread_id, title=question, chapter=chapter, model=model)
            is_first = len(thread["messages"]) == 0
            retrieved = KB.search(question, chapter_filter=chapter, top_k_pages=5)
            full_prompt = build_turn_prompt(
                question=question,
                chapter=chapter,
                report_style=report_style,
                is_first_turn_in_thread=is_first,
                retrieved=retrieved,
                image_path=saved_image_path,
            )

            user_msg = {
                "id": str(uuid.uuid4())[:8],
                "role": "user",
                "text": question,
                "chapter": chapter,
                "style": report_style,
                "has_image": bool(saved_image_path),
                "ts": time.time(),
            }
            thread["messages"].append(user_msg)
            thread["updated_at"] = time.time()
            STORE.save()

            sse_headers = [
                (b"content-type", b"text/event-stream; charset=utf-8"),
                (b"cache-control", b"no-cache, no-transform"),
                (b"connection", b"keep-alive"),
                (b"x-accel-buffering", b"no"),
                *CORS_HEADERS,
            ]
            await send({"type": "http.response.start", "status": 200, "headers": sse_headers})

            async def emit_sse(event_name: str, obj: Any):
                chunk = f"event: {event_name}\ndata: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                await send({"type": "http.response.body", "body": chunk, "more_body": True})

            await emit_sse("meta", {
                "thread_id": thread["id"],
                "thread_title": thread["title"],
                "matched_pages": [
                    {
                        "title": p["title"],
                        "print_page": p.get("print_page"),
                        "pdf_page": p.get("pdf_page"),
                    }
                    for p in retrieved.get("eit_pages", [])
                ],
            })

            sess = await STORE.get_session(thread, model=model)
            t0 = time.time()
            q_events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

            async def run_generation_in_background() -> None:
                full_ans = ""
                dur_s = 0.0
                try:
                    async for ev in sess.ask_stream(full_prompt):
                        if ev["type"] == "init":
                            thread["agy_conversation_id"] = ev.get("conversation_id")
                        elif ev["type"] == "delta":
                            full_ans += ev["text"]
                        elif ev["type"] == "result":
                            if ev.get("response"):
                                full_ans = ev["response"]
                            dur_s = ev.get("duration_seconds") or round(time.time() - t0, 2)
                            thread["agy_conversation_id"] = ev.get("conversation_id") or thread.get("agy_conversation_id")
                        await q_events.put(ev)
                except Exception as gen_exc:
                    await q_events.put({"type": "error", "error": str(gen_exc)})
                finally:
                    if full_ans.strip():
                        citations = extract_page_citations(full_ans, retrieved.get("eit_pages", []))
                        assistant_msg = {
                            "id": str(uuid.uuid4())[:8],
                            "role": "assistant",
                            "text": full_ans,
                            "citations": citations,
                            "duration_seconds": round(dur_s or (time.time() - t0), 2),
                            "model": model,
                            "ts": time.time(),
                        }
                        thread["messages"].append(assistant_msg)
                        thread["generating"] = False
                        thread["updated_at"] = time.time()
                        STORE.save()
                        await q_events.put({"type": "saved_done", "message": assistant_msg})
                    else:
                        thread["generating"] = False
                        STORE.save()
                    await q_events.put(None)

            thread["generating"] = True
            STORE.save()
            asyncio.create_task(run_generation_in_background())

            try:
                while True:
                    try:
                        ev = await asyncio.wait_for(q_events.get(), timeout=3.0)
                    except asyncio.TimeoutError:
                        # Emit keepalive heartbeat every 3s so phone ladder / VPS proxy never times out
                        await emit_sse("ping", {"ts": int(time.time())})
                        continue

                    if ev is None:
                        break
                    if ev["type"] == "init":
                        await emit_sse("status", {"stage": "agent_connected", "conversation_id": ev.get("conversation_id")})
                    elif ev["type"] == "tool":
                        await emit_sse("status", {"stage": "tool", "tool_name": ev.get("tool_name")})
                    elif ev["type"] == "delta":
                        await emit_sse("delta", {"text": ev["text"]})
                    elif ev["type"] == "error":
                        await emit_sse("error", {"error": ev["error"]})
                    elif ev["type"] == "saved_done":
                        await emit_sse("done", {
                            "thread_id": thread["id"],
                            "agy_conversation_id": thread.get("agy_conversation_id"),
                            "message": ev["message"],
                        })
                await send({"type": "http.response.body", "body": b"", "more_body": False})
            except Exception:
                # Client disconnected mid-stream; background task continues and saves final report for VPS poll recovery!
                pass
            return

        # 6. Original Textbook / Slide Page PNG Renderer
        if path == "/api/page-image" and method == "GET":
            src = (qs.get("source", ["eit_en"])[0]).strip()
            print_p = int(qs["print_page"][0]) if "print_page" in qs else None
            pdf_p = int(qs["pdf_page"][0]) if "pdf_page" in qs else None
            slide_name = qs.get("slide", [None])[0]
            png_bytes = await asyncio.to_thread(render_pdf_page_png, src, print_p, pdf_p, slide_name)
            await send_bytes(send, png_bytes, "image/png")
            return

        # 7. Direct APK Download Endpoint (for 1-click phone download over Tailscale / ZeroTier!)
        if path in ("/download/apk", "/EIT-Classroom-Assistant.apk") and method in ("GET", "HEAD"):
            if not APK_PATH.exists():
                await send_json(send, {"ok": False, "error": "APK 正在编译中，请稍候刷新"}, status=404)
                return
            apk_bytes = APK_PATH.read_bytes() if method == "GET" else b""
            headers = [
                (b"content-type", b"application/vnd.android.package-archive"),
                (b"content-length", str(APK_PATH.stat().st_size).encode("ascii")),
                (b"content-disposition", b'attachment; filename="EIT-Classroom-Assistant.apk"'),
                *CORS_HEADERS,
            ]
            await send({"type": "http.response.start", "status": 200, "headers": headers})
            await send({"type": "http.response.body", "body": apk_bytes})
            return

        # 8. Serve Web / Download Portal UI on `/` so opening http://<tailscale_ip>:8765 works in browser AND provides 1-tap APK download!
        if method in ("GET", "HEAD"):
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            candidate = (WEB_UI_DIR / rel).resolve()
            if WEB_UI_DIR.exists() and str(candidate).startswith(str(WEB_UI_DIR.resolve())) and candidate.is_file():
                ctype = MIME_MAP.get(candidate.suffix.lower(), "application/octet-stream")
                raw = candidate.read_bytes() if method == "GET" else b""
                headers = [
                    (b"content-type", ctype.encode("ascii")),
                    (b"content-length", str(candidate.stat().st_size).encode("ascii")),
                    *CORS_HEADERS,
                ]
                await send({"type": "http.response.start", "status": 200, "headers": headers})
                await send({"type": "http.response.body", "body": raw})
                return

        await send_json(send, {"ok": False, "error": f"Not found: {path}"}, status=404)

    except Exception as exc:
        await send_json(send, {"ok": False, "error": str(exc)}, status=500)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
