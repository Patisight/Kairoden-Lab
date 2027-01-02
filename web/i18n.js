/* i18n.js — Zero-dependency, lossless Chinese ↔ English UI switcher for Kairoden Lab */
(function (global) {
  "use strict";

  const STORAGE_KEY = "kairoden-lang";
  const origTextMap = new WeakMap();
  const origAttrMap = new WeakMap();

  const SKIP_TAGS = new Set(["SCRIPT", "STYLE", "CODE", "PRE", "NOSCRIPT"]);
  const SKIP_SELECTOR = ".bubble-content, .md-body, .file-preview-body, .raw-log, .st-msg.user .st-bubble, #reportPreview, [data-i18n-skip]";

  // Exact trimmed Chinese -> English phrase dictionary (UI chrome only)
  const DICT = {
    // Brand & Left Rail
    "在岗成员 (": "Members (",
    "默认科研协作项目": "Default Workspace",
    "本地已连接": "Local Connected",
    "连接断开": "Disconnected",
    "项目": "Projects",
    "群组": "Channels",
    "+ 送审": "+ Review",
    "科研群": "Research",
    "独立审核": "Review",
    "群聊": "Chat",
    "工作台": "Workbench",
    "看板": "Board",
    "文献": "Literature",
    "记忆与方法": "Memory & Rules",
    "成员设置": "Settings",
    "自动调度: 开启": "Auto-Dispatch: ON",
    "自动调度: 已暂停": "Auto-Dispatch: PAUSED",
    "提醒": "Notify",
    "提醒开": "Alerts ON",
    "浅色": "Light",
    "深色": "Dark",
    "关闭": "Close",
    "返回科研群": "Research",
    "独立送审": "New Review",
    "回传报告": "Return Report",
    "新复审": "Re-review",
    "侧栏": "Sidebar",
    "团队群聊": "Team Chat",
    "成员工作台": "Member Workbench",
    "任务看板": "Task Board",
    "文献库": "Literature",
    "记忆与方法论": "Memory & Playbook",
    "成员与设置": "Members & Settings",
    "长期目标": "Goal",
    "点击设置长期目标": "Set long-term goal",
    "未指定主责": "No Lead",
    "编辑": "Edit",
    "清除": "Clear",
    "检索": "Search",
    "🔍 历史": "🔍 History",
    "全部发言人": "All Senders",
    "PI（你）": "PI (You)",
    "系统": "System",
    "全员": "All",

    // Composer & Routing
    "群聊 / 多选 @": "Chat / Multi-@",
    "分派阶段任务": "Assign Stage",
    "自动唤醒": "Auto-wake",
    "仅告知": "FYI only",
    "并行全部": "All parallel",
    "引用文件": "Attach",
    "发送": "Send",
    "发给:": "To:",
    "发给：": "To:",
    "回复": "Reply",
    "⚡ 立即插话": "⚡ Interrupt",
    "📥 温和注入": "📥 Inject",
    "⏳ 排到本轮后": "⏳ Queue",
    "展开全文 ▼": "Show more ▼",
    "收起全文 ▲": "Show less ▲",
    "收起 ▲": "Collapse ▲",
    "展开 ▼": "Expand ▼",
    "展开": "Expand",
    "收起": "Collapse",
    "取消": "Cancel",
    "保存": "Save",
    "确定": "OK",
    "创建": "Create",
    "确认": "Confirm",
    "刷新": "Refresh",
    "下载": "Download",
    "新窗口": "Open Tab",
    "预览": "Preview",
    "返回编辑": "Edit",
    "删除": "Delete",
    "归档": "Archive",
    "恢复": "Restore",
    "恢复显示": "Unarchive",
    "恢复启用": "Restore",
    "启用": "Enable",
    "停用": "Disable",
    "暂离": "Pause",
    "克隆": "Clone",
    "测试": "Test",
    "唤醒": "Wake",
    "中止": "Stop",
    "重试": "Retry",
    "看进度": "Progress",
    "终端": "Terminal",
    "开终端": "Terminal",
    "新会话": "New Session",
    "压缩换新": "Compact",
    "全部 →": "All →",
    "查看全文 →": "Full Log →",
    "重新扫描": "Rescan",
    "扫描新下载": "Scan Downloads",

    // Member Status & Roles
    "空闲": "Idle",
    "空闲待命": "Idle",
    "干活中": "Running",
    "疑似卡住": "Stalled?",
    "排队中": "Queued",
    "未检测到": "Not Found",
    "已停用": "Disabled",
    "等你处理": "Needs You",
    "订阅异常": "Auth Error",
    "已暂离": "Paused",
    "已完成": "Done",
    "失败": "Failed",
    "已取消": "Cancelled",
    "超时": "Timeout",
    "已跳过": "Skipped",
    "待办": "To Do",
    "进行中": "In Progress",
    "待评审": "Review",
    "待审": "Review",
    "阻塞": "Blocked",
    "积压": "Backlog",
    "通过": "Pass",
    "部分引文缺失": "Some Citations Missing",
    "已核查忽略": "Dismiss Alert",
    "退修": "Revise",
    "重开核查": "Re-verify",
    "发起独审": "Start Review",
    "新一轮复审": "New Review Round",
    "完全访问": "Full Access",
    "只读": "Read-only",
    "规划只读": "Plan-only",
    "工作区可写": "Workspace Write",
    "Yolo 全开": "Yolo",
    "全自动": "Auto",
    "自动编辑": "Auto Edit",
    "受控": "Guarded",
    "已就绪": "Ready",
    "跨平台自动识别": "Auto-detected",
    "已交稿·免重跑": "Delivered",
    "未完成": "Incomplete",
    "已执行": "Applied",
    "已忽略": "Dismissed",
    "执行失败": "Failed",
    "待审提议": "Pending",
    "已归档": "Archived",
    "待确认": "Pending",
    "待处理": "Waiting",
    "等待处理": "Waiting",
    "已作答": "Answered",
    "已恢复": "Resumed",
    "已取得原文": "Downloaded",
    "仍受限": "Restricted",

    // Member Workbench
    "🔧 技术日志": "🔧 Tech Log",
    "👁 返回人话视图": "👁 Summary View",
    "清理旧日志": "Clean Logs",
    "暂无运行记录": "No runs yet",
    "💬 去群聊叫它": "💬 Message in Chat",
    "⚡ 去插话给它": "⚡ Steer Now",
    "⚡ 打断并重试": "⚡ Interrupt & Retry",
    "↻ 重跑这一轮": "↻ Rerun",
    "✨ 问管家诊断": "✨ Diagnose",
    "💬 有没有做完 / 为什么还没汇报": "💬 Completion Status & Why Quiet",
    "请选择上方任意一位成员，查看它现在做到哪了、产出了哪些文件、以及像日常对话一样清晰的工作过程。":
      "Select any member above to inspect current progress, produced files, and step-by-step activity.",

    // Board & Literature
    "当前活跃": "Active",
    "等待 PI 材料": "Waiting on PI",
    "文件已变更": "Files Changed",
    "全部（含历史归档）": "All (incl. Archived)",
    "+ 新建任务": "+ New Task",
    "本稿引用与案例": "Draft Citations & Cases",
    "课题文献索引 (Step1)": "Project Index",
    "全部": "All",
    "有本地 PDF": "Has PDF",
    "待补全文": "Missing PDF",
    "高优先": "High Priority",
    "读PDF": "Read PDF",
    "DOI打开": "Open DOI",
    "浏览器打开": "Open in Browser",
    "加载文献与本稿引用…": "Loading literature…",
    "引文": "Citation",
    "BibTeX 键": "BibTeX Key",
    "DOI / WoS": "DOI / Index",
    "关联案例与证据": "Cases & Evidence",
    "状态": "Status",
    "操作": "Actions",
    "行号": "Row",
    "优先": "Prio",
    "主题": "Topic",
    "题名": "Title",
    "有 PDF": "PDF",
    "待补": "Missing",

    // Memory & Playbook
    "项目记忆（当前群隔离）": "Project Memory (Scoped)",
    "共享方法论（跨项目精炼）": "Shared Playbook (Cross-Project)",
    "具体群聊、工作记录与会话严格按群隔离": "Chat, worklogs, and CLI sessions stay strictly isolated per channel.",
    "跨项目共享精炼方法论与批判边界 · 旧版自动归档不污染日常记忆": "Distilled cross-project methods with critical boundaries · Older versions auto-archive.",
    "共享记忆文档（当前群共用）": "Shared Memory Docs (Current Channel)",
    "当前文件锁": "Active File Locks",
    "请选择左侧文档": "Select a document on the left",
    "保存文档": "Save Doc",
    "科研方法": "Research",
    "审核技巧": "Review",
    "通用准则": "Common",
    "含历史归档": "Show Archived",
    "含已归档": "Show Archived",
    "✨ 管家帮审": "✨ Steward Audit",
    "+ 提炼经验": "+ Add Rule",
    "✨ 问管家": "✨ Ask Steward",
    "✨ 问": "✨ Ask",
    "✨ 管家体检": "✨ Checkup",
    "✨ 管家解读": "✨ Explain",
    "✨ 管家盯进度": "✨ Track Progress",
    "通过并启用": "Approve",
    "撤回待审": "Withdraw",
    "通用": "Common",
    "科研": "Research",
    "审核": "Review",
    "暂无待审方法论提议。": "No pending playbook proposals.",
    "版本修订与归档历史（不注入日常上下文，仅按需回查）": "Revision & Archive History (not injected into daily prompts)",
    "暂无历史修订快照。": "No historical snapshots yet.",
    "原则：精炼、抽象、附批判边界；日常只注入活跃条目，旧版自动移入档案，遇新证据须独立核验勿照搬。":
      "Keep rules concise with explicit boundaries. Only active rules enter prompts; older versions archive automatically.",

    // Deliverable / Review Banners
    "查看正文 PDF": "View PDF",
    "源码包下载": "Download Source",
    "发起独立审核": "Start Review",
    "同步最新目标": "Sync Goal",
    "沿用旧快照": "Keep Snapshot",
    "为新版本建复审轮次": "New Review Round",
    "追加结论更正": "Add Clarification",
    "揭盲并并排对比": "Reveal & Compare",
    "全部恢复": "Resume All",
    "全部忽略": "Dismiss All",

    // Settings
    "团队成员与平台设置": "Team Members & Platform Settings",
    "📜 版本与问题日志": "📜 Versions & Issues",
    "刷新 CLI 与模型": "Refresh CLIs",
    "测试全员连通": "Ping All",
    "+ 新增成员": "+ Add Member",
    "本机 Agent 引擎自动探测与自定义路径（跨平台通用）": "Local Agent Engine Discovery & Custom Paths",
    "↻ 重新扫描本机": "↻ Rescan",
    "保存路径并重测": "Save & Rescan",
    "+ 建成员": "+ Add Member",
    "全局协作安全与日志策略": "Global Safety & Log Policies",
    "保存全局策略": "Save Policy",
    "最大连续协作跳数": "Max Collaboration Hops",
    "单轮最大自动任务数": "Max Auto Jobs per Round",
    "单次总超时（秒）": "Command Timeout (s)",
    "疑似卡住提醒阈值（静默秒）": "Stall Warning (idle s)",
    "静默卡死自动终止（秒）": "Stall Auto-Stop (idle s)",
    "最多保留日志文件数": "Max Log Files",
    "日志总容量上限（MB）": "Max Total Logs (MB)",
    "单条日志截断上限（KB）": "Max Single Log (KB)",
    "上下文预警阈值（Token）": "Context Warning (tokens)",
    "发布新阶段任务时自动重置全员会话": "Reset sessions on new stage assignment",
    "多人 @ 含 Lead 时先由 Lead 汇总防抢答": "Route multi-@ with Lead to Lead first",

    // Right Inspector & Browser
    "运行与锁": "Queue",
    "文件预览": "Files",
    "浏览器": "Browser",
    "✨ 管家": "✨ Steward",
    "最近任务（最多 8 条）": "Recent Jobs (max 8)",
    "文件锁": "File Locks",
    "当前无活动文件锁。": "No active file locks.",
    "共享工作记录": "Shared Worklog",
    "暂无工作记录，成员产出后自动汇总于此。": "No worklog entries yet.",
    "最近决策": "Recent Decisions",
    "点击群聊里的文件路径即可预览": "Click any file path in chat to preview",
    "暂未打开文件。群聊中的 Markdown、PDF、CSV、图片及源码包均可直接预览或下载。":
      "No file open. Click Markdown, PDF, CSV, image, or archive links in chat to preview or download.",
    "打开": "Open",
    "前往": "Go",
    "关": "Off",
    "人工接管回查记录": "Human Handoff Records",
    "暂无人工登录/验证接管记录": "No human handoff records",
    "自动归档下载": "Archived Downloads",
    "暂无新下载记录": "No downloaded files yet",
    "研究浏览器未启动": "Browser Not Running",
    "本群暂时没有浏览器标签页": "No browser tabs for this channel",
    "独立干净 Chrome/Edge 配置：完成一次所在机构图书馆 / CARSI 登录，各成员即可共用登录态并按群组与角色分配独立标签页。":
      "Isolated Chrome/Edge profile: sign in once to your institution SSO/library so members share cookies in separate tabs.",
    "项目共享简报 (01_PROJECT_BRIEF.md)": "Project Brief (01_PROJECT_BRIEF.md)",
    "共享工作记录 (08_WORKLOG.md)": "Shared Worklog (08_WORKLOG.md)",
    "项目协作规则 (AGENTS.md)": "Project Rules (AGENTS.md)",
    "无活动锁": "No active locks",
    "当前项目尚未生成 11_文献工作索引.csv，也没有下载 PDF。": "No literature index CSV or downloaded PDFs found yet.",
    "同一底层引擎（如 Antigravity）可创建任意多个自定义命名成员、搭配不同模型和权限；科研与审核角色分群运行。克隆只复制配置，模型或职责变更后自动开始新会话。":
      "Create multiple custom-named members per engine with independent models and permissions. Research and review roles run in isolated channels.",
    "自动扫描本机已安装的 CLI 与浏览器；若安装在非标准位置可手动填入路径覆盖（或通过环境变量 ":
      "Auto-scans installed CLIs and browsers; enter custom paths below to override (or set ",
    " 指定）。": ").",
    "模型": "Model",
    "风格": "Style",
    "当前会话": "Session",
    "待启动": "Not started",
    "每次新建": "Fresh per run",
    "其他群": "Other room",
    "默认": "Default",
    "实任务结果": "Last Result",
    "配置来源": "Config Source",
    "配置提醒": "Config Note",
    "兼容告警": "Compat Warning",
    "职责": "Duty",
    "健康状态": "Health",
    "末轮用量": "Last Turn",
    "稳定性与并发调度": "Stability & Concurrency",
    "浏览器与文献工具": "Browser & Literature",
    "人机交互与可观测性": "UX & Observability",
    "模型配置与权限": "Models & Permissions",
    "界面布局与体验": "Layout & UI",
    "目标、审核与调度": "Goals, Review & Routing",
    "引擎适配与验证": "Engine Adapters",
    "方法论与群组体验": "Playbook & Channels",
    "质量整改（QA-01~QA-17）": "Quality Sweep (QA-01–17)",
    "内置管家与三层记忆治理": "Steward & 3-Tier Memory",
    "开源通用化、多引擎适配与更新机制": "OSS, Engines & Updater",
    "加载成员工作台失败：未启用自动调度": "Workbench unavailable: start without --no-dispatch to enable auto-dispatch.",
    "独立审稿员": "Reviewer",

    // Steward Panel
    "巡检": "Audit",
    "简报": "Brief",
    "记忆": "Memory",
    "设置": "Settings",
    "立即开启": "Enable Now",
    "Kairoden 管家当前已关闭（零后台占用）。": "Steward is disabled (zero background overhead).",
    "🔒 仅你与管家私密可见，绝不发进群聊 · Alt+G 呼出": "🔒 Private to you, never posted to chat · Alt+G",
    "批准执行": "Approve",
    "忽略": "Dismiss",
    "填入群聊框": "Use Draft",
    "批准方法论": "Approve Rule",
    "归档方法论": "Archive Rule",
    "合并精炼方法论": "Merge Rules",
    "修订方法论": "Revise Rule",
    "更新阶段/版本": "Update Stage",
    "调整任务": "Update Task",
    "同步审核目标": "Sync Review Goal",
    "释放文件锁": "Release Lock",
    "发送温和提醒": "Send Reminder",
    "群聊指令草稿": "Chat Draft",
    "存入长期记忆": "Save Memory",
    "审读待审方法论": "Review Pending Rules",
    "精炼重叠旧规则": "Consolidate Rules",
    "解读审稿意见": "Explain Reviews",
    "巡检审稿规范": "Audit Review",
    "查任务漏项与漂移": "Check Tasks & Drift",
    "5行进展简报": "5-Line Brief",
    "5行态势简报": "5-Line Status Brief",
    "翻译最新报错": "Explain Latest Error",
    "全面巡检": "Full Audit",
    "全面巡检修复": "Audit & Fix",
    "帮我拟发群指令": "Draft Group Message",
    "管家正在阅读上下文并整理人话建议…": "Steward is analyzing context…",
    "管家正在对比现行规则并整理人话建议…": "Comparing against active rules…",
    "管家正在分析全项目巡检项并拟定修复卡…": "Analyzing project audit items…",
    "管家正在阅读三层记忆与项目上下文…": "Reading 3-tier memory & context…",

    // Modals
    "新增团队成员": "Add Team Member",
    "保存成员": "Save Member",
    "显示名称（可自由命名）": "Display Name",
    "成员 ID（用于 @id，新建自动生成）": "Member ID (for @id)",
    "底层引擎": "Engine",
    "头像文字 (≤4字)": "Avatar Text (≤4)",
    "头像颜色": "Avatar Color",
    "所属群组": "Channel",
    "独立审核群": "Review Group",
    "快速填写职责": "Duty Template",
    "保留自定义职责": "Keep Custom Duty",
    "分工定位标签": "Role Tag",
    "角色职责边界（每次唤醒自动注入，防分工越界）": "Role Boundary (injected on wake)",
    "ZCode 供应商": "ZCode Provider",
    "仅临时排序，绝不改写原密钥配置。": "Temporary ordering only; never modifies credentials.",
    "模型选择": "Model",
    "思考强度": "Reasoning Effort",
    "权限模式（默认全开）": "Permission Mode",
    "单次超时 / 秒（0=全局）": "Timeout / sec (0 = global)",
    "后台自动跳过权限确认（Turbo 全自动）": "Skip permission prompts automatically",
    "每次唤醒都开新会话": "Start fresh session on every wake",
    "启用该成员": "Enabled",
    "沟通风格预设": "Persona Preset",
    "自定义角色提示词 / 补充偏好（可选）": "Custom Persona / Instructions (optional)",
    "新建协作项目": "New Project",
    "项目名称": "Project Name",
    "本地项目文件夹路径": "Local Project Path",
    "只读归档子目录（每行一个，可选）": "Read-only Subfolders (one per line, optional)",
    "创建并切换": "Create & Switch",
    "新建独立审核群": "New Independent Review Group",
    "关联交付任务": "Linked Task",
    "审核版本标签（如 v1 / v2-复审）": "Review Version Tag (e.g. v1 / v2)",
    "选择独立审稿员（选 ≥2 人自动启用背对背盲审与各自工作目录）": "Select Reviewers (≥2 enables blind isolation & separate dirs)",
    "冻结待审文件清单（每行一个相对路径，自动记录大小与 SHA-256）": "Frozen Files (one relative path per line, auto SHA-256)",
    "审核方向与验收标准（可选，也可进群再发）": "Review Criteria (optional; can add after entering)",
    "建群后立即唤醒所选审稿员（默认不勾选，建议先入群提要求）": "Wake reviewers immediately (unchecked lets you brief first)",
    "建群并进入（先提要求）": "Create & Enter",
    "确认综合审核结论": "Final Verdict",
    "请选择": "Select…",
    "需修改": "Changes Requested",
    "证据不足": "Insufficient Evidence",
    "结论覆写理由（必填：当前选择比原报告更宽松）": "Override Rationale (required for more lenient verdict)",
    "提炼共享方法论": "Add Playbook Rule",
    "适用赛道": "Track",
    "科研方法（科研群注入）": "Research (research channel)",
    "审核技巧（审核群注入）": "Review (review channel)",
    "通用准则（全群注入）": "Common (all channels)",
    "标签（逗号分隔，可选）": "Tags (comma-separated, optional)",
    "标题（简短有力）": "Title",
    "方法要点（抽象可迁移，勿写某项目具体数值或路径）": "Rule Summary (portable principle)",
    "批判边界（何时不可照搬、遇什么情况必须重验）": "When to Question / Exceptions",
    "修订说明（旧版将自动归档留存）": "Revision Note (previous version auto-archives)",
    "保存并启用": "Save & Activate",
    "目标与分工": "Goal & Assignment",
    "长期目标 · 仅 PI 可修改": "Long-Term Goal (PI only)",
    "更改长期目标会取消本群排队任务并重置会话。调整阶段任务或版本标签将保留长期目标并自动记入变更历史。":
      "Changing the long-term goal cancels queued jobs and resets sessions. Updating stage or version keeps the goal and records history.",
    "当前主责负责人 (Lead)": "Current Lead",
    "当前交付版本标签（如 v1 / v2）": "Version Tag (e.g. v1 / v2)",
    "当前阶段任务与验收要求": "Current Stage & Acceptance Criteria",
    "同时开启新调度轮次（换版推荐，旧轮次排队单不会串台）": "Start new dispatch round (recommended for new version)",
    "保存修正": "Save Changes",
    "新建团队任务": "New Task",
    "任务标题": "Task Title",
    "负责人": "Owner",
    "优先级": "Priority",
    "P0（紧急）": "P0 (Urgent)",
    "P1（常规）": "P1 (Normal)",
    "P2（后续）": "P2 (Later)",
    "范围路径（可选）": "Scope Path (optional)",
    "具体要求": "Description",
    "验收标准": "Acceptance Criteria",
    "Kairoden Lab · 版本更新与问题统计日志": "Kairoden Lab · Versions & Issue Ledger",
    "完整 Markdown": "Full Markdown",
    "统计卡片视图": "Summary Cards",
    "检查远程更新": "Check Updates",
    "⬇ 一键 Git 更新": "⬇ Git Update",
    "正式版 (Stable)": "Stable",
    "抢先体验版 (Beta)": "Early Access (Beta)",
    "当前版本": "Current Version",
    "迭代版本总数": "Total Versions",
    "累计定位问题": "Total Issues",
    "待实机验收": "Open Checks",
    "各类问题累计数量": "Issues by Category",
    "🧠 Kairoden 管家 · 三层持久化记忆（切换模型绝不重置）": "🧠 Steward · 3-Tier Persistent Memory",
    "立即滚动压缩": "Compact Now",
    "Tier 2 · 滚动压缩摘要历史（原始对话完整留存）": "Tier 2 · Rolling Compaction Summaries (raw logs preserved)",
    "Tier 3 · 结构化长期记忆库（按需召回·带适用边界）": "Tier 3 · Curated Long-Term Memory",
    "+ 手动添加一条管家长期记忆（如你的审批偏好 / 课题关键前提）": "+ Add a long-term memory entry manually",
    "作用范围": "Scope",
    "全院通用（跨所有课题生效）": "Global (all projects)",
    "仅当前课题（隔离不串味）": "Project-scoped",
    "记忆分类": "Category",
    "PI 偏好与表达习惯": "User Preferences",
    "方法论治理原则": "Memory Curation",
    "课题关键脉络": "Project Context",
    "软件运维经验": "Operations",
    "简短标题": "Title",
    "记忆要点": "Content",
    "适用边界（可选）": "Boundary (optional)",
    "✨ Kairoden 管家 · 双模式引擎与安全设置": "✨ Steward · Dual-Mode Engine & Safety",
    "启用 Kairoden 管家（关闭后零后台占用，平台 100% 退回纯净模式）": "Enable Steward (off = zero background overhead)",
    "驱动模式（任何切换均保持同一份本地三层记忆，绝不重置）": "Engine Mode (memory persists across all switches)",
    "双模式自动（推荐：优先直连 API，未填 Key 或断连自动无缝切本机 DSH）": "Auto Dual-Mode (API first, local DSH fallback)",
    "仅直连 API（DeepSeek / OpenAI 兼容接口）": "Direct API only (OpenAI-compatible)",
    "仅本机 DeepSeek Harness（免额外 Key，只读沙箱）": "Local DeepSeek Harness only (read-only)",
    "直连 API Base URL": "API Base URL",
    "直连模型名": "API Model",
    "直连 API Key（安全存本地独立文件，永不回传明文；留空保持不变）": "API Key (stored locally, never returned; blank keeps current)",
    "清空 Key": "Clear Key",
    "本机 DSH 备用模型": "Local DSH Fallback Model",
    "自动滚动压缩阈值（轮数）": "Auto-Compact Threshold (turns)",
    "压缩后保留最近原话（轮数）": "Keep Recent Turns",
    "开启静默巡检徽标（纯本地零开销检测遗漏与待审项，不弹窗打扰）": "Quiet Local Audit Badge (zero token cost)",
    "测试连通性": "Test Connection",
    "保存设置": "Save Settings",
    "Kairoden Lab 已安全关闭": "Kairoden Lab Stopped Safely",
    "后台服务和调度器已停止，所有项目记录、群聊消息、自定义成员、配置与会话上下文均保存在本地磁盘。下次运行本地启动脚本（":
      "Server and dispatcher stopped. All local data, chats, members, and sessions are safely stored on disk. Run ",
    "）即可恢复。": " to restart.",
    "加载版本与问题统计…": "Loading version ledger…",
    "正在读取本地 Git 状态…": "Reading local Git status…",
    "加载三层记忆统计…": "Loading 3-tier memory stats…",
    "问 →": "Ask →",
  };

  // Dynamic placeholder & title translations
  const ATTR_DICT = {
    "输入消息… 可点击上方成员标签精准多选 @ 任意 1~N 人，或输入 @ 联想；Ctrl+Enter 发送":
      "Type a message… Click chips above for multi-@ or type @ to mention; Ctrl+Enter to send",
    "输入消息… 点击上方标签可精准多选 @ 1~N 人，或文内输入 @ 联想；Ctrl+Enter 发送":
      "Type a message… Click chips above for multi-@ or type @ to mention; Ctrl+Enter to send",
    "关闭后仅留记录，不自动启动 Agent": "Log only without waking agents",
    "仅告知或签收，不触发任何成员回复或续跑（QA-08）": "FYI / ack only — never wakes agents",
    "切换查看该成员的历史运行轮次": "Switch historical run",
    "输入 #消息号（如 #12）或关键词回车检索全历史…": "Enter #ID (e.g. #12) or keyword to search full history…",
    "搜索项目文件（如 05_综述、BRIEF、AGENTS）…": "Search project files (e.g. README, BRIEF, main.pdf)…",
    "搜引文 / 案例 / DOI / 主题…": "Search citations / cases / DOI / topic…",
    "搜标题 / 边界 / 标签…": "Search title / boundary / tags…",
    "输入网址（如 ieeexplore.ieee.org）": "Enter URL (e.g. ieeexplore.ieee.org)",
    "随口问管家：如“帮我用人话解释 #7”或“帮我草拟一段发给 Codex 的要求”…":
      "Ask Steward privately: e.g. 'Explain rule #7 in plain terms' or 'Draft a message for Codex'…",
    "GitHub 仓库（如 Patisight/Kairoden-Lab，绑定 Git remote 后自动识别）":
      "GitHub repo (e.g. Patisight/Kairoden-Lab; auto-detected from git remote)",
    "GitHub 仓库（如 owner/kairoden-lab，绑定 Git remote 后自动识别）":
      "GitHub repo (e.g. owner/kairoden-lab; auto-detected from git remote)",
    "自动探测，或填入 agy 可执行文件完整路径": "Auto-detected, or enter custom agy binary path",
    "自动探测，或填入 codex 可执行文件完整路径": "Auto-detected, or enter custom codex binary path",
    "自动探测，或填入 dsh / dsh.cmd 路径": "Auto-detected, or enter custom dsh binary path",
    "自动探测，或填入 opencode 可执行文件路径": "Auto-detected, or enter custom opencode binary path",
    "自动探测，或填入 zcode.cjs / zcode 路径": "Auto-detected, or enter custom zcode path",
    "自动探测，或填入 chrome / msedge 路径": "Auto-detected, or enter custom Chrome/Edge path",
    "例如：docs/manuscript/main.pdf": "e.g. docs/manuscript/main.pdf",
    "如 v1": "e.g. v1",
    "如 docs/literature/": "e.g. docs/literature/",
    "输入新 sk-... 密钥（可选）": "Enter new API key sk-... (optional)",
    "切换中英文界面": "Switch UI language (中文 / English)",
    "切换深浅色主题": "Toggle Light / Dark theme",
    "查看版本更新、问题统计与远程更新": "Versions, issue ledger & remote updates",
    "抢先体验版（测试中，点击查看更新或切换正式版通道）": "Early Access (Beta) — click for updates or switch channel",
    "程序目录：": "Program dir:",
    "个人数据目录（更新不覆盖）：": "User data dir (preserved on update):",
    "环境变量指定": "KAIRODEN_HOME",
    "便携原地模式": "Portable Mode",
    "系统标准目录": "OS Standard Dir",
    "扩展插件（可选 · 按需启用，不内置进核心）": "Extension Plugins (Optional · Off Core)",
    "输入插件本地文件夹路径（含 kairoden_plugin.json）": "Local plugin directory path (with kairoden_plugin.json)",
    "+ 添加插件": "+ Add Plugin",
    "启动界面": "Start UI",
    "打开界面": "Open UI",
    "停止界面": "Stop UI",
    "移除": "Remove",
    "切换科研课题项目": "Switch project",
    "新建项目": "New project",
    "新建独立审核群": "New independent review group",
    "新增或克隆成员": "Add or clone member",
    "重新检测 CLI 与模型清单": "Rescan CLIs & models",
    "开启桌面提醒（待确认/需登录时弹窗）": "Enable desktop alerts",
    "点击编辑长期目标与阶段任务": "Edit long-term goal & stage",
    "点击编辑阶段任务或切换主责 Lead": "Edit stage task or Lead",
    "检索全部历史消息（含 #消息号 / 关键词 / 成员 / 任务）": "Search full chat history",
    "拖动调节左栏宽度，双击还原": "Drag to resize left rail, double-click to reset",
    "拖动调节右侧栏宽度（阅读 PDF/浏览器时可拉宽），双击还原": "Drag to resize sidebar, double-click to reset",
    "拖动调节输入框高度，双击还原": "Drag to resize composer, double-click to reset",
    "拖动调节文档栏宽度，双击还原": "Drag to resize doc list, double-click to reset",
    "一键加宽/还原右侧栏（看 PDF、浏览器或管家更舒服）": "Toggle wide sidebar",
    "Kairoden 管家 · 私密解惑与记忆治理（快捷键 Alt+G）": "Steward · Private helper & memory curation (Alt+G)",
  };

  // Dynamic regex patterns for counters & compound UI labels
  const PATTERNS = [
    [/^(\d+)\s*进行中$/, "$1 active"],
    [/^自动调度:\s*运行中\s*\((\d+)\)$/, "Auto-Dispatch: Running ($1)"],
    [/^显示\s*(\d+)\s*\/\s*共\s*(\d+)\s*个任务(.*)$/, (_, a, b, rest) => `Showing ${a} / ${b} tasks${rest.replace("已归档", "Archived").replace("文件变更", "Changed")}`],
    [/^共\s*(\d+)\s*个任务$/, "$1 tasks"],
    [/^在岗成员\s*\((\d+)\)$/, "Members ($1)"],
    [/^记忆\s*(\d+\/\d+)\s*·\s*长期\s*(\d+)条$/, "Mem $1 · LTM $2"],
    [/^🔍\s*静默巡检发现\s*(\d+)\s*项待关注$/, "🔍 Audit: $1 items"],
    [/^查看\s*(\d+)\s*案例$/, "View $1 Cases"],
    [/^核对\s*(\d+)\s*引用$/, "Check $1 Refs"],
    [/^(.+)\s*交付总览$/, "$1 Deliverable Summary"],
    [/^作者稿已交付\s*·\s*整稿待独审$/, "Draft delivered · Pending review"],
    [/^独立复审已通过$/, "Review Passed"],
    [/^独立复审进行中$/, "Review In Progress"],
    [/^主责统筹\s*·\s*1人\s*\((.+)\)$/, "Lead Routing · 1 ($1)"],
    [/^并行全部\s*·\s*(\d+)人$/, "All Parallel · $1"],
    [/^↑\s*加载更早消息（还有\s*(\d+)\s*条）$/, "↑ Load earlier ($1 more)"],
    [/^↑\s*加载更早消息$/, "↑ Load earlier"],
    [/^来源：(.+)$/, "Source: $1"],
    [/^活跃容量：科研\s*(\S+)\s*·\s*审核\s*(\S+)\s*·\s*通用\s*(\S+)\s*·\s*待审提议\s*(\d+)\s*·\s*已归档\s*(\d+)$/,
      "Active: Research $1 · Review $2 · Common $3 · Pending $4 · Archived $5"],
    [/^(\d+)\s*项$/, "$1"],
    [/^(.+)\s*·\s*修复\s*(\d+)\s*项$/, "$1 · $2 resolved"],
    [/^Git 分支：(\S+)\s*@\s*(\S+)(.*)$/, (_, b, c, r) => `Git: ${b} @ ${c}${r ? " (dirty)" : ""}`],
    [/^通道：(\S+)\s*·\s*Git：(\S+)\s*@\s*(\S+)(.*)$/, (_, ch, b, c, r) => `Channel: ${ch} · Git: ${b} @ ${c}${r ? " (dirty)" : ""}`],
    [/^已启用插件：$/, "Enabled plugins:"],
    [/^历史待核$/, "Legacy Unverified"],
    [/^评审群$/, "Review Group"],
    [/^评审轮次$/, "Review Round"],
    [/^\+\s*新轮次$/, "+ Round"],
    [/^\+\s*新开一轮评审$/, "+ New Round"],
    [/^未开轮$/, "Idle"],
    [/^已替代$/, "Superseded"],
    [/^原样执行$/, "Direct"],
    [/^管家已改写$/, "Rewritten"],
    [/^新拟动作$/, "New Action"],
    [/^跨群派审$/, "Dispatch Review"],
    [/^派发评审任务$/, "Dispatch Review"],
    [/^新建看板任务$/, "Create Task"],
    [/^派发到评审群$/, "Dispatch to Review"],
    [/^改发到科研群重试$/, "Retry in Research"],
    [/^派审\s+(\S+)$/, "Review $1"],
    [/^目标：(.+)$/, "Target: $1"],
    [/^清单已变更·待确认$/, "Manifest changed · Confirm"],
    [/^最近错误：(.+)$/, "Last error: $1"],
    [/^如需同时并行运行 Stable 与 Beta，请为 Beta 单独指定 KAIRODEN_HOME 与 --port（如 8788）。$/, "To run Stable & Beta in parallel, give Beta its own KAIRODEN_HOME and --port (e.g. 8788)."],
    [/^⬇ 安装 (\S+)$/, "⬇ Install $1"],
    [/^当前目录尚未初始化 Git（上传 GitHub 后即可一键远程拉取更新）$/, "Not a Git repo yet (push/clone from GitHub to enable one-click updates)"],
    [/^🔄\s*零服务器远程版本更新（当前\s*(\S+)）$/, "🔄 Zero-Server Remote Updates (Current $1)"],
    [/^发现新版本\s*(\S+)！$/, "New version $1 available!"],
    [/^发现新版本标签\s*(\S+)（经 Git 远程检测）。(.*)$/, "New tag $1 found (via Git remote).$2"],
    [/^发现新抢先体验版\s*(\S+)！$/, "New Early Access $1 available!"],
    [/^发现新正式版\s*(\S+)！$/, "New Stable $1 available!"],
    [/^发现新抢先体验版\s*(\S+)（经 Git 远程检测）。(.*)$/, "New Early Access $1 found (via Git remote).$2"],
    [/^发现新正式版\s*(\S+)（经 Git 远程检测）。(.*)$/, "New Stable $1 found (via Git remote).$2"],
    [/^当前已是最新版本（(.+?)）。?(.*)$/, "Already up to date ($1).$2"],
    [/^●\s*本机 DSH\s*·\s*(.+)$/, "● Local DSH · $1"],
    [/^●\s*直连 API\s*·\s*(.+)$/, "● Direct API · $1"],
    [/^●\s*已关闭$/, "● Disabled"],
    [/^用户需求：/, "Goal: "],
    [/^此前问题：/, "Previous Issues: "],
    [/^管理与优化：/, "Changes: "],
    [/^最近已完成\s*\((.+)\)$/, "Done ($1)"],
    [/^Lead:\s*(.+)$/, "Lead: $1"],
    [/^主审:\s*(.+)$/, "Lead Reviewer: $1"],
    [/^证据\s*(\d+)$/, "Evid $1"],
    [/^批判边界\s*\/\s*反例：(.+)$/, "Boundary / Exceptions: $1"],
    [/^自动下载目录：(.+)$/, "Download dir: $1"],
    [/^(\d+)\s*\/\s*(\d+)\s*条\s*·\s*未入索引新PDF\s*(\d+)\s*份$/, "$1 / $2 items · $3 new PDFs"],
    [/^加载成员工作台失败：(.+)$/, "Workbench error: $1"],
    [/^Tier 1 未压缩对话：(\S+)\s*轮（累计\s*(\d+)\s*条）\s*·\s*Tier 2 压缩摘要：(\d+)\s*段\s*·\s*Tier 3 长期记忆：通用\s*(\d+)\s*条\s*\/\s*本课题\s*(\d+)\s*条$/,
      "Tier 1 active: $1 turns ($2 total) · Tier 2 compactions: $3 · Tier 3 LTM: $4 global / $5 project"],
    [/^本机未检测到（如已装在自定义目录请在下方填入路径）$/, "Not detected locally (enter custom path below if installed)"],
    [/^当前已配置 API Key：(.+)（来源：(.+)）$/, "API Key configured: $1 (source: $2)"],
    [/^当前未填直连 API Key（.*）$/, "No API Key set (automatically falls back to local DeepSeek Harness)."],
    [/^本机 DSH 就绪\s*·\s*有效备用模型：(.+)$/, "Local DSH ready · Fallback model: $1"],
    [/^本机 DSH 暂不可用：(.+)$/, "Local DSH unavailable: $1"],
  ];

  let currentLang = (localStorage.getItem(STORAGE_KEY) === "en" ? "en" : "zh");
  const listeners = new Set();
  let observer = null;
  let rafId = 0;

  function translateString(raw) {
    if (currentLang !== "en" || !raw) return raw;
    const lead = (raw.match(/^\s*/) || [""])[0];
    const trail = (raw.match(/\s*$/) || [""])[0];
    const core = raw.trim();
    if (!core) return raw;
    if (Object.prototype.hasOwnProperty.call(DICT, core)) return lead + DICT[core] + trail;
    if (Object.prototype.hasOwnProperty.call(ATTR_DICT, core)) return lead + ATTR_DICT[core] + trail;
    for (let i = 0; i < PATTERNS.length; i++) {
      const [re, rep] = PATTERNS[i];
      if (re.test(core)) {
        return lead + core.replace(re, rep) + trail;
      }
    }
    return raw;
  }

  function shouldSkipNode(node) {
    const el = node.nodeType === 1 ? node : node.parentElement;
    if (!el) return true;
    if (SKIP_TAGS.has(el.tagName)) return true;
    if (el.closest && el.closest(SKIP_SELECTOR)) return true;
    return false;
  }

  function translateNodeText(node, orig) {
    if (currentLang !== "en" || !orig) return orig;
    const parentId = node.parentElement && node.parentElement.id;
    if (parentId === "shutdownBtn" && orig.trim() === "关闭") return "Stop";
    return translateString(orig);
  }

  function translateTextNode(node) {
    if (!node || node.nodeType !== 3 || shouldSkipNode(node)) return;
    if (!origTextMap.has(node)) {
      origTextMap.set(node, node.nodeValue);
    } else if (currentLang === "en") {
      // If JS updated the text node dynamically in Chinese, capture new original!
      const prevOrig = origTextMap.get(node);
      const prevTrans = translateNodeText(node, prevOrig);
      if (node.nodeValue !== prevTrans && node.nodeValue !== prevOrig) {
        origTextMap.set(node, node.nodeValue);
      }
    }
    const orig = origTextMap.get(node);
    const target = currentLang === "en" ? translateNodeText(node, orig) : orig;
    if (node.nodeValue !== target) node.nodeValue = target;
  }

  function translateAttrs(el) {
    if (!el || el.nodeType !== 1 || SKIP_TAGS.has(el.tagName)) return;
    let saved = origAttrMap.get(el);
    for (const attr of ["placeholder", "title"]) {
      const val = el.getAttribute(attr);
      if (val === null) continue;
      if (!saved) { saved = {}; origAttrMap.set(el, saved); }
      if (!(attr in saved)) {
        saved[attr] = val;
      } else if (currentLang === "en") {
        const prevTrans = translateString(saved[attr]);
        if (val !== prevTrans && val !== saved[attr]) saved[attr] = val;
      }
      const target = currentLang === "en" ? translateString(saved[attr]) : saved[attr];
      if (val !== target) el.setAttribute(attr, target);
    }
  }

  function applyDom(root) {
    const start = root || document.body;
    if (!start) return;
    document.documentElement.lang = currentLang === "en" ? "en" : "zh-CN";
    document.documentElement.dataset.lang = currentLang;

    const btn = document.getElementById("langBtn");
    if (btn) btn.textContent = currentLang === "en" ? "中文" : "EN";

    if (start.nodeType === 1) translateAttrs(start);
    const walker = document.createTreeWalker(start, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    let n;
    while ((n = walker.nextNode())) {
      if (n.nodeType === 3) {
        translateTextNode(n);
      } else if (n.nodeType === 1) {
        translateAttrs(n);
      }
    }
    document.title = currentLang === "en"
      ? "Kairoden Lab · Multi-Agent Research Workbench"
      : "Kairoden Lab · 多 Agent 科研协作平台";
  }

  function scheduleApply() {
    if (currentLang !== "en") return;
    if (rafId) return;
    rafId = requestAnimationFrame(() => {
      rafId = 0;
      if (observer) observer.disconnect();
      try { applyDom(document.body); } finally { startObserver(); }
    });
  }

  function startObserver() {
    if (!document.body || typeof MutationObserver === "undefined") return;
    if (!observer) {
      observer = new MutationObserver(() => scheduleApply());
    }
    observer.observe(document.body, {
      childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ["title", "placeholder"],
    });
  }

  function setLang(lang) {
    const next = lang === "en" ? "en" : "zh";
    currentLang = next;
    try { localStorage.setItem(STORAGE_KEY, next); } catch {}
    if (observer) observer.disconnect();
    try { applyDom(document.body); } finally { startObserver(); }
    listeners.forEach((fn) => { try { fn(next); } catch {} });
  }

  function init() {
    const btn = document.getElementById("langBtn");
    if (btn) {
      btn.onclick = () => setLang(currentLang === "en" ? "zh" : "en");
    }
    applyDom(document.body);
    startObserver();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }

  global.KairodenI18n = {
    getLang: () => currentLang,
    setLang,
    t: translateString,
    applyDom,
    onChange: (fn) => listeners.add(fn),
  };
})(window);
