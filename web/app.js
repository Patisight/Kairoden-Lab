/* app.js — Unified Kairoden Lab Multi-Agent Platform Frontend */
(function () {
  "use strict";

  const ST_LABEL = {
    idle: "空闲", running: "干活中", stalled: "疑似卡住", queued: "排队中", missing: "未检测到", disabled: "已停用",
    awaiting_pi: "等你处理", auth_error: "订阅异常", paused: "已暂离",
    succeeded: "已完成", failed: "失败", cancelled: "已取消", timeout: "超时", skipped: "已跳过",
    todo: "待办", in_progress: "进行中", review: "待审", blocked: "阻塞", backlog: "积压", done: "已完成",
  };
  const ROLE_LABEL = { lead: "Lead 分工", worker: "执行任务", review: "审校汇总", mention: "@回复", steer: "插话纠偏" };
  const ENGINE_LABEL = {
    dsh: "DeepSeek Harness",
    codex_go: "Codex · OpenCode Go",
    antigravity: "Antigravity",
    codex: "Codex",
    opencode: "OpenCode",
    zcode: "ZCode",
  };
  const SWATCHES = ["#8b5cf6", "#10a37f", "#f59e0b", "#3b82f6", "#ec4899", "#06b6d4", "#ef4444", "#84cc16"];
  const EFF_SUFFIX_RE = /-(?:none|low|medium|high|xhigh|max)$/i;

  const expandedFacts = new Set();
  let state = null;
  let activeProjectId = localStorage.getItem("sh-project") || "";
  let currentView = "chat";
  let composerMode = "chat";
  let selectedRecipients = new Set(["all"]); // TRUE multi-select set: {"all"} OR {"m1", "m2"}
  let selectedLead = "";
  let replyToMsg = null; // {id, sender, excerpt}
  let steerTargetId = ""; // explicit steer member ID (from banner/work view)
  let interjectMode = "interrupt"; // default mid-run mode when targeting running member: "interrupt" | "inject" | "queue"
  let seenQuestionIds = new Set();
  let notifEnabled = localStorage.getItem("sh-notify") === "1";
  let litCache = null;
  let litFilter = "all";
  let litSubTab = "manuscript"; // "manuscript" | "step1"
  let litVerDir = "";
  let boardFilter = "active"; // "active" | "waiting_pi" | "drifted" | "all"
  let olderMsgs = [];
  let summaryCollapsed = false;
  let selectedSubIds = new Set();
  let currentInspTab = "queue";
  let stewardCache = null;
  let stewardBusy = false;
  let stewardAuditCollapsed = false;
  let browserTimer = null;
  let selectedWorkMemberId = "";
  let selectedWorkJobId = 0;
  let workTechMode = false;
  let changelogCache = null;
  let changelogRawMd = false;
  let selectedMemKey = "PROJECT_BRIEF";
  let memSubTab = "docs"; // "docs" | "playbook"
  let pbTrackFilter = "all";
  let pbCache = null;
  let editingPlaybookId = 0;
  let memPreviewMode = false;
  let expandedMsgs = new Set();
  let lastMsgSig = "";
  let lastOpenedFile = "";
  let globalDirty = false;
  let editingMemberId = "";
  let editingIsNew = true;
  let pollTimer = null;
  let eventTimer = null;
  let stopped = false;

  const $ = (id) => document.getElementById(id);

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function toast(msg, ms = 3400) {
    const t = $("toast");
    t.textContent = msg;
    t.style.display = "block";
    clearTimeout(window._toastT);
    window._toastT = setTimeout(() => { t.style.display = "none"; }, ms);
  }

  async function apiGet(url) {
    const r = await fetch(url);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || r.statusText);
    return d;
  }

  async function apiPost(url, payload) {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || r.statusText);
    return d;
  }

  function membersList(includeDisabled = false) {
    const all = (state && state.members) || [];
    return includeDisabled ? all : all.filter((m) => m.enabled);
  }

  function memberById(id) {
    return membersList(true).find((m) => m.id === id) || state?.directory?.find(m=>m.id===id) || null;
  }

  function displayName(id) {
    if (id === "user") return "PI（你）";
    if (id === "system") return "系统";
    if (id === "all") return "全员";
    const m = memberById(id);
    return m ? m.name : id;
  }

  function avatarMeta(id) {
    if (id === "user") return { text: "PI", color: "#2563eb" };
    const m = memberById(id);
    if (m) return { text: m.avatar_text || m.name.slice(0, 2).toUpperCase(), color: m.avatar_color || "#3b82f6" };
    return { text: String(id || "?").slice(0, 2).toUpperCase(), color: "#64748b" };
  }

  function permBadgeInfo(m) {
    if (!m) return { text: "未知", cls: "ro" };
    if (["codex","codex_go","dsh"].includes(m.engine)) {
      if (m.mode === "danger-full-access") return { text: "完全访问", cls: "" };
      if (m.mode === "read-only") return { text: "只读", cls: "ro" };
      return { text: "工作区可写", cls: "mid" };
    }
    if (m.engine === "antigravity") {
      if (m.mode === "auto" && m.skip_permissions) return { text: "Turbo", cls: "" };
      if (m.mode === "plan") return { text: "规划只读", cls: "ro" };
      return { text: m.mode || "受控", cls: "mid" };
    }
    if (m.engine === "opencode") {
      if (m.mode === "plan") return { text: "只读规划", cls: "ro" };
      return { text: "全自动", cls: "" };
    }
    if (m.mode === "yolo") return { text: "Yolo 全开", cls: "" };
    if (m.mode === "plan") return { text: "只读", cls: "ro" };
    return { text: m.mode || "build", cls: "mid" };
  }

  function memberModelSummary(m) {
    if (!m) return "";
    const mod = m.model || state?.dispatch?.model_catalog?.[m.engine]?.default_model || "默认";
    if (m.engine === "antigravity") {
      const eff = EFF_SUFFIX_RE.test(mod) ? "" : (m.effort ? ` · ${m.effort}` : "");
      return `${mod}${eff}`;
    }
    if (["codex","codex_go","dsh"].includes(m.engine)) return `${mod}${m.effort ? " · " + m.effort : ""}`;
    return `${mod}${m.provider ? " (" + m.provider + ")" : ""}`;
  }

  function fmtTokens(u) {
    if (!u || typeof u !== "object") return "";
    const parts = [];
    if (u.wall_duration_sec) parts.push(`${u.wall_duration_sec}s`);
    // QA-13: Never add input + cached as fake total; display separated metrics cleanly!
    if (u.context_used && u.context_window) {
      const warn = u.context_used > u.context_window ? " ⚠口径待查" : "";
      parts.push(`上下文 ${fmtCtxTok(u.context_used)}/${fmtCtxTok(u.context_window)}${warn}`);
    }
    if (u.input_tokens || u.output_tokens) {
      parts.push(`入 ${fmtCtxTok(u.input_tokens || 0)}` + (u.cached_tokens ? `/缓 ${fmtCtxTok(u.cached_tokens)}` : "") + `/出 ${fmtCtxTok(u.output_tokens || 0)}`);
    } else if (u.total_tokens) {
      parts.push(`总 ${fmtCtxTok(u.total_tokens)}`);
    }
    return parts.join(" · ");
  }

  function fmtCtxTok(n) {
    if (!n) return "0";
    return n >= 1000000 ? `${(n / 1000000).toFixed(1)}M` : (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
  }

  function playChime() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine"; osc.frequency.value = 660;
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
      osc.connect(gain); gain.connect(ctx.destination);
      osc.start(); osc.stop(ctx.currentTime + 0.36);
    } catch {}
  }

  function notifyUser(title, body) {
    if (!notifEnabled) return;
    playChime();
    if ("Notification" in window && Notification.permission === "granted") {
      try { new Notification(title, { body: String(body || "").slice(0, 120) }); } catch {}
    }
  }

  function elapsedSec(startedAt) {
    if (!startedAt) return "";
    const dt = new Date(startedAt.replace(" ", "T") + "+08:00").getTime();
    if (Number.isNaN(dt)) return "";
    const sec = Math.max(0, Math.floor((Date.now() - dt) / 1000));
    const m = Math.floor(sec / 60);
    return m > 0 ? `${m}m${sec % 60}s` : `${sec}s`;
  }

  function bindMarkdownActions(root) {
    root.querySelectorAll(".md-file-link").forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.onclick = () => openFilePreview(btn.dataset.file);
    });
    root.querySelectorAll(".md-copy-btn").forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        const code = btn.closest(".md-pre-wrap").querySelector("code").textContent;
        try {
          await navigator.clipboard.writeText(code);
          btn.textContent = "已复制";
          setTimeout(() => { btn.textContent = "复制"; }, 1400);
        } catch { toast("复制失败"); }
      };
    });
  }

  // --- Theme & Views ---
  function initTheme() {
    const saved = localStorage.getItem("sh-theme") || "dark";
    document.documentElement.dataset.theme = saved;
    $("themeBtn").textContent = saved === "dark" ? "浅色" : "深色";
  }
  $("themeBtn").onclick = () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("sh-theme", next);
    $("themeBtn").textContent = next === "dark" ? "浅色" : "深色";
  };

  const VIEW_TITLES = {
    chat: "团队群聊",
    activity: "成员工作台",
    board: "任务看板",
    lit: "文献库",
    memory: "记忆与方法论",
    settings: "成员与设置",
  };

  function switchView(view) {
    currentView = view;
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
    const pname = state && state.active_project ? state.active_project.name : "";
    $("topbarTitle").textContent = view === "chat" && pname ? pname : (VIEW_TITLES[view] || view);
    if (view === "memory" && state) {
      applyMemSubTab(memSubTab);
    }
    if (view === "board" && state) renderKanban(state);
    if (view === "lit") loadLiterature();
    if (view === "settings" && state) renderSettingsView(state);
    if (view === "activity" && state) {
      renderWorkMemberTabs();
      refreshMemberWork();
    }
    if (currentInspTab === "steward") renderStewardQuickChips();
  }

  function openMemberWork(memberId, jobId = 0) {
    if (memberId) selectedWorkMemberId = memberId;
    selectedWorkJobId = Number(jobId || 0);
    workTechMode = false;
    switchView("activity");
  }
  document.querySelectorAll(".nav-item").forEach((b) => { b.onclick = () => switchView(b.dataset.view); });

  function switchInspector(tab) {
    currentInspTab = tab;
    document.querySelectorAll(".insp-tab").forEach((t) => t.classList.toggle("active", t.dataset.insp === tab));
    $("insp-queue").hidden = tab !== "queue";
    $("insp-file").hidden = tab !== "file";
    $("insp-browser").hidden = tab !== "browser";
    if ($("insp-steward")) $("insp-steward").hidden = tab !== "steward";
    document.querySelector(".app-shell").classList.remove("inspector-closed");
    if (tab === "browser") refreshBrowserPanel(false);
    if (tab === "steward") refreshStewardPanel();
  }
  document.querySelectorAll(".insp-tab").forEach((t) => { t.onclick = () => switchInspector(t.dataset.insp); });
  $("toggleInspectorBtn").onclick = () => document.querySelector(".app-shell").classList.toggle("inspector-closed");
  $("openAllActivityBtn").onclick = () => switchView("activity");
  $("openWorklogBtn").onclick = () => { selectedMemKey = "WORKLOG"; memSubTab = "docs"; switchView("memory"); };

  // --- Draggable Resizable Pane Splitters (persisted to localStorage) ---
  const LAYOUT_DEFAULTS = { rail: 244, insp: 350, act: 300, mem: 250, comp: 58 };
  let layoutSizes = { ...LAYOUT_DEFAULTS };
  let prevInspWidth = 350;

  function loadLayoutSizes() {
    try {
      const saved = JSON.parse(localStorage.getItem("sh-layout-v1") || "{}");
      Object.keys(LAYOUT_DEFAULTS).forEach((k) => {
        if (typeof saved[k] === "number" && Number.isFinite(saved[k])) layoutSizes[k] = saved[k];
      });
    } catch {}
    applyLayoutSizes();
  }

  function saveLayoutSizes() {
    try { localStorage.setItem("sh-layout-v1", JSON.stringify(layoutSizes)); } catch {}
  }

  function applyLayoutSizes() {
    const vw = window.innerWidth || 1440;
    const minMain = vw <= 1280 ? 440 : 480;
    const railMax = Math.min(380, Math.max(200, vw - 680));
    const rail = Math.max(185, Math.min(layoutSizes.rail, railMax));
    const inspMax = Math.min(780, Math.max(260, vw - rail - minMain - 10));
    const insp = Math.max(250, Math.min(layoutSizes.insp, inspMax));
    const act = Math.max(210, Math.min(layoutSizes.act, 520));
    const mem = Math.max(180, Math.min(layoutSizes.mem, 440));
    const comp = Math.max(46, Math.min(layoutSizes.comp, 320));
    const root = document.documentElement.style;
    root.setProperty("--rail-w", `${Math.round(rail)}px`);
    root.setProperty("--insp-w", `${Math.round(insp)}px`);
    root.setProperty("--act-w", `${Math.round(act)}px`);
    root.setProperty("--mem-w", `${Math.round(mem)}px`);
    root.setProperty("--comp-h", `${Math.round(comp)}px`);
  }

  function bindSplitter(id, axis, key, calcValue) {
    const handle = $(id);
    if (!handle) return;
    handle.addEventListener("dblclick", () => {
      layoutSizes[key] = LAYOUT_DEFAULTS[key];
      applyLayoutSizes();
      saveLayoutSizes();
      toast("已还原默认分区宽度", 1800);
    });
    handle.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      const startX = e.clientX;
      const startY = e.clientY;
      const startVal = layoutSizes[key];
      handle.classList.add("dragging");
      document.body.classList.add(axis === "h" ? "resizing-h" : "resizing");
      const onMove = (ev) => {
        layoutSizes[key] = calcValue(startVal, ev.clientX - startX, ev.clientY - startY);
        applyLayoutSizes();
      };
      const onUp = () => {
        handle.classList.remove("dragging");
        document.body.classList.remove("resizing", "resizing-h");
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        saveLayoutSizes();
      };
      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
    });
  }

  function initSplitters() {
    loadLayoutSizes();
    bindSplitter("splitRail", "v", "rail", (s, dx) => Math.max(185, Math.min(380, s + dx)));
    bindSplitter("splitInsp", "v", "insp", (s, dx) => Math.max(250, Math.min(780, s - dx)));
    bindSplitter("splitActivity", "v", "act", (s, dx) => Math.max(210, Math.min(520, s + dx)));
    bindSplitter("splitMemory", "v", "mem", (s, dx) => Math.max(180, Math.min(440, s + dx)));
    bindSplitter("splitComposer", "h", "comp", (s, _dx, dy) => Math.max(46, Math.min(320, s - dy)));
    $("inspWidenBtn").onclick = () => {
      const targetWide = Math.min(660, Math.max(460, Math.floor((window.innerWidth || 1440) * 0.44)));
      if (layoutSizes.insp >= targetWide - 30) {
        layoutSizes.insp = prevInspWidth || LAYOUT_DEFAULTS.insp;
      } else {
        prevInspWidth = layoutSizes.insp;
        layoutSizes.insp = targetWide;
      }
      applyLayoutSizes();
      saveLayoutSizes();
    };
  }

  // --- File Preview (PDF, Markdown, CSV, Image, Downloadable ZIP/Office) ---
  async function openFilePreview(relPath) {
    switchInspector("file");
    $("filePreviewPath").textContent = relPath;
    $("filePreviewBody").textContent = "加载中…";
    $("filePreviewRefresh").hidden = false;
    lastOpenedFile = relPath;
    try {
      const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
      const d = await apiGet(`/api/file?project_id=${encodeURIComponent(pid)}&path=${encodeURIComponent(relPath)}`);
      const body = $("filePreviewBody");
      const openExt = $("filePreviewOpenExt");
      const dlBtn = $("filePreviewDownload");
      if (dlBtn) {
        if (d.download_url) { dlBtn.href = d.download_url; dlBtn.hidden = false; }
        else dlBtn.hidden = true;
      }
      if (d.preview_type === "pdf" || (d.ext === ".pdf" && d.raw_url)) {
        openExt.href = d.raw_url;
        openExt.hidden = false;
        body.textContent = "";
        const info = el("div", "muted-text", `${d.name} · ${(d.size / 1024).toFixed(0)} KB`);
        info.style.marginBottom = "6px";
        const ifr = document.createElement("iframe");
        ifr.className = "pdf-frame";
        ifr.src = d.raw_url;
        body.append(info, ifr);
      } else if (d.preview_type === "image" && d.raw_url) {
        openExt.href = d.raw_url;
        openExt.hidden = false;
        body.textContent = "";
        const info = el("div", "muted-text", `${d.name} · ${(d.size / 1024).toFixed(0)} KB`);
        info.style.marginBottom = "8px";
        const img = document.createElement("img");
        img.className = "img-preview";
        img.src = d.raw_url;
        body.append(info, img);
      } else if (d.preview_type === "download" || d.binary) {
        openExt.hidden = true;
        body.textContent = "";
        const box = el("div", "empty-state");
        box.append(el("div", "", d.content || `${d.name} (${(d.size / 1024).toFixed(1)} KB)`));
        if (d.download_url) {
          const a = el("a", "btn-primary small", `下载 ${d.name}`);
          a.href = d.download_url;
          a.download = d.name;
          a.style.display = "inline-block";
          a.style.marginTop = "12px";
          box.appendChild(a);
        }
        body.appendChild(box);
      } else if (d.ext === ".md") {
        openExt.hidden = true;
        const idx = d.path.lastIndexOf("/");
        body.innerHTML = window.EMCMarkdown.render(d.content, { baseDir: idx > 0 ? d.path.slice(0, idx) : "" });
        bindMarkdownActions(body);
      } else if (d.ext === ".csv") {
        openExt.hidden = true;
        const parseCsvLine = (ln) => {
          const out = []; let cur = "", inQ = false;
          for (let i = 0; i < ln.length; i++) {
            const ch = ln[i];
            if (ch === '"') { if (inQ && ln[i + 1] === '"') { cur += '"'; i++; } else inQ = !inQ; }
            else if (ch === "," && !inQ) { out.push(cur); cur = ""; }
            else cur += ch;
          }
          out.push(cur);
          return out;
        };
        const rows = d.content.split(/\r?\n/).filter(Boolean).slice(0, 120).map(parseCsvLine);
        const wrap = el("div", "md-table-wrap");
        const tbl = el("table", "md-table");
        rows.forEach((r, ri) => {
          const tr = document.createElement("tr");
          r.forEach((c) => { tr.appendChild(el(ri === 0 ? "th" : "td", "", c)); });
          tbl.appendChild(tr);
        });
        wrap.appendChild(tbl);
        body.textContent = "";
        body.appendChild(wrap);
      } else {
        openExt.hidden = true;
        body.textContent = "";
        body.appendChild(el("pre", "raw-log", d.content));
      }
      if (d.truncated) body.appendChild(el("div", "muted-text", "（文件超过 512 KB，仅展示开头部分）"));
    } catch (e) {
      $("filePreviewBody").innerHTML = `<div class="empty-state">无法预览：${window.EMCMarkdown.escHtml(e.message)}</div>`;
    }
  }
  $("filePreviewRefresh").onclick = () => { if (lastOpenedFile) openFilePreview(lastOpenedFile); };

  async function switchRoom(id, focusComposer = false) {
    if (!id || id === activeProjectId) {
      if (focusComposer) { switchView("chat"); $("composerInput").focus(); }
      return;
    }
    sessionStorage.setItem("draft:" + activeProjectId, $("composerInput").value);
    activeProjectId = id;
    localStorage.setItem("sh-project", id);
    // Cancel any stale in-flight poll immediately so old room never overwrites new room!
    stateSeq++;
    $("composerInput").value = sessionStorage.getItem("draft:" + id) || "";
    lastMsgSig = "";
    olderMsgs = [];
    expandedMsgs.clear();
    replyToMsg = null;
    steerTargetId = "";
    selectedRecipients = new Set(["all"]);
    selectedLead = "";
    litCache = null;
    selectedWorkMemberId = "";
    selectedWorkJobId = 0;
    $("pendingQuestions").dataset.sig = "";
    if ($("roomBannersArea")) $("roomBannersArea").dataset.sig = "";
    if ($("chatSearchResults")) { $("chatSearchResults").hidden = true; $("chatSearchResults").textContent = ""; }
    renderReplyBar();
    renderSteerBar();
    await apiPost("/api/projects/switch", { project_id: id }).catch(() => {});
    await fetchState();
    if (focusComposer) {
      switchView("chat");
      $("composerInput").focus();
    } else if (currentView === "memory" && memSubTab === "docs") {
      loadMemoryDoc(selectedMemKey);
    } else if (currentView === "lit") {
      loadLiterature();
    }
  }
  if (activeProjectId) $("composerInput").value = sessionStorage.getItem("draft:" + activeProjectId) || "";
  $("returnResearch").onclick = () => switchRoom(state.root_project_id || state.active_project.parent_id);
  $("anchorBtn").onclick = () => $("missionChip").click();
  if ($("stageEditBtn")) $("stageEditBtn").onclick = () => $("missionChip").click();
  if ($("railNewReviewBtn")) $("railNewReviewBtn").onclick = () => showReview("", true);

  let reviewModalMode = "create"; // "create" | "publish"
  const VERDICT_SEV = { "通过": 0, "部分完成": 1, "需修改": 2, "证据不足": 2 };

  function showReview(taskId = "", forceCreate = false) {
    const inReview = !!state.active_project.parent_id;
    const publish = inReview && !forceCreate && !state.active_project.verdict;
    reviewModalMode = publish ? "publish" : "create";
    $("publishReview").hidden = !publish;
    $("newReview").hidden = publish;
    $("reviewTitle").textContent = publish ? "回传正式独立审核报告" : "新建独立审核轮次";

    const syncOverrideVis = () => {
      if (!publish) return;
      const subs = (state.review_summary && state.review_summary.submissions) || [];
      const chosen = subs.filter((s) => selectedSubIds.has(s.id));
      const v = $("verdict").value;
      const conflict = v && chosen.some((s) => (VERDICT_SEV[s.verdict] ?? 1) > (VERDICT_SEV[v] ?? 1));
      $("overrideReasonWrap").hidden = !conflict;
    };

    const syncReviewBtn = () => {
      if (publish) {
        $("submitReview").textContent = selectedSubIds.size > 1 ? `合并回传 (${selectedSubIds.size}份报告)` : "确认并回传";
        syncOverrideVis();
        return;
      }
      const checkedCount = document.querySelectorAll("#reviewMembersList input:checked").length;
      const modeTxt = checkedCount >= 2 ? `新开${checkedCount}人盲审轮次` : "新开评审轮次";
      $("submitReview").textContent = $("reviewAutoWake").checked ? `${modeTxt}并立即唤醒` : `${modeTxt}并进入（先提要求）`;
    };

    if (publish) {
      const subs = (state.review_summary && state.review_summary.submissions) || [];
      if (!subs.length) return toast("尚未收到通过 submit_review_report 提交的正式审核报告（归档回执不可直接回传）", 5200);
      selectedSubIds = new Set(subs.map((s) => s.id));
      const list = $("reviewSubmissionsList");
      list.textContent = "";
      subs.forEach((s) => {
        const lbl = el("label", "rev-sub-item");
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.checked = true;
        chk.onchange = () => {
          if (chk.checked) selectedSubIds.add(s.id); else selectedSubIds.delete(s.id);
          syncReviewBtn();
        };
        const meta = el("div", "rev-sub-meta");
        const top = el("div", "");
        top.style.display = "flex"; top.style.gap = "6px"; top.style.flexWrap = "wrap"; top.style.alignItems = "center";
        top.append(
          el("strong", "", `#${s.id} ${displayName(s.reviewer_id)}`),
          el("span", `st ${s.verdict === "通过" ? "st-done" : "st-review"}`, s.verdict),
          el("span", "muted-text", (s.depth_tags || []).join(" / ") || "未标深度"),
        );
        meta.append(
          top,
          el("div", "muted-text", `已查：${s.checked_scope || "—"}` + (s.sample_ratio ? ` (${s.sample_ratio})` : "")),
          el("div", "muted-text", `未覆盖：${s.unchecked_items || "—"}`),
        );
        lbl.onclick = (ev) => {
          if (ev.target !== chk) $("reportPreview").textContent = s.body || "";
        };
        lbl.append(chk, meta);
        list.appendChild(lbl);
      });
      $("reportPreview").textContent = subs[0].body || "";
      $("verdict").value = "";
      $("overrideReason").value = "";
      $("verdict").onchange = syncOverrideVis;
    } else {
      const reviewers = state.directory.filter((m) => m.room === "review" && m.enabled && m.health_state === "ok");
      if (!reviewers.length) return toast("请先在成员设置中启用至少一名独立审核员");
      const rBox = $("reviewMembersList");
      rBox.textContent = "";
      reviewers.forEach((m, idx) => {
        const lbl = el("label", "rev-check-pill");
        const chk = document.createElement("input");
        chk.type = "checkbox";
        chk.value = m.id;
        chk.checked = idx === 0;
        chk.onchange = syncReviewBtn;
        lbl.append(chk, el("span", "", `${m.name} (${ENGINE_LABEL[m.engine] || m.engine})`));
        rBox.appendChild(lbl);
      });
      // Always pull tasks from the ROOT research project (never the review room's own T-001!)
      const rootTasks = state.root_tasks || (state.tasks && state.tasks.tasks) || [];
      const tasks = [...rootTasks].filter((t) => !t.archived).sort((a, b) => b.id.localeCompare(a.id));
      $("reviewTask").replaceChildren(...tasks.map((t) => new Option(`${t.id} · ${t.title}`, t.id)), new Option("专项审核", ""));
      if (taskId) $("reviewTask").value = taskId;
      else if (state.deliverables?.latest?.primary_task_id && tasks.some((t) => t.id === state.deliverables.latest.primary_task_id)) {
        $("reviewTask").value = state.deliverables.latest.primary_task_id;
      }
      $("reviewTask").onchange = () => {
        const t = tasks.find((x) => x.id === $("reviewTask").value);
        let files = (t && t.artifact_list && t.artifact_list.length)
          ? t.artifact_list
          : (t && t.artifacts ? t.artifacts.split(/[;\n]+/).map((s) => s.trim()).filter(Boolean) : []);
        if (!files.length && state.deliverables?.latest?.pdf_path) {
          files = [state.deliverables.latest.pdf_path, state.deliverables.latest.evidence_path, state.deliverables.latest.references_path].filter(Boolean);
        }
        $("reviewFrozenFiles").value = files.join("\n");
        const verM = (t ? `${t.title} ${t.artifacts}` : "").match(/R\d+/i);
        $("reviewRoundLabel").value = (verM ? verM[0].toUpperCase() : "") || state.deliverables?.latest?.version || "";
        $("reviewBrief").value = t ? [t.title, t.acceptance].filter(Boolean).join("\n\n") : "";
      };
      $("reviewTask").onchange();
      $("reviewAutoWake").checked = false;
      $("reviewAutoWake").onchange = syncReviewBtn;
    }
    syncReviewBtn();
    $("reviewModal").classList.add("open");
  }
  $("reviewBtn").onclick = () => showReview("", !!state.active_project.verdict);
  $("submitReview").onclick = async () => {
    const publish = reviewModalMode === "publish";
    if (publish) {
      if (!selectedSubIds.size) return toast("请至少勾选一份正式审核报告");
      if (!$("verdict").value) return toast("请选择综合结论");
    } else {
      const picked = [...document.querySelectorAll("#reviewMembersList input:checked")].map((x) => x.value);
      if (!picked.length) return toast("请至少选择一名独立审核员");
      if ($("reviewAutoWake").checked && !$("reviewBrief").value.trim() && !$("reviewFrozenFiles").value.trim()) {
        return toast("立即唤醒前请先填写冻结文件或审核要求");
      }
    }
    $("submitReview").disabled = true;
    try {
      const rootPid = state.root_project_id || activeProjectId;
      if (publish) {
        const result = await apiPost("/api/reviews/publish", {
          project_id: activeProjectId,
          submission_ids: [...selectedSubIds],
          verdict: $("verdict").value,
          override_reason: $("overrideReason").value.trim(),
        });
        $("reviewModal").classList.remove("open");
        toast(`已合并回传 ${result.published_count} 份正式报告（结论：${result.verdict}）`);
        await switchRoom(result.project_id, false);
      } else {
        const picked = [...document.querySelectorAll("#reviewMembersList input:checked")].map((x) => x.value);
        const frozen = $("reviewFrozenFiles").value.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
        const wantWake = $("reviewAutoWake").checked;
        const result = await apiPost("/api/reviews", {
          project_id: rootPid,
          task_id: $("reviewTask").value,
          reviewers: picked,
          review_mode: picked.length >= 2 ? "blind_parallel" : "single",
          round_label: $("reviewRoundLabel").value.trim(),
          frozen_files: frozen,
          brief: $("reviewBrief").value,
          auto_wake: wantWake,
        });
        $("reviewModal").classList.remove("open");
        toast(wantWake ? `已建立审核群并唤醒 ${picked.length} 名审稿员` : "已建立独立审核群（待你入群吩咐要求）");
        await switchRoom(result.project.id, true);
      }
    } catch (e) { toast(e.message, 5200); }
    finally { $("submitReview").disabled = false; }
  };

  // --- Top-level Project Switcher + In-Project Channel/Group Switcher ---
  function renderProjectSwitcher(d) {
    const sel = $("projectSelect");
    const topProjects = d.top_projects || (d.projects || []).filter((p) => !p.parent_id);
    const rootId = d.root_project_id || (d.active_project ? (d.active_project.parent_id || d.active_project.id) : "");
    const sig = topProjects.map((p) => `${p.id}:${p.name}`).join("|") + "::" + rootId;
    if (sel.dataset.sig !== sig) {
      sel.dataset.sig = sig;
      sel.textContent = "";
      topProjects.forEach((p) => {
        const o = document.createElement("option");
        o.value = p.id;
        o.textContent = p.name;
        if (p.id === rootId) o.selected = true;
        sel.appendChild(o);
      });
    }

    const chBox = $("railChannels");
    if (!chBox) return;
    const curId = d.active_project ? d.active_project.id : "";
    const inReview = !!(d.active_project && d.active_project.parent_id);
    const reviews = d.review_groups || [];
    const sortedReviews = reviews.slice().reverse();
    const activeRound = sortedReviews.find((r) => !r.verdict) || sortedReviews[0] || null;
    const chSig = `${rootId}|${curId}|` + sortedReviews.map((r) => `${r.id}:${r.verdict || ""}:${r.review_round_label || ""}`).join(",");
    if (chBox.dataset.sig === chSig) return;
    chBox.dataset.sig = chSig;
    chBox.textContent = "";

    const mainCh = el("button", `ch-item ${!inReview ? "active" : ""}`);
    mainCh.type = "button";
    mainCh.append(el("span", "ch-dot"), el("span", "ch-name", "科研群"));
    mainCh.onclick = () => switchRoom(rootId, false);
    chBox.appendChild(mainCh);

    const revCh = el("button", `ch-item ch-review ${inReview ? "active" : ""}`);
    revCh.type = "button";
    const openCount = sortedReviews.filter((r) => !r.verdict).length;
    const badgeTxt = !activeRound
      ? "未开轮"
      : (openCount > 0 ? `${activeRound.review_round_label || "进行中"}` : (activeRound.verdict || "已结案"));
    const badgeCls = !activeRound
      ? ""
      : (openCount > 0 ? "wait" : (activeRound.verdict === "通过" ? "ok" : "fix"));
    revCh.append(el("span", "ch-dot review"), el("span", "ch-name", "评审群"));
    if (badgeTxt) revCh.append(el("span", `ch-badge ${badgeCls}`, badgeTxt));
    revCh.title = sortedReviews.length
      ? `评审群（共 ${sortedReviews.length} 轮评审记录，可在群内顶部切换轮次）`
      : "评审群（暂无评审轮次，点击发起首轮）";
    revCh.onclick = () => {
      if (activeRound) switchRoom(activeRound.id, false);
      else showReview("", true);
    };
    chBox.appendChild(revCh);
  }

  $("projectSelect").onchange = async (e) => {
    const nextPid = e.target.value;
    try {
      await apiPost("/api/projects/switch", { project_id: nextPid });
      await switchRoom(nextPid, false);
    } catch (err) { toast("切换失败：" + err.message); }
  };

  $("newProjectBtn").onclick = () => $("projectModal").classList.add("open");
  $("createProjectBtn").onclick = async () => {
    try {
      const res = await apiPost("/api/projects", {
        name: $("npName").value,
        root_path: $("npRoot").value,
        readonly_paths: $("npReadonly").value,
      });
      $("projectModal").classList.remove("open");
      $("npName").value = ""; $("npRoot").value = ""; $("npReadonly").value = "";
      switchRoom(res.project.id);
    } catch (e) { toast("创建失败：" + e.message, 4500); }
  };

  // --- Multi-Select @ Chips & Composer ---
  function renderRecipientBar() {
    const bar = $("recipientBar");
    bar.textContent = "";
    const enabled = membersList(false);
    // Clean stale deleted/disabled members
    for (const id of [...selectedRecipients]) {
      if (id !== "all" && !enabled.some((m) => m.id === id)) selectedRecipients.delete(id);
    }
    if (!selectedRecipients.size) selectedRecipients.add("all");

    if (composerMode === "lead") {
      bar.hidden = true;
      const wrap = $("leadSelectWrap");
      wrap.hidden = false;
      wrap.textContent = "";
      const sel = document.createElement("select");
      if (!selectedLead || !enabled.some((m) => m.id === selectedLead)) {
        selectedLead = (state && state.status.current_lead && enabled.some((m) => m.id === state.status.current_lead))
          ? state.status.current_lead : (enabled[0] ? enabled[0].id : "");
      }
      enabled.forEach((m) => {
        const o = document.createElement("option");
        o.value = m.id;
        o.textContent = `主责：${m.name}`;
        if (m.id === selectedLead) o.selected = true;
        sel.appendChild(o);
      });
      sel.onchange = () => { selectedLead = sel.value; };
      wrap.appendChild(sel);
      $("sendBtn").textContent = "指派并启动";
      $("sendBtn").className = "btn-primary lead";
      $("composerInput").placeholder = "描述本轮阶段任务（越清晰越好）；指定 Lead 后会自动拆解分工…";
      return;
    }

    $("leadSelectWrap").hidden = true;
    bar.hidden = false;
    bar.appendChild(el("span", "rec-label", "发给："));

    const allChip = el("button", `rec-chip ${selectedRecipients.has("all") ? "active" : ""}`, "全员");
    allChip.type = "button";
    allChip.onclick = () => {
      selectedRecipients = new Set(["all"]);
      renderRecipientBar();
    };
    bar.appendChild(allChip);

    enabled.forEach((m) => {
      const chip = el("button", `rec-chip ${selectedRecipients.has(m.id) ? "active" : ""}`);
      chip.type = "button";
      const dot = el("span", "rec-dot");
      dot.style.background = m.avatar_color || "#3b82f6";
      chip.append(dot, document.createTextNode(m.name));
      chip.title = `@${m.id} · ${m.role_tag || ENGINE_LABEL[m.engine] || m.engine}（点击可多选）`;
      chip.onclick = () => {
        if (selectedRecipients.has("all")) selectedRecipients.delete("all");
        if (selectedRecipients.has(m.id)) selectedRecipients.delete(m.id);
        else selectedRecipients.add(m.id);
        if (selectedRecipients.size === 0) selectedRecipients.add("all");
        // Convenience: if user explicitly picked every single member, keep them explicitly checked or fold to all
        renderRecipientBar();
      };
      bar.appendChild(chip);
    });

    const isAll = selectedRecipients.has("all");
    const leadId = state && state.status ? state.status.current_lead : "";
    const healthyEnabled = enabled.filter((m) => (m.health_state || "ok") === "ok");
    const chosenHealthy = isAll ? healthyEnabled : healthyEnabled.filter((m) => selectedRecipients.has(m.id));
    const isBlindReview = state?.active_project?.review_mode === "blind_parallel";
    const preferLead = state?.dispatch?.config?.prefer_lead_on_multi !== false;
    const multiHasLead = chosenHealthy.length >= 2 && leadId && chosenHealthy.some((m) => m.id === leadId);
    // QA-06: ALWAYS show explicit routing mode pill for multi-target (including "全员"!)
    const routeBtn = $("routingModeBtn");
    if (routeBtn) {
      if (isBlindReview && chosenHealthy.length >= 2) {
        $("forceParallelChk").checked = true;
        routeBtn.hidden = false;
        routeBtn.className = "routing-pill parallel";
        routeBtn.textContent = `背对背并行 · ${chosenHealthy.length}人`;
        routeBtn.disabled = true;
      } else if (multiHasLead && preferLead) {
        routeBtn.hidden = false;
        routeBtn.disabled = false;
        const isPar = $("forceParallelChk").checked;
        routeBtn.className = isPar ? "routing-pill parallel" : "routing-pill";
        routeBtn.textContent = isPar ? `并行全部 · ${chosenHealthy.length}人` : `主责统筹 · 1人 (${displayName(leadId)})`;
      } else {
        routeBtn.hidden = true;
      }
    }
    $("forceParallelWrap").hidden = true;

    // Detect whether any targeted member is currently running/stalled -> default to immediate mid-run interjection!
    const ms = (state && state.dispatch && state.dispatch.member_states) || {};
    const targetIds = steerTargetId ? [steerTargetId] : (isAll ? enabled.map((m) => m.id) : [...selectedRecipients]);
    const busyTargets = targetIds.filter((id) => ms[id] && (ms[id].state === "running" || ms[id].state === "stalled"));
    const ijBar = $("interjectBar");
    if (ijBar) {
      ijBar.hidden = composerMode !== "chat" || busyTargets.length === 0;
      if (!ijBar.hidden) {
        const names = busyTargets.map(displayName).join("、");
        $("interjectHint").textContent = `⚡ ${names} 正在执行，发送方式：`;
        document.querySelectorAll("#interjectPills .ij-pill").forEach((p) => p.classList.toggle("active", p.dataset.ij === interjectMode));
      }
    }

    const willInterrupt = busyTargets.length > 0 && (!!steerTargetId || interjectMode === "interrupt");
    const willInject = busyTargets.length > 0 && !steerTargetId && interjectMode === "inject";
    if (willInterrupt) {
      $("sendBtn").textContent = "⚡ 插话发送";
      $("sendBtn").className = "btn-primary lead";
    } else if (willInject) {
      $("sendBtn").textContent = "📥 注入发送";
      $("sendBtn").className = "btn-primary";
    } else {
      $("sendBtn").textContent = isAll ? "发送" : `发送 (${selectedRecipients.size}人)`;
      $("sendBtn").className = "btn-primary";
    }
    $("composerInput").placeholder = willInterrupt
      ? `将立即插话给正在执行的 ${busyTargets.map(displayName).join("、")}（不再干等排队，Ctrl+Enter 发送）…`
      : (isAll
        ? "输入消息… 点击上方标签可精准多选 @ 1~N 人，或文内输入 @ 联想；Ctrl+Enter 发送"
        : `将精准通知：${[...selectedRecipients].map(displayName).join("、")}（Ctrl+Enter 发送）`);
  }

  document.querySelectorAll("#interjectPills .ij-pill").forEach((btn) => {
    btn.onclick = () => {
      interjectMode = btn.dataset.ij || "interrupt";
      renderRecipientBar();
    };
  });

  function renderSteerBar() {
    const bar = $("steerBar");
    if (!steerTargetId) { bar.hidden = true; return; }
    bar.hidden = false;
    $("steerBarText").textContent = `⚡ 插话纠偏模式：发送后将立即中断 ${displayName(steerTargetId)} 当前任务并按你的新指示重启`;
  }
  $("steerCancelBtn").onclick = () => { steerTargetId = ""; renderSteerBar(); renderRecipientBar(); };

  function renderReplyBar() {
    const bar = $("replyBar");
    if (!replyToMsg) { bar.hidden = true; return; }
    bar.hidden = false;
    $("replyBarText").textContent = `↩ 回复 #${replyToMsg.id} ${displayName(replyToMsg.sender)}：${replyToMsg.excerpt}`;
  }
  $("replyCancelBtn").onclick = () => { replyToMsg = null; renderReplyBar(); };

  document.querySelectorAll(".mode-pill").forEach((b) => {
    b.onclick = () => {
      document.querySelectorAll(".mode-pill").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      composerMode = b.dataset.mode;
      renderRecipientBar();
    };
  });

  async function sendComposer() {
    const inp = $("composerInput");
    const body = inp.value.trim();
    if (!body) { toast("先输入内容"); return; }
    const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
    const autoWake = $("autoWakeChk").checked;
    $("sendBtn").disabled = true;
    try {
      if (composerMode === "lead") {
        await apiPost("/api/assign_lead", { project_id: pid, lead_id: selectedLead, mission: body, auto_wake: autoWake });
        inp.value = "";
        sessionStorage.removeItem("draft:" + activeProjectId);
        toast(autoWake ? `已指定 ${displayName(selectedLead)} 为 Lead 并自动唤醒` : `已指定 ${displayName(selectedLead)} 为 Lead（仅记录）`);
      } else {
        const recs = steerTargetId ? [steerTargetId] : [...selectedRecipients];
        const subj = body.replace(/\s+/g, " ").slice(0, 28);
        const effMode = steerTargetId ? "interrupt" : interjectMode;
        const resp = await apiPost("/api/chat", {
          project_id: pid,
          recipients: recs,
          subject: subj,
          body,
          reply_to_id: replyToMsg ? replyToMsg.id : null,
          auto_wake: autoWake,
          force_parallel: $("forceParallelChk").checked,
          intent: $("fyiIntentChk")?.checked ? "fyi" : "",
          interject_mode: effMode,
        });
        inp.value = "";
        if ($("fyiIntentChk")) $("fyiIntentChk").checked = false;
        sessionStorage.removeItem("draft:" + activeProjectId);
        replyToMsg = null;
        steerTargetId = "";
        renderReplyBar();
        renderSteerBar();
        if (resp.sealed_review) {
          toast("已留存消息（本审核轮次已封存，未自动唤醒；如需审新稿请新建复审轮次）", 5000);
        } else if (resp.intent === "fyi" || resp.routing_mode === "fyi_no_wake") {
          toast("已作为「仅告知/无需回复」记录，未唤醒成员");
        } else if (resp.interject_applied === "interrupt" && resp.steered_members && resp.steered_members.length) {
          toast(`⚡ 已立即插话给 ${resp.steered_members.map(displayName).join("、")} 并重启本轮`);
        } else if (resp.interject_applied === "inject" && resp.injected_members && resp.injected_members.length) {
          toast(`📥 已发送，将在 ${resp.injected_members.map(displayName).join("、")} 下一步操作时自动注入`);
        } else if (resp.dispatched_members && resp.dispatched_members.length) {
          const names = resp.dispatched_members.map(displayName).join("、");
          const skipTxt = resp.skipped_members && resp.skipped_members.length ? `（跳过异常/暂离 ${resp.skipped_members.length} 人）` : "";
          const modeLabel = resp.routing_mode === "lead_first" ? "主责统筹" : "并行派发";
          toast(`${modeLabel} · ${resp.dispatched_members.length} 人接单：${names}${skipTxt}`, 4800);
        } else {
          toast("消息已记录（未自动唤醒）");
        }
      }
      await fetchState();
    } catch (e) {
      toast("发送失败：" + e.message, 4500);
    } finally {
      $("sendBtn").disabled = false;
    }
  }
  $("sendBtn").onclick = sendComposer;
  $("composerInput").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); sendComposer(); }
    if (e.key === "Escape") { $("mentionPopover").hidden = true; $("attachPopover").hidden = true; }
  });

  // Inline multi-@ autocomplete matching custom display names AND IDs
  $("composerInput").addEventListener("input", () => {
    const inp = $("composerInput");
    const pos = inp.selectionStart || 0;
    const before = inp.value.slice(0, pos);
    const m = before.match(/@([^\s@]*)$/);
    const pop = $("mentionPopover");
    if (!m) { pop.hidden = true; return; }
    const q = m[1].toLowerCase();
    const choices = membersList(false)
      .map((mem) => ({ token: mem.id, name: mem.name, sub: `@${mem.id} · ${mem.role_tag || ENGINE_LABEL[mem.engine]}`, color: mem.avatar_color }))
      .concat([{ token: "all", name: "全员", sub: "@all", color: "#3b82f6" }])
      .filter((c) => c.token.toLowerCase().includes(q) || c.name.toLowerCase().includes(q));
    if (!choices.length) { pop.hidden = true; return; }
    pop.textContent = "";
    const list = el("div", "popover-list");
    choices.forEach((c) => {
      const btn = el("button", "pop-item");
      btn.type = "button";
      const left = el("span", "");
      left.style.display = "flex"; left.style.alignItems = "center"; left.style.gap = "6px";
      const d = el("span", "rec-dot"); d.style.background = c.color || "#3b82f6";
      left.append(d, el("strong", "", c.name));
      btn.append(left, el("span", "muted-text", c.sub));
      btn.onclick = () => {
        const replaced = before.replace(/@([^\s@]*)$/, `@${c.token} `);
        inp.value = replaced + inp.value.slice(pos);
        inp.focus();
        pop.hidden = true;
      };
      list.appendChild(btn);
    });
    pop.appendChild(list);
    pop.hidden = false;
  });

  // Project file picker
  async function loadAttachFiles(q) {
    const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
    const d = await apiGet(`/api/files?project_id=${encodeURIComponent(pid)}&q=${encodeURIComponent(q || "")}`);
    const list = $("attachList");
    list.textContent = "";
    if (!d.files.length) { list.appendChild(el("div", "muted-text", "未找到匹配文件")); return; }
    d.files.forEach((f) => {
      const btn = el("button", "pop-item");
      btn.type = "button";
      btn.append(el("span", "", f.path), el("span", "muted-text", `${(f.size / 1024).toFixed(0)}K`));
      btn.onclick = () => {
        const inp = $("composerInput");
        inp.value = (inp.value ? inp.value + " " : "") + `\`${f.path}\` `;
        inp.focus();
        $("attachPopover").hidden = true;
      };
      list.appendChild(btn);
    });
  }
  $("attachBtn").onclick = () => {
    const p = $("attachPopover");
    p.hidden = !p.hidden;
    if (!p.hidden) { loadAttachFiles($("attachSearch").value); $("attachSearch").focus(); }
  };
  $("attachSearch").oninput = (e) => loadAttachFiles(e.target.value);

  // --- Main Render ---
  function renderState(d) {
    state = d;
    if (d.active_project) {
      activeProjectId = d.active_project.id;
      localStorage.setItem("sh-project", activeProjectId);
      if (currentView === "chat") $("topbarTitle").textContent = d.active_project.name;
    }
    window.EMCMarkdown.setMembers(d.members || []);
    renderProjectSwitcher(d);

    const lead = d.status.current_lead || "";
    const mission = d.status.current_mission || "";
    const review = !!d.active_project.parent_id;
    $("roomLabel").textContent = review ? "独立审核" : "科研群";
    $("anchorText").textContent = d.status.anchor_goal || "点击设置长期目标";
    $("anchorBtn").title = `长期目标：${$("anchorText").textContent}（点击编辑）`;
    $("returnResearch").hidden = !review;
    $("roundPill").hidden = review;
    $("reviewBtn").textContent = review ? (d.active_project.verdict ? "新复审" : "回传报告") : "独立送审";
    $("reviewBtn").disabled = false;
    $("missionChip").title = mission ? `阶段任务：${mission}` : "点击编辑阶段任务与 Lead";
    document.body.classList.toggle("review-room", review);
    const disp = d.dispatch;
    $("leadTag").textContent = lead ? `${review ? "主审" : "Lead"}: ${displayName(lead)}` : "未指定主责";
    $("roundPill").title = disp?.current_round_id || "手动";
    $("roundPill").textContent = (d.status.task_counts.in_progress || 0) + " 进行中";

    const strip = $("stageStrip");
    if (strip) {
      const hasPiMsg = (d.chat?.messages || []).some((m) => m.sender === "user");
      if (review && !hasPiMsg) {
        strip.hidden = false;
        strip.classList.add("unbriefed");
        $("missionText").textContent = `主审 @${displayName(lead)} 尚未开工 · 请在下方直接吩咐审核要求、材料范围与验收标准`;
      } else if (mission && mission !== d.status.anchor_goal) {
        strip.hidden = false;
        strip.classList.remove("unbriefed");
        $("missionText").textContent = (review ? "委托摘要：" : "当前阶段：") + mission.replace(/\s+/g, " ");
      } else {
        strip.hidden = true;
      }
    }

    const pbPend = Number(d.playbook_stats?.pending_count || 0);
    if ($("navPlaybookBadge")) { $("navPlaybookBadge").hidden = pbPend === 0; $("navPlaybookBadge").textContent = String(pbPend); }
    if ($("pbPendingCountBadge")) { $("pbPendingCountBadge").hidden = pbPend === 0; $("pbPendingCountBadge").textContent = String(pbPend); }

    const sb = d.steward_badge || {};
    const sbEl = $("stewardTabBadge");
    if (sbEl) {
      const aCnt = Number(sb.audit_count || 0);
      const pCnt = Number(sb.pending_proposals || 0);
      const totalAlerts = sb.enabled ? (aCnt + pCnt) : 0;
      sbEl.hidden = totalAlerts <= 0;
      sbEl.textContent = totalAlerts > 9 ? "9+" : String(totalAlerts);
      sbEl.classList.toggle("high", Number(sb.high_count || 0) > 0);
      if ($("inspStewardTab")) {
        const parts = [];
        if (aCnt) parts.push(`${aCnt} 项巡检关注`);
        if (pCnt) parts.push(`${pCnt} 条待拍板提案`);
        $("inspStewardTab").title = parts.length
          ? `Kairoden 管家（${parts.join(" + ")}，快捷键 Alt+G）`
          : "Kairoden 管家 · 私密解惑与记忆治理（快捷键 Alt+G）";
      }
    }

    const autoOn = disp ? !!disp.config.auto_enabled : false;
    const runningTotal = disp ? disp.running_total : 0;
    $("autoToggle").className = "auto-switch " + (autoOn ? "on" : "off");
    $("autoDot").className = "dot " + (!autoOn ? "off" : (runningTotal > 0 ? "busy" : ""));
    $("autoLabel").textContent = autoOn
      ? (runningTotal > 0 ? `自动调度: 运行中 (${runningTotal})` : "自动调度: 开启")
      : "自动调度: 已暂停";

    const pendQ = d.pending_questions || [];
    const stalledTotal = disp ? (disp.stalled_total || 0) : 0;
    if (d.version && $("versionBtn")) {
      const vStr = String(d.version);
      const isBeta = /-(?:alpha|beta|preview|rc)/i.test(vStr);
      $("versionBtn").textContent = "v" + vStr;
      $("versionBtn").classList.toggle("beta", isBeta);
      const rawTitle = isBeta
        ? "抢先体验版（测试中，点击查看更新或切换正式版通道）"
        : "查看版本更新、问题统计与远程更新";
      $("versionBtn").title = (window.KairodenI18n && window.KairodenI18n.t) ? window.KairodenI18n.t(rawTitle) : rawTitle;
    }
    $("navPendingBadge").hidden = pendQ.length === 0;
    $("navPendingBadge").textContent = String(pendQ.length);
    $("navLiveBadge").hidden = runningTotal === 0 && stalledTotal === 0;
    $("navLiveBadge").textContent = stalledTotal > 0 ? `卡${stalledTotal}` : String(runningTotal);
    $("navLiveBadge").className = stalledTotal > 0 ? "nav-badge stalled" : "nav-badge live";

    renderRailMembers(d);
    renderRoomBanners(d);
    renderRecipientBar();
    renderPendingQuestions(pendQ);
    renderChatStream(d);
    renderLiveBanner(disp);
    renderInspector(d);
    if (currentView === "activity") { renderWorkMemberTabs(); }
    if (currentView === "board") renderKanban(d);
    if (currentView === "memory") renderMemoryMeta(d);
    if (currentView === "settings" && !globalDirty) renderSettingsView(d);
  }

  if ($("routingModeBtn")) {
    $("routingModeBtn").onclick = () => {
      $("forceParallelChk").checked = !$("forceParallelChk").checked;
      renderRecipientBar();
    };
  }

  // --- Historical Chat Search (QA-12) ---
  if ($("chatSearchToggleBtn")) {
    $("chatSearchToggleBtn").onclick = () => {
      const bar = $("chatSearchBar");
      bar.hidden = !bar.hidden;
      if (!bar.hidden) {
        const sel = $("chatSearchSender");
        const prev = sel.value;
        sel.textContent = "";
        sel.add(new Option("全部发言人", ""));
        sel.add(new Option("PI（你）", "user"));
        membersList(true).forEach((m) => sel.add(new Option(m.name, m.id)));
        sel.value = prev;
        $("chatSearchInput").focus();
      }
    };
  }
  async function runChatSearch() {
    const q = ($("chatSearchInput")?.value || "").trim();
    const sender = $("chatSearchSender")?.value || "";
    const box = $("chatSearchResults");
    if (!q && !sender) { box.hidden = true; return; }
    try {
      const r = await apiGet(`/api/chat/search?project_id=${encodeURIComponent(activeProjectId)}&q=${encodeURIComponent(q)}&sender=${encodeURIComponent(sender)}`);
      box.textContent = "";
      box.hidden = false;
      if (!r.messages.length) {
        box.appendChild(el("div", "muted-text", "未检索到匹配的历史消息。"));
        return;
      }
      r.messages.forEach((m) => {
        const btn = el("button", "csr-item");
        btn.type = "button";
        btn.append(
          el("span", "chip", `#${m.id}`),
          el("strong", "", displayName(m.sender)),
          el("span", "csr-excerpt", `${m.subject || ""} · ${(m.body || "").replace(/\s+/g, " ").slice(0, 90)}`),
          el("span", "muted-text", m.created_at.slice(5, 16)),
        );
        btn.onclick = async () => {
          let target = $(`msg-${m.id}`);
          if (!target) {
            if (!olderMsgs.some((x) => x.id === m.id)) {
              olderMsgs.unshift(m);
              olderMsgs.sort((a, b) => a.id - b.id);
              lastMsgSig = "";
              renderChatStream(state);
            }
            target = $(`msg-${m.id}`);
          }
          if (target) {
            target.scrollIntoView({ behavior: "smooth", block: "center" });
            target.classList.add("highlight");
            setTimeout(() => target.classList.remove("highlight"), 1800);
          }
        };
        box.appendChild(btn);
      });
    } catch (e) { toast("检索失败：" + e.message); }
  }
  if ($("chatSearchRunBtn")) $("chatSearchRunBtn").onclick = runChatSearch;
  if ($("chatSearchInput")) $("chatSearchInput").onkeydown = (e) => { if (e.key === "Enter") runChatSearch(); };
  if ($("chatSearchClearBtn")) {
    $("chatSearchClearBtn").onclick = () => {
      $("chatSearchInput").value = "";
      $("chatSearchSender").value = "";
      $("chatSearchResults").hidden = true;
      $("chatSearchResults").textContent = "";
    };
  }

  // --- PI Deliverable Summary, Review Lifecycle & Restart Recovery Banners ---
  function renderRoomBanners(d) {
    const area = $("roomBannersArea");
    if (!area) return;
    const review = !!d.active_project.parent_id;
    const latest = d.deliverables?.latest || null;
    const rsum = d.review_summary || null;
    const recovs = d.recovery_items || [];
    const sig = JSON.stringify([
      d.active_project.id, d.active_project.verdict, d.anchor_drifted, summaryCollapsed,
      latest ? [latest.version, latest.stage_label, latest.checks_done, latest.checks_total, latest.evidence_count, latest.references_count] : null,
      rsum ? [rsum.review_mode, rsum.blind_revealed, rsum.submitted_reviewers, rsum.submissions.length] : null,
      recovs.map((x) => `${x.id}:${x.already_delivered}`),
    ]);
    if (area.dataset.sig === sig) return;
    area.dataset.sig = sig;
    area.textContent = "";

    // 1. Restart Recovery Manifest Banner (QA-07)
    if (recovs.length) {
      const rc = el("div", "recov-card");
      const top = el("div", "pi-summary-top");
      top.appendChild(el("strong", "", `↻ 平台重启恢复清单（上次中断 ${recovs.length} 项）`));
      const tActs = el("div", "pi-summary-actions");
      const resAll = el("button", "mini-btn accent", "一键恢复未完成");
      resAll.onclick = async () => {
        try {
          const r = await apiPost("/api/recovery", { action: "resume_all", project_id: activeProjectId });
          toast(`已恢复 ${r.resumed?.length || 0} 项未完成任务（已交稿项自动跳过）`);
          fetchState();
        } catch (e) { toast(e.message); }
      };
      const disAll = el("button", "mini-btn", "全部忽略");
      disAll.onclick = async () => {
        await apiPost("/api/recovery", { action: "dismiss_all", project_id: activeProjectId });
        toast("已清空恢复清单");
        fetchState();
      };
      tActs.append(resAll, disAll);
      top.appendChild(tActs);
      rc.appendChild(top);
      recovs.slice(0, 5).forEach((it) => {
        const row = el("div", "recov-row");
        const left = el("span", "", `${displayName(it.member_id)} (#${it.job_id}${it.task_id ? " · " + it.task_id : ""})：${it.last_activity || it.prev_status}`);
        const right = el("div", "pi-summary-actions");
        right.appendChild(el("span", `st ${it.already_delivered ? "st-done" : "st-review"}`, it.already_delivered ? "已交稿·免重跑" : "未完成"));
        if (!it.already_delivered) {
          const rb = el("button", "mini-btn accent", "恢复");
          rb.onclick = async () => {
            try { await apiPost("/api/recovery", { action: "resume", id: it.id }); toast(`已恢复 ${displayName(it.member_id)}`); fetchState(); }
            catch (e) { toast(e.message); }
          };
          right.appendChild(rb);
        }
        const db = el("button", "mini-btn", "忽略");
        db.onclick = async () => { await apiPost("/api/recovery", { action: "dismiss", id: it.id }); fetchState(); };
        right.appendChild(db);
        row.append(left, right);
        rc.appendChild(row);
      });
      area.appendChild(rc);
    }

    // 2. Review Group Fixed Round Switcher & Banners (single permanent Review Group!)
    if (review) {
      const rounds = (d.review_groups || []).slice().reverse();
      if (rounds.length) {
        const rb = el("div", "rev-round-bar");
        rb.append(el("strong", "", "评审轮次"));
        const rSel = document.createElement("select");
        rounds.forEach((rv) => {
          const stTxt = rv.verdict ? `已结案 · ${rv.verdict}` : "评审中";
          const lbl = `${rv.review_round_label || rv.source_task || "专项"} · ${stTxt} · ${rv.name.replace(/^(?:独立审核|盲审\d+人)\s*·\s*/, "").slice(0, 26)}`;
          const opt = new Option(lbl, rv.id);
          if (rv.id === d.active_project.id) opt.selected = true;
          rSel.appendChild(opt);
        });
        rSel.onchange = () => switchRoom(rSel.value, false);
        const newRndBtn = el("button", "mini-btn accent", "+ 新开一轮评审");
        newRndBtn.onclick = () => showReview("", true);
        rb.append(rSel, newRndBtn);
        area.appendChild(rb);
      }
      if (d.anchor_drifted) {
        const ab = el("div", "banner-warn");
        ab.appendChild(el("span", "", "⚠ 母项目「长期目标」已变更，本审核群仍保留送审时的旧目标快照。"));
        const acts = el("div", "pi-summary-actions");
        const syncB = el("button", "mini-btn accent", "同步最新目标");
        syncB.onclick = async () => { await apiPost("/api/reviews/sync_anchor", { project_id: activeProjectId, action: "sync" }); toast("已同步最新长期目标"); fetchState(); };
        const keepB = el("button", "mini-btn", "沿用旧快照");
        keepB.onclick = async () => { await apiPost("/api/reviews/sync_anchor", { project_id: activeProjectId, action: "keep" }); toast("已确认沿用旧快照"); fetchState(); };
        acts.append(syncB, keepB);
        ab.appendChild(acts);
        area.appendChild(ab);
      }
      if (d.active_project.verdict) {
        const sb = el("div", "banner-sealed");
        const legacyFlag = !!(rsum && rsum.legacy_unverified_verdict);
        const msgWrap = el("span", "", `🔒 本轮独立审核已回传封存（当前标注：${d.active_project.verdict}）。旧群保留讨论但不再自动派单，审新稿请建复审轮次。`);
        if (legacyFlag) {
          const warn = el("span", "st st-review", "历史待核");
          warn.style.marginLeft = "6px";
          warn.title = rsum.legacy_verdict_note || "该历史“通过”结论缺少正式审稿提交或裁定留痕，仅供核查参考。";
          msgWrap.appendChild(warn);
        }
        sb.appendChild(msgWrap);
        const acts = el("div", "pi-summary-actions");
        const newB = el("button", "btn-primary small", "为新版本建复审轮次");
        newB.onclick = () => showReview("", true);
        const stRevB = el("button", "btn-subtle st-ask-btn", "✨ 管家解读");
        stRevB.onclick = () => askStewardAbout("review", activeProjectId, "请用人话帮我复盘这轮审核的真实结论、主要硬伤与遗留项，告诉我下一步新版本复审最该盯什么。");
        const clarB = el("button", "btn-subtle", "追加结论更正");
        clarB.onclick = async () => {
          const nv = window.prompt("将历史结论更正为（输入：需修改 / 证据不足 / 通过）：", "需修改");
          if (!nv) return;
          const rsn = window.prompt("请填写更正说明（保留原记录，仅追加更正链）：", "原回传关联了归档回执而非正式大修报告，现更正为需修改");
          if (!rsn) return;
          try {
            await apiPost("/api/reviews/clarify", { project_id: activeProjectId, verdict: nv.trim(), reason: rsn.trim() });
            toast("已追加结论更正记录");
            fetchState();
          } catch (e) { toast(e.message, 4500); }
        };
        acts.append(newB, stRevB, clarB);
        sb.appendChild(acts);
        area.appendChild(sb);
      }
      if (rsum && rsum.review_mode === "blind_parallel") {
        const bbCard = el("div", "banner-blind");
        const top = el("div", "pi-summary-top");
        const totalR = (rsum.assigned_reviewers || []).length;
        const doneR = (rsum.submitted_reviewers || []).length;
        top.appendChild(el("strong", "", `🙈 背对背盲审隔离中 · 正式报告进度 ${doneR} / ${totalR}${rsum.blind_revealed ? "（已揭盲）" : "（未揭盲·互不可见）"}`));
        if (!rsum.blind_revealed && !d.active_project.verdict) {
          const revBtn = el("button", "mini-btn accent", "揭盲并并排对比");
          revBtn.onclick = async () => {
            if (!window.confirm("确认现在揭盲吗？揭盲后将开放并排对比并允许勾选合并回传。")) return;
            await apiPost("/api/reviews/reveal", { project_id: activeProjectId });
            toast("已揭盲，现在可点击「回传报告」并排核对与合并回传");
            fetchState();
          };
          top.appendChild(revBtn);
        }
        const stBlindBtn = el("button", "mini-btn st-ask-btn", "✨ 管家盯进度");
        stBlindBtn.onclick = () => askStewardAbout("review", activeProjectId, "请私下帮我汇总本轮盲审的提交进度、已交报告核心分歧和是否存在漏走正式提交的情况。");
        top.appendChild(stBlindBtn);
        bbCard.appendChild(top);
        const pills = el("div", "blind-pills");
        (rsum.assigned_reviewers || []).forEach((rid) => {
          const sub = (rsum.submissions || []).find((s) => s.reviewer_id === rid);
          pills.appendChild(el("span", `chip ${sub ? "chip-task" : ""}`, `${displayName(rid)}：${sub ? "已交 · " + sub.verdict : "待提交正式报告"}`));
        });
        pills.appendChild(el("span", "muted-text", "（注：平台隔离消息/日志/历史检索；同机全权限 CLI 请勿要求互访他人目录）"));
        bbCard.appendChild(pills);
        area.appendChild(bbCard);
      }
      return;
    }

    // 3. Research Room PI Deliverable Summary Card (QA-10 & QA-16)
    if (latest) {
      const card = el("div", "pi-summary-card");
      const top = el("div", "pi-summary-top");
      const title = el("div", "pi-summary-title");
      title.append(
        el("span", "", `${latest.version} 交付总览`),
        el("span", `st ${latest.linked_review_verdict === "通过" ? "st-done" : "st-review"}`, latest.stage_label || "作者稿已交付"),
      );
      const toggleBtn = el("button", "link-btn", summaryCollapsed ? "展开 ▼" : "收起 ▲");
      toggleBtn.onclick = () => { summaryCollapsed = !summaryCollapsed; area.dataset.sig = ""; renderRoomBanners(state); };
      top.append(title, toggleBtn);
      card.appendChild(top);
      if (!summaryCollapsed) {
        const metaParts = [];
        if (latest.checks_total) metaParts.push(`关联核查 ${latest.checks_done}/${latest.checks_total}`);
        if (latest.references_count) metaParts.push(`${latest.references_count} 条引用`);
        if (latest.evidence_count) metaParts.push(`${latest.evidence_count} 个案例`);
        if (latest.pdf_size) metaParts.push(`PDF ${(latest.pdf_size / 1024).toFixed(0)} KB`);
        card.appendChild(el("div", "pi-summary-meta", metaParts.join(" · ") + ` · 目录：${latest.dir}`));
        const acts = el("div", "pi-summary-actions");
        if (latest.pdf_path) {
          const b = el("button", "mini-btn accent", "查看正文 PDF");
          b.onclick = () => openFilePreview(latest.pdf_path);
          acts.appendChild(b);
        }
        if (latest.evidence_path) {
          const b = el("button", "mini-btn", `查看 ${latest.evidence_count || ""} 案例`);
          b.onclick = () => openFilePreview(latest.evidence_path);
          acts.appendChild(b);
        }
        if (latest.references_path) {
          const b = el("button", "mini-btn", `核对 ${latest.references_count || ""} 引用`);
          b.onclick = () => { litSubTab = "manuscript"; litVerDir = latest.dir; switchView("lit"); };
          acts.appendChild(b);
        }
        if (latest.zip_path) {
          const b = el("button", "mini-btn", "源码包下载");
          b.onclick = () => openFilePreview(latest.zip_path);
          acts.appendChild(b);
        }
        const revB = el("button", "mini-btn accent", "发起独立审核");
        revB.onclick = () => showReview(latest.primary_task_id || "", true);
        const stDelivB = el("button", "mini-btn st-ask-btn", "✨ 管家体检");
        stDelivB.onclick = () => askStewardAbout("inspect", latest.version, `帮我做一次 ${latest.version} 交付送审前体检：检查任务漂移、待审方法论、阶段对齐和遗留风险，直接给行动建议。`);
        acts.append(revB, stDelivB);
        card.appendChild(acts);
      }
      area.appendChild(card);
    }
  }

  function renderRailMembers(d) {
    const box = $("railAgents");
    box.textContent = "";
    const enabled = membersList(false);
    $("railMemberCount").textContent = String(enabled.length);
    const lead = d.status.current_lead || "";
    const disp = d.dispatch;
    const pid = d.active_project ? d.active_project.id : "";

    enabled.forEach((m) => {
      const info = (disp && disp.member_states && disp.member_states[m.id]) || { state: "missing", available: false, active_job_id: 0 };
      const pb = permBadgeInfo(m);
      const isStalled = info.state === "stalled" || !!info.is_stalled;
      const card = el("div", `rail-agent ${isStalled ? "stalled" : ""}`);
      const top = el("div", "rail-agent-top");
      const av = el("span", "rail-av-dot", m.avatar_text || m.name.slice(0, 2).toUpperCase());
      av.style.background = m.avatar_color || "#3b82f6";
      top.append(av, el("span", "rail-agent-name", m.name));
      if (lead === m.id) top.appendChild(el("span", "chip chip-lead", "Lead"));
      const dotCls = isStalled ? "stalled"
        : (info.state === "awaiting_pi" ? "wait"
        : (info.state === "running" ? "busy"
        : (info.state === "auth_error" ? "off"
        : (info.state === "paused" ? "dim" : (info.available ? "" : "off")))));
      top.appendChild(el("span", `dot ${dotCls}`));
      top.lastChild.style.marginLeft = "auto";
      card.appendChild(top);

      card.appendChild(el("div", "rail-agent-model", memberModelSummary(m)));

      if (isStalled) {
        const sm = Math.floor((info.silent_sec || 0) / 60);
        card.appendChild(el("div", "rail-agent-activity", `🟠 疑似卡住 · 已静默 ${sm}m${(info.silent_sec || 0) % 60}s`));
      } else {
        card.appendChild(el("div", "rail-agent-activity", info.current_activity || "空闲待命"));
      }

      const acts = el("div", "rail-agent-actions");
      if (isStalled) acts.appendChild(el("span", "st st-stalled", "疑似卡住"));
      else if (info.state === "auth_error") acts.appendChild(el("span", "st st-auth_error", "订阅异常"));
      else if (info.state === "paused") acts.appendChild(el("span", "st st-paused", "已暂离"));
      else if (info.state === "awaiting_pi") acts.appendChild(el("span", "st st-awaiting_pi", "等你处理"));
      else acts.appendChild(el("span", `perm-badge ${pb.cls}`, pb.text));

      const viewBtn = el("button", `mini-btn ${(info.state === "running" || isStalled) ? "accent" : ""}`, "看进度");
      viewBtn.title = "像日常聊天一样查看它的实时进展、产出文件和状态";
      viewBtn.onclick = () => openMemberWork(m.id, info.active_job_id || 0);
      acts.appendChild(viewBtn);

      if (isStalled && info.active_job_id) {
        const retryBtn = el("button", "mini-btn accent", "重试");
        retryBtn.onclick = async () => {
          try { await apiPost("/api/dispatch/retry_job", { job_id: info.active_job_id }); toast(`已终止卡住进程并为 ${m.name} 重试`); fetchState(); }
          catch (e) { toast(e.message); }
        };
        acts.appendChild(retryBtn);
      } else if (disp && info.available && info.state !== "running") {
        const wake = el("button", "mini-btn", "唤醒");
        wake.onclick = async () => {
          try { await apiPost("/api/dispatch/wake", { project_id: pid, member_id: m.id }); toast(`已唤醒 ${m.name}`); fetchState(); }
          catch (e) { toast(e.message); }
        };
        acts.appendChild(wake);
      }
      if ((info.state === "running" || isStalled) && info.active_job_id) {
        const stop = el("button", "mini-btn danger", "中止");
        stop.onclick = async () => { await apiPost("/api/dispatch/cancel_member", { project_id:activeProjectId, member_id: m.id }); toast(`已中止 ${m.name}`); fetchState(); };
        acts.appendChild(stop);
      }
      const term = el("button", "mini-btn", "终端");
      term.title = "弹出原生 CLI 窗口接续当前项目会话";
      term.onclick = async () => {
        try { await apiPost("/api/dispatch/open_terminal", { project_id: pid, member_id: m.id }); toast(`已打开 ${m.name} 终端`); }
        catch (e) { toast(e.message); }
      };
      acts.appendChild(term);
      card.appendChild(acts);
      box.appendChild(card);
    });
  }

  function renderPendingQuestions(questions) {
    // Trigger Desktop Notification for newly arrived pending questions/login requests
    questions.forEach((q) => {
      if (!seenQuestionIds.has(q.id)) {
        seenQuestionIds.add(q.id);
        if (lastMsgSig) {
          const kLbl = q.q_kind === "login" ? "需要你登录" : (q.q_kind === "captcha" ? "需要人机验证" : "需要你确认");
          notifyUser(`${displayName(q.sender)} ${kLbl}`, q.subject || q.body);
        }
      }
    });
    const area = $("pendingQuestions");
    const sig = JSON.stringify(questions.map((q) => `${q.id}:${q.q_kind}`));
    if (area.dataset.sig === sig) return;
    area.dataset.sig = sig;
    area.textContent = "";
    const pid = activeProjectId;
    questions.forEach((q) => {
      const card = el("div", "q-card");
      const head = el("div", "q-head");
      const kIco = q.q_kind === "login" ? "🔐 机构登录" : (q.q_kind === "captcha" ? "🧩 人机验证" : "⚠ 待你确认");
      head.append(el("strong", "", `${kIco} · ${displayName(q.sender)}：${q.subject}`), el("span", "muted-text", q.created_at.slice(11, 16)));
      card.appendChild(head);
      const qBody = el("div", "md-body");
      qBody.innerHTML = window.EMCMarkdown.render(q.body);
      card.appendChild(qBody);
      if (q.q_url) {
        const urlRow = el("div", "q-opts");
        const openBtn = el("button", "mini-btn accent", "在研究浏览器打开目标页");
        openBtn.onclick = async () => {
          try {
            await apiPost("/api/browser/open", { project_id: pid, member_id:q.sender, url: q.q_url, bring_front: true });
            switchInspector("browser");
            refreshBrowserPanel(true);
            toast("已弹出研究浏览器，请完成操作后点下方「继续」");
          } catch (e) { toast("打开失败：" + e.message); }
        };
        urlRow.append(openBtn, el("span", "muted-text", q.q_url.slice(0, 64)));
        card.appendChild(urlRow);
      }
      if (q.options && q.options.length) {
        const opts = el("div", "q-opts");
        q.options.forEach((opt) => {
          const btn = el("button", "q-opt-btn", opt);
          btn.onclick = async () => {
            await apiPost("/api/answer_question", { project_id: pid, message_id: q.id, reply: opt });
            toast(`已确认并通知 ${displayName(q.sender)}`);
            area.dataset.sig = "";
            fetchState();
          };
          opts.appendChild(btn);
        });
        card.appendChild(opts);
      }
      const row = el("div", "q-reply-row");
      const inp = document.createElement("input");
      inp.placeholder = "或者直接输入你的回复…";
      const send = el("button", "btn-primary small", "回复并继续");
      send.onclick = async () => {
        if (!inp.value.trim()) return;
        await apiPost("/api/answer_question", { project_id: pid, message_id: q.id, reply: inp.value.trim() });
        toast(`已回复并唤醒 ${displayName(q.sender)}`);
        area.dataset.sig = "";
        fetchState();
      };
      row.append(inp, send);
      card.appendChild(row);
      area.appendChild(card);
    });
  }

  function renderChatStream(d) {
    const liveMsgs = d.chat.messages || [];
    const seenIds = new Set(liveMsgs.map((m) => m.id));
    const mergedOlder = olderMsgs.filter((m) => !seenIds.has(m.id));
    const msgs = [...mergedOlder, ...liveMsgs];
    const lead = d.status.current_lead || "";
    const sig = `${d.active_project?.id}|${lead}|${msgs.length}|${msgs.length ? msgs[0].id : 0}|${msgs.length ? msgs[msgs.length - 1].id : 0}|${d.chat.has_more}|${[...expandedMsgs].join(",")}|${(d.members || []).length}`;
    if (sig === lastMsgSig) return;
    lastMsgSig = sig;

    const stream = $("chatStream");
    const nearBottom = stream.scrollHeight - stream.scrollTop - stream.clientHeight < 120;
    stream.textContent = "";

    // QA-12: Load earlier messages pagination button when total_count > currently displayed!
    const oldestShown = msgs.length ? msgs[0].id : 0;
    if (d.chat.has_more && oldestShown > 1) {
      const wrap = el("div", "load-more-wrap");
      const remain = Math.max(0, (d.chat.total_count || msgs.length) - msgs.length);
      const btn = el("button", "btn-subtle", remain > 0 ? `↑ 加载更早消息（还有 ${remain} 条）` : "↑ 加载更早消息");
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          const p = await apiGet(`/api/chat/page?project_id=${encodeURIComponent(activeProjectId)}&before_id=${oldestShown}&limit=100`);
          if (p.messages && p.messages.length) {
            olderMsgs = [...p.messages, ...olderMsgs];
            state.chat.has_more = p.has_more;
            lastMsgSig = "";
            renderChatStream(state);
          } else {
            state.chat.has_more = false;
            lastMsgSig = "";
            renderChatStream(state);
          }
        } catch (e) { toast(e.message); }
        finally { btn.disabled = false; }
      };
      wrap.appendChild(btn);
      stream.appendChild(wrap);
    }

    msgs.forEach((m) => {
      if (m.sender === "system") {
        if (m.dismissed_alert) {
          const det = el("details", "sys-msg");
          det.id = `msg-${m.id}`;
          det.style.opacity = "0.6";
          const sum = el("summary", "", `#${m.id} 已忽略：${m.subject}${m.dismiss_reason ? `（${m.dismiss_reason}）` : ""}`);
          sum.style.cursor = "pointer";
          det.appendChild(sum);
          const sb = el("div", "md-body");
          sb.style.marginTop = "4px";
          sb.innerHTML = window.EMCMarkdown.render(m.body);
          bindMarkdownActions(sb);
          det.appendChild(sb);
          stream.appendChild(det);
          return;
        }
        const box = el("div", "sys-msg");
        box.id = `msg-${m.id}`;
        box.append(el("strong", "", `#${m.id} ${m.subject}  `));
        const sb = el("span", "md-body");
        sb.innerHTML = window.EMCMarkdown.render(m.body);
        bindMarkdownActions(sb);
        box.appendChild(sb);
        if (String(m.subject || "").includes("调度异常") && currentProject) {
          const db = el("button", "btn btn-xs btn-ghost", "已核查忽略");
          db.style.marginLeft = "8px";
          db.onclick = async () => {
            try {
              await api("/api/messages/dismiss", { method: "POST", body: { project_id: currentProject.id, message_id: m.id, reason: "PI 手动标记已核查" } });
              await refreshState();
            } catch (err) { toast(err.message, true); }
          };
          box.appendChild(db);
        }
        stream.appendChild(box);
        return;
      }
      const isSelf = m.sender === "user";
      const row = el("div", `msg-row ${isSelf ? "self" : ""}`);
      row.id = `msg-${m.id}`;
      const avm = avatarMeta(m.sender);
      const av = el("div", "avatar", avm.text);
      av.style.background = avm.color;
      row.appendChild(av);

      const col = el("div", "msg-col");
      const meta = el("div", "msg-meta");
      meta.appendChild(el("span", "msg-sender", displayName(m.sender)));
      if (lead && m.sender === lead) meta.appendChild(el("span", "chip chip-lead", "Lead"));
      const recs = (m.recipients && m.recipients.length) ? m.recipients : [m.recipient || "all"];
      meta.appendChild(el("span", "", `→ ${recs.map((r) => "@" + displayName(r)).join(", ")}`));
      if (m.message_type === "question") meta.appendChild(el("span", "chip chip-q", "待确认"));
      if (m.task_id) meta.appendChild(el("span", "chip chip-task", m.task_id));
      meta.appendChild(el("span", "", m.created_at.slice(5, 16)));
      const replyBtn = el("button", "msg-reply-btn", "回复");
      replyBtn.type = "button";
      replyBtn.onclick = () => {
        replyToMsg = { id: m.id, sender: m.sender, excerpt: (m.body || "").replace(/\s+/g, " ").slice(0, 70) };
        if (m.sender !== "user" && memberById(m.sender)?.enabled) {
          selectedRecipients = new Set([m.sender]);
          renderRecipientBar();
        }
        renderReplyBar();
        $("composerInput").focus();
      };
      meta.appendChild(replyBtn);
      col.appendChild(meta);

      const bubble = el("div", "bubble");
      if (m.reply_preview) {
        const q = el("button", "quote-chip", `↩ #${m.reply_preview.id} ${displayName(m.reply_preview.sender)}：${m.reply_preview.excerpt}`);
        q.type = "button";
        q.onclick = () => {
          const target = $(`msg-${m.reply_preview.id}`);
          if (target) {
            target.scrollIntoView({ behavior: "smooth", block: "center" });
            target.classList.add("highlight");
            setTimeout(() => target.classList.remove("highlight"), 1400);
          }
        };
        bubble.appendChild(q);
      }
      if (m.subject && m.subject !== (m.body || "").slice(0, m.subject.length)) {
        bubble.appendChild(el("div", "bubble-subj", m.subject));
      }
      const content = el("div", "bubble-content md-body");
      content.innerHTML = window.EMCMarkdown.render(m.body);
      bindMarkdownActions(content);
      const isLong = (m.body || "").length > 900 || (m.body || "").split("\n").length > 18;
      if (isLong && !expandedMsgs.has(m.id)) content.classList.add("collapsed");
      bubble.appendChild(content);
      if (isLong) {
        const tog = el("button", "collapse-toggle", expandedMsgs.has(m.id) ? "收起全文 ▲" : "展开全文 ▼");
        tog.onclick = () => {
          if (expandedMsgs.has(m.id)) expandedMsgs.delete(m.id); else expandedMsgs.add(m.id);
          lastMsgSig = "";
          renderChatStream(state);
        };
        bubble.appendChild(tog);
      }
      col.appendChild(bubble);
      row.appendChild(col);
      stream.appendChild(row);
    });

    if (nearBottom || stream.scrollTop === 0) stream.scrollTop = stream.scrollHeight;
  }

  function fmtDur(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    return m > 0 ? `${m}分${s % 60}秒` : `${s}秒`;
  }

  function renderLiveBanner(disp) {
    const area = $("liveBannerArea");
    area.textContent = "";
    if (!disp || !disp.member_states) return;
    Object.entries(disp.member_states).forEach(([mid, info]) => {
      if (info.state !== "running" && info.state !== "stalled") return;
      const isStalled = info.state === "stalled" || !!info.is_stalled;
      const job = (disp.jobs || []).find((j) => j.id === info.active_job_id);
      const card = el("div", `live-card ${isStalled ? "stalled" : ""}`);
      card.appendChild(el("span", `dot ${isStalled ? "stalled" : "busy"}`));
      const main = el("div", "live-card-main");
      const titleTxt = isStalled
        ? `🟠 ${displayName(mid)} 疑似卡住（已静默 ${fmtDur(info.silent_sec)} · 总计 ${fmtDur(info.elapsed_sec)}）`
        : `${displayName(mid)} 正在干活（${ROLE_LABEL[job?.role] || "任务"} · 已跑 ${fmtDur(info.elapsed_sec)} · ${info.silent_sec || 0}秒前活跃）`;
      main.appendChild(el("div", "live-card-title", titleTxt));
      main.appendChild(el("div", "live-card-step", info.current_activity || "正在初始化会话…"));
      const viewBtn = el("button", "btn-subtle", "看进度");
      viewBtn.onclick = () => openMemberWork(mid, info.active_job_id);
      if (isStalled && info.active_job_id) {
        const retryBtn = el("button", "btn-primary small", "⚡ 打断并重试");
        retryBtn.onclick = async () => {
          try { await apiPost("/api/dispatch/retry_job", { job_id: info.active_job_id }); toast(`已终止卡住进程并为 ${displayName(mid)} 重试`); fetchState(); }
          catch (e) { toast(e.message); }
        };
        card.append(main, viewBtn, retryBtn);
      } else {
        const steerBtn = el("button", "btn-subtle", "⚡ 插话");
        steerBtn.onclick = () => {
          steerTargetId = mid;
          selectedRecipients = new Set([mid]);
          renderSteerBar();
          renderRecipientBar();
          $("composerInput").focus();
        };
        card.append(main, viewBtn, steerBtn);
      }
      const stopBtn = el("button", "btn-danger-outline", "中止");
      stopBtn.onclick = async () => { await apiPost("/api/dispatch/cancel_member", { project_id:activeProjectId, member_id: mid }); toast(`已中止 ${displayName(mid)}`); fetchState(); };
      card.appendChild(stopBtn);
      area.appendChild(card);
    });
  }

  function renderInspector(d) {
    const disp = d.dispatch;
    const jList = $("inspJobList");
    jList.textContent = "";
    ((disp && disp.jobs) || []).slice(0, 8).forEach((j) => {
      const btn = el("button", "insp-job");
      const top = el("div", "insp-job-top");
      top.append(el("span", "", `#${j.id} ${displayName(j.member_id)} · ${ROLE_LABEL[j.role] || j.role}`), el("span", `st st-${j.status}`, ST_LABEL[j.status] || j.status));
      btn.append(top, el("div", "muted-text", `${(j.started_at || j.created_at).slice(11, 19)} ${j.task_id || ""} ${fmtTokens(j.usage)}`.trim()));
      btn.onclick = () => openMemberWork(j.member_id, j.id);
      jList.appendChild(btn);
    });

    const locks = (d.locks && d.locks.locks) || [];
    $("inspLockCount").textContent = String(locks.length);
    const lBox = $("inspLockList");
    lBox.textContent = "";
    if (!locks.length) lBox.textContent = "当前无活动文件锁。";
    else locks.forEach((lk) => {
      const row = el("div", "insp-job");
      row.append(el("span", "", lk.rel_path), el("span", "muted-text", `${displayName(lk.member_id)} · 至 ${lk.expires_at.slice(11, 16)}`));
      lBox.appendChild(row);
    });

    const wBox = $("inspWorklogList");
    wBox.textContent = "";
    const wlogs = d.worklog || [];
    if (!wlogs.length) wBox.appendChild(el("div", "muted-text", "暂无工作记录，成员产出后自动汇总于此。"));
    else wlogs.slice(0, 5).forEach((w) => {
      const row = el("details","work-evidence");
      row.appendChild(el("summary","", (w.task_id || displayName(w.member_id)) + " · " + w.summary.slice(0,52)));
      for (const [label,key] of [["记录","summary"],["已核事实","verified_facts"],["产出","artifacts"],["下一步","next_step"]]) {
        if (w[key]) row.appendChild(el("p","",label+" · "+w[key]));
      }
      row.open = expandedFacts.has(w.id);
      row.ontoggle = () => { if (row.isConnected) row.open ? expandedFacts.add(w.id) : expandedFacts.delete(w.id); };
      wBox.appendChild(row);
    });

    const dBox = $("inspDecisionList");
    dBox.textContent = "";
    (d.status.latest_decisions || []).slice(0, 5).forEach((dec) => dBox.appendChild(el("div", "", `• ${dec.id} ${dec.title}`)));
  }

  // --- Human-Readable Member Work Console (v5.0) ---
  function renderWorkMemberTabs() {
    const box = $("workMemberTabs");
    if (!box || !state) return;
    const ms = (state.dispatch && state.dispatch.member_states) || {};
    const list = membersList(true);
    if (!selectedWorkMemberId || !list.some((m) => m.id === selectedWorkMemberId)) {
      const running = list.find((m) => ms[m.id] && (ms[m.id].state === "stalled" || ms[m.id].state === "running" || ms[m.id].state === "awaiting_pi"));
      selectedWorkMemberId = running ? running.id : (list[0] ? list[0].id : "");
    }
    box.textContent = "";
    list.forEach((m) => {
      const info = ms[m.id] || { state: "idle" };
      const isStalled = info.state === "stalled" || !!info.is_stalled;
      const btn = el("button", `work-tab ${selectedWorkMemberId === m.id ? "active" : ""} ${isStalled ? "stalled" : ""}`);
      const av = el("span", "rail-av-dot", m.avatar_text || m.name.slice(0, 2).toUpperCase());
      av.style.background = m.avatar_color || "#3b82f6";
      const dotCls = isStalled ? "stalled" : (info.state === "running" ? "busy" : (info.state === "awaiting_pi" ? "wait" : (info.state === "auth_error" ? "off" : "")));
      btn.append(av, document.createTextNode(m.name), el("span", `dot ${dotCls}`), el("span", `st st-${info.state}`, ST_LABEL[info.state] || info.state));
      btn.onclick = () => {
        selectedWorkMemberId = m.id;
        selectedWorkJobId = 0;
        renderWorkMemberTabs();
        refreshMemberWork();
      };
      box.appendChild(btn);
    });
    $("workTechToggleBtn").textContent = workTechMode ? "👁 返回人话视图" : "🔧 技术日志";
  }

  async function refreshMemberWork() {
    if (!selectedWorkMemberId) return;
    const main = $("memberWorkMain");
    const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
    try {
      const url = `/api/member_work?project_id=${encodeURIComponent(pid)}&member_id=${encodeURIComponent(selectedWorkMemberId)}${selectedWorkJobId ? "&job_id=" + selectedWorkJobId : ""}`;
      const d = await apiGet(url);
      // Populate run history selector
      const sel = $("workRunSelect");
      sel.textContent = "";
      const recent = d.recent_jobs || [];
      if (!recent.length) {
        const o = document.createElement("option"); o.value = "0"; o.textContent = "暂无运行记录"; sel.appendChild(o);
      } else {
        recent.forEach((j, idx) => {
          const o = document.createElement("option");
          o.value = String(j.id);
          o.textContent = `${idx === 0 ? "最新 " : ""}#${j.id} · ${ROLE_LABEL[j.role] || j.role} · ${ST_LABEL[j.status] || j.status} (${(j.started_at || j.created_at).slice(11, 16)})`;
          if (d.job && d.job.id === j.id) o.selected = true;
          sel.appendChild(o);
        });
      }

      main.textContent = "";
      const m = d.member;
      // 1. Hero Status Card answering PI's 4 exact questions!
      const hero = el("div", `work-hero ${d.live_state || ""}`);
      const hTop = el("div", "work-hero-top");
      const hId = el("div", "work-hero-id");
      const av = el("div", "mc-av", m.avatar_text || m.name.slice(0, 2).toUpperCase());
      av.style.background = m.avatar_color || "#3b82f6";
      const hTitles = el("div", "");
      const tokStr = d.job && d.job.usage ? fmtTokens(d.job.usage) : "";
      hTitles.append(
        el("div", "work-hero-headline", `${m.name} · ${d.headline}`),
        el("div", "muted-text", `${m.role_tag || ENGINE_LABEL[m.engine] || m.engine} · ${memberModelSummary(m)}${tokStr ? " · " + tokStr : ""}`)
      );
      hId.append(av, hTitles);

      const hActs = el("div", "work-hero-actions");
      const chatSteerBtn = el("button", "btn-primary small", d.live_state === "running" || d.live_state === "stalled" ? "⚡ 去插话给它" : "💬 去群聊叫它");
      chatSteerBtn.onclick = () => {
        selectedRecipients = new Set([m.id]);
        if (d.live_state === "running" || d.live_state === "stalled") steerTargetId = m.id;
        renderSteerBar();
        renderRecipientBar();
        switchView("chat");
        $("composerInput").focus();
      };
      hActs.appendChild(chatSteerBtn);
      if (d.job && d.job.id) {
        const retryBtn = el("button", "btn-subtle", d.live_state === "stalled" ? "⚡ 打断并重试" : "↻ 重跑这一轮");
        retryBtn.onclick = async () => {
          try { await apiPost("/api/dispatch/retry_job", { job_id: d.job.id }); toast(`已重新启动 ${m.name}`); selectedWorkJobId = 0; fetchState(); refreshMemberWork(); }
          catch (e) { toast(e.message); }
        };
        hActs.appendChild(retryBtn);
      }
      if (d.live_state === "running" || d.live_state === "stalled") {
        const stopBtn = el("button", "btn-danger-outline", "中止");
        stopBtn.onclick = async () => { await apiPost("/api/dispatch/cancel_member", { project_id:activeProjectId, member_id: m.id }); toast(`已中止 ${m.name}`); fetchState(); refreshMemberWork(); };
        hActs.appendChild(stopBtn);
      }
      const termBtn = el("button", "btn-subtle", "开终端");
      termBtn.onclick = async () => {
        try { await apiPost("/api/dispatch/open_terminal", { project_id: pid, member_id: m.id }); toast(`已打开 ${m.name} 原生终端`); }
        catch (e) { toast(e.message); }
      };
      const stWorkBtn = el("button", "btn-subtle st-ask-btn", "✨ 问管家诊断");
      stWorkBtn.title = "让 Kairoden 管家把本轮状态与报错翻译成人话并给出处理建议";
      stWorkBtn.onclick = () => askStewardAbout("job", String(d.job?.id || m.id), `请用大白话帮我诊断 ${m.name} 这一轮运行情况（有没有真报错、卡在哪、接下来怎么处理）。`);
      hActs.append(termBtn, stWorkBtn);
      hTop.append(hId, hActs);
      hero.appendChild(hTop);

      const qa = el("div", "work-qa-grid");
      const box1 = el("div", "work-qa-box");
      const timeMeta = `排队 ${fmtDur(d.queue_wait_sec || 0)} · 运行 ${fmtDur(d.run_duration_sec || d.elapsed_sec || 0)}` + (d.streaming_mode === "start_end_only" ? " · 仅起止状态" : "");
      box1.append(el("div", "work-qa-k", `📍 现在在干嘛 / 做到哪了（${timeMeta}）`), el("div", "work-qa-v", d.current_activity || "—"));
      const box2 = el("div", "work-qa-box");
      box2.append(el("div", "work-qa-k", "💬 有没有做完 / 为什么还没汇报"), el("div", "work-qa-v", d.why_not_reported || "—"));
      qa.append(box1, box2);
      hero.appendChild(qa);
      if (d.streaming_note) hero.appendChild(el("div", "muted-text", `ℹ ${d.streaming_note}`));
      main.appendChild(hero);

      // 2. Pending Question / Login Card if awaiting PI
      if (d.pending_question) {
        const q = d.pending_question;
        const qBox = el("div", "q-card");
        qBox.appendChild(el("strong", "", `🟡 它正在等你处理：${q.subject}`));
        const qb = el("div", "md-body"); qb.innerHTML = window.EMCMarkdown.render(q.body);
        qBox.appendChild(qb);
        const qActs = el("div", "q-opts");
        if (q.q_url) {
          const ob = el("button", "mini-btn accent", "在研究浏览器打开目标页");
          ob.onclick = async () => { await apiPost("/api/browser/open", { project_id: pid, url: q.q_url, bring_front: true }); switchInspector("browser"); refreshBrowserPanel(true); };
          qActs.appendChild(ob);
        }
        (q.options || []).forEach((opt) => {
          const b = el("button", "q-opt-btn", opt);
          b.onclick = async () => { await apiPost("/api/answer_question", { project_id: pid, message_id: q.id, reply: opt }); toast("已确认并唤醒继续执行"); fetchState(); refreshMemberWork(); };
          qActs.appendChild(b);
        });
        qBox.appendChild(qActs);
        main.appendChild(qBox);
      }

      // 3. Produced Files Strip (clickable -> opens inline preview!)
      if (d.produced_files && d.produced_files.length) {
        const fCard = el("div", "work-files-bar");
        fCard.appendChild(el("div", "work-qa-k", `📁 本轮产出 / 修改的文件（共 ${d.produced_files.length} 个，点击右侧直接阅读）`));
        const chips = el("div", "work-files-chips");
        d.produced_files.forEach((f) => {
          const b = el("button", "work-file-chip", `${f.path.endsWith(".pdf") ? "📕" : "📄"} ${f.name} (${f.action})`);
          b.title = f.path;
          b.onclick = () => openFilePreview(f.path);
          chips.appendChild(b);
        });
        fCard.appendChild(chips);
        main.appendChild(fCard);
      }

      // 4. Developer Technical Log Mode vs Human-Readable Conversation Progress Feed
      if (workTechMode) {
        const tl = el("div", "timeline");
        (d.raw_events || []).forEach((ev) => {
          const row = el("div", "ev-row");
          row.append(el("div", "ev-ts", ev.ts || ""), el("div", `ev-kind ${ev.state === "error" ? "error" : ev.kind}`, ev.kind));
          const mc = el("div", "");
          mc.appendChild(el("div", "ev-label", ev.label || ""));
          if (ev.detail) mc.appendChild(el("div", "ev-detail", ev.detail));
          row.appendChild(mc);
          tl.appendChild(row);
        });
        main.appendChild(tl);
        if (d.raw_log) main.appendChild(el("pre", "raw-log", d.raw_log));
        return;
      }

      const feedBox = el("div", "work-feed");
      const items = d.readable_feed || [];
      if (!items.length) {
        feedBox.appendChild(el("div", "empty-state", d.job && d.job.output_preview ? d.job.output_preview : "这一轮还没有产生展示记录（或该成员尚未运行过任务）。"));
      } else {
        items.forEach((it) => {
          if (it.type === "message") {
            const card = el("div", "work-msg-card");
            const mh = el("div", "work-msg-head");
            mh.append(el("strong", "", `💬 ${m.name} · ${it.label || "阶段说明"}`), el("span", "", it.ts || ""));
            const body = el("div", "md-body");
            body.innerHTML = window.EMCMarkdown.render(it.text || "");
            bindMarkdownActions(body);
            card.append(mh, body);
            feedBox.appendChild(card);
          } else if (it.type === "group") {
            const det = document.createElement("details");
            det.className = `work-group ${it.has_error ? "has-error" : ""}`;
            const sum = document.createElement("summary");
            sum.className = "work-group-summary";
            const tsRange = it.ts_start === it.ts_end ? it.ts_start : `${it.ts_start}–${it.ts_end}`;
            sum.append(el("span", "work-group-caret", "▶"), el("span", "", it.icon || "🔧"), el("span", "", it.title || ""), el("span", "work-group-ts", tsRange));
            det.appendChild(sum);
            const list = el("div", "work-group-items");
            (it.items || []).forEach((sub) => {
              const ln = el("div", "work-step-line");
              ln.append(el("span", "work-step-ts", sub.ts || ""), el("span", "", `${sub.error ? "❌ " : (sub.active ? "⏳ " : "• ")}${sub.human || sub.label}`));
              list.appendChild(ln);
            });
            det.appendChild(list);
            feedBox.appendChild(det);
          } else if (it.type === "milestone") {
            feedBox.appendChild(el("div", "work-milestone", `${it.icon || "•"} ${it.label}${it.detail ? " · " + it.detail : ""} (${it.ts || ""})`));
          } else if (it.type === "alert") {
            const al = el("div", "work-alert");
            const rep = it.repeat_count && it.repeat_count > 1 ? `（连续折叠 ×${it.repeat_count}）` : "";
            al.append(el("strong", "", `⚠ ${it.label}${rep}`), el("div", "", it.detail || ""));
            feedBox.appendChild(al);
          }
        });
      }
      main.appendChild(feedBox);
    } catch (e) {
      main.innerHTML = `<div class="empty-state">加载成员工作台失败：${window.EMCMarkdown.escHtml(e.message)}</div>`;
    }
  }

  $("workRunSelect").onchange = (e) => {
    selectedWorkJobId = Number(e.target.value || 0);
    refreshMemberWork();
  };
  $("workTechToggleBtn").onclick = () => {
    workTechMode = !workTechMode;
    $("workTechToggleBtn").textContent = workTechMode ? "👁 返回人话视图" : "🔧 技术日志";
    refreshMemberWork();
  };

  // --- Version History & Issue Statistics Modal ---
  async function openChangelogModal() {
    $("changelogModal").classList.add("open");
    $("changelogBody").innerHTML = '<div class="empty-state">加载版本与问题统计…</div>';
    try {
      changelogCache = await apiGet("/api/changelog");
      changelogRawMd = false;
      renderChangelogModal();
    } catch (e) {
      $("changelogBody").innerHTML = `<div class="empty-state">加载失败：${window.EMCMarkdown.escHtml(e.message)}</div>`;
    }
  }

  function renderChangelogModal() {
    const body = $("changelogBody");
    if (!changelogCache) return;
    $("changelogModeBtn").textContent = changelogRawMd ? "统计卡片视图" : "完整 Markdown";
    body.textContent = "";
    if (changelogRawMd) {
      const md = el("div", "md-body");
      const isEn = window.KairodenI18n && window.KairodenI18n.getLang() === "en";
      const src = isEn ? (changelogCache.markdown_en || changelogCache.markdown || "No CHANGELOG.en.md") : (changelogCache.markdown || "暂无 CHANGELOG.md");
      md.innerHTML = window.EMCMarkdown.render(src);
      bindMarkdownActions(md);
      body.appendChild(md);
      return;
    }
    const st = changelogCache.issue_stats || {};
    // Zero-server GitHub + Git remote updater bar (v0.8.1.0)
    const updBar = el("div", "upd-bar");
    const updHead = el("div", "upd-row");
    const gitMeta = el("span", "muted-text", "正在读取本地 Git 状态…");
    updHead.append(el("strong", "", `🔄 零服务器远程版本更新（当前 v${changelogCache.current_version || "0.8.1.0"}）`), gitMeta);
    const updRow = el("div", "upd-row");
    const repoInp = document.createElement("input");
    repoInp.type = "text";
    repoInp.className = "upd-repo-inp";
    repoInp.id = "updRepoInput";
    repoInp.placeholder = "GitHub 仓库（如 Patisight/Kairoden-Lab，绑定 Git remote 后自动识别）";
    const chSel = document.createElement("select");
    chSel.className = "upd-ch-sel";
    chSel.id = "updChannelSel";
    chSel.add(new Option("正式版 (Stable)", "stable"));
    chSel.add(new Option("抢先体验版 (Beta)", "beta"));
    const chkBtn = el("button", "btn-primary small", "检查远程更新");
    const applyBtn = el("button", "btn-subtle", "⬇ 一键 Git 更新");
    applyBtn.hidden = true;
    const updRes = el("div", "upd-result", "");
    const updStorage = el("div", "upd-storage");
    updStorage.hidden = true;
    updRow.append(repoInp, chSel, chkBtn, applyBtn);
    updBar.append(updHead, updRow, updRes, updStorage);
    body.appendChild(updBar);

    let lastUpdatePlan = null;
    apiGet("/api/update/status").then((us) => {
      const g = us.git || {};
      if (g.effective_repo) repoInp.value = g.effective_repo;
      if (us.channel) chSel.value = us.channel;
      if (g.is_git_repo) {
        gitMeta.textContent = `通道：${us.channel || "stable"} · Git：${g.branch || "main"} @ ${g.commit || "—"}${g.dirty ? "（有未提交修改）" : ""}`;
      } else {
        gitMeta.textContent = "当前目录尚未初始化 Git（上传 GitHub 后即可按通道精准更新）";
      }
      applyBtn.hidden = true;
      const stg = us.storage || null;
      if (stg && stg.data_dir) {
        updStorage.hidden = false;
        updStorage.textContent = "";
        const modeMap = { env: "环境变量指定", portable: "便携原地模式", "os-default": "系统标准目录" };
        const r1 = el("div", "upd-storage-row");
        r1.append(el("span", "muted-text", "程序目录："), el("code", "", stg.platform_dir || "—"), el("span", "upd-storage-pill", modeMap[stg.mode] || stg.mode || ""));
        const r2 = el("div", "upd-storage-row");
        r2.append(el("span", "muted-text", "个人数据目录（更新不覆盖）："), el("code", "", stg.data_dir));
        updStorage.append(r1, r2);
        const plugs = us.enabled_plugins || [];
        if (plugs.length) {
          const r3 = el("div", "upd-storage-row");
          r3.append(el("span", "muted-text", "已启用插件："), el("code", "", plugs.map((p) => `${p.id} v${p.version || "?"}`).join(", ")));
          updStorage.append(r3);
        }
        if (us.beta_isolation_tip) {
          const r4 = el("div", "upd-storage-row");
          r4.append(el("span", "muted-text", us.beta_isolation_tip));
          updStorage.append(r4);
        }
      }
    }).catch(() => { gitMeta.textContent = "未获取到本地 Git 状态"; });

    chSel.onchange = () => {
      lastUpdatePlan = null;
      applyBtn.hidden = true;
    };

    chkBtn.onclick = async () => {
      chkBtn.disabled = true;
      lastUpdatePlan = null;
      applyBtn.hidden = true;
      updRes.className = "upd-result";
      updRes.textContent = "正在连接 GitHub Releases API 检查最新版本…";
      try {
        const r = await apiPost("/api/update/check", { repo: repoInp.value.trim(), channel: chSel.value });
        if (!r.ok) {
          updRes.textContent = `ℹ ${r.error || "暂未能检查远程版本"}`;
        } else {
          updRes.className = `upd-result ${r.has_update ? "new" : ""}`;
          updRes.textContent = r.note + (r.release_notes ? `\n${r.release_notes.slice(0, 320)}` : "");
          if (r.has_update && r.can_git_update && r.plan && r.plan.has_update) {
            lastUpdatePlan = r.plan;
            applyBtn.hidden = false;
            applyBtn.textContent = `⬇ 安装 ${r.plan.target_tag || ("v" + r.latest_version)}`;
          }
        }
      } catch (e) { updRes.textContent = "检查失败：" + e.message; }
      finally { chkBtn.disabled = false; }
    };
    applyBtn.onclick = async () => {
      if (!lastUpdatePlan || !lastUpdatePlan.has_update) {
        updRes.textContent = "请先点击「检查远程更新」获取当前通道的可用版本计划。";
        applyBtn.hidden = true;
        return;
      }
      if (!window.confirm(`确认按 ${chSel.value} 通道精准安装目标标签 ${lastUpdatePlan.target_tag} 吗？\n个人数据与浏览器登录态均独立保留，不会被覆盖。`)) return;
      applyBtn.disabled = true;
      updRes.textContent = `正在安全切换至已校验版本 ${lastUpdatePlan.target_tag}…`;
      try {
        const r = await apiPost("/api/update/apply", { plan: lastUpdatePlan, channel: chSel.value });
        updRes.className = `upd-result ${r.updated ? "new" : ""}`;
        updRes.textContent = r.note || r.output;
        lastUpdatePlan = null;
        applyBtn.hidden = true;
        toast(r.note || "更新完成", 5000);
      } catch (e) { updRes.textContent = "更新中止：" + e.message; }
      finally { applyBtn.disabled = false; }
    };

    const kpis = el("div", "cl-kpi-grid");
    [
      { n: `v${changelogCache.current_version || "5.0.0"}`, l: "当前版本" },
      { n: String((changelogCache.versions || []).length), l: "迭代版本总数" },
      { n: String(st.total_issues || 0), l: "累计定位问题" },
      { n: String(st.open_issues || 0), l: "待实机验收" },
    ].forEach((it) => {
      const c = el("div", "cl-kpi");
      c.append(el("div", "cl-kpi-num", it.n), el("div", "cl-kpi-lbl", it.l));
      kpis.appendChild(c);
    });
    body.appendChild(kpis);

    const cats = st.by_category || [];
    if (cats.length) {
      const maxC = Math.max(1, ...cats.map((c) => c.count || 0));
      const box = el("div", "cl-cat-bars");
      box.appendChild(el("div", "work-qa-k", "各类问题累计数量"));
      cats.forEach((c) => {
        const row = el("div", "cl-cat-row");
        const track = el("div", "cl-bar-track");
        const fill = el("div", "cl-bar-fill");
        fill.style.width = `${Math.round(((c.count || 0) / maxC) * 100)}%`;
        track.appendChild(fill);
        row.append(el("span", "", c.category), track, el("span", "muted-text", `${c.count} 项`));
        box.appendChild(row);
      });
      body.appendChild(box);
    }

    (changelogCache.versions || []).forEach((v) => {
      const card = el("div", "cl-ver-card");
      const head = el("div", "cl-ver-head");
      head.append(el("span", "cl-ver-tag", `${v.version} · ${v.title}`), el("span", "muted-text", `${v.date} · 修复 ${v.issues_fixed || 0} 项`));
      card.appendChild(head);
      if (v.user_request) card.appendChild(el("div", "cl-ver-meta", `用户需求：${v.user_request}`));
      if (v.previous_issues) card.appendChild(el("div", "cl-ver-meta", `此前问题：${v.previous_issues}`));
      if (v.management_and_optimization) card.appendChild(el("div", "cl-ver-meta", `管理与优化：${v.management_and_optimization}`));
      if (v.summary) card.appendChild(el("div", "muted-text", v.summary));
      const ul = el("ul", "cl-ver-list");
      (v.highlights || []).forEach((h) => ul.appendChild(el("li", "", h)));
      card.appendChild(ul);
      body.appendChild(card);
    });
  }

  $("versionBtn").onclick = openChangelogModal;
  $("cfgChangelogBtn").onclick = openChangelogModal;
  $("changelogModeBtn").onclick = () => { changelogRawMd = !changelogRawMd; renderChangelogModal(); };

  $("cleanupLogsBtn").onclick = async () => {
    try {
      const r = await apiPost("/api/dispatch/cleanup_logs", {});
      toast(`已清理：删除 ${r.removed_files} 个旧文件、截断 ${r.truncated_files} 个日志，释放 ${r.freed_mb} MB`);
      fetchState();
    } catch (e) { toast("清理失败：" + e.message); }
  };

  // --- Kanban (QA-03 drift badge, QA-10 clickable artifact buttons, QA-12 zoning & archive) ---
  document.querySelectorAll("#boardFilters .filter-chip").forEach((c) => {
    c.onclick = () => {
      document.querySelectorAll("#boardFilters .filter-chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      boardFilter = c.dataset.bf || "active";
      $("kanbanGrid").dataset.sig = "";
      if (state) renderKanban(state);
    };
  });

  function renderKanban(d) {
    const allTasks = (d.tasks && d.tasks.tasks) || [];
    let tasks = allTasks;
    if (boardFilter === "active") tasks = allTasks.filter((t) => !t.archived);
    else if (boardFilter === "waiting_pi") tasks = allTasks.filter((t) => !t.archived && (t.owner === "user" || t.status === "blocked"));
    else if (boardFilter === "drifted") tasks = allTasks.filter((t) => t.artifact_drifted);
    const sig = JSON.stringify([boardFilter, tasks, d.projects.map((p) => [p.id, p.verdict]), d.members.map((m) => m.name)]);
    if ($("kanbanGrid").dataset.sig === sig) return;
    $("kanbanGrid").dataset.sig = sig;
    const arcCnt = allTasks.filter((t) => t.archived).length;
    const driftCnt = allTasks.filter((t) => t.artifact_drifted).length;
    $("boardStats").textContent = `显示 ${tasks.length} / 共 ${allTasks.length} 个任务` + (arcCnt ? ` · 已归档 ${arcCnt}` : "") + (driftCnt ? ` · 文件变更 ${driftCnt}` : "");
    const grid = $("kanbanGrid");
    grid.textContent = "";
    const pid = activeProjectId;
    [
      { key: "todo", label: "待办" },
      { key: "in_progress", label: "进行中" },
      { key: "review", label: "待评审" },
      { key: "blocked", label: "阻塞" },
      { key: "done", label: "已完成" },
    ].forEach((col) => {
      const box = el("div", "kb-col");
      const items = tasks.filter((t) => t.status === col.key || (col.key === "todo" && t.status === "backlog"));
      const head = el("div", "kb-head");
      head.append(el("span", "", col.label), el("span", "muted-text", String(items.length)));
      const body = el("div", "kb-body");
      items.forEach((t) => {
        const card = el("div", `kb-card ${t.artifact_drifted ? "drifted" : ""} ${t.archived ? "archived" : ""}`);
        const meta = el("div", "kb-card-meta");
        meta.append(el("span", "", `${t.id} · ${t.priority}${t.version_tag ? " · " + t.version_tag : ""}`), el("span", "", displayName(t.owner)));
        card.append(meta, el("div", "kb-card-title", t.title));
        if (t.artifact_drifted) {
          const df = (t.drifted_files || []).map((x) => x.path.split("/").pop()).join("、");
          card.appendChild(el("span", "st st-stalled", `⚠ 文件已变更需复核：${df || "产物变动"}`));
        }
        if (t.summary) card.appendChild(el("div", "kb-card-sum", t.summary));
        // QA-10: Direct clickable artifact preview/download buttons right on the task card!
        if (t.artifact_list && t.artifact_list.length) {
          const fRow = el("div", "kb-files");
          t.artifact_list.slice(0, 4).forEach((fp) => {
            const fname = fp.split("/").pop() || fp;
            const fb = el("button", "kb-file-btn", `${fp.endsWith(".pdf") ? "📕" : (fp.endsWith(".zip") ? "📦" : "📄")} ${fname}`);
            fb.title = fp;
            fb.onclick = () => openFilePreview(fp);
            fRow.appendChild(fb);
          });
          card.appendChild(fRow);
        }
        const acts = el("div", "kb-actions");
        if (t.status !== "done") {
          const doneBtn = el("button", "mini-btn", "通过");
          doneBtn.onclick = async () => {
            try { await apiPost("/api/task_status", { project_id: pid, task_id: t.id, status: "done" }); fetchState(); }
            catch (e) { toast(e.message, 4800); }
          };
          acts.appendChild(doneBtn);
        }
        if (t.status === "review" || t.status === "done") {
          const redoBtn = el("button", "mini-btn", t.artifact_drifted ? "重开核查" : "退修");
          redoBtn.onclick = async () => {
            const reason = window.prompt(`退回 ${t.id} 的修改/复核意见：`, t.artifact_drifted ? "磁盘产物已变更，请重新核验一致性" : "请补充细节后重新提交");
            if (!reason) return;
            await apiPost("/api/task_status", { project_id: pid, task_id: t.id, status: "todo", wake: true, reason });
            toast(`已退回并唤醒 ${displayName(t.owner)}`);
            fetchState();
          };
          acts.appendChild(redoBtn);
        }
        if (!d.active_project.parent_id) {
          const linked = d.projects.filter((p) => p.parent_id === pid && p.source_task === t.id).at(-1);
          if (linked || t.status === "done" || t.status === "review") {
            const audit = el("button", "mini-btn", linked ? "独审 · " + (linked.verdict || "待回传") : "发起独审");
            audit.onclick = () => linked ? switchRoom(linked.id) : showReview(t.id, true);
            acts.appendChild(audit);
          }
          if (linked?.verdict) {
            const again = el("button", "mini-btn", "新一轮复审");
            again.onclick = () => showReview(t.id, true);
            acts.appendChild(again);
          }
        }
        const arcBtn = el("button", "mini-btn", t.archived ? "恢复显示" : "归档");
        arcBtn.onclick = async () => {
          await apiPost("/api/task_archive", { project_id: pid, task_id: t.id, archived: !t.archived });
          toast(t.archived ? `已恢复 ${t.id}` : `已归档 ${t.id}（仍可在「全部」找回）`);
          fetchState();
        };
        const stTaskBtn = el("button", "mini-btn st-ask-btn", "✨ 问");
        stTaskBtn.title = "私下问管家这条任务做到哪了、有何遗漏或漂移";
        stTaskBtn.onclick = () => askStewardAbout("task", t.id, `请用人话帮我看一下任务 ${t.id}「${t.title}」的当前状态、是否存在遗漏或文件漂移，以及我下一步该做什么。`);
        acts.append(arcBtn, stTaskBtn);
        card.appendChild(acts);
        body.appendChild(card);
      });
      box.append(head, body);
      grid.appendChild(box);
    });
  }

  // --- Memory & Shared Critical Playbook ---
  function applyMemSubTab(tab) {
    memSubTab = tab === "playbook" ? "playbook" : "docs";
    document.querySelectorAll(".seg-tab").forEach((b) => b.classList.toggle("active", b.dataset.mtab === memSubTab));
    $("memDocsPane").hidden = memSubTab !== "docs";
    $("memPlaybookPane").hidden = memSubTab !== "playbook";
    $("memSubnavHint").textContent = memSubTab === "playbook"
      ? "跨项目共享精炼方法论与批判边界 · 旧版自动归档不污染日常记忆"
      : "具体群聊、工作记录与会话严格按群隔离";
    if (memSubTab === "playbook") loadPlaybook();
    else if (state) { renderMemoryMeta(state); loadMemoryDoc(selectedMemKey); }
  }
  if ($("memTabDocs")) $("memTabDocs").onclick = () => applyMemSubTab("docs");
  if ($("memTabPlaybook")) $("memTabPlaybook").onclick = () => applyMemSubTab("playbook");

  async function loadPlaybook() {
    try {
      const incArc = $("pbShowArchiveChk")?.checked ? "1" : "0";
      const q = encodeURIComponent(($("pbSearch")?.value || "").trim());
      const tr = pbTrackFilter === "pending" ? "" : pbTrackFilter;
      const st = pbTrackFilter === "pending" ? "pending" : "";
      pbCache = await apiGet(`/api/playbook?track=${encodeURIComponent(tr)}&status=${encodeURIComponent(st)}&include_archive=${incArc}&q=${q}`);
      renderPlaybook();
    } catch (e) {
      if ($("pbGrid")) $("pbGrid").innerHTML = `<div class="empty-state">加载共享方法论失败：${window.EMCMarkdown.escHtml(e.message)}</div>`;
    }
  }

  function renderPlaybook() {
    if (!pbCache || !$("pbGrid")) return;
    const st = pbCache.stats || {};
    const byT = st.active_by_track || {};
    const maxT = st.max_per_track || 15;
    $("pbBudgetText").textContent = `活跃容量：科研 ${byT.research || 0}/${maxT} · 审核 ${byT.review || 0}/${maxT} · 通用 ${byT.common || 0}/${maxT} · 待审提议 ${st.pending_count || 0} · 已归档 ${st.archived_count || 0}`;
    if ($("pbPendingCountBadge")) {
      $("pbPendingCountBadge").hidden = !(st.pending_count > 0);
      $("pbPendingCountBadge").textContent = String(st.pending_count || 0);
    }
    const grid = $("pbGrid");
    grid.textContent = "";
    const items = pbCache.items || [];
    if (!items.length) {
      grid.appendChild(el("div", "empty-state", pbTrackFilter === "pending" ? "暂无待审方法论提议。" : "当前筛选下无方法论卡片，可点击右上角「+ 提炼经验」。"));
    } else {
      const trLbl = { common: "通用", research: "科研", review: "审核" };
      items.forEach((it) => {
        const card = el("div", `pb-card ${it.status}`);
        const head = el("div", "pb-card-head");
        head.append(
          el("span", `pb-track ${it.track}`, trLbl[it.track] || it.track),
          el("span", "chip", `#${it.id} · v${it.version}`),
          el("span", "muted-text", `证据 ${it.evidence_count}`),
        );
        if (it.status === "pending") head.appendChild(el("span", "st st-review", "待审提议"));
        if (it.status === "archived") head.appendChild(el("span", "st st-disabled", "已归档"));
        card.append(head, el("div", "pb-title", it.title), el("div", "pb-rule", it.rule));
        if (it.when_to_question) {
          card.appendChild(el("div", "pb-crit", `批判边界 / 反例：${it.when_to_question}`));
        }
        // QA-15: Show provenance & side-by-side comparison against related active rules for pending candidates
        if (it.status === "pending" && it.related_active && it.related_active.length) {
          const relBox = el("div", "pb-related-box");
          relBox.appendChild(el("div", "", `相近现行规则对照（批准前请核对是否应合并更新）：`));
          it.related_active.forEach((ra) => {
            relBox.appendChild(el("div", "muted-text", `• #${ra.id}「${ra.title}」（重词：${(ra.overlap || []).join("、")}）— ${ra.rule}`));
          });
          card.appendChild(relBox);
        }
        const foot = el("div", "pb-foot");
        const srcTxt = [it.created_by, it.source_ref, it.tags].filter(Boolean).join(" · ");
        foot.appendChild(el("span", "muted-text", `来源：${srcTxt || "—"}`));
        const acts = el("div", "kb-actions");
        const askPbBtn = el("button", "mini-btn st-ask-btn", "✨ 问管家");
        askPbBtn.title = "私下让管家说人话解读这条方法论，并对比现行规则给合并/通过建议";
        askPbBtn.onclick = () => {
          const prompt = it.status === "pending"
            ? `请用人话帮我解读待审方法论 #${it.id}「${it.title}」，对比相近现行旧规则讲清区别，告诉我应该直接通过、合并进哪条旧规则，还是归档，并给出可直接点击批准的提案卡。`
            : `请用人话帮我评估现行方法论 #${it.id}「${it.title}」：它管的核心问题是什么、跟其他现行规则有没有重叠可以精炼？`;
          askStewardAbout("playbook", String(it.id), prompt);
        };
        acts.appendChild(askPbBtn);
        if (it.status === "pending") {
          const ap = el("button", "mini-btn accent", "通过并启用");
          ap.onclick = async () => {
            try { await apiPost("/api/playbook", { action: "approve", id: it.id }); toast("已启用该共享方法论（将注入对应赛道提示）"); loadPlaybook(); fetchState(); }
            catch (e) { toast(e.message); }
          };
          acts.appendChild(ap);
        } else if (it.status === "active") {
          const wd = el("button", "mini-btn", "撤回待审");
          wd.onclick = async () => {
            try { await apiPost("/api/playbook", { action: "withdraw", id: it.id }); toast("已撤回为待审，不再注入日常提示"); loadPlaybook(); fetchState(); }
            catch (e) { toast(e.message); }
          };
          acts.appendChild(wd);
        }
        const ed = el("button", "mini-btn", "编辑");
        ed.onclick = () => openPlaybookModal(it);
        acts.appendChild(ed);
        if (it.status === "archived") {
          const re = el("button", "mini-btn accent", "恢复");
          re.onclick = async () => {
            try { await apiPost("/api/playbook", { action: "restore", id: it.id }); toast("已从归档恢复"); loadPlaybook(); fetchState(); }
            catch (e) { toast(e.message); }
          };
          acts.appendChild(re);
        } else {
          const ar = el("button", "mini-btn danger", "归档");
          ar.onclick = async () => {
            try { await apiPost("/api/playbook", { action: "archive", id: it.id }); toast("已移入历史归档（不再注入日常提示词）"); loadPlaybook(); fetchState(); }
            catch (e) { toast(e.message); }
          };
          acts.appendChild(ar);
        }
        foot.appendChild(acts);
        card.appendChild(foot);
        grid.appendChild(card);
      });
    }

    const showHist = !!$("pbShowArchiveChk")?.checked;
    const hWrap = $("pbHistoryWrap");
    const hList = $("pbHistoryList");
    hWrap.hidden = !showHist;
    if (showHist && hList) {
      hList.textContent = "";
      const hist = pbCache.history || [];
      if (!hist.length) hList.appendChild(el("div", "muted-text", "暂无历史修订快照。"));
      else hist.forEach((h) => {
        const row = el("div", "pb-hist-row");
        row.append(
          el("span", "chip", `#${h.item_id} v${h.version}`),
          el("strong", "", h.title),
          el("span", "muted-text", h.reason || "历史版本"),
          el("span", "muted-text", `${h.created_at.slice(0, 16)} · ${h.changed_by}`),
        );
        hList.appendChild(row);
      });
    }
  }

  function openPlaybookModal(item = null) {
    editingPlaybookId = item ? item.id : 0;
    $("pbModalTitle").textContent = item ? `编辑方法论 #${item.id}（旧版自动归档）` : "提炼共享方法论";
    $("pbTrack").value = item ? item.track : "research";
    $("pbTags").value = item ? (item.tags || "") : "";
    $("pbTitle").value = item ? item.title : "";
    $("pbRule").value = item ? item.rule : "";
    $("pbQuestion").value = item ? (item.when_to_question || "") : "";
    $("pbReason").value = "";
    $("pbReasonWrap").hidden = !item;
    $("pbSaveBtn").textContent = item ? "保存新版本" : "保存并启用";
    $("playbookModal").classList.add("open");
  }
  if ($("pbAddBtn")) $("pbAddBtn").onclick = () => openPlaybookModal(null);
  if ($("pbStewardAuditBtn")) {
    $("pbStewardAuditBtn").onclick = () => askStewardAbout(
      "playbook_consolidate",
      "all",
      "请帮我逐条用人话对比当前待审方法论与现行规则的区别，看看哪些可以直接通过、哪些应该合并进已有规则瘦身，并给出可一键批准的提案卡。"
    );
  }
  if ($("pbSaveBtn")) $("pbSaveBtn").onclick = async () => {
    try {
      await apiPost("/api/playbook", {
        action: editingPlaybookId ? "update" : "create",
        id: editingPlaybookId,
        track: $("pbTrack").value,
        tags: $("pbTags").value.trim(),
        title: $("pbTitle").value.trim(),
        rule: $("pbRule").value.trim(),
        when_to_question: $("pbQuestion").value.trim(),
        reason: $("pbReason").value.trim(),
        status: "active",
      });
      $("playbookModal").classList.remove("open");
      toast(editingPlaybookId ? "已更新，旧版已自动移入归档" : "已新增共享方法论");
      loadPlaybook();
      fetchState();
    } catch (e) { toast(e.message, 4500); }
  };
  document.querySelectorAll("#pbTrackFilters .filter-chip").forEach((c) => {
    c.onclick = () => {
      document.querySelectorAll("#pbTrackFilters .filter-chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      pbTrackFilter = c.dataset.pt || "all";
      loadPlaybook();
    };
  });
  if ($("pbSearch")) $("pbSearch").oninput = () => loadPlaybook();
  if ($("pbShowArchiveChk")) $("pbShowArchiveChk").onchange = () => loadPlaybook();

  function renderMemoryMeta(d) {
    const tabs = $("memoryDocTabs");
    tabs.textContent = "";
    const docs = d.memory_docs || [];
    if (docs.length && !docs.some((x) => x.key === selectedMemKey)) selectedMemKey = docs[0].key;
    docs.forEach((doc) => {
      const btn = el("button", `mem-tab ${selectedMemKey === doc.key ? "active" : ""}`, doc.label);
      btn.onclick = () => { selectedMemKey = doc.key; renderMemoryMeta(state); loadMemoryDoc(doc.key); };
      tabs.appendChild(btn);
    });
    const lBox = $("memoryLocks");
    lBox.textContent = "";
    const locks = (d.locks && d.locks.locks) || [];
    if (!locks.length) lBox.textContent = "无活动锁";
    else locks.forEach((lk) => {
      const row = el("div", "insp-job");
      row.appendChild(el("div", "", lk.rel_path));
      const b = el("button", "mini-btn danger", "强制释放");
      b.onclick = async () => { await apiPost("/api/lock/release", { project_id: activeProjectId, rel_path: lk.rel_path }); toast("已释放锁"); fetchState(); };
      row.appendChild(b);
      lBox.appendChild(row);
    });
  }

  async function loadMemoryDoc(key) {
    try {
      const d = await apiGet(`/api/memory?project_id=${encodeURIComponent(activeProjectId)}&doc=${encodeURIComponent(key)}`);
      $("memDocTitle").textContent = d.label;
      $("memDocPath").textContent = d.path;
      $("memEditor").value = d.content;
      $("memPreview").innerHTML = window.EMCMarkdown.render(d.content);
      bindMarkdownActions($("memPreview"));
    } catch (e) { toast("读取文档失败：" + e.message); }
  }
  $("memPreviewToggle").onclick = () => {
    memPreviewMode = !memPreviewMode;
    $("memEditor").hidden = memPreviewMode;
    $("memPreview").hidden = !memPreviewMode;
    $("memPreviewToggle").textContent = memPreviewMode ? "编辑" : "预览";
    if (memPreviewMode) {
      $("memPreview").innerHTML = window.EMCMarkdown.render($("memEditor").value);
      bindMarkdownActions($("memPreview"));
    }
  };
  $("memSaveBtn").onclick = async () => {
    try {
      await apiPost("/api/memory", { project_id: activeProjectId, key: selectedMemKey, content: $("memEditor").value });
      toast("已保存共享记忆文档");
      $("memPreview").innerHTML = window.EMCMarkdown.render($("memEditor").value);
    } catch (e) { toast("保存失败：" + e.message); }
  };

  // --- Members & Settings Center ---
  function renderSettingsView(d) {
    const grid = $("memberCardsGrid");
    grid.textContent = "";
    const disp = d.dispatch;
    const pid = d.active_project ? d.active_project.id : "";

    (d.directory || d.members || []).forEach((m) => {
      const otherRoom = !d.members.some(x=>x.id===m.id);
      const stInfo = (disp && disp.member_states && disp.member_states[m.id]) || { state: "missing", available: false, session_id: "" };
      const pb = permBadgeInfo(m);
      const card = el("div", `member-card ${m.enabled ? "" : "disabled"}`);
      const head = el("div", "mc-head");
      const av = el("div", "mc-av", m.avatar_text || m.name.slice(0, 2).toUpperCase());
      av.style.background = m.avatar_color || "#3b82f6";
      const info = el("div", "mc-info");
      const nmRow = el("div", "mc-name");
      nmRow.append(document.createTextNode(m.name), el("span", `perm-badge ${pb.cls}`, pb.text));
      if (!m.enabled) nmRow.appendChild(el("span", "st st-disabled", "已停用"));
      info.append(nmRow, el("div", "mc-sub", `@${m.id} · ${ENGINE_LABEL[m.engine] || m.engine} · ${m.role_tag || "通用协作"}`));
      head.append(av, info, el("span", `st st-${stInfo.state}`, otherRoom ? "其他群" : ST_LABEL[stInfo.state] || stInfo.state));
      card.appendChild(head);

      const meta = el("div", "mc-meta");
      const addMeta = (k, v) => {
        const r = el("div", "mc-meta-row");
        r.append(el("span", "", k), el("span", "", v));
        meta.appendChild(r);
      };
      addMeta("群组", m.room==="review" ? "独立审核" : "科研协作");
      addMeta("模型", memberModelSummary(m));
      if (stInfo.config_source) addMeta("配置来源", stInfo.config_source);
      if (stInfo.compat_warning) addMeta("兼容告警", stInfo.compat_warning);
      else if (disp?.model_catalog?.[m.engine]?.warning) addMeta("配置提醒", disp.model_catalog[m.engine].warning);
      if (m.role_duty) addMeta("职责", m.role_duty);
      addMeta("风格", ((disp && disp.persona_presets && disp.persona_presets[m.persona_preset]) || {}).name || m.persona_preset);
      // QA-13: Separated context window vs turn usage display
      let sessTxt = m.fresh_session ? "每次新建" : "待启动";
      if (stInfo.session_id) {
        const ctxStr = stInfo.context_tokens && stInfo.context_window
          ? ` · 上下文 ${fmtCtxTok(stInfo.context_tokens)}/${fmtCtxTok(stInfo.context_window)}${stInfo.context_suspect ? " ⚠口径待查" : ""}`
          : " · 窗口占比未知";
        sessTxt = `${stInfo.session_id.slice(0, 12)}…${ctxStr}`;
      }
      addMeta("当前会话", sessTxt);
      if (stInfo.turn_usage && (stInfo.turn_usage.input || stInfo.turn_usage.output)) {
        const parts = [`入 ${fmtCtxTok(stInfo.turn_usage.input)}`];
        if (stInfo.turn_usage.cached > 0) parts.push(`缓 ${fmtCtxTok(stInfo.turn_usage.cached)}`);
        parts.push(`出 ${fmtCtxTok(stInfo.turn_usage.output)}`);
        addMeta("末轮用量", parts.join(" / "));
      }
      if (stInfo.last_job_status) {
        addMeta("实任务结果", `${ST_LABEL[stInfo.last_job_status] || stInfo.last_job_status}${stInfo.last_job_finished_at ? " (" + stInfo.last_job_finished_at.slice(5, 16) + ")" : ""}`);
      }
      if (stInfo.health_note) addMeta("健康状态", stInfo.health_note);
      card.appendChild(meta);

      const acts = el("div", "mc-actions");
      const editBtn = el("button", "mini-btn accent", "编辑");
      editBtn.onclick = () => openMemberModal(m, false);
      const cloneBtn = el("button", "mini-btn", "克隆");
      cloneBtn.title = "同引擎快速复制出另一个命名成员（可换不同模型）";
      cloneBtn.onclick = () => openMemberModal(m, true);
      const testBtn = el("button", "mini-btn", "测试");
      testBtn.onclick = async () => {
        testBtn.disabled = true;
        toast(`正在测试 ${m.name} 连通性…`, 5000);
        try {
          const r = await apiPost("/api/dispatch/ping", { project_id: pid, member_id: m.id });
          const x = r[m.id];
          toast(`${m.name}: ${x && x.ok ? `在线 (${x.duration_sec}s)` : "失败: " + (x?.error || "无响应")}`, 5000);
        } catch (e) { toast(e.message); }
        finally { testBtn.disabled = false; }
      };
      const compactBtn = el("button", `mini-btn ${stInfo.context_warn ? "accent" : ""}`, "压缩换新");
      compactBtn.title = "保存交接摘要并重置该成员超长会话，大幅省 Token";
      compactBtn.onclick = async () => {
        await apiPost("/api/dispatch/compact_session", { project_id: pid, member_id: m.id });
        toast(`已保存交接摘要并为 ${m.name} 开启新会话`);
        fetchState();
      };
      const hBtn = el("button", "mini-btn", (m.health_state || "ok") === "ok" ? "暂离" : "恢复");
      hBtn.onclick = async () => {
        const nextH = (m.health_state || "ok") === "ok" ? "paused" : "ok";
        await apiPost("/api/members/health", { member_id: m.id, health_state: nextH, note: nextH === "paused" ? "PI 手动暂离" : "" });
        toast(`${m.name} 已${nextH === "paused" ? "设为暂离（自动跳过派单）" : "恢复在岗"}`);
        fetchState();
      };
      const resetBtn = el("button", "mini-btn", "新会话");
      resetBtn.onclick = async () => {
        await apiPost("/api/dispatch/reset_session", { project_id: pid, member_id: m.id });
        toast(`已重置 ${m.name} 在本项目的会话`);
        fetchState();
      };
      const termBtn = el("button", "mini-btn", "终端");
      termBtn.onclick = async () => {
        try { await apiPost("/api/dispatch/open_terminal", { project_id: pid, member_id: m.id }); toast(`已打开 ${m.name} 终端`); }
        catch (e) { toast(e.message); }
      };
      const togBtn = el("button", "mini-btn", m.enabled ? "停用" : "启用");
      togBtn.onclick = async () => {
        await apiPost("/api/members", { id: m.id, name: m.name, engine: m.engine, enabled: !m.enabled });
        toast(`${m.name} 已${m.enabled ? "停用" : "启用"}`);
        fetchState();
      };
      const delBtn = el("button", "mini-btn danger", "删除");
      delBtn.onclick = async () => {
        if (!window.confirm(`确认删除成员「${m.name}」吗？（若已有历史消息/任务，会自动改为停用保留记录）`)) return;
        const r = await apiPost("/api/members/delete", { id: m.id });
        toast(r.detail || `已删除 ${m.name}`);
        fetchState();
      };
      acts.append(editBtn, cloneBtn, togBtn, hBtn);
      if (!otherRoom) {
        acts.append(testBtn,compactBtn);
        if (!m.fresh_session) acts.appendChild(resetBtn);
        if (m.engine !== "dsh") acts.appendChild(termBtn);
      }
      acts.appendChild(delBtn);
      card.appendChild(acts);
      grid.appendChild(card);
    });

    // Universal Cross-Platform Engine Discovery & Custom Path Overrides (v0.8.1.0)
    const engGrid = $("engineProbeGrid");
    if (engGrid && disp) {
      engGrid.textContent = "";
      const probeMap = disp.engine_probe || disp.probe || {};
      const customPaths = (disp.config && disp.config.engine_paths) || {};
      const engineOrder = [
        { id: "antigravity", name: "Antigravity (agy)", ph: "自动探测，或填入 agy 可执行文件完整路径" },
        { id: "codex", name: "Codex (OpenAI)", ph: "自动探测，或填入 codex 可执行文件完整路径" },
        { id: "dsh", name: "DeepSeek Harness (dsh)", ph: "自动探测，或填入 dsh / dsh.cmd 路径" },
        { id: "opencode", name: "OpenCode (opencode)", ph: "自动探测，或填入 opencode 可执行文件路径" },
        { id: "zcode", name: "ZCode (zcode.cjs / zcode)", ph: "自动探测，或填入 zcode.cjs / zcode 路径" },
        { id: "browser", name: "共享研究浏览器 (Chrome/Edge)", ph: "自动探测，或填入 chrome / msedge 路径" },
      ];
      engineOrder.forEach((eg) => {
        const pInfo = eg.id === "browser" ? null : (probeMap[eg.id] || {});
        const ok = eg.id === "browser" ? true : !!pInfo.available;
        const card = el("div", `eng-probe-card ${ok ? "ok" : ""} ${eg.full ? "full" : ""}`);
        const hd = el("div", "eng-probe-head");
        const left = el("strong", "", eg.name);
        const right = el("div", "pi-summary-actions");
        if (eg.id !== "browser") {
          right.appendChild(el("span", `st ${ok ? "st-done" : "st-disabled"}`, ok ? "已就绪" : "未检测到"));
          if (ok) {
            const addB = el("button", "mini-btn accent", "+ 建成员");
            addB.onclick = () => {
              openMemberModal(null, false);
              $("mmEngine").value = eg.id;
              $("mmName").value = ENGINE_LABEL[eg.id] || eg.id;
              syncMemberEngineFields();
            };
            right.appendChild(addB);
          }
        } else {
          right.appendChild(el("span", "chip", "跨平台自动识别"));
        }
        hd.append(left, right);
        card.appendChild(hd);
        if (eg.id !== "browser") {
          const detTxt = ok
            ? `${pInfo.version ? pInfo.version + " · " : ""}${pInfo.path || ""}`
            : (pInfo.reason || "本机未检测到（如已装在自定义目录请在下方填入路径）");
          card.appendChild(el("div", "eng-probe-path", detTxt));
        }
        const inp = document.createElement("input");
        inp.type = "text";
        inp.className = "eng-probe-input";
        inp.dataset.engPath = eg.id;
        inp.placeholder = eg.ph;
        inp.value = customPaths[eg.id] || "";
        card.appendChild(inp);
        engGrid.appendChild(card);
      });
    }

    // Global Config
    const gg = $("globalCfgGrid");
    gg.textContent = "";
    if (!disp) return;
    const cfg = disp.config || {};
    const addNum = (label, id, val) => {
      const f = el("label", "field");
      f.appendChild(el("span", "", label));
      const inp = document.createElement("input");
      inp.type = "number"; inp.id = id; inp.value = String(val ?? "");
      inp.oninput = () => { globalDirty = true; };
      f.appendChild(inp);
      gg.appendChild(f);
    };
    addNum("最大连续协作跳数", "gc_max_hops", cfg.max_hops);
    addNum("单轮最大自动任务数", "gc_max_jobs", cfg.max_jobs_per_round);
    addNum("单次总超时（秒）", "gc_timeout", cfg.default_timeout_sec);
    addNum("疑似卡住提醒阈值（静默秒）", "gc_stall_warn", cfg.stall_warn_sec || 120);
    addNum("静默卡死自动终止（秒）", "gc_stall_timeout", cfg.stall_timeout_sec || 480);
    addNum("最多保留日志文件数", "gc_log_files", cfg.max_log_files);
    addNum("日志总容量上限（MB）", "gc_log_mb", cfg.max_log_total_mb);
    addNum("单条日志截断上限（KB）", "gc_log_kb", cfg.max_single_log_kb);
    addNum("上下文预警阈值（Token）", "gc_ctx_warn", cfg.context_warn_tokens || 2000000);
    const addChk = (label, id, val) => {
      const l = el("label", "field field-check");
      const c = document.createElement("input");
      c.type = "checkbox"; c.id = id; c.checked = !!val;
      c.onchange = () => { globalDirty = true; };
      l.append(c, el("span", "", label));
      gg.appendChild(l);
    };
    addChk("发布新阶段任务时自动重置全员会话", "gc_reset_mission", cfg.reset_sessions_on_new_mission);
    addChk("多人 @ 含 Lead 时先由 Lead 汇总防抢答", "gc_prefer_lead", cfg.prefer_lead_on_multi !== false);
    loadPluginsPanel();
  }

  let _pluginsLoading = false;
  async function loadPluginsPanel() {
    const listEl = $("pluginList");
    if (!listEl || _pluginsLoading) return;
    _pluginsLoading = true;
    try {
      const r = await apiGet("/api/plugins");
      const items = r.plugins || [];
      listEl.textContent = "";
      if (!items.length) {
        const empty = el("div", "muted-text", "暂未安装外部插件。填入插件目录路径即可按需接入（未启用时不占用任何资源）。");
        empty.style.gridColumn = "1 / -1";
        listEl.appendChild(empty);
        return;
      }
      items.forEach((p) => {
        const card = el("div", `eng-probe-card ${p.enabled && p.valid ? "ok" : ""}`);
        card.style.gridColumn = "1 / -1";
        const hd = el("div", "eng-probe-head");
        const title = el("strong", "", `${p.name_zh || p.name}${p.version ? " v" + p.version : ""}`);
        const acts = el("div", "pi-summary-actions");
        acts.appendChild(el("span", `st ${p.enabled ? "st-done" : "st-disabled"}`, p.enabled ? "已启用" : "已停用"));
        if (p.manifest_changed) acts.appendChild(el("span", "st st-review", "清单已变更·待确认"));
        if (p.has_ui) {
          if (p.ui_running && p.ui_url) {
            if (p.enabled) {
              const openB = el("button", "mini-btn accent", "打开界面");
              openB.onclick = () => window.open(p.ui_url, "_blank", "noopener");
              acts.appendChild(openB);
            }
            const stopB = el("button", "mini-btn", "停止界面");
            stopB.onclick = async () => {
              await apiPost("/api/plugins/stop_ui", { id: p.id });
              toast("已发送插件界面停止信号");
              setTimeout(loadPluginsPanel, 500);
            };
            acts.appendChild(stopB);
          } else if (p.enabled) {
            const runB = el("button", "mini-btn accent", "启动界面");
            runB.onclick = async () => {
              try {
                const confirmChg = p.manifest_changed
                  ? window.confirm(`插件「${p.name}」清单或命令已变更，确认信任新变更并启动吗？`)
                  : false;
                if (p.manifest_changed && !confirmChg) return;
                const sr = await apiPost("/api/plugins/start_ui", { id: p.id, confirm_changes: confirmChg });
                toast("插件界面已启动");
                setTimeout(() => {
                  loadPluginsPanel();
                  if (sr.ui_url) window.open(sr.ui_url, "_blank", "noopener");
                }, 900);
              } catch (e) { toast("启动失败：" + e.message); }
            };
            acts.appendChild(runB);
          }
        }
        const togB = el("button", "mini-btn", p.enabled ? "停用" : "启用");
        togB.onclick = async () => {
          try {
            let confirmChg = false;
            if (!p.enabled && p.manifest_changed) {
              confirmChg = window.confirm(`插件「${p.name}」清单或命令已变更，确认信任并启用吗？`);
              if (!confirmChg) return;
            }
            await apiPost("/api/plugins/toggle", { id: p.id, enabled: !p.enabled, confirm_changes: confirmChg });
            toast(p.enabled ? "已停用插件" : "已启用插件（MCP 工具已同步）");
            loadPluginsPanel();
          } catch (e) { toast(e.message); }
        };
        const delB = el("button", "mini-btn danger", "移除");
        delB.onclick = async () => {
          if (!window.confirm(`确定移除插件登记「${p.name}」吗？（不会删除插件目录源码）`)) return;
          try {
            await apiPost("/api/plugins/remove", { id: p.id });
            toast("已移除插件登记");
            loadPluginsPanel();
          } catch (e) { toast(e.message); }
        };
        acts.append(togB, delB);
        hd.append(title, acts);
        const desc = el("div", "muted-text", p.valid ? (p.description || p.path) : `清单异常：${p.error}`);
        const toolsRow = el("div", "muted-text", `路径：${p.path} · MCP 工具 (${(p.tools || []).length})：${(p.tools || []).slice(0, 6).join(", ")}${(p.tools || []).length > 6 ? "…" : ""}`);
        card.append(hd, desc, toolsRow);
        if (p.last_error) {
          const errRow = el("div", "muted-text", `最近错误：${p.last_error}`);
          errRow.style.color = "var(--red, #ef4444)";
          card.append(errRow);
        }
        listEl.appendChild(card);
      });
    } catch {
      listEl.textContent = "加载插件列表失败";
    } finally {
      _pluginsLoading = false;
    }
  }
  if ($("pluginRefreshBtn")) $("pluginRefreshBtn").onclick = () => loadPluginsPanel();
  if ($("pluginAddBtn")) {
    $("pluginAddBtn").onclick = async () => {
      const val = ($("pluginPathInp").value || "").trim();
      if (!val) { toast("请先填入插件本地目录路径"); return; }
      try {
        const r = await apiPost("/api/plugins/register", { path: val, enabled: true });
        $("pluginPathInp").value = "";
        toast(`已添加插件：${r.plugin?.name || val}`);
        loadPluginsPanel();
      } catch (e) { toast("添加失败：" + e.message); }
    };
  }

  if ($("engReprobeBtn")) {
    $("engReprobeBtn").onclick = async () => {
      try {
        await apiPost("/api/dispatch/probe", {});
        toast("已完成本机全部 Agent 引擎重扫");
        fetchState();
      } catch (e) { toast(e.message); }
    };
  }
  if ($("engSavePathsBtn")) {
    $("engSavePathsBtn").onclick = async () => {
      const map = {};
      document.querySelectorAll("#engineProbeGrid [data-eng-path]").forEach((inp) => {
        const k = inp.dataset.engPath;
        const v = (inp.value || "").trim();
        if (k && v) map[k] = v;
      });
      try {
        await apiPost("/api/engines/paths", { engine_paths: map });
        toast("已保存自定义路径并重新检测全部引擎");
        fetchState();
      } catch (e) { toast("保存失败：" + e.message); }
    };
  }

  $("saveGlobalCfgBtn").onclick = async () => {
    try {
      await apiPost("/api/dispatch/config", {
        max_hops: Number($("gc_max_hops").value || 10),
        max_jobs_per_round: Number($("gc_max_jobs").value || 24),
        default_timeout_sec: Number($("gc_timeout").value || 600),
        stall_warn_sec: Number($("gc_stall_warn").value || 120),
        stall_timeout_sec: Number($("gc_stall_timeout").value || 480),
        max_log_files: Number($("gc_log_files").value || 30),
        max_log_total_mb: Number($("gc_log_mb").value || 20),
        max_single_log_kb: Number($("gc_log_kb").value || 1500),
        context_warn_tokens: Number($("gc_ctx_warn").value || 2000000),
        reset_sessions_on_new_mission: $("gc_reset_mission").checked,
        prefer_lead_on_multi: $("gc_prefer_lead").checked,
      });
      globalDirty = false;
      toast("全局策略已保存");
      fetchState();
    } catch (e) { toast("保存失败：" + e.message); }
  };

  // --- Member Create/Edit/Clone Modal ---
  function initSwatches() {
    const row = $("mmSwatches");
    row.textContent = "";
    SWATCHES.forEach((hex) => {
      const s = el("button", "swatch");
      s.type = "button";
      s.style.background = hex;
      s.onclick = () => { $("mmAvatarColor").value = hex; };
      row.appendChild(s);
    });
  }

  const templates = {
    "文献调研":"记录数据库、检索式、日期、去重及排除理由。逐条标注全文或摘要，附 DOI 与证据页码。",
    "论文撰写":"明确研究问题与贡献，按机制对照文献，区分推断和实测，编译并检查图表、引用与版面。",
    "电磁仿真":"记录求解器版本、材料、端口、边界、网格、单位与收敛判据。运行对照算例并保存可复现脚本及结果。",
    "科研方法":"从文献提炼假设、物理机制、适用条件与反例，提出可证伪的预测和下一步最小验证方案。",
    "独立审核":"独立核验原始材料，按严重性逐项给出定位、证据、影响、修改建议与复核方法，标注未查范围。"
  };
  for (const key of Object.keys(templates)) $("mmTemplate").add(new Option(key,key));
  $("mmTemplate").onchange = () => {
    const key = $("mmTemplate").value;
    if (!key) return;
    $("mmRoleTag").value = key;
    $("mmRoleDuty").value = templates[key];
    $("mmRoom").value = key==="独立审核" ? "review" : "research";
  };

  function syncMemberEngineFields(keepModel = "", keepEffort = "", keepProvider = "", keepMode = "", keepSkip = true) {
    const eng = $("mmEngine").value;
    const disp = (state && state.dispatch) || {};
    const cat = disp.model_catalog || {};
    const perms = (disp.permission_presets && disp.permission_presets[eng]) || [];

    const follow = ["dsh","codex_go"].includes(eng);
    $("modelHint").textContent = follow ? [cat[eng]?.warning, "每次唤醒重新读取本机配置并开启新会话。", cat[eng]?.default_model || "请指定模型"].filter(Boolean).join(" · ") : "";
    $("mmFresh").disabled = follow;
    if (follow) $("mmFresh").checked = true;
    // Provider (ZCode only)
    $("mmProviderRow").hidden = eng !== "zcode";
    const provSel = $("mmProvider");
    provSel.textContent = "";
    const provs = disp.zcode_providers || [];
    provs.forEach((p) => {
      const o = document.createElement("option");
      const cnt = (p.models || []).length;
      const keyTag = p.has_api_key === false ? " · 未配Key" : "";
      o.value = p.id; o.textContent = `${p.name} (${cnt}个模型${keyTag})`;
      if (p.id === keepProvider) o.selected = true;
      provSel.appendChild(o);
    });
    if (!provSel.value && provs[0]) provSel.value = provs[0].id;

    // Models
    const fillModels = (targetKeep) => {
      const mSel = $("mmModel");
      mSel.textContent = "";
      let list = [{ value: "", label: "默认（CLI 当前配置）" }];
      if (eng === "codex" || follow || eng === "opencode") {
        list = list.concat((cat[eng]?.models || []).map((m) => ({ value: m.id, label: m.name && m.name !== m.id ? `${m.name} (${m.id})` : m.id })));
      } else if (eng === "antigravity") {
        list = list.concat(((cat.antigravity && cat.antigravity.models) || []).map((m) => ({ value: m.id, label: m.name && m.name !== m.id ? `${m.name} (${m.id})` : m.id })));
      } else {
        const cur = provs.find((p) => p.id === provSel.value);
        list = list.concat(((cur && cur.models) || []).map((id) => ({ value: id, label: id })));
      }
      if (targetKeep && !list.some((x) => x.value === targetKeep)) list.push({ value: targetKeep, label: `${targetKeep} (自定义)` });
      list.forEach((it) => {
        const o = document.createElement("option");
        o.value = it.value; o.textContent = it.label;
        if (it.value === targetKeep) o.selected = true;
        mSel.appendChild(o);
      });
    };
    fillModels(keepModel);
    provSel.onchange = () => fillModels("");

    // Effort
    const effSel = $("mmEffort");
    effSel.textContent = "";
    const effList = follow ? ["","low","medium","high","xhigh","max"] : eng === "codex"
      ? ["", "low", "medium", "high", "xhigh", "max", "ultra"]
      : (eng === "antigravity" ? ["", "none", "low", "medium", "high", "xhigh", "max"] : [""]);
    effList.forEach((v) => {
      const o = document.createElement("option");
      o.value = v; o.textContent = v || (eng === "zcode" ? "无独立参数（跟随供应商）" : "默认（跟随模型）");
      if (v === keepEffort) o.selected = true;
      effSel.appendChild(o);
    });
    const syncEffortLock = () => {
      const opts = cat[eng]?.models?.find(x=>x.id===($("mmModel").value || cat[eng].default_model))?.efforts;
      for (const opt of effSel.options) opt.disabled = !!(opt.value && opts?.length && !opts.includes(opt.value));
      if (effSel.selectedOptions[0]?.disabled) effSel.value="";
      const locked = ["zcode", "opencode"].includes(eng) || (eng === "antigravity" && EFF_SUFFIX_RE.test($("mmModel").value || ""));
      effSel.disabled = locked;
      if (locked) effSel.value = "";
      $("mmEffortLabel").textContent = eng === "antigravity" ? "思考强度（带档位后缀模型自动锁定）" : (["zcode", "opencode"].includes(eng) ? "思考强度（该引擎无独立参数）" : (eng === "dsh" ? "思考强度（依 DSH 模型支持）" : "思考强度"));
    };
    $("mmModel").onchange = syncEffortLock;
    syncEffortLock();

    // Modes / Permissions
    const modeSel = $("mmMode");
    modeSel.textContent = "";
    perms.forEach((p) => {
      const o = document.createElement("option");
      o.value = p.mode; o.textContent = `${p.label} — ${p.desc}`;
      if (p.mode === keepMode) o.selected = true;
      modeSel.appendChild(o);
    });
    if (!keepMode && perms[0]) modeSel.value = perms[0].mode;
    $("mmSkipPermWrap").hidden = eng !== "antigravity";
    $("mmSkipPerm").checked = keepSkip;
    modeSel.onchange = () => {
      if (eng === "antigravity") $("mmSkipPerm").checked = modeSel.value === "auto";
    };

    // Persona presets
    const ppSel = $("mmPersonaPreset");
    const prevPreset = ppSel.value;
    ppSel.textContent = "";
    Object.entries((disp && disp.persona_presets) || {}).forEach(([k, v]) => {
      const o = document.createElement("option");
      o.value = k; o.textContent = v.name;
      ppSel.appendChild(o);
    });
    if (prevPreset) ppSel.value=prevPreset;
  }

  $("mmEngine").onchange = () => syncMemberEngineFields("", "", "", "", true);

  function openMemberModal(src, isClone) {
    editingIsNew = !src || !!isClone;
    editingMemberId = src && !isClone ? src.id : "";
    $("memberModalTitle").textContent = !src ? "新增团队成员" : (isClone ? `克隆成员：${src.name}` : `编辑成员：${src.name}`);
    $("mmId").disabled = !editingIsNew;
    $("mmName").value = !src ? "" : (isClone ? `${src.name}-2` : src.name);
    $("mmId").value = !src ? "" : (isClone ? `${src.id}-2` : src.id);
    $("mmRoom").value = src?.room || (state.active_project.parent_id ? "review" : "research");
    $("mmTemplate").value = "";
    $("mmEngine").value = src ? src.engine : "antigravity";
    $("mmAvatarText").value = src ? (isClone ? (src.avatar_text || "A").slice(0, 1) + "2" : src.avatar_text) : "AG";
    $("mmAvatarColor").value = src ? src.avatar_color : "#8b5cf6";
    $("mmRoleTag").value = src ? src.role_tag : "";
    $("mmRoleDuty").value = src ? (src.role_duty || "") : "";
    $("mmTimeout").value = src ? (src.timeout_sec || 0) : 0;
    $("mmFresh").checked = src ? !!src.fresh_session : false;
    $("mmEnabled").checked = src ? (isClone ? true : !!src.enabled) : true;
    syncMemberEngineFields(
      src ? src.model : "",
      src ? src.effort : "",
      src ? src.provider : "",
      src ? src.mode : "",
      src ? !!src.skip_permissions : true
    );
    $("mmPersonaPreset").value = (src && src.persona_preset) || "natural";
    $("mmPersonaCustom").value = (src && src.persona_custom) || "";
    $("memberModal").classList.add("open");
  }

  $("addMemberBtn").onclick = () => openMemberModal(null, false);
  $("quickAddMemberBtn").onclick = () => openMemberModal(null, false);

  $("saveMemberBtn").onclick = async () => {
    try {
      const payload = {
        is_new: editingIsNew,
        id: editingIsNew ? $("mmId").value.trim() : editingMemberId,
        name: $("mmName").value.trim(),
        room: $("mmRoom").value,
        engine: $("mmEngine").value,
        avatar_text: $("mmAvatarText").value.trim(),
        avatar_color: $("mmAvatarColor").value,
        role_tag: $("mmRoleTag").value.trim(),
        role_duty: $("mmRoleDuty").value.trim(),
        provider: $("mmEngine").value === "zcode" ? $("mmProvider").value : "",
        model: $("mmModel").value,
        effort: $("mmEffort").disabled ? "" : $("mmEffort").value,
        mode: $("mmMode").value,
        skip_permissions: $("mmEngine").value === "antigravity" ? $("mmSkipPerm").checked : true,
        timeout_sec: Number($("mmTimeout").value || 0),
        fresh_session: $("mmFresh").checked,
        enabled: $("mmEnabled").checked,
        persona_preset: $("mmPersonaPreset").value,
        persona_custom: $("mmPersonaCustom").value.trim(),
      };
      await apiPost("/api/members", payload);
      $("memberModal").classList.remove("open");
      toast(editingIsNew ? `已创建成员：${payload.name}` : `已更新成员：${payload.name}`);
      await fetchState();
    } catch (e) { toast("保存失败：" + e.message, 4500); }
  };

  $("cfgRefreshCliBtn").onclick = async () => {
    try {
      await apiPost("/api/dispatch/probe", {});
      await fetchState();
      if (currentView === "settings") renderSettingsView(state);
      toast("已刷新本地 CLI 与模型清单");
    } catch (e) { toast(e.message); }
  };
  $("probeBtn").onclick = () => $("cfgRefreshCliBtn").click();

  $("cfgPingAllBtn").onclick = async () => {
    const b = $("cfgPingAllBtn"); b.disabled = true;
    toast("正在测试所有在岗成员连通性（约 15–40 秒）…", 6000);
    try {
      const r = await apiPost("/api/dispatch/ping", { project_id: activeProjectId });
      const msg = Object.entries(r).map(([id, x]) => `${displayName(id)}: ${x.ok ? "在线(" + x.duration_sec + "s)" : "失败"}`).join(" | ");
      toast(msg || "无在岗成员", 7500);
    } catch (e) { toast("测试失败：" + e.message); }
    finally { b.disabled = false; }
  };

  $("autoToggle").onclick = async () => {
    if (!state || !state.dispatch) return;
    const next = !state.dispatch.config.auto_enabled;
    await apiPost("/api/dispatch/config", { auto_enabled: next });
    toast(next ? "自动调度已开启" : "自动调度已暂停");
    fetchState();
  };

  // --- Mission & Task Modals ---
  document.querySelectorAll("[data-close]").forEach((b) => { b.onclick = () => $(b.dataset.close).classList.remove("open"); });

  $("missionChip").onclick = () => {
    if (!state) return;
    const sel = $("editLeadSel");
    sel.textContent = "";
    membersList(false).forEach((m) => {
      const o = document.createElement("option");
      o.value = m.id; o.textContent = `${m.name} (@${m.id})`;
      if (m.id === state.status.current_lead) o.selected = true;
      sel.appendChild(o);
    });
    $("editAnchor").value = state.status.anchor_goal || "";
    $("editMissionInput").value = state.status.current_mission || "";
    if ($("editVersionLabel")) $("editVersionLabel").value = state.active_project?.version_label || state.deliverables?.latest?.version || "";
    if ($("editBumpRound")) $("editBumpRound").checked = false;
    $("missionModal").classList.add("open");
  };
  $("saveMissionBtn").onclick = async () => {
    try {
      await apiPost("/api/mission/edit", {
        project_id: activeProjectId,
        lead: $("editLeadSel").value,
        anchor: $("editAnchor").value,
        mission: $("editMissionInput").value || $("editAnchor").value,
        version_label: $("editVersionLabel")?.value.trim(),
        bump_round: !!$("editBumpRound")?.checked,
      });
      $("missionModal").classList.remove("open");
      toast("已保存目标、版本与分工（变更已记入历史）");
      fetchState();
    } catch (e) { toast(e.message); }
  };

  $("newTaskBtn").onclick = () => {
    const sel = $("ntOwner");
    sel.textContent = "";
    membersList(false).forEach((m) => {
      const o = document.createElement("option");
      o.value = m.id; o.textContent = m.name;
      sel.appendChild(o);
    });
    const uo = document.createElement("option"); uo.value = "user"; uo.textContent = "PI（我）"; sel.appendChild(uo);
    $("taskModal").classList.add("open");
  };
  $("createTaskSaveBtn").onclick = async () => {
    try {
      await apiPost("/api/task_create", {
        project_id: activeProjectId,
        title: $("ntTitle").value,
        owner: $("ntOwner").value,
        priority: $("ntPrio").value,
        scope_paths: $("ntScope").value,
        description: $("ntDesc").value,
        acceptance: $("ntAcc").value,
      });
      $("taskModal").classList.remove("open");
      $("ntTitle").value = ""; $("ntDesc").value = ""; $("ntAcc").value = "";
      toast("任务已创建");
      fetchState();
    } catch (e) { toast(e.message); }
  };

  // --- v8.0 Embedded AI Steward ("Kairoden Steward") ---
    const ST_ACTION_LABEL = {
    playbook_approve: "批准方法论",
    playbook_archive: "归档方法论",
    playbook_merge: "合并精炼方法论",
    playbook_update: "修订方法论",
    mission_update: "更新阶段/版本",
    task_update: "调整任务",
    task_create: "新建看板任务",
    review_dispatch: "派发评审任务",
    review_sync_anchor: "同步审核目标",
    lock_release: "释放文件锁",
    member_remind: "发送温和提醒",
    chat_draft: "群聊指令草稿",
    steward_memory_save: "存入长期记忆",
  };
  const ST_ORIGIN_LABEL = {
    direct: "原样执行",
    refined: "管家已改写",
    new: "新拟动作",
    dispatch: "跨群派审",
  };
  const ST_CAT_LABEL = { pi_pref: "PI 偏好", curation: "记忆治理", project_fact: "课题脉络", ops_rule: "运维经验" };

  function renderStewardQuickChips() {
    const box = $("stQuickChips");
    if (!box) return;
    box.textContent = "";
    const review = !!(state && state.active_project && state.active_project.parent_id);
    const latestVer = state && state.deliverables && state.deliverables.latest ? state.deliverables.latest.version : "";
    let chips = [];
    if (currentView === "memory") {
      chips = [
        { lbl: "审读待审方法论", k: "playbook_consolidate", r: "all", p: "用人话帮我对比全部待审方法论与现行规则的区别，给出通过或合并提案卡。" },
        { lbl: "精炼重叠旧规则", k: "playbook_consolidate", r: "all", p: "体检全部现行活跃方法论，找出可以二合一精炼的规则，出合并提案卡。" },
      ];
    } else if (review) {
      chips = [
        { lbl: "解读审稿意见", k: "review", r: activeProjectId, p: "用人话帮我总结这轮评审的核心意见、硬伤与可放行项。" },
        { lbl: "巡检审稿规范", k: "inspect", r: activeProjectId, p: "检查当前评审轮次有没有目标漂移或漏走正式报告提交的情况，给修复提案。" },
      ];
    } else if (currentView === "board") {
      chips = [
        { lbl: "查任务漏项与漂移", k: "inspect", r: "board", p: "扫描当前看板任务，指出产物漂移、阻塞或标题不清的问题，给整理提案卡。" },
        { lbl: "5行进展简报", k: "brief", r: "", p: "给我一份 5 行极简进展简报，指出我下一步最该拍板的事。" },
      ];
    } else if (currentView === "activity") {
      chips = [
        { lbl: "翻译最新报错", k: "job", r: String(selectedWorkJobId || selectedWorkMemberId || ""), p: "用大白话翻译这个成员当前运行状态或报错原因，告诉我怎么处理。" },
        { lbl: "全面巡检", k: "inspect", r: "", p: "做一次全项目运行与协作巡检，列出最值得处理的异常与修复提案。" },
      ];
    } else {
      chips = [
        { lbl: "5行态势简报", k: "brief", r: "", p: "给我一份当前课题的 5 行极简态势简报：进展、卡点、待审项和最推荐我立刻做的一件事。" },
        { lbl: "全面巡检修复", k: "inspect", r: "", p: "对当前课题做一次全面体检（阶段版本、任务漂移、待审方法论、文件锁），给出可一键批准的修复提案卡。" },
        { lbl: "帮我拟发群指令", k: "chat", r: "", p: "帮我根据当前最新进展，起草一段清晰不啰嗦的下一步工作指示草稿（填入群聊框待我确认，不要自动发）。" },
      ];
      if (latestVer) {
        chips.unshift({
          lbl: `派审 ${latestVer}`,
          k: "chat",
          r: latestVer,
          p: `新版 ${latestVer} 已经交付了，请帮我起草一张派发到「评审群」的评审任务提案卡（选当前在岗审稿员并锁定最新文件指纹），等我批准后直接开工。`,
        });
      }
    }
    chips.forEach((c) => {
      const b = el("button", "st-qchip", c.lbl);
      b.type = "button";
      b.onclick = () => sendStewardAsk(c.p, c.k, c.r);
      box.appendChild(b);
    });
  }

  function renderStewardProposalCard(prop) {
    const meta = (prop.payload && prop.payload._meta) || {};
    const card = el("div", `st-prop-card ${prop.status || "pending"}`);
    const head = el("div", "st-prop-head");
    head.append(
      el("span", "st-prop-type", ST_ACTION_LABEL[prop.action_type] || prop.action_type),
    );
    if (meta.origin_mode && ST_ORIGIN_LABEL[meta.origin_mode]) {
      const og = el("span", `st-prop-origin ${meta.origin_mode}`, ST_ORIGIN_LABEL[meta.origin_mode]);
      og.title = meta.origin_note || "";
      head.appendChild(og);
    }
    head.appendChild(el("span", "st-prop-title", prop.title || "建议操作"));
    if (prop.status === "applied") head.appendChild(el("span", "st st-done", "已执行"));
    else if (prop.status === "dismissed") head.appendChild(el("span", "st st-disabled", "已忽略"));
    else if (prop.status === "superseded") head.appendChild(el("span", "st st-disabled", "已替代"));
    else if (prop.status === "failed") head.appendChild(el("span", "st st-failed", "执行失败"));
    card.appendChild(head);

    if (meta.target_label || meta.audience_label) {
      const mRow = el("div", "st-prop-meta");
      if (meta.target_label) mRow.appendChild(el("span", "", `目标：${meta.target_label}`));
      if (meta.audience_label) mRow.appendChild(el("span", "muted-text", `· ${meta.audience_label}`));
      card.appendChild(mRow);
    }
    if (prop.stale_warning) {
      card.appendChild(el("div", "st-stale-warn", `⚠ ${prop.stale_warning}`));
    }
    if (prop.reason) card.appendChild(el("div", "st-prop-reason", prop.reason));
    if (prop.before_preview || prop.after_preview) {
      const diff = el("div", "st-diff-box");
      if (prop.before_preview) diff.appendChild(el("div", "st-diff-before", `改前：${prop.before_preview}`));
      if (prop.after_preview) diff.appendChild(el("div", "st-diff-after", `改后：${prop.after_preview}`));
      card.appendChild(diff);
    }
    const doProposal = async (decision, btn) => {
      if (btn) btn.disabled = true;
      try {
        const r = await apiPost("/api/steward/proposal", { id: prop.id, decision });
        if (r.draft) {
          const inp = $("composerInput");
          if (inp) {
            inp.value = r.draft.body || "";
            if (Array.isArray(r.draft.recipients) && r.draft.recipients.length) {
              selectedRecipients = new Set(r.draft.recipients);
              renderRecipientBar();
            }
            switchView("chat");
            inp.focus();
          }
        }
        toast(r.note || "已处理", 4000);
        await refreshStewardPanel();
        fetchState();
        if (currentView === "memory" && memSubTab === "playbook") loadPlaybook();
        if (r.open_room_id) switchRoom(r.open_room_id, false);
      } catch (e) {
        toast("未能执行：" + e.message, 5200);
        // Always refresh card status so failed state & retry buttons appear immediately!
        await refreshStewardPanel();
      }
    };
    if (prop.status === "pending") {
      const acts = el("div", "st-prop-acts");
      const okLbl = prop.action_type === "chat_draft"
        ? "填入群聊框"
        : (prop.action_type === "review_dispatch" ? "派发到评审群" : "批准执行");
      const okBtn = el("button", "mini-btn accent", okLbl);
      okBtn.onclick = () => doProposal("approve", okBtn);
      const noBtn = el("button", "mini-btn", "忽略");
      noBtn.onclick = () => doProposal("dismiss", noBtn);
      acts.append(okBtn, noBtn);
      card.appendChild(acts);
    } else if (prop.status === "failed" && prop.can_retry_research) {
      const acts = el("div", "st-prop-acts");
      const retryBtn = el("button", "mini-btn accent", "改发到科研群重试");
      retryBtn.onclick = () => doProposal("retry_research", retryBtn);
      const noBtn = el("button", "mini-btn", "忽略");
      noBtn.onclick = () => doProposal("dismiss", noBtn);
      acts.append(retryBtn, noBtn);
      card.appendChild(acts);
    }
    if (prop.result_note) {
      const rc = el("div", `st-receipt-box ${prop.status || ""}`, prop.result_note);
      card.appendChild(rc);
    }
    return card;
  }

  function renderStewardPanel() {
    if (!stewardCache) return;
    const cfg = stewardCache.config || {};
    const ms = stewardCache.memory_stats || {};
    const audit = stewardCache.audit || { count: 0, items: [] };

    const engPill = $("stEnginePill");
    if (engPill) {
      const ok = cfg.active_route === "api" || cfg.active_route === "dsh";
      engPill.textContent = `● ${cfg.active_label || "未知"}`;
      engPill.className = `st-engine-pill ${ok ? "ok" : "warn"}`;
    }
    if ($("stMemPill")) {
      $("stMemPill").textContent = `记忆 ${ms.uncompacted_turns || 0}/${ms.compact_threshold || 14} · 长期 ${ms.active_memories || 0}条`;
    }
    if ($("stDisabledBanner")) $("stDisabledBanner").hidden = !!cfg.enabled;
    if ($("stInput")) $("stInput").disabled = !cfg.enabled || stewardBusy;
    if ($("stSendBtn")) $("stSendBtn").disabled = !cfg.enabled || stewardBusy;

    // Audit findings strip (zero-cost deterministic checks)
    const aStrip = $("stAuditStrip");
    if (aStrip) {
      const aItems = (cfg.enabled && audit.items) ? audit.items : [];
      aStrip.hidden = !aItems.length;
      aStrip.textContent = "";
      if (aItems.length) {
        const hd = el("div", "st-audit-head");
        hd.appendChild(el("span", "", `🔍 静默巡检发现 ${aItems.length} 项待关注`));
        const tog = el("button", "link-btn", stewardAuditCollapsed ? "展开" : "收起");
        tog.onclick = () => { stewardAuditCollapsed = !stewardAuditCollapsed; renderStewardPanel(); };
        hd.appendChild(tog);
        aStrip.appendChild(hd);
        if (!stewardAuditCollapsed) {
          aItems.slice(0, 6).forEach((it) => {
            const btn = el("button", `st-audit-item ${it.severity === "high" ? "high" : ""}`);
            btn.type = "button";
            btn.title = it.detail || it.title;
            btn.append(el("span", "st-audit-item-txt", `[${it.category}] ${it.title}`), el("span", "muted-text", "问 →"));
            btn.onclick = () => sendStewardAsk(it.ask_prompt || it.title, it.ask_kind || "inspect", it.ask_ref || "");
            aStrip.appendChild(btn);
          });
        }
      }
    }

    renderStewardQuickChips();

    const stream = $("stStream");
    if (!stream) return;
    stream.textContent = "";
    const msgs = stewardCache.messages || [];
    const props = stewardCache.proposals || [];
    const propsByMsg = new Map();
    const looseProps = [];
    props.forEach((p) => {
      if (p.message_id) {
        if (!propsByMsg.has(p.message_id)) propsByMsg.set(p.message_id, []);
        propsByMsg.get(p.message_id).push(p);
      } else if (p.status === "pending") {
        looseProps.push(p);
      }
    });

    if (!msgs.length) {
      const wel = el("div", "st-welcome");
      const isEn = window.KairodenI18n && window.KairodenI18n.getLang() === "en";
      wel.innerHTML = isEn
        ? `<strong>Hi, I'm Kairoden Steward</strong><br/>` +
          `Our chats stay strictly private and <strong>never post to the team channel</strong>. My 3-tier memory lives in local SQLite (recent turns + rolling compression + curated long-term memory), ` +
          `so switching between Direct API and local DSH never wipes context.<br/><br/>` +
          `• Click <code>✨ Ask Steward</code> on any playbook card, task, review banner, or workbench to get plain-language explanations and before/after approval cards.`
        : `<strong>你好，我是 Kairoden 管家（Steward）</strong><br/>` +
          `我只跟你私下交流，<strong>绝不发进群聊惊动团队</strong>。我的记忆由本地数据库独立管理（近期轮次 + 自动滚动压缩 + 结构化长期记忆），` +
          `无论你切直连 DeepSeek API 还是本机 DSH，记忆都连续不重置。<br/><br/>` +
          `• 在<strong>方法论审批 / 看板 / 审核群 / 工作台</strong>点 <code>✨ 问管家</code>，立刻帮你翻成人话并给出「改前→改后」一键批准卡。`;
      stream.appendChild(wel);
    } else {
      msgs.forEach((m) => {
        const box = el("div", `st-msg ${m.role}`);
        const meta = el("div", "st-msg-meta");
        const who = m.role === "user" ? "PI（你）" : "✨ Kairoden 管家";
        const engTag = m.engine_used ? ` · ${m.engine_used.replace(/^api:/, "API:").replace(/^dsh:/, "DSH:")}` : "";
        const compTag = m.compacted_into_id ? " · 已压缩归档" : "";
        meta.textContent = `${who} · ${(m.created_at || "").slice(5, 16)}${engTag}${compTag}`;
        const bub = el("div", "st-bubble md-body");
        if (m.role === "user") {
          bub.textContent = m.content || "";
        } else {
          bub.innerHTML = window.EMCMarkdown.render(m.content || "");
          bindMarkdownActions(bub);
        }
        box.append(meta, bub);
        (propsByMsg.get(m.id) || []).forEach((p) => box.appendChild(renderStewardProposalCard(p)));
        stream.appendChild(box);
      });
    }
    looseProps.forEach((p) => stream.appendChild(renderStewardProposalCard(p)));
    stream.scrollTop = stream.scrollHeight;
  }

  async function refreshStewardPanel(includeArchived = false) {
    try {
      const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
      stewardCache = await apiGet(`/api/steward/state?project_id=${encodeURIComponent(pid)}&include_archived=${includeArchived ? "1" : "0"}`);
      renderStewardPanel();
      if ($("stewardMemoryModal")?.classList.contains("open")) renderStewardMemoryModal();
    } catch (e) {
      if ($("stEnginePill")) $("stEnginePill").textContent = "● 管家加载失败";
    }
  }

  async function sendStewardAsk(promptText, contextKind = "chat", contextRef = "") {
    const text = (promptText || "").trim();
    if (!text || stewardBusy) return;
    stewardBusy = true;
    if ($("stThinking")) {
      $("stThinking").hidden = false;
      $("stThinkingText").textContent = contextKind === "playbook" ? "管家正在对比现行规则并整理人话建议…"
        : (contextKind === "inspect" ? "管家正在分析全项目巡检项并拟定修复卡…" : "管家正在阅读三层记忆与项目上下文…");
    }
    if ($("stInput")) $("stInput").disabled = true;
    if ($("stSendBtn")) $("stSendBtn").disabled = true;
    try {
      const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
      const r = await apiPost("/api/steward/ask", {
        project_id: pid,
        prompt: text,
        context_kind: contextKind,
        context_ref: contextRef,
        lang: window.KairodenI18n ? window.KairodenI18n.getLang() : "zh",
      });
      if ($("stInput") && contextKind === "chat") $("stInput").value = "";
      if (r.compacted) toast("早期对话已自动滚动压缩并提炼长期记忆", 3200);
      await refreshStewardPanel();
      fetchState();
    } catch (e) {
      toast("管家暂未响应：" + e.message, 5200);
    } finally {
      stewardBusy = false;
      if ($("stThinking")) $("stThinking").hidden = true;
      if ($("stInput")) $("stInput").disabled = false;
      if ($("stSendBtn")) $("stSendBtn").disabled = false;
    }
  }

  function askStewardAbout(kind, ref, promptText) {
    switchInspector("steward");
    // Ensure comfortable reading width without jarring resize
    if (layoutSizes.insp < 360) {
      layoutSizes.insp = Math.min(430, Math.floor((window.innerWidth || 1440) * 0.31));
      applyLayoutSizes();
    }
    sendStewardAsk(promptText, kind, ref);
  }

  if ($("stSendBtn")) {
    $("stSendBtn").onclick = () => sendStewardAsk($("stInput").value, "chat", "");
  }
  if ($("stInput")) {
    $("stInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendStewardAsk($("stInput").value, "chat", "");
      }
    });
  }
  if ($("stAuditBtn")) {
    $("stAuditBtn").onclick = () => sendStewardAsk(
      "请对当前项目做一次全面巡检，按轻重缓急用人话列出发现的遗漏、漂移或异常，并给出可直接批准执行的修复提案卡。",
      "inspect",
      ""
    );
  }
  if ($("stBriefBtn")) {
    $("stBriefBtn").onclick = () => sendStewardAsk(
      "给我一份当前课题的 5 行极简态势简报：核心进展、阻塞/卡点、待审方法论/审稿动态，以及我下一步最该拍板的事。",
      "brief",
      ""
    );
  }
  if ($("stEnableQuickBtn")) {
    $("stEnableQuickBtn").onclick = async () => {
      await apiPost("/api/steward/config", { enabled: true });
      toast("已开启 Kairoden 管家");
      refreshStewardPanel();
      fetchState();
    };
  }

  // Steward 3-Tier Memory Modal
  function renderStewardMemoryModal() {
    if (!stewardCache) return;
    const ms = stewardCache.memory_stats || {};
    $("stMemModalSummary").textContent =
      `Tier 1 未压缩对话：${ms.uncompacted_turns || 0}/${ms.compact_threshold || 14} 轮（累计 ${ms.total_turns || 0} 条） · ` +
      `Tier 2 压缩摘要：${ms.compaction_count || 0} 段 · Tier 3 长期记忆：通用 ${ms.global_memories || 0} 条 / 本课题 ${ms.project_memories || 0} 条`;

    const cList = $("stCompactionsList");
    cList.textContent = "";
    const comps = stewardCache.compactions || [];
    if (!comps.length) {
      cList.appendChild(el("div", "muted-text", "暂无压缩摘要（对话达到阈值后自动滚动压缩，也可点上方「立即滚动压缩」手动触发）。"));
    } else {
      comps.slice().reverse().forEach((c) => {
        const card = el("div", "st-mem-card");
        card.append(
          el("div", "st-msg-meta", `#${c.id} · 压缩了 ${c.msg_count} 条对话（#${c.from_msg_id}–#${c.to_msg_id}）· ${c.created_at.slice(0, 16)} · ${c.engine_used}`),
          el("div", "", c.summary),
        );
        if (c.key_facts && c.key_facts.length) {
          card.appendChild(el("div", "muted-text", "关键点：" + c.key_facts.join("；")));
        }
        cList.appendChild(card);
      });
    }

    const mList = $("stMemoriesList");
    mList.textContent = "";
    const mems = stewardCache.memories || [];
    if (!mems.length) {
      mList.appendChild(el("div", "muted-text", "暂无长期记忆条目。管家会在压缩对话或得到你批准后自动沉淀偏好与课题脉络，也可在下方手动添加。"));
    } else {
      mems.forEach((m) => {
        const card = el("div", `st-mem-card ${m.status === "archived" ? "archived" : ""}`);
        const top = el("div", "pb-card-head");
        top.append(
          el("span", `pb-track ${m.scope === "global" ? "common" : ""}`, m.scope === "global" ? "全院通用" : "本课题"),
          el("span", "chip", ST_CAT_LABEL[m.category] || m.category),
          el("strong", "", `#${m.id} ${m.title}`),
          el("span", "muted-text", `v${m.version} · 调用 ${m.use_count}次`),
        );
        card.append(top, el("div", "", m.content));
        if (m.boundary) card.appendChild(el("div", "muted-text", `适用边界：${m.boundary}`));
        const foot = el("div", "st-prop-acts");
        const togBtn = el("button", "mini-btn", m.status === "archived" ? "恢复启用" : "归档");
        togBtn.onclick = async () => {
          await apiPost("/api/steward/memory", { action: m.status === "archived" ? "restore" : "archive", id: m.id });
          toast(m.status === "archived" ? "已恢复该条长期记忆" : "已归档该条长期记忆");
          refreshStewardPanel($("stMemShowArcChk")?.checked);
        };
        foot.appendChild(togBtn);
        card.appendChild(foot);
        mList.appendChild(card);
      });
    }
  }

  async function openStewardMemoryModal() {
    $("stewardMemoryModal").classList.add("open");
    await refreshStewardPanel($("stMemShowArcChk")?.checked);
    renderStewardMemoryModal();
  }
  if ($("stMemBtn")) $("stMemBtn").onclick = openStewardMemoryModal;
  if ($("stMemPill")) $("stMemPill").onclick = openStewardMemoryModal;
  if ($("stMemShowArcChk")) $("stMemShowArcChk").onchange = () => refreshStewardPanel($("stMemShowArcChk").checked);
  if ($("stCompactNowBtn")) {
    $("stCompactNowBtn").onclick = async () => {
      const btn = $("stCompactNowBtn");
      btn.disabled = true;
      try {
        const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
        const r = await apiPost("/api/steward/compact", { project_id: pid, force: true });
        toast(r.compacted ? `压缩完成！提炼 ${r.promoted_memories?.length || 0} 条长期记忆` : (r.reason || "无需压缩"), 3600);
        await refreshStewardPanel($("stMemShowArcChk")?.checked);
      } catch (e) { toast(e.message, 4500); }
      finally { btn.disabled = false; }
    };
  }
  if ($("stMemAddBtn")) {
    $("stMemAddBtn").onclick = async () => {
      try {
        const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
        await apiPost("/api/steward/memory", {
          action: "upsert",
          scope: $("stMemScope").value,
          project_id: pid,
          category: $("stMemCat").value,
          title: $("stMemTitle").value.trim(),
          content: $("stMemContent").value.trim(),
          boundary: $("stMemBoundary").value.trim(),
          source_ref: "PI 手动录入",
        });
        $("stMemTitle").value = ""; $("stMemContent").value = ""; $("stMemBoundary").value = "";
        toast("已存入管家长期记忆（跨引擎持久化）");
        await refreshStewardPanel($("stMemShowArcChk")?.checked);
      } catch (e) { toast(e.message, 4200); }
    };
  }

  // Steward Settings Modal (Dual-Mode API + DSH Fallback)
  async function openStewardSettingsModal() {
    await refreshStewardPanel();
    const cfg = (stewardCache && stewardCache.config) || {};
    $("stCfgEnabled").checked = cfg.enabled !== false;
    $("stCfgMode").value = cfg.mode || "auto";
    $("stCfgApiBase").value = cfg.api_base || "https://api.deepseek.com/v1";
    $("stCfgApiModel").value = cfg.api_model || "deepseek-chat";
    $("stCfgApiKey").value = "";
    $("stCfgKeyHint").textContent = cfg.has_api_key
      ? `当前已配置 API Key：${cfg.api_key_masked}（来源：${cfg.api_key_source}）`
      : "当前未填直连 API Key（双模式自动下将无缝使用本机 DeepSeek Harness）。";
    const dSel = $("stCfgDshModel");
    dSel.textContent = "";
    dSel.add(new Option(`自动选择默认（当前：${cfg.effective_dsh_model || "无"}）`, ""));
    (cfg.dsh_models || []).forEach((m) => dSel.add(new Option(m.name || m.id, m.id)));
    dSel.value = cfg.dsh_model || "";
    $("stCfgDshHint").textContent = cfg.dsh_available
      ? `本机 DSH 就绪 · 有效备用模型：${cfg.effective_dsh_model}`
      : `本机 DSH 暂不可用：${cfg.dsh_warning || "未检测到 dsh.cmd"}`;
    $("stCfgCompactTh").value = String(cfg.compact_threshold || 14);
    $("stCfgKeepRecent").value = String(cfg.keep_recent || 6);
    $("stCfgQuietAudit").checked = cfg.quiet_audit !== false;
    $("stCfgTestResult").textContent = "";
    $("stewardSettingsModal").classList.add("open");
  }
  if ($("stCfgBtn")) $("stCfgBtn").onclick = openStewardSettingsModal;
  if ($("stCfgClearKeyBtn")) {
    $("stCfgClearKeyBtn").onclick = async () => {
      await apiPost("/api/steward/config", { clear_api_key: true });
      $("stCfgApiKey").value = "";
      toast("已清空本地直连 API Key（将自动切回本机 DSH）");
      openStewardSettingsModal();
    };
  }
  if ($("stCfgSaveBtn")) {
    $("stCfgSaveBtn").onclick = async () => {
      try {
        const body = {
          enabled: $("stCfgEnabled").checked,
          mode: $("stCfgMode").value,
          api_base: $("stCfgApiBase").value.trim(),
          api_model: $("stCfgApiModel").value.trim(),
          dsh_model: $("stCfgDshModel").value,
          compact_threshold: Number($("stCfgCompactTh").value || 14),
          keep_recent: Number($("stCfgKeepRecent").value || 6),
          quiet_audit: $("stCfgQuietAudit").checked,
        };
        if ($("stCfgApiKey").value.trim()) body.api_key = $("stCfgApiKey").value.trim();
        await apiPost("/api/steward/config", body);
        $("stewardSettingsModal").classList.remove("open");
        toast("管家设置已保存（现有记忆完整保留）");
        await refreshStewardPanel();
        fetchState();
      } catch (e) { toast(e.message, 4500); }
    };
  }
  if ($("stCfgTestBtn")) {
    $("stCfgTestBtn").onclick = async () => {
      const btn = $("stCfgTestBtn");
      btn.disabled = true;
      $("stCfgTestResult").textContent = "正在测试当前管家引擎连通性…";
      try {
        const r = await apiPost("/api/steward/test", {});
        $("stCfgTestResult").textContent = `✓ 连通成功！引擎：${r.engine_used} · 耗时 ${r.duration_sec}s · 回复：「${r.reply}」` + (r.fallback_note ? `（${r.fallback_note}）` : "");
      } catch (e) {
        $("stCfgTestResult").textContent = `✗ 测试失败：${e.message}`;
      } finally { btn.disabled = false; }
    };
  }

  // Global Alt+G shortcut to toggle Steward panel cleanly
  window.addEventListener("keydown", (e) => {
    if (e.altKey && (e.key === "g" || e.key === "G")) {
      e.preventDefault();
      const shell = document.querySelector(".app-shell");
      if (!shell.classList.contains("inspector-closed") && currentInspTab === "steward") {
        shell.classList.add("inspector-closed");
      } else {
        switchInspector("steward");
        setTimeout(() => $("stInput")?.focus(), 60);
      }
    }
  });

  // --- Shutdown ---
  $("shutdownBtn").onclick = async () => {
    if (!window.confirm("确定关闭 Kairoden Lab 吗？\n所有项目、群聊、成员配置和会话都会安全保存。")) return;
    stopped = true;
    clearInterval(pollTimer);
    clearInterval(eventTimer);
    try { await apiPost("/api/shutdown", {}); } catch {}
    $("closedOverlay").classList.add("open");
  };

  // --- Polling ---
  let stateSeq = 0;
  async function fetchState() {
    const seq=++stateSeq;
    if (stopped) return;
    try {
      const q = activeProjectId ? `?project_id=${encodeURIComponent(activeProjectId)}` : "";
      const d = await apiGet(`/api/state${q}`);
      if (seq!==stateSeq) return;
      $("railConn").innerHTML = '<span class="dot"></span> 本地已连接';
      renderState(d);
    } catch (err) {
      if (seq !== stateSeq) return;
      if (!state && activeProjectId && err.message.includes("项目或群组不存在")) {
        activeProjectId = "";
        localStorage.removeItem("sh-project");
        $("composerInput").value = "";
        return fetchState();
      }
      if (!stopped) $("railConn").innerHTML = '<span class="dot off"></span> 连接断开';
    }
  }

  // --- Desktop Notifications ---
  function syncNotifyBtn() {
    $("notifyBtn").textContent = notifEnabled ? "提醒开" : "提醒";
    $("notifyBtn").title = notifEnabled ? "已开启待确认/需登录桌面弹窗提醒" : "点击开启桌面提醒";
  }
  $("notifyBtn").onclick = async () => {
    if (!notifEnabled) {
      if ("Notification" in window && Notification.permission === "default") {
        await Notification.requestPermission().catch(() => {});
      }
      notifEnabled = true;
      localStorage.setItem("sh-notify", "1");
      playChime();
      toast("已开启桌面提醒与提示音");
    } else {
      notifEnabled = false;
      localStorage.setItem("sh-notify", "0");
      toast("已关闭桌面提醒");
    }
    syncNotifyBtn();
  };

  // --- Shared Research Browser Panel ---
  async function refreshBrowserPanel(liveShot = false) {
    try {
      const pid = activeProjectId || (state && state.active_project && state.active_project.id) || "";
      const d = await apiGet(`/api/browser/status?project_id=${encodeURIComponent(pid)}`);
      $("brStatusLabel").innerHTML = d.running
        ? `<span class="dot"></span> 研究浏览器在线 (${window.EMCMarkdown.escHtml(d.browser_kind || "chrome")})`
        : `<span class="dot dim"></span> 研究浏览器未启动`;
      if (d.active_url && document.activeElement !== $("brUrlInput")) $("brUrlInput").value = d.active_url;
      $("brDlDir").textContent = d.download_dir ? `自动下载目录：${d.download_dir}` : "";
      const tbBox = $("brTabsList");
      tbBox.textContent = "";
      if (d.running && d.tabs && d.tabs.length) {
        d.tabs.slice(0, 6).forEach((t, idx) => {
          const pill = el("div", "br-tab-pill");
          pill.append(el("span", "chip", t.owner ? displayName(t.owner) : `Tab ${idx + 1}`), el("span", "", t.title || t.url || "about:blank"));
          tbBox.appendChild(pill);
        });
      }
      const al = $("brAlert");
      if (d.needs_human) {
        al.hidden = false;
        al.textContent = d.human_kind === "captcha" ? "⚠ 当前页面检测到人机验证，请在浏览器窗口完成" : "🔐 当前页面需要账号登录，请在浏览器窗口完成";
      } else { al.hidden = true; }
      const wrap = $("brShotWrap");
      if (d.running && d.tabs?.length && (liveShot || !wrap.querySelector("img"))) {
        wrap.textContent = "";
        const img = document.createElement("img");
        img.src = "/api/browser/screenshot?project_id="+encodeURIComponent(pid)+"&t="+Date.now();
        img.title = "点击刷新实时画面";
        img.onclick = () => refreshBrowserPanel(true);
        wrap.appendChild(img);
      } else if (d.running && !d.tabs?.length) {
        wrap.textContent = "本群暂时没有浏览器标签页";
      } else if (!d.running) {
        wrap.innerHTML = '<div class="empty-state" style="padding:18px 8px;">独立干净 Chrome/Edge 配置：登录一次所在机构图书馆 / CARSI 后，全员共享登录态，按群组与角色隔离标签页。</div>';
      }
      const hoBox = $("brHandoffList");
      if (hoBox) {
        hoBox.textContent = "";
        const hos = (state && state.handoff_verifications) || [];
        const hoLbl = { waiting_human: "等待处理", answered: "已作答", resumed: "已恢复", downloaded: "已取得原文", still_restricted: "仍受限" };
        if (!hos.length) hoBox.appendChild(el("div", "muted-text", "暂无人工登录/验证接管记录"));
        else hos.slice(0, 6).forEach((h) => {
          const row = el("div", "insp-job");
          const top = el("div", "insp-job-top");
          top.append(el("span", "", `${displayName(h.member_id)} · ${h.task_id || "网页接管"}`), el("span", `st ${h.state === "downloaded" ? "st-done" : (h.state === "still_restricted" ? "st-failed" : "st-review")}`, hoLbl[h.state] || h.state));
          row.append(top, el("div", "muted-text", `${h.downloaded_file ? "文件：" + h.downloaded_file + " · " : ""}${h.note || h.target_url}`.slice(0, 88)));
          if (h.downloaded_file) row.onclick = () => openFilePreview(h.downloaded_file);
          hoBox.appendChild(row);
        });
      }
      const dlBox = $("brDlList");
      dlBox.textContent = "";
      if (!d.downloads || !d.downloads.length) dlBox.appendChild(el("div", "muted-text", "暂无新下载记录"));
      else d.downloads.forEach((f) => {
        const b = el("button", "insp-job");
        b.append(el("span", "", f.filename), el("span", "muted-text", `${(f.size_bytes / 1024).toFixed(0)} KB · ${f.created_at.slice(5, 16)}`));
        b.onclick = () => openFilePreview(f.rel_path);
        dlBox.appendChild(b);
      });
    } catch (e) { $("brStatusLabel").textContent = "浏览器状态异常"; }
  }
  $("brLaunchBtn").onclick = async () => {
    try { await apiPost("/api/browser/launch", { project_id: activeProjectId, url: $("brUrlInput").value.trim() }); refreshBrowserPanel(true); toast("已启动/前置共享研究浏览器"); }
    catch (e) { toast("启动失败：" + e.message); }
  };
  $("brGoBtn").onclick = async () => {
    if (!$("brUrlInput").value.trim()) return;
    try { await apiPost("/api/browser/open", { project_id: activeProjectId, url: $("brUrlInput").value.trim(), bring_front: true }); refreshBrowserPanel(true); }
    catch (e) { toast("打开失败：" + e.message); }
  };
  $("brUrlInput").onkeydown = (e) => { if (e.key === "Enter") $("brGoBtn").click(); };
  $("brRefreshBtn").onclick = () => refreshBrowserPanel(true);
  $("brCloseBtn").onclick = async () => { await apiPost("/api/browser/close", {}); refreshBrowserPanel(false); toast("已关闭研究浏览器"); };
  $("brScanDlBtn").onclick = async () => {
    const r = await apiGet(`/api/browser/downloads?project_id=${encodeURIComponent(activeProjectId)}`);
    toast(`扫描完成，新发现 ${r.newly_detected.length} 份文件`);
    refreshBrowserPanel(false);
  };

  // --- Literature & Manuscript Citations View (QA-16) ---
  function applyLitSubTab(tab) {
    litSubTab = tab === "step1" ? "step1" : "manuscript";
    document.querySelectorAll("#litSubTabs .seg-tab").forEach((b) => b.classList.toggle("active", b.dataset.ltab === litSubTab));
    if ($("litStep1FilterBar")) $("litStep1FilterBar").hidden = litSubTab !== "step1";
    renderLiterature();
  }
  if ($("litTabManuscript")) $("litTabManuscript").onclick = () => applyLitSubTab("manuscript");
  if ($("litTabStep1")) $("litTabStep1").onclick = () => applyLitSubTab("step1");
  if ($("litVersionSelect")) {
    $("litVersionSelect").onchange = (e) => {
      litVerDir = e.target.value || "";
      loadLiterature();
    };
  }

  async function loadLiterature() {
    try {
      const vq = litVerDir ? `&ver_dir=${encodeURIComponent(litVerDir)}` : "";
      litCache = await apiGet(`/api/literature?project_id=${encodeURIComponent(activeProjectId)}${vq}`);
      const ms = litCache.manuscript || {};
      if (!ms.selected && litSubTab === "manuscript") litSubTab = "step1";
      applyLitSubTab(litSubTab);
    } catch (e) { $("litBody").innerHTML = `<div class="empty-state">加载失败：${window.EMCMarkdown.escHtml(e.message)}</div>`; }
  }

  function renderLiterature() {
    const body = $("litBody");
    if (!litCache) return;
    const q = ($("litSearch").value || "").trim().toLowerCase();
    const ms = litCache.manuscript || {};
    const vSel = $("litVersionSelect");
    if (vSel) {
      const vers = ms.versions || [];
      vSel.hidden = litSubTab !== "manuscript" || !vers.length;
      if (vers.length) {
        vSel.replaceChildren(...vers.map((v) => new Option(`${v.version} (${v.references_count}引 / ${v.evidence_count}例)`, v.dir)));
        if (ms.selected) vSel.value = ms.selected.dir;
      }
    }

    if (litSubTab === "manuscript") {
      if (!ms.selected) {
        body.innerHTML = '<div class="empty-state">当前项目尚未发现含 references.csv / evidence.csv 的稿件目录，可切换到「课题文献索引 (Step1)」。</div>';
        $("litStats").textContent = "—";
        return;
      }
      let cits = ms.citations || [];
      if (q) cits = cits.filter((c) => `${c.citation} ${c.key} ${c.doi} ${c.wos} ${c.status_label} ${(c.cases || []).map((x) => x.evidence + " " + x.band).join(" ")}`.toLowerCase().includes(q));
      $("litStats").textContent = `${ms.selected.version}：${cits.length}/${(ms.citations || []).length} 条引用 · ${(ms.cases || []).length} 个案例`;
      body.textContent = "";
      const headBar = el("div", "pb-budget-row");
      headBar.style.marginBottom = "10px";
      headBar.appendChild(el("span", "", `本稿目录：${ms.selected.dir}（引用与 Step1 索引用途不同，未匹配 Step1 旧表不代表缺失原文）`));
      const hActs = el("div", "pi-summary-actions");
      if (ms.selected.pdf_path) {
        const b = el("button", "mini-btn accent", "读正文 PDF");
        b.onclick = () => openFilePreview(ms.selected.pdf_path);
        hActs.appendChild(b);
      }
      if (ms.selected.evidence_path) {
        const b = el("button", "mini-btn", "查看完整案例表");
        b.onclick = () => openFilePreview(ms.selected.evidence_path);
        hActs.appendChild(b);
      }
      headBar.appendChild(hActs);
      body.appendChild(headBar);

      const tbl = el("table", "lit-table");
      tbl.innerHTML = "<thead><tr><th>引文</th><th>BibTeX 键</th><th>DOI / WoS</th><th>关联案例与证据</th><th>状态</th><th>操作</th></tr></thead>";
      const tb = document.createElement("tbody");
      cits.forEach((c) => {
        const tr = document.createElement("tr");
        const evTd = document.createElement("td");
        if (c.cases && c.cases.length) {
          c.cases.forEach((cs) => {
            evTd.appendChild(el("div", "cit-case-row", `${cs.evidence} · ${cs.band} · ${cs.observable} (${cs.source_location || "—"})`));
          });
        } else {
          evTd.appendChild(el("span", "muted-text", "背景/支撑引文"));
        }
        tr.append(
          el("td", "", c.citation),
          el("td", "", c.key),
          el("td", "", [c.doi, c.wos].filter(Boolean).join(" / ") || "—"),
          evTd,
          el("td", "", c.status_label),
        );
        const op = document.createElement("td");
        op.style.whiteSpace = "nowrap";
        if (c.local_pdf) {
          const pBtn = el("button", "mini-btn accent", "读PDF");
          pBtn.onclick = () => openFilePreview(c.local_pdf);
          op.appendChild(pBtn);
        }
        if (c.url) {
          const bBtn = el("button", "mini-btn", "DOI打开");
          bBtn.style.marginLeft = "4px";
          bBtn.onclick = async () => {
            try { await apiPost("/api/browser/open", { project_id: activeProjectId, url: c.url, bring_front: true }); switchInspector("browser"); refreshBrowserPanel(true); }
            catch (e) { toast(e.message); }
          };
          op.appendChild(bBtn);
        }
        tr.appendChild(op);
        tb.appendChild(tr);
      });
      tbl.appendChild(tb);
      body.appendChild(tbl);
      return;
    }

    let rows = litCache.rows || [];
    if (litFilter === "pdf") rows = rows.filter((r) => r.has_pdf);
    else if (litFilter === "missing") rows = rows.filter((r) => !r.has_pdf);
    else if (litFilter === "p0") rows = rows.filter((r) => /P0|高|优先/i.test(r.priority));
    if (q) rows = rows.filter((r) => `${r.id} ${r.title} ${r.topic} ${r.doi}`.toLowerCase().includes(q));
    $("litStats").textContent = `${rows.length} / ${(litCache.rows || []).length} 条 · 未入索引新PDF ${(litCache.extra_pdfs || []).length} 份`;
    if (!litCache.has_index && !(litCache.extra_pdfs || []).length) {
      body.innerHTML = '<div class="empty-state">当前项目尚未生成 11_文献工作索引.csv，也没有下载 PDF。</div>';
      return;
    }
    body.textContent = "";
    if (litCache.extra_pdfs && litCache.extra_pdfs.length) {
      const box = el("div", "q-card");
      box.style.marginBottom = "12px"; box.style.borderColor = "rgba(59,130,246,.35)"; box.style.background = "var(--accent-soft)";
      box.appendChild(el("strong", "", `📁 新下载/未入表 PDF（${litCache.extra_pdfs.length} 份）`));
      const row = el("div", "q-opts");
      litCache.extra_pdfs.slice(0, 10).forEach((p) => {
        const b = el("button", "mini-btn accent", p.name);
        b.onclick = () => openFilePreview(p.rel_path);
        row.appendChild(b);
      });
      box.appendChild(row);
      body.appendChild(box);
    }
    const tbl = el("table", "lit-table");
    tbl.innerHTML = "<thead><tr><th>行号</th><th>优先</th><th>主题</th><th>题名</th><th>状态</th><th>操作</th></tr></thead>";
    const tb = document.createElement("tbody");
    rows.slice(0, 150).forEach((r) => {
      const tr = document.createElement("tr");
      tr.append(el("td", "", r.id), el("td", "", r.priority), el("td", "", r.topic), el("td", "", r.title.slice(0, 110)), el("td", "", r.has_pdf ? "有 PDF" : (r.status || "待补")));
      const op = document.createElement("td");
      op.style.whiteSpace = "nowrap";
      if (r.has_pdf) {
        const pBtn = el("button", "mini-btn accent", "读PDF");
        pBtn.onclick = () => openFilePreview(r.rel_path);
        op.appendChild(pBtn);
      }
      if (r.url) {
        const bBtn = el("button", "mini-btn", "浏览器打开");
        bBtn.style.marginLeft = "4px";
        bBtn.onclick = async () => {
          try { await apiPost("/api/browser/open", { project_id: activeProjectId, url: r.url, bring_front: true }); switchInspector("browser"); refreshBrowserPanel(true); }
          catch (e) { toast(e.message); }
        };
        op.appendChild(bBtn);
      }
      tr.appendChild(op);
      tb.appendChild(tr);
    });
    tbl.appendChild(tb);
    body.appendChild(tbl);
  }
  document.querySelectorAll("#litFilters .filter-chip").forEach((c) => {
    c.onclick = () => {
      document.querySelectorAll("#litFilters .filter-chip").forEach((x) => x.classList.remove("active"));
      c.classList.add("active");
      litFilter = c.dataset.lf;
      renderLiterature();
    };
  });
  $("litSearch").oninput = () => renderLiterature();
  $("litScanBtn").onclick = async () => {
    await apiGet(`/api/browser/downloads?project_id=${encodeURIComponent(activeProjectId)}`);
    loadLiterature();
    toast("已扫描项目下载目录");
  };

  if (window.KairodenI18n) {
    window.KairodenI18n.onChange(() => {
      if ($("changelogModal")?.classList.contains("open") && changelogCache) renderChangelogModal();
      if (stewardCache) renderStewardPanel();
      if (state) renderState(state);
    });
  }
  initTheme();
  syncNotifyBtn();
  initSwatches();
  initSplitters();
  const syncInspectorForViewport = () => {
    applyLayoutSizes();
    if (window.innerWidth <= 1080) document.querySelector(".app-shell").classList.add("inspector-closed");
  };
  syncInspectorForViewport();
  let lastNarrow = window.innerWidth <= 1080;
  window.addEventListener("resize", () => {
    applyLayoutSizes();
    const narrow = window.innerWidth <= 1080;
    if (narrow && !lastNarrow) document.querySelector(".app-shell").classList.add("inspector-closed");
    lastNarrow = narrow;
  });
  fetchState();
  // Background tabs still receive PI alerts, at a lower polling rate.
  let pollTick = 0;
  pollTimer = setInterval(() => { if (!document.hidden || ++pollTick % 5 === 0) fetchState(); }, 2000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) fetchState(); });
  browserTimer = setInterval(() => {
    if (!stopped && currentInspTab === "browser" && !document.querySelector(".app-shell").classList.contains("inspector-closed")) {
      refreshBrowserPanel(false);
    }
  }, 4000);
  eventTimer = setInterval(() => {
    if (!stopped && currentView === "activity" && selectedWorkMemberId) {
      const ms = state && state.dispatch && state.dispatch.member_states && state.dispatch.member_states[selectedWorkMemberId];
      if (ms && (ms.state === "running" || ms.state === "stalled" || ms.state === "queued")) refreshMemberWork();
    }
  }, 2500);
})();
