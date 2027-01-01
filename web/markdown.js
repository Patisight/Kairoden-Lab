/* markdown.js — XSS-safe GFM Markdown renderer with dynamic @member highlighting */
(function (global) {
  "use strict";

  function escHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    const u = String(url || "").trim();
    return /^(https?:\/\/|mailto:)/i.test(u) ? u : "";
  }

  const FILE_EXTS = "(?:md|txt|csv|json|jsonl|py|js|css|html|bib|ris|tex|log|pdf|yaml|yml|toml|zip|png|jpg|jpeg|webp|svg|docx|xlsx)";
  // QA-10: Match ANY safe project-relative file path (including Chinese folders like SCI综述_.../R6_TEMC_13页/main.pdf)
  const REL_FILE_RE = new RegExp(`^(?:\\.\\/)?((?:[^\\s\`|<>"':\\\\/]+\\/)*[^\\s\`|<>"':\\\\/]+\\.${FILE_EXTS})$`, "i");
  const PROSE_FILE_RE = new RegExp(`(^|[\\s（(【\\[：:,，;；])((?:[^\\s\`|<>"':\\\\/（）()【】\\[\\]，,；;：:]+\\/)+[^\\s\`|<>"':\\\\/（）()【】\\[\\]，,；;：:]+\\.${FILE_EXTS})(?=$|[\\s）)】\\]，,。；;：:!！?？])`, "gi");

  let currentBaseDir = "";
  let memberTokens = []; // [{token, color}] sorted longest-first

  function setMembers(members) {
    const map = [];
    (members || []).forEach((m) => {
      if (m.id) map.push({ token: String(m.id), color: m.avatar_color || "#3b82f6" });
      if (m.name && m.name !== m.id) map.push({ token: String(m.name), color: m.avatar_color || "#3b82f6" });
    });
    map.push({ token: "anti-gravity", color: "#8b5cf6" });
    map.push({ token: "all", color: "#3b82f6" });
    map.push({ token: "全员", color: "#3b82f6" });
    map.push({ token: "user", color: "#2563eb" });
    map.push({ token: "pi", color: "#2563eb" });
    map.sort((a, b) => b.token.length - a.token.length);
    memberTokens = map;
  }

  function escapeRe(s) {
    return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  function resolveRelLink(rawUrl) {
    let u = String(rawUrl || "").replace(/&amp;/g, "&").trim();
    if (!u || /^(https?:\/\/|mailto:|#|file:)/i.test(u)) return "";
    u = u.replace(/^\.\//, "").split("#")[0];
    if (u.includes("..") || /^[A-Za-z]:/.test(u) || u.startsWith("/")) return "";
    if (!new RegExp(`\\.${FILE_EXTS}$`, "i").test(u)) return "";
    if (!u.includes("/") && currentBaseDir) return `${currentBaseDir}/${u}`;
    if (u.startsWith("../") && currentBaseDir) {
      const parts = currentBaseDir.split("/").filter(Boolean);
      const ups = u.split("/");
      while (ups[0] === "..") { ups.shift(); parts.pop(); }
      return parts.concat(ups).join("/");
    }
    return u;
  }

  function renderInline(raw) {
    const tokens = [];
    function stash(html) {
      const id = tokens.length;
      tokens.push(html);
      return `\u0000${id}\u0000`;
    }

    // 1. Inline code + clickable file paths (also supports semicolon-separated artifact lists!)
    let s = String(raw || "").replace(/`([^`\n]+)`/g, (_, code) => {
      const cleaned = code.trim();
      if (cleaned.includes(";") && cleaned.includes("/")) {
        const parts = cleaned.split(";").map((x) => x.trim()).filter(Boolean);
        if (parts.length > 1 && parts.every((p) => !p.includes("..") && REL_FILE_RE.test(p))) {
          return stash(parts.map((p) => {
            const rel = p.replace(/^\.\//, "");
            return `<button type="button" class="md-file-link" data-file="${escHtml(rel)}" title="点击预览或下载 ${escHtml(rel)}">${escHtml(rel)}</button>`;
          }).join(" "));
        }
      }
      const fm = cleaned.match(REL_FILE_RE);
      if (fm && !cleaned.includes("..") && !/^[A-Za-z]:/.test(cleaned) && (cleaned.includes("/") || /^(?:AGENTS|README|SEARCH)\.md$/i.test(cleaned))) {
        const rel = (fm[1] || cleaned).replace(/^\.\//, "");
        return stash(
          `<button type="button" class="md-file-link" data-file="${escHtml(rel)}" title="点击在右侧预览或下载">${escHtml(cleaned)}</button>`
        );
      }
      return stash(`<code class="md-code">${escHtml(code)}</code>`);
    });

    // 2. Escape raw HTML before inserting markup
    s = escHtml(s);

    // 3. Markdown links (including PDF, ZIP, images, CSV, etc.)
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
      const su = safeUrl(url.replace(/&amp;/g, "&"));
      if (su) return stash(`<a class="md-link" href="${escHtml(su)}" target="_blank" rel="noopener noreferrer">${label}</a>`);
      const rel = resolveRelLink(url);
      if (rel) return stash(`<button type="button" class="md-file-link" data-file="${escHtml(rel)}" title="点击预览 ${escHtml(rel)}">${label}</button>`);
      return `[${label}](${url})`;
    });

    // 4. Bare URLs
    s = s.replace(/(https?:\/\/[^\s<>"')\]]+)/g, (m) => {
      const url = m.replace(/&amp;/g, "&");
      return stash(`<a class="md-link" href="${escHtml(url)}" target="_blank" rel="noopener noreferrer">${escHtml(url)}</a>`);
    });

    // 4b. Plain prose project-relative file paths (e.g. SCI综述_.../R6_TEMC_13页/main.pdf)
    s = s.replace(PROSE_FILE_RE, (full, pre, pathStr) => {
      if (pathStr.includes("..") || /^https?:/i.test(pathStr)) return full;
      const rel = pathStr.replace(/^\.\//, "");
      return `${pre}${stash(`<button type="button" class="md-file-link" data-file="${escHtml(rel)}" title="点击预览或下载 ${escHtml(rel)}">${escHtml(rel)}</button>`)}`;
    });

    // 5. Bold (handles nested *italic* and stashed code), strike, italic
    s = s.replace(/\*\*((?:(?!\*\*).)+?)\*\*/g, "<strong>$1</strong>");
    s = s.replace(/~~((?:(?!~~).)+?)~~/g, "<del>$1</del>");
    s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");

    // 5b. Obsidian wikilinks
    s = s.replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, target, alias) => {
      const rawT = target.replace(/&amp;/g, "&").trim();
      const label = (alias || rawT.split("/").pop()).trim();
      let rel = rawT.endsWith(".md") ? rawT : rawT + ".md";
      if (!rel.includes("/") || rel.startsWith("handoffs/") || rel.startsWith("inbox/")) {
        if (!rel.startsWith("team_hub/")) rel = "team_hub/" + rel;
      }
      return stash(`<button type="button" class="md-file-link" data-file="${escHtml(rel)}" title="点击预览 ${escHtml(rel)}">${escHtml(label)}</button>`);
    });

    // 6. Dynamic @mention highlighting matching custom display names & IDs
    if (memberTokens.length) {
      const union = memberTokens.map((x) => escapeRe(escHtml(x.token))).join("|");
      const re = new RegExp(`(^|[\\s>(\\uff08])@(${union})(?![A-Za-z0-9_])`, "gi");
      s = s.replace(re, (_, pre, who) => {
        const match = memberTokens.find((x) => escHtml(x.token).toLowerCase() === who.toLowerCase());
        const c = match ? match.color : "#3b82f6";
        return `${pre}<span class="mention-chip" style="color:${escHtml(c)};background:${escHtml(c)}22">@${who}</span>`;
      });
    }

    return s.replace(/\u0000(\d+)\u0000/g, (_, idx) => tokens[Number(idx)] || "");
  }

  function isTableSep(line) {
    return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(line);
  }

  function splitTableRow(line) {
    let t = line.trim();
    if (t.startsWith("|")) t = t.slice(1);
    if (t.endsWith("|")) t = t.slice(0, -1);
    return t.split("|").map((c) => c.trim());
  }

  function renderMarkdown(md, opts) {
    const prevBase = currentBaseDir;
    if (opts && typeof opts.baseDir === "string") currentBaseDir = opts.baseDir.replace(/\/+$/, "");
    let src = String(md || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    const out = [];

    const fmMatch = src.match(/^---\n([\s\S]*?)\n---\n?/);
    if (fmMatch && /^[a-zA-Z_][\w-]*:/m.test(fmMatch[1])) {
      const pairs = fmMatch[1]
        .split("\n")
        .map((ln) => ln.trim())
        .filter((ln) => ln && ln.includes(":"))
        .map((ln) => {
          const idx = ln.indexOf(":");
          return `<span class="md-fm-item"><b>${escHtml(ln.slice(0, idx).trim())}</b>: ${escHtml(ln.slice(idx + 1).trim())}</span>`;
        });
      if (pairs.length) out.push(`<div class="md-frontmatter">${pairs.join("")}</div>`);
      src = src.slice(fmMatch[0].length);
    }

    const lines = src.split("\n");
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }

      const fence = line.match(/^```([\w.+-]*)\s*$/);
      if (fence) {
        const lang = fence[1] || "";
        const codeLines = [];
        i++;
        while (i < lines.length && !/^```\s*$/.test(lines[i])) { codeLines.push(lines[i]); i++; }
        if (i < lines.length) i++;
        out.push(
          `<div class="md-pre-wrap"><div class="md-pre-head"><span>${escHtml(lang || "text")}</span>` +
          `<button type="button" class="md-copy-btn">复制</button></div>` +
          `<pre class="md-pre"><code>${escHtml(codeLines.join("\n"))}</code></pre></div>`
        );
        continue;
      }

      if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { out.push('<hr class="md-hr" />'); i++; continue; }

      const hm = line.match(/^(#{1,6})\s+(.+)$/);
      if (hm) {
        const lvl = hm[1].length;
        out.push(`<h${lvl} class="md-h md-h${lvl}">${renderInline(hm[2].trim())}</h${lvl}>`);
        i++;
        continue;
      }

      if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const headers = splitTableRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].includes("|")) { rows.push(splitTableRow(lines[i])); i++; }
        let html = '<div class="md-table-wrap"><table class="md-table"><thead><tr>';
        headers.forEach((h) => { html += `<th>${renderInline(h)}</th>`; });
        html += "</tr></thead><tbody>";
        rows.forEach((r) => {
          html += "<tr>";
          headers.forEach((_, ci) => { html += `<td>${renderInline(r[ci] || "")}</td>`; });
          html += "</tr>";
        });
        html += "</tbody></table></div>";
        out.push(html);
        continue;
      }

      if (/^\s*>/.test(line)) {
        const bq = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) { bq.push(lines[i].replace(/^\s*>\s?/, "")); i++; }
        out.push(`<blockquote class="md-quote">${renderMarkdown(bq.join("\n"))}</blockquote>`);
        continue;
      }

      if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
        const ordered = /^\s*\d+[.)]\s+/.test(line);
        const baseIndent = (line.match(/^(\s*)/) || ["", ""])[1].length;
        const tag = ordered ? "ol" : "ul";
        const items = [];
        while (i < lines.length) {
          const cur = lines[i];
          const curIndent = (cur.match(/^(\s*)/) || ["", ""])[1].length;
          const m = ordered ? cur.match(/^\s*\d+[.)]\s+(.+)$/) : cur.match(/^\s*[-*+]\s+(.+)$/);
          if (m && curIndent === baseIndent) {
            const body = m[1];
            const cb = body.match(/^\[( |x|X)\]\s+(.*)$/);
            let inner = cb
              ? `<input type="checkbox" disabled ${cb[1].toLowerCase() === "x" ? "checked" : ""} /> <span>${renderInline(cb[2])}</span>`
              : renderInline(body);
            const liCls = cb ? ' class="md-task-item"' : "";
            i++;
            const subBullets = [];
            const subQuotes = [];
            while (i < lines.length) {
              const nx = lines[i];
              if (!nx.trim()) break;
              const nxIndent = (nx.match(/^(\s*)/) || ["", ""])[1].length;
              if (nxIndent <= baseIndent) break;
              const sm = nx.match(/^\s*[-*+]\s+(.+)$/);
              const qm = nx.match(/^\s*>\s?(.*)$/);
              if (sm) subBullets.push(`<li>${renderInline(sm[1])}</li>`);
              else if (qm) subQuotes.push(qm[1]);
              else inner += `<br />${renderInline(nx.trim())}`;
              i++;
            }
            if (subQuotes.length) inner += `<blockquote class="md-quote">${renderMarkdown(subQuotes.join("\n"))}</blockquote>`;
            if (subBullets.length) inner += `<ul class="md-list md-list-nested">${subBullets.join("")}</ul>`;
            items.push(`<li${liCls}>${inner}</li>`);
          } else break;
        }
        out.push(`<${tag} class="md-list">${items.join("")}</${tag}>`);
        continue;
      }

      const para = [line];
      i++;
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(?:```|#{1,6}\s|\s*>|\s*[-*+]\s|\s*\d+[.)]\s|\s*(?:-{3,}|\*{3,})\s*$)/.test(lines[i]) &&
        !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))
      ) {
        para.push(lines[i]);
        i++;
      }
      out.push(`<p class="md-p">${para.map((pl) => renderInline(pl)).join("<br />")}</p>`);
    }

    currentBaseDir = prevBase;
    return out.join("\n");
  }

  global.EMCMarkdown = { render: renderMarkdown, escHtml: escHtml, setMembers: setMembers };
})(window);
