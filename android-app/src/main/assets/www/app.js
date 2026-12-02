(() => {
  "use strict";

  const isNative = !!(window.AndroidBridge && window.AndroidBridge.isNativeApp && window.AndroidBridge.isNativeApp());

  const urlParams = new URLSearchParams(window.location.search);

  const FALLBACK_ENDPOINTS = [
    { id: "tailscale", name: "Tailscale 专线 (主力)", url: "http://100.85.48.79:8765", priority: 1 },
    { id: "zerotier", name: "ZeroTier 组网", url: "http://10.21.114.136:8765", priority: 3 },
    { id: "lan", name: "同局域网直连", url: "http://192.168.31.121:8765", priority: 4 },
  ];

  const state = {
    authToken: urlParams.get("k") || "",
    endpoints: [...FALLBACK_ENDPOINTS],
    activeBaseUrl: FALLBACK_ENDPOINTS[0].url,
    activeEndpointName: FALLBACK_ENDPOINTS[0].name,
    latencies: {},
    connected: false,
    userLockedEndpoint: false,
    chapter: "all",
    currentThreadId: null,
    threads: [],
    pendingImageBase64: null,
    streaming: false,
    viewerPage: { source: "eit_en", printPage: 13 },
  };

  function apiHeaders(extra = {}) {
    const h = { ...extra };
    if (state.authToken) {
      h["X-EIT-Token"] = state.authToken;
    }
    return h;
  }

  function appendAuthQuery(url) {
    if (!state.authToken) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}k=${encodeURIComponent(state.authToken)}`;
  }

  async function loadBundledEndpoints() {
    try {
      const res = await fetch("endpoints.json");
      if (res.ok) {
        const cfg = await res.json();
        if (cfg.token && !state.authToken) state.authToken = cfg.token;
        if (Array.isArray(cfg.endpoints) && cfg.endpoints.length > 0) {
          state.endpoints = cfg.endpoints;
        }
      }
    } catch (_) {}

    if (!isNative && window.location.protocol.startsWith("http")) {
      const origin = window.location.origin;
      if (!state.endpoints.some((e) => e.url === origin)) {
        state.endpoints.unshift({
          id: "origin",
          name: "当前网页节点",
          url: origin,
          priority: 0,
        });
      }
    }
    state.activeBaseUrl = state.endpoints[0].url;
    state.activeEndpointName = state.endpoints[0].name;
  }

  function loadSavedConfig() {
    try {
      let raw = "";
      if (isNative) {
        raw = window.AndroidBridge.getConfigJson() || "";
      } else {
        raw = localStorage.getItem("eit_classroom_cfg") || "";
      }
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (parsed.customUrl) {
        upsertCustomEndpoint(parsed.customUrl);
      }
      if (parsed.authToken && !state.authToken) {
        state.authToken = parsed.authToken;
      }
      // Always prefer Tailscale on fresh start unless user explicitly chose a custom URL
      if (parsed.activeBaseUrl && parsed.userLockedEndpoint) {
        state.activeBaseUrl = parsed.activeBaseUrl;
        state.userLockedEndpoint = true;
      }
      if (parsed.model) {
        const sel = document.getElementById("selectModel");
        if (sel) sel.value = parsed.model;
      }
    } catch (_) {}
  }

  function saveConfig() {
    const customInput = document.getElementById("customUrlInput");
    const selModel = document.getElementById("selectModel");
    const cfg = {
      activeBaseUrl: state.activeBaseUrl,
      userLockedEndpoint: state.userLockedEndpoint,
      customUrl: customInput ? customInput.value.trim() : "",
      authToken: state.authToken,
      model: selModel ? selModel.value : "Gemini 4 Hydrogen (Low)",
    };
    const json = JSON.stringify(cfg);
    try {
      if (isNative) {
        window.AndroidBridge.saveConfigJson(json);
      } else {
        localStorage.setItem("eit_classroom_cfg", json);
      }
    } catch (_) {}
  }

  function upsertCustomEndpoint(url) {
    const clean = url.replace(/\/+$/, "");
    if (!clean) return;
    const idx = state.endpoints.findIndex((e) => e.id === "custom");
    const entry = { id: "custom", name: "自定义节点", url: clean, priority: 0 };
    if (idx >= 0) state.endpoints[idx] = entry;
    else state.endpoints.push(entry);
  }

  function setupDialogs() {
    document.querySelectorAll("dialog").forEach((dialog) => {
      if (!("closedBy" in HTMLDialogElement.prototype)) {
        dialog.addEventListener("click", (event) => {
          if (event.target !== dialog) return;
          const rect = dialog.getBoundingClientRect();
          const inside =
            rect.top <= event.clientY &&
            event.clientY <= rect.top + rect.height &&
            rect.left <= event.clientX &&
            event.clientX <= rect.left + rect.width;
          if (!inside) dialog.close();
        });
      }
    });

    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dlg = document.getElementById(btn.getAttribute("data-close"));
        if (dlg && dlg.open) dlg.close();
      });
    });

    window.__handleAndroidBack = () => {
      const openDialog = Array.from(document.querySelectorAll("dialog")).find((d) => d.open);
      if (openDialog) {
        openDialog.close();
        return true;
      }
      return false;
    };
  }

  function renderMathMarkdown(el, markdownText) {
    if (!markdownText) {
      el.innerHTML = "";
      return;
    }
    const mathBlocks = [];
    const placeholder = (idx) => `@@EITMATH_${idx}@@`;

    let safeMd = markdownText
      .replace(/\$\$([\s\S]+?)\$\$/g, (_, m) => {
        mathBlocks.push({ display: true, tex: m });
        return placeholder(mathBlocks.length - 1);
      })
      .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => {
        mathBlocks.push({ display: true, tex: m });
        return placeholder(mathBlocks.length - 1);
      })
      .replace(/\\\(([\s\S]+?)\\\)/g, (_, m) => {
        mathBlocks.push({ display: false, tex: m });
        return placeholder(mathBlocks.length - 1);
      })
      .replace(/(?<!\$)\$(?!\$)([^\n$]+?)\$(?!\$)/g, (_, m) => {
        mathBlocks.push({ display: false, tex: m });
        return placeholder(mathBlocks.length - 1);
      });

    let html = window.marked ? window.marked.parse(safeMd, { breaks: true }) : safeMd;

    html = html.replace(/@@EITMATH_(\d+)@@/g, (_, idxStr) => {
      const item = mathBlocks[Number(idxStr)];
      if (!item) return "";
      if (window.katex) {
        try {
          return window.katex.renderToString(item.tex.trim(), {
            displayMode: item.display,
            throwOnError: false,
            strict: false,
          });
        } catch (_) {
          return `<code>${escapeHtml(item.tex)}</code>`;
        }
      }
      return item.display ? `$$${item.tex}$$` : `$${item.tex}$`;
    });

    el.innerHTML = html;
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  // Generous 12s timeout so Tailscale DERP wakeup over China Mobile 4G/5G (4-9s) never aborts prematurely!
  async function probeEndpoint(ep, timeoutMs = 12000) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    const t0 = performance.now();
    try {
      const res = await fetch(`${ep.url}/api/health`, {
        headers: apiHeaders(),
        signal: ctrl.signal,
      });
      clearTimeout(timer);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const ms = Math.round(performance.now() - t0);
      state.latencies[ep.url] = { ok: true, ms, data };
      return { ep, ms, data };
    } catch (err) {
      clearTimeout(timer);
      state.latencies[ep.url] = { ok: false, error: err.message };
      throw err;
    }
  }

  // VPS-Relay-First Smart Connection Strategy:
  // 1. Prioritizes my-vps relay (works seamlessly with phone ladder ON or OFF!)
  // 2. Simultaneously probes Tailscale / ZeroTier / LAN as instant backups.
  async function autoConnectBestEndpoint(preferCurrent = false) {
    const netBtn = document.getElementById("btnNetStatus");
    const netLabel = document.getElementById("netLabel");
    netBtn.className = "net-pill net-connecting";
    netLabel.textContent = "连接 VPS 中继…";

    if (preferCurrent) {
      const curEp = state.endpoints.find((e) => e.url === state.activeBaseUrl) || {
        name: "选定节点",
        url: state.activeBaseUrl,
      };
      try {
        const win = await probeEndpoint(curEp, 10000);
        applyConnectedState(win.ep, win.ms, win.data, true);
        probeAllInBackground();
        return;
      } catch (_) {}
    }

    const vpsEp = state.endpoints.find((e) => e.id === "vps");
    const vpsPromise = vpsEp
      ? probeEndpoint(vpsEp, 10000).then((win) => {
          if (!state.userLockedEndpoint) {
            applyConnectedState(win.ep, win.ms, win.data, !state.connected);
          }
          return win;
        })
      : Promise.reject(new Error("no vps"));

    try {
      const firstWinner = await Promise.any(
        state.endpoints.map((ep) => (ep.id === "vps" ? vpsPromise : probeEndpoint(ep, 10000)))
      );
      if (!state.connected) {
        applyConnectedState(firstWinner.ep, firstWinner.ms, firstWinner.data, true);
      }
      probeAllInBackground();
    } catch (_) {
      state.connected = false;
      netBtn.className = "net-pill net-err";
      netLabel.textContent = "重连中 · 点此切换";
      renderEndpointModal();
    }
  }

  async function probeAllInBackground() {
    await Promise.allSettled(state.endpoints.map((ep) => probeEndpoint(ep, 10000)));
    renderEndpointModal();
  }

  function startKeepAliveLoop() {
    setInterval(async () => {
      if (state.streaming) return;
      const vpsEp = state.endpoints.find((e) => e.id === "vps");
      const targetEp =
        (!state.userLockedEndpoint && vpsEp) ||
        state.endpoints.find((e) => e.url === state.activeBaseUrl) ||
        state.endpoints[0];
      try {
        const win = await probeEndpoint(targetEp, 10000);
        if (!state.connected) {
          applyConnectedState(win.ep, win.ms, win.data, false);
        }
      } catch (_) {
        if (targetEp.url === state.activeBaseUrl) {
          autoConnectBestEndpoint(false);
        }
      }
    }, 20000);
  }

  function applyConnectedState(ep, ms, healthData, refreshData = true) {
    state.connected = true;
    state.activeBaseUrl = ep.url;
    state.activeEndpointName = ep.name;
    saveConfig();

    const netBtn = document.getElementById("btnNetStatus");
    const netLabel = document.getElementById("netLabel");
    netBtn.className = "net-pill net-ok";
    netLabel.textContent = `${ep.name.split(" ")[0]} · ${ms}ms`;

    const apkBanner = document.getElementById("apkBanner");
    const apkLink = document.getElementById("apkDownloadLink");
    if (!isNative && healthData && healthData.apk_ready) {
      apkBanner.hidden = false;
      apkLink.href = appendAuthQuery(`${state.activeBaseUrl}/download/apk`);
    }

    const bridgeBox = document.getElementById("bridgeStatusBox");
    if (bridgeBox && healthData) {
      const kbMeta = healthData.kb_meta || {};
      bridgeBox.innerHTML =
        `✅ <strong>当前线路：${escapeHtml(ep.name)}</strong> (${ms}ms)<br>` +
        `📚 索引块：${kbMeta.total_chunks || 260}（原书 ${kbMeta.eit_en_pages || 124} 页 + 技能笔记 ${kbMeta.skill_count || 11} 份）<br>` +
        `🔗 已桥接桌面主对话：<code>${(healthData.desktop_bridge && healthData.desktop_bridge.desktop_conversation_id) || "9f6a120f"}</code>`;
    }

    renderEndpointModal();
    if (refreshData) {
      loadCheatsheetAndPresets();
      refreshThreadsList();
    }
  }

  function renderEndpointModal() {
    const listEl = document.getElementById("endpointList");
    if (!listEl) return;
    listEl.innerHTML = "";
    state.endpoints.forEach((ep) => {
      const row = document.createElement("div");
      const isActive = ep.url === state.activeBaseUrl && state.connected;
      row.className = `endpoint-item${isActive ? " active" : ""}`;
      const probe = state.latencies[ep.url];
      let statusHtml = `<span class="endpoint-latency" style="color:var(--text-secondary)">探测中…</span>`;
      if (probe) {
        statusHtml = probe.ok
          ? `<span class="endpoint-latency" style="color:var(--ok)">${probe.ms} ms 在线</span>`
          : `<span class="endpoint-latency" style="color:var(--err)">不可达</span>`;
      }
      row.innerHTML = `
        <div class="endpoint-meta">
          <span class="endpoint-name">${escapeHtml(ep.name)} ${isActive ? "✓" : ""}</span>
          <span class="endpoint-url">${escapeHtml(ep.url)}</span>
        </div>
        ${statusHtml}
      `;
        row.addEventListener("click", async () => {
        state.activeBaseUrl = ep.url;
        state.userLockedEndpoint = ep.id !== "vps";
        saveConfig();
        await autoConnectBestEndpoint(true);
      });
      listEl.appendChild(row);
    });
  }

  async function loadCheatsheetAndPresets() {
    try {
      const res = await fetch(`${state.activeBaseUrl}/api/cheatsheet`, { headers: apiHeaders() });
      const data = await res.json();
      if (!data.ok) return;

      const grid = document.getElementById("presetGrid");
      if (grid && data.presets) {
        grid.innerHTML = "";
        data.presets.forEach((item) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "preset-card";
          btn.innerHTML = `
            <div class="preset-card-top">Ch.${escapeHtml(item.chapter)} · ${escapeHtml(item.title)}</div>
            <div class="preset-card-q">${escapeHtml(item.q)}</div>
          `;
          btn.addEventListener("click", () => {
            setChapterFilter(item.chapter);
            document.getElementById("questionInput").value = item.q;
            sendQuestion();
          });
          grid.appendChild(btn);
        });
      }

      const csContainer = document.getElementById("cheatsheetContainer");
      if (csContainer && data.notes) {
        csContainer.innerHTML = "";
        data.notes.forEach((note, idx) => {
          const det = document.createElement("details");
          det.className = "note-details";
          if (idx === 0 || idx === 1) det.open = true;
          const sum = document.createElement("summary");
          sum.textContent = note.title.replace("Skill Note: references/", "");
          const body = document.createElement("div");
          body.className = "note-details-body markdown-body";
          renderMathMarkdown(body, note.text);
          det.appendChild(sum);
          det.appendChild(body);
          csContainer.appendChild(det);
        });
      }
    } catch (_) {}
  }

  function setChapterFilter(ch) {
    state.chapter = ch;
    document.querySelectorAll("#chapterChips .chip").forEach((c) => {
      c.classList.toggle("active", c.getAttribute("data-ch") === ch);
    });
  }

  function openTextbookPage(source, printPage, pdfPage) {
    state.viewerPage = { source: source || "eit_en", printPage: printPage || 13, pdfPage: pdfPage || 39 };
    updatePageViewerImage();
    const dlg = document.getElementById("pageDialog");
    if (dlg && !dlg.open) dlg.showModal();
  }

  function updatePageViewerImage() {
    const { source, printPage } = state.viewerPage;
    const pdfP = printPage + 26;
    document.getElementById("pageDialogTitle").textContent = `📄 EIT 原书 印刷 p.${printPage} (PDF p.${pdfP})`;
    const img = document.getElementById("pageViewerImg");
    img.src = appendAuthQuery(
      `${state.activeBaseUrl}/api/page-image?source=${encodeURIComponent(source)}&print_page=${printPage}`
    );
  }

  function renderThreadMessages(thread) {
    const welcome = document.getElementById("welcomePanel");
    const list = document.getElementById("messagesList");
    list.innerHTML = "";
    if (!thread || !thread.messages || thread.messages.length === 0) {
      welcome.hidden = false;
      return;
    }
    welcome.hidden = true;
    thread.messages.forEach((m) => {
      if (m.role === "user") {
        appendUserBubble(m.text, m.has_image);
      } else {
        const card = createAssistantReportCard();
        renderMathMarkdown(card.bodyEl, m.text);
        card.statusLeft.textContent = `✅ 原教材精讲报告 (${m.duration_seconds || ""}s)`;
        card.statusRight.textContent = m.model || "";
        attachCitationsAndActions(card.citationsEl, m.text, m.citations || []);
      }
    });
    scrollToBottom();
  }

  function appendUserBubble(text, hasImage) {
    const list = document.getElementById("messagesList");
    const div = document.createElement("div");
    div.className = "msg-user";
    div.textContent = (hasImage ? "📷 [附课堂实拍图] " : "") + text;
    list.appendChild(div);
  }

  function createAssistantReportCard() {
    const list = document.getElementById("messagesList");
    const wrap = document.createElement("article");
    wrap.className = "msg-report";

    const statusBar = document.createElement("div");
    statusBar.className = "report-status-bar";
    const statusLeft = document.createElement("span");
    statusLeft.textContent = "⚡ 正在检索原教材与知识库…";
    const statusRight = document.createElement("span");
    statusBar.appendChild(statusLeft);
    statusBar.appendChild(statusRight);

    const bodyEl = document.createElement("div");
    bodyEl.className = "markdown-body";

    const citationsEl = document.createElement("div");
    citationsEl.className = "citations-bar";
    citationsEl.hidden = true;

    wrap.appendChild(statusBar);
    wrap.appendChild(bodyEl);
    wrap.appendChild(citationsEl);
    list.appendChild(wrap);
    return { wrap, statusLeft, statusRight, bodyEl, citationsEl };
  }

  function attachCitationsAndActions(container, markdownText, citations) {
    container.innerHTML = "";
    container.hidden = false;

    (citations || []).forEach((c) => {
      if (!c.print_page) return;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cite-btn";
      btn.textContent = `📄 原书 p.${c.print_page}`;
      btn.addEventListener("click", () => openTextbookPage("eit_en", c.print_page, c.pdf_page));
      container.appendChild(btn);
    });

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "action-mini-btn";
    copyBtn.textContent = "📋 复制报告";
    copyBtn.addEventListener("click", () => {
      if (isNative) {
        window.AndroidBridge.copyText(markdownText);
      } else if (navigator.clipboard) {
        navigator.clipboard.writeText(markdownText);
        copyBtn.textContent = "✓ 已复制";
        setTimeout(() => (copyBtn.textContent = "📋 复制报告"), 1500);
      }
    });
    container.appendChild(copyBtn);

    if (isNative) {
      const shareBtn = document.createElement("button");
      shareBtn.type = "button";
      shareBtn.className = "action-mini-btn";
      shareBtn.textContent = "📤 导出分享";
      shareBtn.addEventListener("click", () => {
        window.AndroidBridge.shareReport("信息论课堂精讲报告", markdownText);
      });
      container.appendChild(shareBtn);
    }
  }

  function scrollToBottom() {
    const stream = document.getElementById("reportStream");
    stream.scrollTop = stream.scrollHeight;
  }

  async function postStreamWithFailover(bodyObj) {
    try {
      const resp = await fetch(`${state.activeBaseUrl}/api/ask/stream`, {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(bodyObj),
      });
      if (resp.ok && resp.body) return resp;
      throw new Error(`HTTP ${resp.status}`);
    } catch (primaryErr) {
      // Automatic failover to next reachable endpoint (e.g. Tailscale <-> my-vps) without losing the user's question!
      await autoConnectBestEndpoint(false);
      if (!state.connected) throw primaryErr;
      const resp2 = await fetch(`${state.activeBaseUrl}/api/ask/stream`, {
        method: "POST",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(bodyObj),
      });
      if (!resp2.ok || !resp2.body) throw new Error(`HTTP ${resp2.status}`);
      return resp2;
    }
  }

  async function sendQuestion() {
    if (state.streaming) return;
    const input = document.getElementById("questionInput");
    const question = input.value.trim();
    if (!question && !state.pendingImageBase64) return;

    if (!state.connected) {
      await autoConnectBestEndpoint(false);
      if (!state.connected) {
        document.getElementById("netDialog").showModal();
        return;
      }
    }

    const style = document.getElementById("selectStyle").value;
    const model = document.getElementById("selectModel").value;
    const imgB64 = state.pendingImageBase64;
    saveConfig();

    document.getElementById("welcomePanel").hidden = true;
    appendUserBubble(question || "请解析课堂图片中的内容", !!imgB64);

    input.value = "";
    input.style.height = "auto";
    clearPendingImage();

    const card = createAssistantReportCard();
    scrollToBottom();

    state.streaming = true;
    document.getElementById("btnSend").disabled = true;

    let rawAccum = "";
    let renderScheduled = false;

    const scheduleRender = () => {
      if (renderScheduled) return;
      renderScheduled = true;
      requestAnimationFrame(() => {
        renderScheduled = false;
        renderMathMarkdown(card.bodyEl, rawAccum);
      });
    };

    try {
      const resp = await postStreamWithFailover({
        question,
        chapter: state.chapter,
        style,
        model,
        thread_id: state.currentThreadId,
        image_base64: imgB64,
      });

      const reader = resp.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let boundary;
        while ((boundary = buffer.indexOf("\n\n")) !== -1) {
          const packet = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          handleSsePacket(packet);
        }
      }

      function handleSsePacket(packet) {
        let evName = "message";
        let dataStr = "";
        packet.split("\n").forEach((ln) => {
          if (ln.startsWith("event:")) evName = ln.slice(6).trim();
          else if (ln.startsWith("data:")) dataStr += ln.slice(5).trim();
        });
        if (!dataStr) return;
        let payload;
        try {
          payload = JSON.parse(dataStr);
        } catch (_) {
          return;
        }

        if (evName === "meta") {
          state.currentThreadId = payload.thread_id;
          const pages = (payload.matched_pages || [])
            .map((p) => (p.print_page ? `p.${p.print_page}` : ""))
            .filter(Boolean)
            .slice(0, 4);
          card.statusLeft.textContent = pages.length
            ? `📖 已命中原书 ${pages.join(", ")} · 正在推导…`
            : "📖 已载入技能库 · 正在生成报告…";
        } else if (evName === "status") {
          if (payload.stage === "tool") {
            card.statusLeft.textContent = `🔍 正在调用工具核验 (${payload.tool_name})…`;
          }
        } else if (evName === "delta") {
          rawAccum += payload.text || "";
          card.statusLeft.textContent = "✍️ 正在实时输出精讲报告…";
          scheduleRender();
        } else if (evName === "done") {
          const msg = payload.message || {};
          if (msg.text) rawAccum = msg.text;
          renderMathMarkdown(card.bodyEl, rawAccum);
          card.statusLeft.textContent = `✅ 原书对齐报告完成 (${msg.duration_seconds || ""}s)`;
          card.statusRight.textContent = state.activeEndpointName.split(" ")[0];
          attachCitationsAndActions(card.citationsEl, rawAccum, msg.citations || []);
          if (isNative) window.AndroidBridge.vibrateShort();
          refreshThreadsList();
        } else if (evName === "error") {
          card.statusLeft.textContent = "⚠️ 生成中断";
          card.bodyEl.innerHTML += `<p style="color:var(--err)">错误：${escapeHtml(payload.error || "未知错误")}</p>`;
        }
      }
    } catch (err) {
      // If mobile SSE stream blipped while Mac is still pushing the reply to VPS, poll VPS to pull down finished report!
      if (state.currentThreadId) {
        card.statusLeft.textContent = "🔄 正在从 VPS 中继拉取已完成回复…";
        const recovered = await pollVpsForCompletedReply(state.currentThreadId, card);
        if (recovered) return;
      }
      card.statusLeft.textContent = "❌ 网络请求失败";
      card.bodyEl.innerHTML = `<p style="color:var(--err)">连接异常：${escapeHtml(err.message)}。请点击右上角线路胶囊查看 VPS / 梯子状态后重试。</p>`;
    } finally {
      state.streaming = false;
      document.getElementById("btnSend").disabled = false;
    }
  }

  async function pollVpsForCompletedReply(threadId, card) {
    for (let i = 0; i < 45; i++) {
      await new Promise((r) => setTimeout(r, 2500));
      try {
        const res = await fetch(`${state.activeBaseUrl}/api/threads`, { headers: apiHeaders() });
        if (!res.ok) continue;
        const data = await res.json();
        const t = (data.threads || []).find((x) => x.id === threadId);
        if (t && !t.generating && t.messages && t.messages.length > 0) {
          const last = t.messages[t.messages.length - 1];
          if (last.role === "assistant") {
            renderMathMarkdown(card.bodyEl, last.text);
            card.statusLeft.textContent = `✅ 已从 VPS 中继下发完整报告 (${last.duration_seconds || ""}s)`;
            card.statusRight.textContent = "VPS Relay";
            attachCitationsAndActions(card.citationsEl, last.text, last.citations || []);
            if (isNative) window.AndroidBridge.vibrateShort();
            refreshThreadsList();
            return true;
          }
        }
      } catch (_) {}
    }
    return false;
  }

  async function refreshThreadsList() {
    try {
      const res = await fetch(`${state.activeBaseUrl}/api/threads`, { headers: apiHeaders() });
      const data = await res.json();
      if (!data.ok) return;
      state.threads = data.threads || [];
      const container = document.getElementById("threadsList");
      if (!container) return;
      if (state.threads.length === 0) {
        container.innerHTML = `<p class="dialog-hint">暂无历史问题记录，提问后会自动保存在此。</p>`;
        return;
      }
      container.innerHTML = "";
      state.threads.forEach((t) => {
        const row = document.createElement("div");
        row.className = `thread-row${t.id === state.currentThreadId ? " active" : ""}`;
        const count = (t.messages || []).length;
        row.innerHTML = `
          <div style="flex:1;min-width:0;">
            <div style="font-weight:600;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${escapeHtml(t.title)}</div>
            <div style="font-size:11.5px;color:var(--text-secondary);">共 ${Math.ceil(count / 2)} 轮问答 · Ch.${escapeHtml(t.chapter || "all")}</div>
          </div>
          <button class="btn-text-danger" data-del="${escapeHtml(t.id)}" type="button">删除</button>
        `;
        row.addEventListener("click", (ev) => {
          const delId = ev.target.getAttribute("data-del");
          if (delId) {
            ev.stopPropagation();
            deleteThread(delId);
            return;
          }
          state.currentThreadId = t.id;
          renderThreadMessages(t);
          document.getElementById("threadsDialog").close();
          switchTab("qa");
        });
        container.appendChild(row);
      });
    } catch (_) {}
  }

  async function deleteThread(tid) {
    try {
      await fetch(`${state.activeBaseUrl}/api/threads/${encodeURIComponent(tid)}`, {
        method: "DELETE",
        headers: apiHeaders(),
      });
      if (state.currentThreadId === tid) {
        state.currentThreadId = null;
        renderThreadMessages(null);
      }
      refreshThreadsList();
    } catch (_) {}
  }

  async function runDirectKbSearch() {
    const q = document.getElementById("kbSearchInput").value.trim();
    const out = document.getElementById("kbSearchResults");
    if (!q) {
      out.innerHTML = "";
      return;
    }
    out.innerHTML = `<p class="dialog-hint">正在检索《Elements of Information Theory》原书页码…</p>`;
    try {
      const res = await fetch(
        `${state.activeBaseUrl}/api/kb/search?q=${encodeURIComponent(q)}&chapter=${encodeURIComponent(state.chapter)}`,
        { headers: apiHeaders() }
      );
      const data = await res.json();
      const pages = (data.results && data.results.eit_pages) || [];
      if (pages.length === 0) {
        out.innerHTML = `<p class="dialog-hint">未找到直接匹配的英文原书页，可切回问答页让助教跨章推导。</p>`;
        return;
      }
      out.innerHTML = "";
      pages.forEach((p) => {
        const card = document.createElement("div");
        card.className = "bridge-card";
        card.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
            <strong style="font-size:13px;color:var(--accent);">${escapeHtml(p.title)}</strong>
            <button class="cite-btn" type="button">查看扫描原页</button>
          </div>
          <div style="font-size:12px;color:var(--text-secondary);max-height:110px;overflow:hidden;">${escapeHtml(p.text.slice(0, 320))}…</div>
        `;
        card.querySelector("button").addEventListener("click", () => {
          openTextbookPage("eit_en", p.print_page, p.pdf_page);
        });
        out.appendChild(card);
      });
    } catch (err) {
      out.innerHTML = `<p style="color:var(--err)">检索失败：${escapeHtml(err.message)}</p>`;
    }
  }

  function clearPendingImage() {
    state.pendingImageBase64 = null;
    document.getElementById("fileInput").value = "";
    document.getElementById("imagePreviewBar").hidden = true;
  }

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-tab") === tabName);
    });
    document.getElementById("viewQa").hidden = tabName !== "qa";
    document.getElementById("viewNotes").hidden = tabName !== "notes";
  }

  function bindEvents() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
    });

    document.querySelectorAll("#chapterChips .chip").forEach((chip) => {
      chip.addEventListener("click", () => setChapterFilter(chip.getAttribute("data-ch")));
    });

    document.getElementById("btnNetStatus").addEventListener("click", () => {
      renderEndpointModal();
      document.getElementById("netDialog").showModal();
      probeAllInBackground();
    });

    document.getElementById("btnThreads").addEventListener("click", () => {
      refreshThreadsList();
      document.getElementById("threadsDialog").showModal();
    });

    document.getElementById("btnNewThread").addEventListener("click", () => {
      state.currentThreadId = null;
      renderThreadMessages(null);
      switchTab("qa");
    });

    document.getElementById("btnSaveCustomUrl").addEventListener("click", async () => {
      const val = document.getElementById("customUrlInput").value.trim();
      if (!val) return;
      upsertCustomEndpoint(val);
      state.activeBaseUrl = val.replace(/\/+$/, "");
      state.userLockedEndpoint = true;
      saveConfig();
      await autoConnectBestEndpoint(true);
    });

    document.getElementById("chkKeepAwake").addEventListener("change", (e) => {
      if (isNative) {
        window.AndroidBridge.setKeepScreenOn(!!e.target.checked);
      }
    });

    document.getElementById("btnSend").addEventListener("click", sendQuestion);

    const qInput = document.getElementById("questionInput");
    qInput.addEventListener("input", () => {
      qInput.style.height = "auto";
      qInput.style.height = Math.min(qInput.scrollHeight, 110) + "px";
    });
    qInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendQuestion();
      }
    });

    document.getElementById("fileInput").addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const img = new Image();
        img.onload = () => {
          const maxDim = 1400;
          let { width, height } = img;
          if (width > maxDim || height > maxDim) {
            const scale = maxDim / Math.max(width, height);
            width = Math.round(width * scale);
            height = Math.round(height * scale);
          }
          const canvas = document.createElement("canvas");
          canvas.width = width;
          canvas.height = height;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, width, height);
          const dataUrl = canvas.toDataURL("image/jpeg", 0.82);
          state.pendingImageBase64 = dataUrl;
          document.getElementById("imagePreviewThumb").src = dataUrl;
          document.getElementById("imagePreviewBar").hidden = false;
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });

    document.getElementById("btnClearImage").addEventListener("click", clearPendingImage);

    document.getElementById("btnKbSearch").addEventListener("click", runDirectKbSearch);
    document.getElementById("kbSearchInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") runDirectKbSearch();
    });

    document.getElementById("btnPrevPage").addEventListener("click", () => {
      if (state.viewerPage.printPage > 1) {
        state.viewerPage.printPage -= 1;
        updatePageViewerImage();
      }
    });
    document.getElementById("btnNextPage").addEventListener("click", () => {
      if (state.viewerPage.printPage < 748) {
        state.viewerPage.printPage += 1;
        updatePageViewerImage();
      }
    });
  }

  (async () => {
    await loadBundledEndpoints();
    loadSavedConfig();
    setupDialogs();
    bindEvents();
    await autoConnectBestEndpoint(false);
    startKeepAliveLoop();
  })();
})();
