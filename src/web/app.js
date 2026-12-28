'use strict';
/* CampusKeep 6.4 · 极简本地学习工作台
 * 三大纯粹核心：待交作业（直达DDL与配套课件）、双栏文件夹资料库、关键动态提炼与AI中文总结。
 * 严格零内联脚本/样式 CSP。 */
(function () {
  let S = null;
  let routeState = { page: 'due', q: new URLSearchParams() };

  // 待交页状态
  let dueTab = 'pending'; // 'pending' | 'submitted' | 'all'
  let dueCourseFilter = '';
  let dueSearch = '';

  // 资料页状态
  const emptyFileView = {scope: '', folder: '', category: 'all', search: '', onlyAvailable: false};
  let library = {...emptyFileView};
  let courseFiles = {};
  const materialLedgerCache = new Map(); // scope -> { status: 'loading'|'ready'|'error', data, error }
  const materialLedgerExpanded = new Set(); // 按课程记录账本折叠展开态
  const gradeTargets = new Map(); // scope -> 目标总评（仅本次打开有效）
  const advancedOpen = new Set(); // 设置页「高级设置」展开态，避免后台重绘时自动收起
  let fileListLimit = 200;
  let fileListContext = '';
  let openTreeScope = null;
  let expandedFolders = new Set(); // 默认折叠所有子目录
  let fileCountMode = (() => { try { return localStorage.getItem('ck_file_count_mode') === 'raw' ? 'raw' : 'grouped'; } catch { return 'grouped'; } })(); // 'grouped' | 'raw'
  let bulkNoticeExpanded = false; // 批量数据集归并说明默认日常收起
  let fileStatsCache = { entriesRef: null, foldersRef: null, model: null };
  let indexedFileEntries = null;
  const filesByScope = new Map();

  // 动态页状态
  let newsFilter = 'key'; // 'key' | 'all' | 'unread'
  let newsCourseFilter = '';

  // 抽屉与 AI 状态
  let drawer = null; // { kind: 'task' | 'news', key }
  let drawerTrigger = null;
  let draftState = null;
  let aiBusyKey = '';
  const aiSelectedPdfs = new Map(); // key -> Set(file_key)
  let aiOnceOverrides = new Map(); // key -> { content_mode?, model?, reasoning_effort?, service_tier? }
  let aiOnceOpenKey = '';
  let aiSettingsDraft = null; // 未保存的 AI 设置草稿，防止后台轮询 refresh() 冲掉刚选的模型/参数
  let aiTestBusy = false;
  let aiSaveBusy = false;
  let aiAuthTab = ''; // '' (auto) | 'oauth' | 'apikey'
  let ttWeekOffset = 0; // 0 = 本周
  let ttImportBusy = false;
  const seenNotifIds = new Map();
  let autoDlBackfillAttempted = false;
  let fileSearchTimer = null;
  let cloudSaveBusy = false;
  let cloudDetectedFolders = null; // null | Array<{provider,label,folder,exists}>
  let cloudDetectBusy = false;
  let settingsTab = 'sync'; // 'sync' | 'cloud' | 'ai' | 'appearance' | 'updates'
  let dismissedUpdateKey = '';
  let autoUpdateCheckedOnce = false;

  // 新用户欢迎与配置引导状态
  let welcomeWizardOpen = false;
  let welcomeWizardStep = 0; // 0: 欢迎 | 1: 连接 Canvas | 2: 选课与同步 | 3: 可选增强
  let welcomeWizardDismissedSession = false;
  let welcomeWizardAutoChecked = false;
  let welcomeWizardBusy = false;
  let welcomeWizardError = '';
  let welcomeWizardOriginDraft = '';
  let welcomeWizardSchoolQuery = '';
  let welcomeWizardCourseDraft = null; // null 表示尚未初始化，Set 表示用户已手动调整过的勾选草稿
  let welcomeWizardAutoSync = true;
  let welcomeWizardAutoDl = true;

  // 学期档案状态
  let archivePreviewData = null;
  let archivePreviewLoading = false;
  let archivePreviewError = '';
  let archiveExportBusy = false;
  let archiveLastResult = null;
  let archiveSelectedScopes = null;
  let archiveIncludeFiles = true;
  let archiveIncludeNotes = true;
  let archiveCreateZip = true;

  // 运行态
  let refreshPromise = null;
  let taskChangeTimer, renderedCalendar;
  let stateRequestSequence = 0;
  let stateObservationWatermark = 0;
  let liveObservationWatermark = 0;
  const liveStateKeys = ['desktop_sync', 'file_sync', 'file_download', 'cloud_sync', 'app_update', 'auto_sync', 'notifications', 'ai_settings', 'storage'];
  let startupRenderFailed = false;
  let toastTimer = null;
  let localThemeOverride = null;
  let lastSingleUndo = null;
  let singleUndoTimer = null;
  let isComposing = false;
  let deferredContentRender = false;
  let activeRouteHash = location.hash;
  // 精简宿主可能仅提供 hash；完整浏览器仍使用原生历史遍历。
  const routeHistory = typeof history !== 'undefined' &&
    typeof history.replaceState === 'function' && typeof history.go === 'function' ? history : null;
  let activeRouteIndex = Number.isSafeInteger(routeHistory?.state?.ckRouteIndex) ? routeHistory.state.ckRouteIndex : 0;
  let routeHistoryEpoch = routeHistory?.state?.ckRouteEpoch || null;
  let restoringRoute = null;
  let lastRenderedRouteKey = '';
  let syncPollTimer = null;

  // 同步串联队列状态（作业/动态 -> 官方文件夹目录 -> 可选自动下载缺失课件）
  let syncChainStage = null; // 等待完成的阶段：desktop | files | download
  let syncChainStarting = false;

  const ERROR_LABELS = {
    sync_mode_invalid: '请先在同步中心选择课程',
    sync_consent_required: '联网同步需要确认',
    sync_scope_invalid: '请先在课程管理中勾选至少一门课程',
    sync_already_running: '当前已有同步或下载任务在进行',
    desktop_sync_unavailable: '请先配置 Canvas 域名与凭据',
    canvas_setup_consent_required: '保存 Canvas 域名需要确认',
    canvas_origin_invalid: '请输入有效的 HTTPS Canvas 域名',
    canvas_existing_workspace_origin_locked: '当前工作区已绑定既定 Canvas 域名',
    existing_canvas_connection_unavailable: '本机钥匙串未找到可复用的旧版凭据',
    credential_authorization_required: '请在系统钥匙串弹窗中允许读取凭据',
    demo_mode_read_only: '示例学期为只读演示，不会写入或修改你的真实文件',
    demo_mode_invalid: '示例模式切换参数无效',
    credential_access_denied: '未授予钥匙串读取权限',
    credential_access_cancelled: '已取消钥匙串授权',
    credential_missing: '请先配置 Canvas Access Token',
    credential_unavailable: '当前凭据暂不可用，请重新填写或授权',
    file_consent_required: '更新目录需先选择课程并确认',
    download_consent_required: '获取课件需要确认',
    download_file_unavailable: '该文件不在当前已选课程范围内或不可获取',
    local_file_changed: '本机副本与下载时的内容不同。',
    local_file_missing: '原位置已找不到这份课件。',
    local_file_missing_local: '本机副本已移走或大小有变化。',
    local_file_executable_blocked: '为防误执行，该类型可执行文件请点「定位」在文件管理器中查看',
    rc_verified_pdf_required: '当前版本不支持直接打开该文件类型，请点「定位」查看',
    invalid_sync_mode: '同步频率选项无效',
    automatic_consent_required: '开启自动同步需要你的确认',
    demo_external_capability_disabled: '演示模式不连接外部网络',
    cloud_quick_connect_already_running: '正在等待云盘授权，请先在浏览器完成登录或点取消',
    cloud_engine_network_failed: '下载云盘传输组件超时或受阻，请检查网络连接（大陆网络访问外网建议先开启代理）后重试',
    cloud_engine_checksum_mismatch: '云盘组件下载校验未通过，请重试',
    cloud_engine_extract_failed: '云盘组件解压失败，请重试',
    cloud_engine_unsupported_platform: '当前系统暂不支持一键下载云盘组件，请手动配置',
    cloud_oauth_timeout: '等待浏览器登录超时（5 分钟内未完成授权），请重试',
    cloud_oauth_port_busy: '本机 53682 授权回调端口正被占用，请关闭其他正在登录的云盘/rclone 窗口后重试',
    cloud_oauth_network_failed: '无法连接云盘授权服务器：如选择 Google Drive 请确认代理可访问 Google，或改选学校自带的 OneDrive',
    cloud_oauth_failed: '云盘账号授权未完成，请确认已在浏览器点击「允许」并检查网络或代理后重试',
    cloud_remote_init_failed: '已授权但创建云盘目录失败，请检查网络连接或代理后重试',
    update_consent_required: '更新软件需要你的确认',
    update_not_available: '当前没有可安装的新版本',
    update_checksum_mismatch: '安装包完整性校验未通过，已中止更新以保护现有软件',
    update_signature_invalid: '安装包签名校验未通过，已中止更新',
    update_version_mismatch: '安装包版本号异常，已中止更新',
    running_from_source: '当前为源码开发模式运行，请通过安装包或 GitHub Releases 更新',
    install_dir_read_only: '当前安装目录无写入权限，请先将应用拖入「应用程序」文件夹后重试',
    update_inplace_unsupported: '当前环境不支持原地覆盖更新，请点右侧链接手动下载',
    invalid_update_policy: '无效的更新策略选项',
    storage_path_empty: '请输入或选择一个有效的存放文件夹路径',
    storage_path_must_be_absolute: '请填写完整绝对路径（例如 D:\\CampusKeep 或 /Volumes/MySSD/CampusKeep）',
    storage_drive_not_mounted: '目标磁盘或外接硬盘未就绪，请先确认盘符或硬盘已连接',
    storage_path_forbidden: '为保障系统安全，不能选择系统目录、应用程序目录或用户主目录根路径',
    storage_path_unchanged: '新位置与当前存放位置相同，无需迁移',
    storage_path_nested: '新位置不能位于当前数据目录内部，也不能包含当前目录',
    storage_path_inside_app: '不能将课件存放在程序安装目录内部，请选择独立文件夹（如 D:\\CampusKeep）',
    storage_insufficient_disk_space: '目标磁盘可用空间不足（需容纳现有数据并预留至少 200 MB）',
    storage_target_not_writable: '无法写入目标文件夹，请检查磁盘权限或更换其他位置',
    storage_target_has_existing_data: '目标文件夹中已存在另一套 CampusKeep 数据，为防止覆盖请选空文件夹，或取消勾选「同时迁移」直接切换过去',
    storage_busy_sync_running: '当前正在同步或下载课件，请等待完成后再更改存放位置',
    storage_picker_unsupported: '当前环境不支持系统文件夹选择器，请直接输入完整路径',
    missing_workbench_token: '本机服务尚未就绪，请重连后再试',
    ai_disabled: '请先在设置页启用 AI 总结',
    ai_invalid_model: '请先在设置页填写或选择模型名称',
    ai_invalid_endpoint: '请输入有效的 HTTPS API 地址（或本机 http://127.0.0.1）',
    ai_key_unavailable: '未找到 API Key，请先在设置页填写保存',
    ai_auth_failed: 'AI API Key 鉴权失败，请检查密钥',
    ai_rate_limited: 'AI 接口触发限流，请稍后再试',
    ai_connection_failed: '无法连接 AI 服务，请检查网络或代理',
    ai_timeout: 'AI 响应超时，请重试',
    ai_model_unavailable: '所选模型不在该服务可用列表中',
    ai_unsupported_evidence: '模型输出未严格引用原文，请重试',
    ai_generation_failed: '整理失败，请检查模型设置后重试',
    ai_preview_expired: '预览已过期，请重新预览',
    ai_preview_changed: '原文或模型设置已变化，请重新预览',
    ai_pdf_selection_invalid: '请重新选择同一门课的 PDF，最多 4 份',
    ai_pdf_not_downloaded: '请先下载所选 PDF 的当前版本',
    ai_pdf_too_large: '单份 PDF 不能超过 25 MB',
    ai_pdf_page_limit: '附读最多 60 页，请减少所选文件',
    ai_pdf_text_limit: '正文和附件文字过多，请减少所选文件',
    ai_pdf_changed: '文件已变化，请重新选择 PDF',
    ai_pdf_encrypted: '无法读取加密的 PDF',
    ai_pdf_ocr_required: '所选 PDF 未提取到文字，请先进行文字识别',
    ai_pdf_extract_failed: 'PDF 文字提取失败，请检查原件',
    ai_oauth_not_connected: '请先登录或导入对应的 AI 账号',
    ai_oauth_failed: 'AI 账号授权未完成，请重试或检查网络代理',
    ai_oauth_timeout: '等待浏览器授权超时，请重试',
    ai_oauth_denied: '授权已取消或被拒绝',
    ai_oauth_cancelled: '已取消授权',
    ai_oauth_local_not_found: '未在本机检测到可用的该厂商 OAuth 登录会话',
    ai_oauth_already_running: '正在等待浏览器授权，请完成登录或点击取消',
    cloud_sync_disabled: '请先启用本地云盘目录或 rclone 上传',
    cloud_folder_unavailable: '指定的本地云盘文件夹不存在',
    cloud_remote_missing: '请填写 rclone 远端目标（例如 remote:CampusKeep）',
    rclone_not_installed: '本机未找到 rclone 可执行文件，请在设置中指定路径',
    task_revision_conflict: '同一字段已有新版本，未覆盖。草稿已保留，请复制后重新打开任务核对',
    invalid_task_revision: '任务版本信息异常，未覆盖本地修改，请刷新页面后重试',
    timetable_title_required: '请填写课程名称',
    timetable_invalid_weekday: '请选择有效的星期（周一至周日）',
    timetable_invalid_time: '请输入有效时间（如 09:00）',
    timetable_invalid_time_range: '下课时间须晚于上课时间',
    timetable_ics_invalid: '课表文件无效或体积过大',
    timetable_ics_range_unsupported: '无法安全解析这组批量调课，请拆分为独立的每周课程后重新导入。原课表未变',
    timetable_ics_empty: '未在 .ics 文件中找到有效课程日程',
    timetable_limit_reached: '周课表最多容纳 150 节。请减少课程数量后重试，原课表未变',
    timetable_replace_empty: '新课表与手动课程完全重复，已保留原课表',
    internal_service_error: '本机服务处理请求时发生异常，请重试或重新打开 CampusKeep',
  };

  function humanError(err) {
    const raw = typeof err === 'string' ? err : (err?.message || '操作未完成');
    if (ERROR_LABELS[raw]) return ERROR_LABELS[raw];
    const lower = String(raw).toLowerCase();
    if (lower.includes('failed to fetch') || lower.includes('load failed') || lower.includes('networkerror')) {
      return '无法连接到本机 CampusKeep 服务：请先重新双击打开 CampusKeep，并确认代理软件未拦截本机地址 127.0.0.1';
    }
    if (err?.name === 'AbortError' || lower.includes('aborted')) {
      return '本机服务响应超时，请稍后重试';
    }
    return raw;
  }

  const $ = (s) => document.querySelector(s);
  const E = (x) => String(x ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  function isWindowsPlatform() {
    const plat = String(S?.application?.platform || S?.runtime?.platform || '').toLowerCase();
    return plat === 'windows' || plat === 'win32' || navigator.platform?.toLowerCase().includes('win');
  }

  function revealAppName() {
    return isWindowsPlatform() ? '资源管理器' : 'Finder';
  }

  function toast(text) {
    const el = $('#toast');
    if (!el) return;
    el.textContent = text;
    // 确保 Toast 永远位于 Top Layer 最顶层，绝不被打开的 <dialog>::backdrop 模糊遮罩遮挡
    if (typeof el.showPopover === 'function') {
      try { el.hidePopover(); } catch {}
      try { el.showPopover(); } catch {}
    } else {
      const openDialog = $('#welcome-wizard')?.open ? $('#welcome-wizard') : ($('#modal')?.open ? $('#modal') : ($('#cmdk-dialog')?.open ? $('#cmdk-dialog') : null));
      if (openDialog && el.parentElement !== openDialog) openDialog.appendChild(el);
      else if (!openDialog && el.parentElement !== document.body) document.body.appendChild(el);
    }
    el.classList.add('is-visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.classList.remove('is-visible');
      if (typeof el.hidePopover === 'function') {
        setTimeout(() => { if (!el.classList.contains('is-visible')) { try { el.hidePopover(); } catch {} } }, 180);
      }
    }, 2800);
  }

  function ts(v) {
    if (v === null || v === undefined || v === '') return null;
    if (typeof v === 'number') {
      if (!Number.isFinite(v)) return null;
      return Math.abs(v) >= 1e12 ? v : v * 1000;
    }
    const n = Date.parse(v);
    return Number.isFinite(n) ? n : null;
  }

  function fmtDate(v, withTime = true) {
    const n = ts(v);
    if (n === null) return '未设截止';
    return new Date(n).toLocaleString('zh-CN', withTime
      ? { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }
      : { month: 'numeric', day: 'numeric' });
  }

  function fmtFullDate(v) {
    const n = ts(v);
    if (n === null) return '未提供';
    return new Date(n).toLocaleString('zh-CN', {
      year: 'numeric', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
    });
  }

  function fmtDateInputValue(epochMs) {
    if (epochMs === null || epochMs === undefined) return '';
    const d = new Date(epochMs);
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fmtSize(bytes) {
    if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '—';
    if (bytes >= 1073741824) return `${(bytes / 1073741824).toFixed(2)} GB`;
    if (bytes >= 1048576) return `${(bytes / 1048576).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  }

  function safeUrl(url) {
    const raw = String(url || '').trim();
    return /^https?:\/\//i.test(raw) ? raw : '';
  }

  function safeLink(url, label) {
    const href = safeUrl(url);
    if (!href) return '';
    return `<a class="btn btn-sm btn-soft" href="${E(href)}" target="_blank" rel="noopener noreferrer">${E(label)}</a>`;
  }

  // ==================== 数据访问与课程代码清洗 ====================
  const courses = () => {
    const raw = S?.courses || [];
    if (S?.demo_semester) return raw;
    const selected = S?.desktop_sync?.course_scope;
    if (Array.isArray(selected) && selected.length) {
      const allowed = new Set(selected.map((id) => `course_${id}`));
      const matched = raw.filter((c) => allowed.has(scopeOf(c)));
      if (matched.length) return matched;
    }
    return raw;
  };
  const tasks = () => S?.tasks || [];
  const activities = () => S?.activities || S?.news || S?.news_timeline || [];
  const fileEntries = () => S?.local_files?.entries || [];
  const fileBlock = { AMBIGUOUS: '文件记录冲突', UNSAFE_PATH: '本机路径异常' };
  const fileFolders = () => S?.local_files?.folders || [];
  function downloadBlock(f) {
    if (fileBlock[f.status]) return fileBlock[f.status];
    if (!S.desktop_sync?.course_scope?.some(id => 'course_' + id === scopeOf(f))) return '未选择此课程';
  }

  function scopeOf(item) {
    return item?.scope || item?.course_scope || (item?.kind === 'manual' ? '' : String(item?.source_key || item?.key || '').replace(/^notice\//, '').split('/')[0]);
  }

  function cleanCourseCode(raw) {
    const text = String(raw || '').trim();
    if (!text) return '个人';
    const m = text.match(/^\d{4,6}([A-Za-z]{2,6}\d{3,5}[A-Za-z]?)$/);
    return m ? m[1] : text;
  }

  function courseRecord(item) {
    const sc = scopeOf(item);
    return courses().find((c) => scopeOf(c) === sc) || item;
  }

  function courseToneMap() {
    const map = new Map();
    const custom = S?.workspace_preferences?.course_tones || {};
    courses().forEach((c, idx) => {
      const sc = scopeOf(c);
      const picked = custom[sc];
      const sv = picked !== undefined ? String(picked).trim() : '';
      const valid = /^(?:[0-9]|1[01])$/.test(sv) || /^#[0-9a-f]{6}$/i.test(sv);
      map.set(sc, valid ? (sv.startsWith('#') ? sv.toLowerCase() : sv) : String(idx % 6));
    });
    return map;
  }

  function toneFor(item) {
    return courseToneMap().get(scopeOf(item)) || '4';
  }

  function applyCustomVisualProps(rootEl = document) {
    const isDark = document.documentElement.dataset.theme === 'dark';
    rootEl.querySelectorAll('[data-tone^="#"]').forEach((node) => {
      const hex = node.getAttribute('data-tone');
      if (hex && /^#[0-9a-f]{6}$/i.test(hex)) {
        node.style.setProperty('--tone-color', hex);
        node.style.setProperty('--tone-soft', hex + (isDark ? '24' : '1a'));
      }
    });
    rootEl.querySelectorAll('[data-progress-pct]').forEach((node) => {
      const pct = Math.max(0, Math.min(100, Number(node.getAttribute('data-progress-pct') || 0)));
      node.style.width = `${pct}%`;
    });
    rootEl.querySelectorAll('[data-tt-top]').forEach((node) => {
      const top = Number(node.getAttribute('data-tt-top') || 0);
      const height = Number(node.getAttribute('data-tt-height') || 44);
      node.style.top = `${top}px`;
      node.style.height = `${Math.max(26, height)}px`;
    });
  }

  function courseCode(item) {
    const c = courseRecord(item);
    return cleanCourseCode(c?.course_code || c?.code || c?.course || item?.course || '个人');
  }

  function courseFullTitle(item) {
    const c = courseRecord(item);
    const raw = String(c?.course_name || c?.name || courseCode(c));
    const code = courseCode(c).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return raw.replace(/^\d{4,6}([A-Za-z]{2,6}\d{3,5}[A-Za-z]?)\s*[-·:：]?\s*/, '')
      .trim().replace(new RegExp(`^${code}(?=$|[\\s\\-·:：])\\s*[-·:：]?\\s*`, 'i'), '').trim() || courseCode(c);
  }

  // ==================== 作业分类：提交状态与个人处理状态 ====================
  function personalDueOf(t) {
    // 新建个人待办只含 due_epoch，明确清空的 personal_due 不能回退到旧时间。
    return t.kind === 'manual' && t.personal_due === undefined ? t.due_epoch : t.personal_due;
  }

  function rawDueOf(t) {
    if (t.kind === 'manual') return personalDueOf(t);
    // 显式 null 表示来源无截止，不能被历史别名重新激活。
    if (Object.prototype.hasOwnProperty.call(t, 'source_due_at')) return t.source_due_at;
    return t.source_due_at || t.recorded_source_due_at || t.source_due || null;
  }

  function isOptionalTask(t) {
    const title = String(t?.title || '');
    return /\[optional\]|\(optional\)|\boptional\b|可选|选做/i.test(title);
  }

  // 示例学期由顶部横幅统一标明是演示，每张卡片按正常作业展示倒计时与分数。
  function isDemoTask(t) {
    return S?.demo_semester?.interactive === true && t?.demo === true;
  }

  function needsResubmission(t) {
    const c = t.canvas_status || {};
    return Boolean(c.needs_resubmission || c.raw?.redo_request === true);
  }

  function classifyTask(t) {
    const c = t.canvas_status || {};
    const raw = c.raw || {};
    const st = c.state;
    const isManual = t.kind === 'manual';
    const needsResub = needsResubmission(t);
    const hasSubmitted = t.task_view?.received ?? c.received ?? (st === 'submitted');
    const isSubmitted = !isManual && hasSubmitted && !needsResub;
    // 用户亲手标记「已处理」或「已归档」后，必须立即移出默认待交页（在「全部」分栏仍可随时查看和恢复）
    const isDismissed = t.status === 'done' || t.status === 'archived';
    const optional = !isManual && isOptionalTask(t);
    const subTypes = c.submission_types || t.work_entry?.submission?.submission_types || [];
    const isNonCanvasSubmit = !isManual && subTypes.length > 0 && subTypes.every((x) => ['none', 'not_graded', 'on_paper', 'external_tool'].includes(x));
    const dueMs = ts(rawDueOf(t));
    const now = Date.now();
    const isOverdue = dueMs !== null && dueMs < now;

    const goal = isManual || isDismissed ? null : ts(t.personal_due);
    const activeGoal = goal > now ? goal : null;
    const expired = c.current_until != null && now > c.current_until * 1000;
    const sourceObligation = !expired && t.task_view?.source_obligation === true;
    const resolved = isSubmitted || (!isManual && (t.task_view?.source_resolved ?? c.resolved ?? (st === 'graded' && c.grade_visibility === 'visible' && !c.missing)) && !needsResub && !sourceObligation);
    const personalPlan = !isDismissed && (goal !== null || t.personal_progress_explicit || taskStatusRecovery.has(t.key));
    if (resolved) {
      const receipt = !isDemoTask(t) && (expired || c.current === false) ? '已提交记录' : '已提交';
      return {
        bucket: personalPlan ? 'upcoming' : isSubmitted ? 'submitted' : 'handled',
        dueMs, goalFirst: activeGoal, isSubmitted, resolved: true, isOverdue: false, isDismissed,
        pillText: st === 'excused' || raw.excused ? '已免交' : st === 'graded' || !isSubmitted ? '已评分' : receipt,
        pillCls: 'is-good',
      };
    }
    if (t.course_completed) {
      const review = needsResub && !isDismissed;
      return {bucket: personalPlan || review ? 'upcoming' : 'handled', dueMs: null, recordedDueMs: dueMs,
        goalFirst: activeGoal, needsVerification: review, isSubmitted: false, isOverdue: false, isDismissed,
        pillText: needsResub ? '课程已结束 · 核对重交' : '课程已结束', pillCls: review ? 'is-warn' : ''};
    }
    const verify = !isManual && !isDemoTask(t) && (expired || t.canvas_due_state === 'unavailable' ||
      (t.deadline_authoritative === false && dueMs !== null) ||
      (!sourceObligation && (t.task_view?.needs_verification || st === 'unknown' || c.current === false)));
    const outside = !sourceObligation && !verify && (optional || isNonCanvasSubmit) && isOverdue;
    if (isDismissed || (outside && !activeGoal)) {
      const sourceText = !isManual && !outside && needsResub
        ? (verify ? 'Canvas 需重交 · 待核实' : (t.task_view?.canvas_label || '需重新提交'))
        : '';
      return {
        bucket: 'handled', dueMs, isSubmitted: false, isOverdue, isDismissed: true,
        pillText: outside ? (optional ? '可选 · 已截止' : '外部/线下提交') : (t.status === 'archived' ? '已归档' : '已处理'),
        pillCls: outside ? '' : 'is-good',
        sourcePillText: sourceText,
        sourcePillCls: sourceText ? (verify ? 'is-warn' : 'is-danger') : '',
      };
    }
    if (verify) {
      return {bucket: 'upcoming', dueMs: null, recordedDueMs: dueMs, needsVerification: true,
        goalFirst: activeGoal, isSubmitted: false, isOverdue: false, isDismissed: false,
        pillText: sourceObligation ? (needsResub ? '需重交 · 截止待核实' : '截止待核实') : '待核实', pillCls: 'is-warn'};
    }
    if (outside) {
      return {bucket: 'upcoming', dueMs: null, recordedDueMs: dueMs, goalFirst: activeGoal,
        isSubmitted: false, isOverdue: false, isDismissed: false,
        pillText: optional ? '可选提交' : '外部/线下提交', pillCls: ''};
    }
    if (isOverdue) {
      const isGroup = Boolean(c.group_assignment || t.work_entry?.submission?.group_category_id);
      return {
        bucket: 'overdue',
        dueMs,
        isSubmitted: false,
        isOverdue: true,
        isDismissed: false,
        pillText: isManual ? '个人目标已过' : needsResub ? '需重交 · 已过期' : (isGroup ? '小组作业 · 未见个人回执' : '已过期未交'),
        pillCls: 'is-danger',
      };
    }
    return {
      bucket: 'upcoming',
      dueMs,
      isSubmitted: false,
      isOverdue: false,
      isDismissed: false,
      goalFirst: dueMs !== null && dueMs <= activeGoal ? null : activeGoal,
      hidePill: !needsResub && !optional && !isNonCanvasSubmit,
      pillText: isManual ? '个人待办' : needsResub ? '需重新提交' : optional ? '可选提交' : isNonCanvasSubmit ? '外部/线下提交' : '待提交',
      pillCls: isManual ? 'is-plan' : (optional ? '' : 'is-primary'),
    };
  }

  function taskDateText(t, info) {
    if (t.kind === 'manual') return info.dueMs === null ? '未设日期' : `目标 ${fmtDate(info.dueMs)}`;
    const date = info.recordedDueMs ?? info.dueMs;
    if (date === null) return info.needsVerification || t.canvas_due_state === 'unavailable' ? '截止时间待确认' : '无截止日期';
    return `${info.needsVerification || (t.deadline_authoritative === false && !isDemoTask(t)) ? '上次记录' : '截止'} ${fmtDate(date)}`;
  }

  function countdownBadge(t, info) {
    if (info.resolved || info.bucket === 'handled') {
      const grade = visibleGrade(t);
      return grade ? { text: grade.text, cls: '' } : null;
    }
    return info.dueMs === null ? null : { ...countdownAt(info.dueMs, t.kind === 'manual'), at: info.dueMs };
  }

  function countdownAt(dueMs, manual) {
    const minutes = (dueMs - Date.now()) / 60000;
    if (minutes < 0) {
      const past = Math.floor(-minutes);
      const elapsed = past < 60 ? `${past} 分钟` : past < 1440 ? `${Math.floor(past / 60)} 小时` : `${Math.floor(past / 1440)} 天`;
      return { text: past ? '已过 ' + elapsed : '刚刚到期', cls: 'is-hot' };
    }
    if (minutes === 0) return { text: '即将到期', cls: 'is-hot' };
    if (minutes > 1440) return { text: `${Math.ceil(minutes / 1440)} 天内${manual ? '' : '截止'}`, cls: minutes <= 4320 ? 'is-soon' : '' };
    const remaining = Math.ceil(minutes);
    const hours = Math.floor(remaining / 60);
    const rest = remaining % 60;
    const duration = hours ? `${hours} 小时${rest ? ' ' + rest + ' 分' : ''}` : `${rest} 分钟`;
    return { text: duration + (manual ? '内' : '后截止'), cls: 'is-hot' };
  }

  function attachmentsFor(item) {
    const entries = item?.local_files?.entries;
    return (Array.isArray(entries) ? entries : []).filter((f) => f.key && !fileBlock[f.status]);
  }

  /**
   * 通用作业配套文件匹配器：
   * 许多 Canvas 课程老师不在作业正文内嵌文件链接，而是直接上传到课程的 Assignment / Lab / Week 文件夹中。
   * 本函数在同课程官方目录与文件中按编号和关键词进行透明打分匹配，绝不跨课程猜测。
   */
  function matchRelatedCourseFiles(task, attached) {
    const sc = scopeOf(task);
    if (!sc || task.kind === 'manual') return { files: [], assignmentFolderKey: '' };
    const titleLow = String(task.title || '').toLowerCase().replace(/phsae/g, 'phase');

    // 标题、文件和目录使用同一编号规则，例如 Assignment #2 与 Assignment_02_Intro。
    const tagRe = /(?:^|[^a-z0-9])(assign(?:ment)?|phase|lab|tut(?:orial)?|problem[\s_-]*set|ps|homework|hw|quiz|week|project|part|report)[\s_#-]*(\d{1,2})(?!\d)/g;
    const tagKey = ([, kind, num]) => kind.replace(/[\s_-]/g, '') + ':' + Number(num);
    const taskNums = new Set(Array.from(titleLow.matchAll(tagRe), tagKey));
    function numberScore(label) {
      let score = 0;
      for (const match of label.matchAll(tagRe)) {
        if (taskNums.has(tagKey(match))) score = 10;
        else if (/^(assign|lab|tut|homework|hw|problem|ps|quiz|project)/.test(match[1])) return -1;
      }
      return score;
    }

    const stop = new Set([
      'assignment', 'assignments', 'optional', 'additional', 'document', 'documents',
      'file', 'files', 'format', 'summary', 'submission', 'submit', 'upload', 'report',
      'program', 'code', 'video', 'demo', 'zip', 'pdf', 'markdown', 'repo', 'your',
      'with', 'from', 'that', 'this', 'into', 'click', 'late', 'phase', 'part', 'for', 'and', 'the', 'course',
    ]);
    const words = (titleLow.match(/[a-z]{4,}|[\u4e00-\u9fa5]{2,}/g) || []).filter((w) => !stop.has(w));
    const isProjectTask = /\b(project|proposal|presentation|capstone)\b|项目|大作业/i.test(titleLow);
    const wantsAssignDir = !isProjectTask && /(assign|homework|hw|phase|lab|problem\s*set|tutorial|quiz|作业|实验)/i.test(titleLow);
    const docExtRe = /\.(pdf|docx?|pptx?|md|txt|ipynb|zip|xlsx?|csv)$/i;

    const entries = fileEntries();
    if (indexedFileEntries !== entries) {
      filesByScope.clear();
      for (const file of entries) {
        const scope = scopeOf(file);
        if (!filesByScope.has(scope)) filesByScope.set(scope, []);
        filesByScope.get(scope).push(file);
      }
      indexedFileEntries = entries;
    }

    const scored = [];
    for (const f of filesByScope.get(sc) || []) {
      if (attached.has(f.key) || fileBlock[f.status]) continue;
      const nameLow = String(f.name || f.filename || '').toLowerCase();
      const pathLow = String(f.folder_path || '').toLowerCase();
      const combined = `${pathLow} ${nameLow}`;
      let score = numberScore(combined);
      if (score < 0) continue;
      const phase = nameLow.match(/(?:^|[^a-z0-9])p(\d{1,2})(?!\d)/);
      if (!score && phase && taskNums.has('phase:' + Number(phase[1]))) score = 6;

      // 专有关键词匹配
      for (const w of words) {
        if (nameLow.includes(w)) score += 6;
        else if (pathLow.includes(w)) score += 4;
      }

      // 项目类任务优先匹配 project/proposal/handout 目录或文件名
      if (isProjectTask && /(project|proposal|presentation|capstone|handout)/i.test(combined)) {
        score += 7;
      }

      // 官方作业目录加权（仅限非项目类或编号兼容）
      const inAssignFolder = /(?:^|\/|\s)(assignments?|homework|hw\d*|homework&projects|problem\s*sets?)(?:$|\/|\s|\d)/i.test(pathLow);
      if (wantsAssignDir && inAssignFolder) {
        score += 4;
        if (docExtRe.test(nameLow)) score += 2;
      }

      // 优先文档型说明文件（而非成百上千张数据集图片）
      if (/\.(png|jpe?g|gif|bmp|npy|pkl|pyc)$/i.test(nameLow)) score -= 6;
      if (docExtRe.test(nameLow) && score > 0) score += 1;

      if (score >= 6) {
        scored.push({ file: f, score });
      }
    }

    scored.sort((a, b) => b.score - a.score || (b.file.status === 'AVAILABLE' ? 1 : 0) - (a.file.status === 'AVAILABLE' ? 1 : 0) || String(a.file.name || '').localeCompare(String(b.file.name || ''), 'zh-Hans-CN', { numeric: true }));

    // 优先同编号目录。没有匹配时只退到未编号的通用目录。
    const folders = fileFolders().filter((fd) => fd.scope === sc);
    const generic = isProjectTask ? /^(projects?|project\s*handout|capstone|proposal)$/i
      : /^(assignments?|homework|homework&projects|problem\s*sets?)$/i;
    const broad = isProjectTask ? /(project|capstone)/i : /(assign|homework|lab)/i;
    const targetFolder = (isProjectTask || wantsAssignDir) && (
      folders.find((fd) => numberScore(fd.name.toLowerCase()) > 0)
      || folders.find((fd) => generic.test(fd.name.trim()))
      || folders.find((fd) => broad.test(fd.name) && fd.name.toLowerCase().search(tagRe) < 0 && !(isProjectTask && /assign/i.test(fd.name)))
    );

    return {
      files: scored.slice(0, 8).map((x) => x.file),
      assignmentFolderKey: targetFolder?.key || '',
      assignmentFolderName: targetFolder?.name || '',
    };
  }

  /**
   * 通用作业关联公告提取：
   * 识别作业正文中直接引用的 Canvas discussion_topics / announcements 链接以及反向关联公告，
   * 让老师把 Project / 作业说明写在公告里时，学生在作业抽屉一眼就能点开阅读并获取公告附件。
   */
  function findReferencedAnnouncements(task) {
    const sc = scopeOf(task);
    if (!sc || task.kind === 'manual') return [];
    const origin = normalizeCanvasOrigin(S?.desktop_sync?.origin || task.source);
    const text = task.work_entry?.original_text || task.text || '';
    const wanted = new Set();
    const links = /(?:^|[\s("'（：\u4e00-\u9fff])(?:(https:\/\/[a-z0-9.-]+(?::\d+)?))?\/courses\/(\d+)\/(?:discussion_topics|announcements)\/(\d+)\/?(?=$|[?#\s)"'）.,，。])/gi;
    for (const [, host, course, id] of text.matchAll(links)) {
      if (sc !== 'course_' + course || (host && (!origin || normalizeCanvasOrigin(host) !== origin))) continue;
      wanted.add(sc + '/announcements/' + id);
    }
    for (const rel of task.related_announcements || []) wanted.add(rel.key);
    if (!wanted.size) return [];
    const notices = new Map();
    for (const row of [...activities(), ...(S?.announcements || [])]) {
      if (wanted.has(row.key) && !notices.has(row.key)) notices.set(row.key, row);
    }
    return [...wanted].map((key) => notices.get(key)).filter(Boolean);
  }

  function taskAttachments(task) {
    const notices = findReferencedAnnouncements(task);
    const files = new Map();
    for (const item of [task, ...notices]) {
      for (const file of attachmentsFor(item)) {
        if (!files.has(file.key)) files.set(file.key, file);
      }
    }
    return { notices, files };
  }

  // ==================== 资料智能分类与真实文件夹树 ====================
  function classifyFileCategory(f) {
    const hay = `${f.name || ''} ${f.filename || ''} ${f.folder_path || ''}`.toLowerCase();
    const name = f.filename || f.name;
    if (/(exam|midterm|final|quiz|mock|sample|past\s*paper|test|solution|review|cheat\s*sheet|模拟|真题|考试|测验|复习)/.test(hay)) {
      return 'exams';
    }
    if (/(assign|homework|\bhw\d|\blab\d|\blab\b|tutorial|\btut\d|project|report|submission|exercise|worksheet|code|starter|作业|实验)/.test(hay)
        || /\.(ipynb|zip|py)$/i.test(name)) {
      return 'assignments';
    }
    if (/(lecture|slide|chapter|\bch\d|\bweek\s*\d|\bnote|handout|syllabus|reading|intro|overview|课件|讲义)/.test(hay)
        || /\.(pptx?|key|pdf)$/i.test(name)) {
      return 'lectures';
    }
    return 'other';
  }

  const BULK_DATA_EXTS = new Set([
    'jpg', 'jpeg', 'png', 'gif', 'bmp', 'webp', 'tif', 'tiff', 'svg', 'ico',
    'npy', 'npz', 'mat', 'pt', 'pth', 'ckpt', 'onnx', 'bin', 'dat', 'h5', 'hdf5', 'pkl', 'pickle', 'parquet', 'feather', 'tfrecord',
    'csv', 'tsv', 'json', 'jsonl', 'xml', 'txt', 'log',
    'wav', 'mp3', 'flac', 'ogg', 'pcm', 'obj', 'ply', 'pcd',
  ]);

  function isBulkDatasetDir(directEntries) {
    const n = directEntries.length;
    if (n >= 50) return true;
    if (n >= 25) {
      let dataLike = 0;
      for (const f of directEntries) {
        const ext = String(f.filename || f.name || '').split('.').pop().toLowerCase();
        if (BULK_DATA_EXTS.has(ext)) dataLike += 1;
      }
      if (dataLike / n >= 0.8) return true;
    }
    return false;
  }

  function getFileStatsModel() {
    const entries = fileEntries();
    const folders = fileFolders();
    if (fileStatsCache.entriesRef === entries && fileStatsCache.foldersRef === folders && fileStatsCache.model) {
      return fileStatsCache.model;
    }
    const folderByKey = new Map();
    for (const fd of folders) folderByKey.set(fd.key, fd);

    const directByFolder = new Map();
    for (const f of entries) {
      if (!f.folder_key) continue;
      let list = directByFolder.get(f.folder_key);
      if (!list) {
        list = [];
        directByFolder.set(f.folder_key, list);
      }
      list.push(f);
    }

    function buildShortPath(fk) {
      const names = [];
      const seen = new Set();
      let cur = folderByKey.get(fk);
      while (cur && !seen.has(cur.key)) {
        seen.add(cur.key);
        const isShell = !cur.parent_key && /^(course files|课程文件)$/i.test(String(cur.name || '').trim());
        if (!isShell && cur.name) names.unshift(cur.name);
        cur = cur.parent_key ? folderByKey.get(cur.parent_key) : null;
      }
      if (names.length <= 2) return names.join(' / ') || '批量目录';
      return `${names[0]} / … / ${names[names.length - 2]} / ${names[names.length - 1]}`;
    }

    const bulkMap = new Map();
    const bulkList = [];
    for (const [fk, list] of directByFolder.entries()) {
      if (!isBulkDatasetDir(list)) continue;
      const fd = folderByKey.get(fk);
      const sc = fd?.scope || scopeOf(list[0]) || '';
      const avail = list.filter((f) => f.status === 'AVAILABLE').length;
      const info = {
        key: fk,
        scope: sc,
        courseCode: courseCode({ scope: sc }),
        name: fd?.name || '批量数据目录',
        shortPath: buildShortPath(fk),
        rawCount: list.length,
        availCount: avail,
        allAvail: avail === list.length,
      };
      bulkMap.set(fk, info);
      bulkList.push(info);
    }
    bulkList.sort((a, b) => b.rawCount - a.rawCount || a.shortPath.localeCompare(b.shortPath, 'zh-Hans-CN'));
    const model = { bulkMap, bulkList };
    fileStatsCache = { entriesRef: entries, foldersRef: folders, model };
    return model;
  }

  function summarizeFileEntries(subset) {
    const { bulkMap } = getFileStatsModel();
    let rawTotal = 0;
    let rawAvail = 0;
    let groupedRegularTotal = 0;
    let groupedRegularAvail = 0;
    const bulkSeen = new Map(); // fk -> { total, avail }

    for (const f of subset) {
      rawTotal += 1;
      const isAvail = f.status === 'AVAILABLE';
      if (isAvail) rawAvail += 1;
      if (f.folder_key && bulkMap.has(f.folder_key)) {
        let rec = bulkSeen.get(f.folder_key);
        if (!rec) {
          rec = { total: 0, avail: 0, info: bulkMap.get(f.folder_key) };
          bulkSeen.set(f.folder_key, rec);
        }
        rec.total += 1;
        if (isAvail) rec.avail += 1;
      } else {
        groupedRegularTotal += 1;
        if (isAvail) groupedRegularAvail += 1;
      }
    }

    let bulkAvailGroups = 0;
    let bulkRawTotal = 0;
    const bulkGroups = [];
    for (const rec of bulkSeen.values()) {
      bulkRawTotal += rec.total;
      if (rec.avail === rec.total && rec.total > 0) bulkAvailGroups += 1;
      bulkGroups.push({ ...rec.info, subsetTotal: rec.total, subsetAvail: rec.avail });
    }
    bulkGroups.sort((a, b) => b.rawCount - a.rawCount || a.shortPath.localeCompare(b.shortPath, 'zh-Hans-CN'));

    const groupedTotal = groupedRegularTotal + bulkSeen.size;
    const groupedAvail = groupedRegularAvail + bulkAvailGroups;
    const useRaw = fileCountMode === 'raw';
    return {
      rawTotal,
      rawAvail,
      groupedTotal,
      groupedAvail,
      displayTotal: useRaw ? rawTotal : groupedTotal,
      displayAvail: useRaw ? rawAvail : groupedAvail,
      bulkCount: bulkSeen.size,
      bulkRawTotal,
      bulkGroups,
    };
  }

  function renderBulkCountNoticeHtml(sum) {
    if (!sum.bulkCount) return '';
    const isGrouped = fileCountMode !== 'raw';
    const summaryLine = isGrouped
      ? `已将 <strong>${sum.bulkCount} 组</strong>批量数据（共 ${sum.bulkRawTotal.toLocaleString()} 份文件）各计为 1 项`
      : `当前按原始文件数统计（含 ${sum.bulkCount} 组批量数据，共 ${sum.bulkRawTotal.toLocaleString()} 份）`;

    return `
      <div class="bulk-count-notice${bulkNoticeExpanded ? ' is-open' : ''}">
        <div class="bulk-count-bar">
          <span class="bulk-count-summary">
            <span class="bulk-count-dot" aria-hidden="true"></span>
            <span>${summaryLine}</span>
          </span>
          <button type="button" class="bulk-count-toggle" data-toggle-bulk-notice>
            ${bulkNoticeExpanded ? '收起 ▴' : '说明与切换 ▾'}
          </button>
        </div>
        ${bulkNoticeExpanded ? `
          <div class="bulk-count-body">
            <p class="bulk-count-desc">课程作业常包含数据集、图片库或特征文件包（单目录 ≥50 份文件，或 ≥25 份同类数据/图片）。为避免碎片文件冲淡真实课件统计，系统默认将每组批量目录在计数中合并为 <strong>1 项</strong>；所有原文件均原样保留在本机，点击下方目录即可直接浏览全部原文件。</p>
            <div class="bulk-group-chips">
              ${sum.bulkGroups.map((g) => `
                <button type="button" class="bulk-group-chip" data-jump-bulk-folder="${E(g.key)}" data-jump-bulk-scope="${E(g.scope)}" title="点击直达 ${E(g.shortPath)}">
                  <strong>${E(g.courseCode)}</strong>
                  <span>${E(g.shortPath)}</span>
                  <small>${g.subsetTotal.toLocaleString()} 份</small>
                </button>
              `).join('')}
            </div>
            <div class="bulk-mode-row">
              <span class="bulk-mode-label">统计口径</span>
              <div class="bulk-mode-switch">
                <button type="button" class="bulk-mode-btn${isGrouped ? ' active' : ''}" data-file-count-mode="grouped">${isGrouped ? '✓ ' : ''}按组归并 (${sum.groupedTotal.toLocaleString()})</button>
                <button type="button" class="bulk-mode-btn${!isGrouped ? ' active' : ''}" data-file-count-mode="raw">${!isGrouped ? '✓ ' : ''}原始文件数 (${sum.rawTotal.toLocaleString()})</button>
              </div>
            </div>
          </div>
        ` : ''}
      </div>
    `;
  }

  const fileCollator = new Intl.Collator('zh-Hans-CN', { numeric: true });
  const byName = (a, b) => fileCollator.compare(a.name || '', b.name || '');
  const byAvailabilityAndName = (a, b) => Number(b.status === 'AVAILABLE') - Number(a.status === 'AVAILABLE') || byName(a, b);

  function buildFolderTree(scope, entries) {
    const allFolders = fileFolders().filter((fd) => !scope || fd.scope === scope);
    const { bulkMap } = getFileStatsModel();
    const byKey = new Map();
    for (const fd of allFolders) {
      byKey.set(fd.key, {
        ...fd,
        children: [],
        directCount: 0,
        totalCount: 0,
        groupedDirectCount: 0,
        groupedTotalCount: 0,
        displayCount: 0,
        isBulk: bulkMap.has(fd.key),
        bulkGroupCount: 0,
      });
    }
    for (const f of entries) {
      const node = byKey.get(f.folder_key);
      if (node) node.directCount += 1;
    }
    const roots = [];
    for (const node of byKey.values()) {
      node.groupedDirectCount = node.isBulk && node.directCount > 0 ? 1 : node.directCount;
      if (node.parent_key && byKey.has(node.parent_key)) {
        byKey.get(node.parent_key).children.push(node);
      } else {
        roots.push(node);
      }
    }
    function calc(node) {
      node.children.sort(byName);
      let rawTotal = node.directCount;
      let grpTotal = node.groupedDirectCount;
      let bulkCnt = node.isBulk && node.directCount > 0 ? 1 : 0;
      for (const ch of node.children) {
        calc(ch);
        rawTotal += ch.totalCount;
        grpTotal += ch.groupedTotalCount;
        bulkCnt += ch.bulkGroupCount;
      }
      node.totalCount = rawTotal;
      node.groupedTotalCount = grpTotal;
      node.bulkGroupCount = bulkCnt;
      node.displayCount = fileCountMode === 'raw' ? rawTotal : grpTotal;
      return rawTotal;
    }
    roots.sort(byName);
    roots.forEach(calc);

    // 展平顶层 "course files" 无意义外壳，并保留父子关系以支持折叠目录树
    const flat = [];
    function walk(node, depth, parentKey) {
      if (node.totalCount === 0) return;
      const isShell = depth === 0 && /^(course files|课程文件)$/i.test(String(node.name || '').trim()) && node.children.length > 0;
      if (isShell) {
        if (node.directCount > 0) {
          node.leafOnly = true;
          flat.push({
            key: node.key,
            name: '根目录文件',
            depth: 0,
            count: fileCountMode === 'raw' ? node.directCount : node.groupedDirectCount,
            rawCount: node.directCount,
            isBulk: node.isBulk,
            bulkGroupCount: node.isBulk ? 1 : 0,
            scope: node.scope,
            parentKey: '',
            hasChildren: false,
          });
        }
        node.children.forEach((ch) => walk(ch, 0, ''));
        return;
      }
      const visibleChildren = (node.children || []).filter((ch) => ch.totalCount > 0);
      flat.push({
        key: node.key,
        name: node.name || '未命名文件夹',
        depth: Math.min(depth, 3),
        count: node.displayCount,
        rawCount: node.totalCount,
        isBulk: node.isBulk,
        bulkGroupCount: node.bulkGroupCount,
        scope: node.scope,
        parentKey: parentKey || '',
        hasChildren: visibleChildren.length > 0,
      });
      visibleChildren.forEach((ch) => walk(ch, depth + 1, node.key));
    }
    roots.forEach((r) => walk(r, 0, ''));
    return { flat, byKey };
  }

  function expandAncestorsFor(folderKey, byKey) {
    let cur = folderKey ? byKey.get(folderKey) : null;
    const seen = new Set();
    while (cur && cur.parent_key && !seen.has(cur.parent_key)) {
      seen.add(cur.parent_key);
      expandedFolders.add(cur.parent_key);
      cur = byKey.get(cur.parent_key);
    }
  }

  function descendantFolderKeys(rootKey, byKey) {
    const out = new Set([rootKey]);
    if (byKey.get(rootKey)?.leafOnly) return out;
    const stack = [byKey.get(rootKey)];
    while (stack.length) {
      const cur = stack.pop();
      if (!cur) continue;
      for (const ch of cur.children || []) {
        if (!out.has(ch.key)) {
          out.add(ch.key);
          stack.push(ch);
        }
      }
    }
    return out;
  }

  // ==================== 动态智能分类与本地关键信息提炼 ====================
  function stripNoise(text) {
    return String(text || '')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&nbsp;/gi, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function analyzeNews(n) {
    const title = String(n.title || '');
    const body = stripNoise(n.text || n.work_entry?.original_text || '');
    const hay = `${title} ${body}`.toLowerCase();
    const dueChange = (n.source_changes || []).find((c) => c.changed_fields?.includes('due_at'));

    let tag = '公告';
    let tagCls = '';
    let isKey = Boolean(n.source_changes?.length || n.priority?.important);

    if (dueChange || /(deadline|due date|extend|postpone|reschedul|截止|延期|改期)/.test(hay)) {
      tag = 'DDL 变更';
      tagCls = 'is-danger';
      isKey = true;
    } else if (/(exam|midterm|final|quiz|test|venue|seat|open book|考试|测验|期中|期末|考场)/.test(hay)) {
      tag = '考试测验';
      tagCls = 'is-warn';
      isKey = true;
    } else if (/(assignment|homework|\bhw\d|\blab\d|project|submit|submission|grading|rubric|作业|提交|评分|实验)/.test(hay)) {
      tag = '作业通知';
      tagCls = 'is-primary';
      isKey = true;
    } else if (/(cancel|room|classroom|zoom|lecture|tutorial|schedule|office hour|makeup|调课|停课|教室|补课|答疑)/.test(hay)) {
      tag = '课程调整';
      tagCls = 'is-plan';
      isKey = true;
    }

    // 优先使用已生成的 AI 中文摘要
    const ai = n.ai_summary;
    const aiText = ai?.status === 'ready'
      ? (ai.result?.summary?.[0]?.text || ai.result?.actions?.[0]?.text || '')
      : '';

    let digest = aiText;
    let isAiDigest = Boolean(aiText);

    if (!digest && body) {
      const sentences = body
        .split(/(?<=[.!?。！？])\s+|\n+/)
        .map((s) => s.trim())
        .filter((s) => s.length >= 12 && !/^(dear|hi|hello|greetings|best regards|thanks|sincerely)\b/i.test(s));
      const scored = sentences.map((s, idx) => {
        let score = 0;
        if (/(deadline|due|submit|exam|quiz|midterm|final|room|zoom|cancel|extend|postpone|grade|weight|%|截止|提交|考试|教室|延期|变更|分值)/i.test(s)) score += 4;
        if (/\b(\d{1,2}[:.]\d{2}|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d{1,2}\/\d{1,2}|monday|tuesday|wednesday|thursday|friday|周[一二三四五六日])\b/i.test(s)) score += 2;
        if (idx === 0) score += 1;
        return { s, score };
      }).sort((a, b) => b.score - a.score);
      digest = scored.slice(0, 2).map((x) => x.s).join(' ');
    }
    const digestChars = Array.from(digest);
    if (digestChars.length > 210) {
      let clipped = digestChars.slice(0, 210).join('');
      if (/[A-Za-z0-9]$/.test(clipped) && /^[A-Za-z0-9]/.test(digestChars[210])) clipped = clipped.replace(/\s+\S*$/, '');
      digest = clipped.trimEnd() + '…';
    }

    // 提取关键日期/分值胶囊
    const highlights = [];
    const dateMatches = body.match(/\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,?\s+\d{4})?(?:\s+(?:at\s+)?\d{1,2}:\d{2}\s*(?:am|pm)?)?|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*|\d{1,2}月\d{1,2}日/gi) || [];
    for (const m of dateMatches) {
      const clean = m.trim();
      if (clean && !highlights.includes(clean) && highlights.length < 2) highlights.push(clean);
    }
    const pctMatch = body.match(/\b\d{1,2}%\b/);
    if (pctMatch && highlights.length < 3) highlights.push(`占比 ${pctMatch[0]}`);

    return { tag, tagCls, isKey, dueChange, digest, isAiDigest, highlights };
  }

  // ==================== 主题引擎 ====================
  function currentThemeChoice() {
    return localThemeOverride || S?.workspace_preferences?.theme || S?.ui_preferences?.appearance || 'light';
  }

  function resolveTheme(choice) {
    if (choice === 'dark') return 'dark';
    if (choice === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) return 'dark';
    return 'light';
  }

  function applyTheme(choice = currentThemeChoice()) {
    const resolved = resolveTheme(choice);
    document.documentElement.dataset.theme = resolved === 'dark' ? 'dark' : 'light';
    try { window.webkit?.messageHandlers?.campuskeepAppearance?.postMessage({ theme: choice }); } catch {}
    const btn = $('#theme-toggle');
    if (btn) {
      btn.title = resolved === 'dark' ? '切换浅色外观' : '切换深色外观';
      btn.innerHTML = resolved === 'dark'
        ? '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>'
        : '<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>';
    }
  }

  async function toggleTheme() {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    localThemeOverride = next;
    applyTheme(next);
    renderAll();
    try {
      await api({ action: 'workspace_preferences', theme: next });
      await confirmLocalMutation();
      await refresh();
    } catch {
      // 离线/预览兜底
    }
  }

  // ==================== 网络与并发同步 ====================
  async function confirmLocalMutation() {
    stateObservationWatermark = ++stateRequestSequence;
    if (refreshPromise) await refreshPromise;
  }

  async function localJSON(url, options = {}) {
    const { timeoutMs = 30000, ...rest } = options;
    const seq = url.startsWith('/api/state') || url.startsWith('/api/live-status') ? ++stateRequestSequence : 0;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      const response = await fetch(url, { cache: 'no-store', signal: ctrl.signal, ...rest });
      const value = await response.json();
      if (seq && response.ok) {
        if (seq < stateObservationWatermark) throw Error('superseded_local_state');
        if (url.startsWith('/api/state')) stateObservationWatermark = seq;
      }
      return { response, value, seq };
    } finally {
      clearTimeout(timer);
    }
  }

  async function api(body) {
    if (!S?.token) throw Error('missing_workbench_token');
    const timeoutMs = ['authorize_canvas_access', 'ai_summarize', 'ai_test', 'semester_archive_export'].includes(body.action) ? 90000 : 20000;
    const { response, value } = await localJSON('/api/action', {
      timeoutMs,
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Canvas-Study-Token': S.token },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw Error(value?.error || 'action_failed');
    return value;
  }

  let nativeNotificationEnabled = null;
  let systemNotificationPermission = '';
  let notificationRequest = '';
  function syncNativeReminders() {
    if (!S || S.demo_semester) return;
    const bridge = window.webkit?.messageHandlers?.campuskeepNotifications;
    const recent = S.notifications?.recent || [];
    const now = Date.now() / 1000;
    const cutoff = now - 90;
    // 完成后撤销会让同一事件短暂消失，保留到补发窗口结束。
    for (const [id, at] of seenNotifIds) {
      if (at <= cutoff) seenNotifIds.delete(id);
    }
    if (S.notifications?.enabled === false) {
      for (const nf of recent) seenNotifIds.set(nf.id, nf.at);
      bridge?.postMessage({ action: 'disable' });
      return;
    }
    const dueEvents = new Map(recent.filter(nf => nf.at <= now && nf.at > cutoff
      && !seenNotifIds.has(nf.id)).map(nf => [nf.id, nf]));
    const future = [], past = [], unseen = [];
    for (const t of tasks()) {
      if (t.status === 'done' || t.status === 'archived') continue;
      const saved = taskPatchRecovery.get(t.key)?.[0].confirmed;
      const due = saved?.personal_due ? saved.personal_due.value : personalDueOf(t);
      if (!Number.isFinite(due) || due < now - 7 * 86400) continue;
      const event = dueEvents.get(t.key + ':' + Math.floor(due));
      if (event) {
        seenNotifIds.set(event.id, event.at);
        unseen.push(event);
      }
      if (!bridge) continue;
      const note = saved?.note ? saved.note.value : t.note;
      const code = courseCode(t);
      const label = code ? `${code} · ${t.title || '作业提醒'}` : (t.title || '学习提醒');
      (due > now ? future : past).push({
        id: `rc5_personal_${t.key.replace(/[^A-Za-z0-9_/-]/g, '_')}_${Math.floor(due)}`,
        at: due,
        title: 'CampusKeep 个人提醒',
        body: label + (note ? `（${String(note).slice(0, 40)}）` : ''),
        route: 'tasks?key=' + encodeURIComponent(t.key),
      });
    }
    if (unseen.length === 1) toast(unseen[0].body || unseen[0].title || '个人提醒时间已到');
    if (unseen.length > 1) toast(`${unseen.length} 条个人提醒到时，可在作业页查看`);
    if (!bridge) return;
    // 先选最近的目标，再按宿主容量截取。已到期的记录只用于保留系统队列中的延迟投递。
    const plans = future.sort((a, b) => a.at - b.at).slice(0, 120);
    past.sort((a, b) => b.at - a.at);
    plans.push(...past.slice(0, 300 - plans.length));
    bridge.postMessage({ action: 'plans', plans });
  }
  window.campuskeepSyncNativeReminders = syncNativeReminders;
  window.campuskeepSystemNotificationStatus = (permission, enabled) => {
    if (nativeNotificationEnabled === enabled && systemNotificationPermission === permission) return;
    nativeNotificationEnabled = enabled;
    systemNotificationPermission = permission;
    if ($('#pref-notify-on')) renderAll({ background: true });
  };
  window.campuskeepNotificationStatus = (st) => {
    if (!notificationRequest) return;
    const feedback = {
      denied: '请在系统设置 → 通知中允许 CampusKeep 发送通知',
      disabled: '请先开启到期系统通知',
      not_requested: '请先开启到期系统通知并允许系统权限',
      channel_disabled: '当前版本不支持系统通知',
      error: '通知未能送达，请检查系统通知设置',
      test_accepted: '测试通知已排期，约 3 秒后送达',
      test_already_sent: '本次打开期间已安排过测试通知',
      enabled: '已开启 CampusKeep 到期系统通知',
    };
    if (notificationRequest === 'test' && st === 'enabled') return;
    if (!feedback[st]) return;
    toast(feedback[st]);
    if (notificationRequest === 'enable') {
      window.campuskeepSystemNotificationStatus(st === 'enabled' ? 'authorized' : st, st === 'enabled');
    }
    notificationRequest = '';
  };

  function pageDidRender() {
    if (window.campuskeepPageReady) return;
    window.campuskeepPageReady = true;
    window.webkit?.messageHandlers?.campuskeepPage?.postMessage('ready');
  }

  function scheduleTaskChange() {
    clearTimeout(taskChangeTimer);
    const delay = S.next_task_change_at * 1000 - Date.now();
    // 到期当刻仍有效，下一毫秒再读。远期时间交给保活检查，避免定时器溢出。
    if (delay >= 0 && delay < 2 ** 31 - 2) taskChangeTimer = setTimeout(refresh, Math.ceil(delay) + 1);
  }

  async function refresh() {
    if (refreshPromise) return refreshPromise;
    refreshPromise = (async () => {
      try {
        const { response, value, seq } = await localJSON('/api/state?view=compact');
        if (!response.ok) throw Error(value?.error || 'state_failed');
        // 全量快照可能早于正在提交的任务操作；先叠加飞行中的个人补丁，
        // 再交给渲染与提醒投影，避免列表/抽屉/提醒看到不同的完成状态。
        if (seq < liveObservationWatermark) {
          for (const key of liveStateKeys) {
            if (S[key] !== undefined) value[key] = S[key];
          }
        }
        S = overlayInFlightTaskState(value);
        startupRenderFailed = false;
        scheduleTaskChange();
        syncNativeReminders();
        applyTheme();
        renderAll({ background: true });
        pageDidRender();
        // 若已开启自动下载且检测到少量新课件尚未缓存（排除近期刚尝试失败的受限文件），静默启动增量下载补齐
        if (!autoDlBackfillAttempted && !syncChainStarting && !syncChainStage
            && !S?.demo_semester && S?.workspace_preferences?.auto_download_files !== false
            && S?.desktop_sync?.status !== 'running' && S?.file_sync?.status !== 'running' && S?.file_download?.status !== 'running') {
          const prevFiles = S?.file_download?.files || {};
          const dirs = S.file_sync;
          const refreshed = dirs?.selected_courses && new Set(dirs.selected_courses
            .filter(id => dirs.course_results?.[id]?.status === 'success').map(id => 'course_' + id));
          const keys = fileEntries().filter(f => f.status === 'VERSION_NOT_DOWNLOADED'
            && (!refreshed || (['success','partial'].includes(dirs.status) && refreshed.has(scopeOf(f))))
            && (f.reference_sources?.length || (!f.retained && (!refreshed || f.metadata_status !== 'DIRECT_LOOKUP')))
            && !downloadBlock(f) && prevFiles[f.key]?.status !== 'failed').map(f => f.key);
          if (keys.length > 0 && keys.length <= 30) {
            autoDlBackfillAttempted = true;
            api({ action: 'download_course_files', consent: true, keys }).catch(err => toast(humanError(err)));
          }
        }
        return true;
      } catch (err) {
        if (err?.message === 'superseded_local_state') {
          if (S && !window.campuskeepPageReady) pageDidRender();
          return;
        }
        startupRenderFailed = !S;
        if (S?.next_task_change_at && Date.now() >= S.next_task_change_at * 1000) renderAll({ background: true });
        const banner = $('#banner');
        if (banner) {
          banner.innerHTML = `<div class="notice-banner is-warn"><span>本机服务暂时未响应，本地资料与笔记安全保留。</span><button type="button" id="refresh" class="btn btn-sm btn-soft">重连</button></div>`;
        }
      } finally {
        refreshPromise = null;
      }
    })();
    return refreshPromise;
  }

  let livePollBusy = false;
  async function pollLiveStatus() {
    if (livePollBusy || !S) return;
    livePollBusy = true;
    try {
      const prevDs = S.desktop_sync?.status;
      const prevDsAt = S.desktop_sync?.finished_at;
      const prevFs = S.file_sync?.status;
      const prevFsAt = S.file_sync?.finished_at;
      const prevFd = S.file_download?.status;
      const prevFdAt = S.file_download?.finished_at;
      const prevFdDone = Number(S.file_download?.batch?.done || 0);
      const prevAiBatch = S.ai_settings?.batch?.status;
      const prevAiAt = S.ai_settings?.batch?.finished_at;
      const { response, value, seq } = await localJSON('/api/live-status', { timeoutMs: 8000 });
      if (!response.ok || !value || !S) return;
      liveObservationWatermark = seq;
      for (const k of liveStateKeys) {
        if (value[k] !== undefined) S[k] = value[k];
      }
      renderAll({ background: true });
      const syncBody = $('#sync-modal-body');
      if ($('#modal')?.open && syncBody && !isComposing && !syncBody.contains(document.activeElement)) renderSyncModalInner();
      const needFullRefresh = (
        (prevDs === 'running' && S.desktop_sync?.status !== 'running')
        || (S.desktop_sync?.finished_at && S.desktop_sync.finished_at !== prevDsAt)
        || (prevFs === 'running' && S.file_sync?.status !== 'running')
        || (S.file_sync?.finished_at && S.file_sync.finished_at !== prevFsAt)
        || (prevFd === 'running' && S.file_download?.status !== 'running')
        || (S.file_download?.finished_at && S.file_download.finished_at !== prevFdAt)
        || (Number(S.file_download?.batch?.done || 0) > prevFdDone)
        || (prevAiBatch === 'running' && S.ai_settings?.batch?.status !== 'running')
        || (S.ai_settings?.batch?.finished_at && S.ai_settings.batch.finished_at !== prevAiAt)
      );
      if (needFullRefresh) {
        // 完成信号出现前发出的快照尚不包含本轮任务与课件。
        if (refreshPromise) await refreshPromise;
        await refresh();
      }
    } catch {
      // 轮询偶发抖动静默忽略，下轮自动重试
    } finally {
      livePollBusy = false;
    }
  }

  async function startSyncChain(courses) {
    if (syncChainStarting || syncChainStage) return;
    await runSyncStage({ action: 'manual_sync', mode: 'live', consent: true, courses }, 'desktop');
  }

  async function runSyncStage(body, stage) {
    syncChainStarting = true;
    try {
      const result = await api(body);
      // 新目录的下载由同步流程统一负责，启动时的补下载不能再发一次。
      if (stage === 'download' || result.status === 'already_started') autoDlBackfillAttempted = true;
      syncChainStage = result.status === 'available' || result.status === 'already_started' ? null : stage;
      // 启动已确认。若随后的完整快照读取失败，仍须轮询，不能拿上轮成功状态继续。
      if (syncChainStage) {
        const field = { desktop: 'desktop_sync', files: 'file_sync', download: 'file_download' }[syncChainStage];
        S[field] = { ...S[field], status: 'running' };
      }
      await confirmLocalMutation();
      await refresh();
    } catch (err) {
      syncChainStage = null;
      throw err;
    } finally {
      syncChainStarting = false;
      scheduleSyncPoll();
    }
  }

  function scheduleSyncPoll() {
    const qcStatus = S?.cloud_sync?.quick_connect?.status;
    const upStatus = S?.app_update?.status;
    const aiOauthStatus = S?.ai_settings?.oauth?.flow?.status;
    const aiBatchStatus = S?.ai_settings?.batch?.status;
    const busy = S?.desktop_sync?.status === 'running'
      || S?.file_sync?.status === 'running'
      || S?.file_download?.status === 'running'
      || S?.cloud_sync?.status === 'running'
      || qcStatus === 'installing'
      || qcStatus === 'authorizing'
      || qcStatus === 'verifying'
      || aiOauthStatus === 'authorizing'
      || aiOauthStatus === 'device_code'
      || aiBatchStatus === 'running'
      || upStatus === 'checking'
      || upStatus === 'downloading'
      || upStatus === 'verifying'
      || upStatus === 'applying';
    if (busy && !syncPollTimer) {
      syncPollTimer = setInterval(() => {
        pollLiveStatus();
      }, 1500);
    } else if (!busy) {
      if (syncPollTimer) {
        clearInterval(syncPollTimer);
        syncPollTimer = null;
        if ($('#modal')?.open && $('#sync-modal-body')) renderSyncModalInner();
      }
      if (!syncChainStage || syncChainStarting) return;
      // 以实际完成阶段和时间与后台轮询共同认领同一次同步。
      const stage = syncChainStage;
      syncChainStage = null;
      const completed = { desktop: S.desktop_sync, files: S.file_sync, download: S.file_download }[stage];
      if (!['success', 'partial'].includes(completed.status)) return;
      const body = { consent: true };
      if (completed.finished_at) Object.assign(body, { after_stage: stage, after_sync: completed.finished_at });
      let next = null;
      if (stage === 'desktop') {
        const courses = (completed.course_scope || []).map(Number).filter(Boolean);
        if (!courses.length) return;
        Object.assign(body, { action: 'sync_files', courses });
        next = 'files';
      } else if (stage === 'files' && S.workspace_preferences?.auto_download_files !== false) {
        body.action = 'download_course_files';
        next = 'download';
      } else {
        const config = S.cloud_sync?.config;
        if (!config || config.type === 'disabled' || config.auto_upload === false) return;
        body.action = 'cloud_sync_run';
      }
      runSyncStage(body, next).catch(err => toast(humanError(err)));
    }
  }

  // ==================== 路由与侧栏 ====================
  function parseRoute() {
    if (!routeHistory && !draftState?.dirty) activeRouteHash = location.hash;
    const hash = (activeRouteHash || '').slice(1) || 'due';
    const [rawPage, qs] = hash.split('?');
    const page = (rawPage === 'overview' || rawPage === 'tasks' || !rawPage) ? 'due' : rawPage;
    return { page, q: new URLSearchParams(qs || '') };
  }

  function renderSidebar() {
    const kbd = $('#cmdk-kbd');
    if (kbd) kbd.textContent = isWindowsPlatform() ? 'Ctrl+K' : '⌘K';

    const r = parseRoute();
    document.querySelectorAll('.main-nav a, [data-page]').forEach((a) => {
      const target = a.dataset.page;
      if (target) a.classList.toggle('active', r.page === target);
    });

    const classified = tasks().map((t) => ({ t, info: classifyTask(t) }));
    const dueCount = classified.filter((x) => x.info.bucket === 'upcoming' || x.info.bucket === 'overdue').length;
    const overdueCount = classified.filter((x) => x.info.bucket === 'overdue').length;
    const unreadNewsCount = activities().filter((n) => !n.read).length;

    const duePill = document.querySelector('[data-nav-badge="due"]');
    if (duePill) {
      duePill.hidden = dueCount <= 0;
      duePill.textContent = String(dueCount);
      duePill.classList.toggle('is-danger', overdueCount > 0);
    }
    const newsPill = document.querySelector('[data-nav-badge="news"]');
    if (newsPill) {
      newsPill.hidden = unreadNewsCount <= 0;
      newsPill.textContent = String(unreadNewsCount);
    }

    const courseNav = $('#course-nav');
    const filterInput = $('#course-search');
    if (filterInput) filterInput.hidden = courses().length < 7;
    const cFilter = (filterInput?.value || '').trim().toLowerCase();

    if (courseNav) {
      const activeCourseId = r.page === 'course' ? r.q.get('id') : '';
      const toneMap = courseToneMap();
      courseNav.innerHTML = courses()
        .filter((c) => !cFilter || `${courseCode(c)} ${courseFullTitle(c)}`.toLowerCase().includes(cFilter))
        .map((c) => {
          const sc = scopeOf(c);
          const tone = toneMap.get(sc) || '0';
          return `<a href="#course?id=${E(encodeURIComponent(sc))}" data-tone="${tone}" class="${activeCourseId === sc ? 'active' : ''}" title="${E(courseFullTitle(c))}">
            <span class="course-dot" aria-hidden="true"></span>
            <span class="course-nav-text">
              <span class="course-nav-code">${E(courseCode(c))}</span>
              <span class="course-nav-name">${E(courseFullTitle(c))}</span>
            </span>
          </a>`;
        }).join('') || '<p class="meta">暂无课程</p>';
    }

    const syncCard = $('#sync-status');
    if (syncCard && S) {
      const ds = S.desktop_sync || {};
      const fs = S.file_sync || {};
      const fd = S.file_download || {};
      const cs = S.cloud_sync || {};
      const isDemo = Boolean(S.demo_semester);
      const isRunning = ds.status === 'running' || fs.status === 'running' || fd.status === 'running' || cs.status === 'running';
      const isSaved = ds.connection?.status === 'saved' || ds.connection?.status === 'legacy';
      syncCard.dataset.health = isDemo ? 'demo' : (ds.available && isSaved ? 'ok' : 'warn');
      const strong = syncCard.querySelector('strong');
      const small = syncCard.querySelector('small');
      let host = '';
      try { if (ds.origin && !ds.origin.includes('.invalid')) host = new URL(ds.origin).host; } catch {}
      if (isDemo) {
        strong.textContent = '演示模式';
        small.textContent = `${courses().length} 门课程`;
      } else if (isRunning) {
        const pStats = cs.progress?.stats;
        let cloudSub = cs.message || '';
        if (cs.status === 'running' && pStats && pStats.totalTransfers > 0) {
          const pct = Math.min(99, Math.round((Number(pStats.transfers || 0) / Number(pStats.totalTransfers)) * 100));
          cloudSub = `已传 ${pStats.transfers || 0}/${pStats.totalTransfers} 个文件 (${pct}%)`;
        }
        strong.textContent = fd.status === 'running' ? '正在下载课件…' : (cs.status === 'running' ? '云盘同步中…' : '同步中…');
        small.textContent = fd.status === 'running' ? (fd.message || '') : (cs.status === 'running' ? cloudSub : (ds.message || fs.message || ''));
      } else if (ds.available && isSaved) {
        strong.textContent = host || 'Canvas 已连接';
        small.textContent = ds.last_success_at ? `同步于 ${fmtDate(ds.last_success_at)}` : `${courses().length} 门课程`;
      } else {
        strong.textContent = host || '未连接 Canvas';
        small.textContent = '点击配置';
      }
      small.hidden = !small.textContent;
    }

    scheduleSyncPoll();
  }

  // ==================== 页面 1：待交作业（首页第一屏） ====================
  function renderDueCardHtml(t, info, currentCourseScope = '') {
    const tone = toneFor(t);
    const cd = countdownBadge(t, info);
    const { files } = taskAttachments(t);
    const inlineFiles = files.size ? [...files.values()].slice(0, 3) : matchRelatedCourseFiles(t, files).files.slice(0, 2);
    const isSel = drawer?.kind === 'task' && drawer.key === t.key;
    const isManual = t.kind === 'manual';
    const dueStr = taskDateText(t, info);
    const toggleLabel = t.status === 'done' ? '恢复待交' : '标为已处理';
    const goalMs = isManual ? null : ts(t.personal_due);
    const lockMs = ts(t.source_lock_at ?? t.lock_at);
    const unlockMs = ts(t.source_unlock_at ?? t.unlock_at);
    const availBits = [];
    if (info.needsVerification) {
      if (lockMs !== null && lockMs !== info.recordedDueMs) availBits.push(`记录关闭时间 ${fmtDate(lockMs)}`);
    } else if (!isManual && t.source_lock_known && lockMs !== null && lockMs <= Date.now()) {
      availBits.push('提交入口已关闭');
    } else if (!isManual && unlockMs !== null && unlockMs > Date.now()) {
      availBits.push(`尚未开放 · Available from ${fmtDate(unlockMs)}`);
    } else if (!isManual && t.source_locked_for_user === true) {
      availBits.push('访问受限');
    }
    if (!isManual && !info.needsVerification && lockMs !== null && (info.dueMs === null || Math.abs(lockMs - info.dueMs) > 60000)) availBits.push(`Available until ${fmtDate(lockMs)}`);

    return `<article class="due-card${info.bucket === 'overdue' ? ' is-overdue' : ''}${isSel ? ' selected' : ''}" data-tone="${tone}" data-card-task="${E(t.key)}">
      <button type="button" class="check-circle${t.status === 'done' ? ' checked' : ''}" data-complete="${E(t.key)}" aria-label="${toggleLabel} ${E(t.title)}" title="${toggleLabel}"></button>
      <div class="due-card-main" data-task="${E(t.key)}" role="button" tabindex="0">
        <div class="due-title-line">
          ${currentCourseScope && scopeOf(t) === currentCourseScope ? '' : `<span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>`}
          <span class="due-title">${E(t.title)}</span>
          ${!info.hidePill ? `<span class="pill ${info.pillCls}">${E(info.pillText)}</span>` : ''}
          ${info.sourcePillText ? `<span class="pill ${info.sourcePillCls}">${E(info.sourcePillText)}</span>` : ''}
        </div>
        <div class="due-meta-line">
          ${info.goalFirst ? `<span class="due-goal">个人目标 ${E(fmtDate(goalMs))}</span>` : ''}
          <span>${info.goalFirst ? '· ' : ''}${E(dueStr)}</span>
          ${goalMs !== null && !info.goalFirst ? `<span>· 个人目标 ${E(fmtDate(goalMs))}</span>` : ''}
          ${availBits.map((b) => `<span>· ${E(b)}</span>`).join('')}
          ${t.note ? `<span>· ${E(t.note.slice(0, 48))}</span>` : ''}
        </div>
        ${inlineFiles.length ? `<div class="attach-row">
          ${inlineFiles.map((f) => `<button type="button" class="attach-chip" data-file="${E(f.key)}" title="${E(f.name)}">
            <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>
            <span>${E(f.name)}</span>
          </button>`).join('')}
        </div>` : ''}
      </div>
      <div class="due-card-right">
        ${cd ? `<span class="countdown-badge ${cd.cls}"${cd.at == null ? '' : ` data-countdown-at="${cd.at}" data-manual="${isManual}"`}>${E(cd.text)}</span>` : ''}
        ${info.bucket === 'overdue' ? `<div class="row-actions"><button type="button" class="btn btn-xs btn-soft" data-complete="${E(t.key)}">标已处理</button></div>` : ''}
      </div>
    </article>`;
  }

  function hasConfiguredCanvas() {
    const ds = S?.desktop_sync || {};
    const origin = String(ds.origin || '').trim();
    const validOrigin = Boolean(origin && !origin.includes('.invalid'));
    const conn = ds.connection || {};
    const connSaved = conn.status === 'saved' || (conn.status === 'legacy' && validOrigin);
    return validOrigin && connSaved;
  }

  function renderDemoBanner() {
    if (!S?.demo_semester) return '';
    return `<div class="notice-banner is-demo" id="demo-semester-banner" role="status">
      <span>当前为示例学期（合成演示数据，不会写入你的真实文件）</span>
      <div class="row-actions">
        <button type="button" class="btn btn-xs btn-primary" id="exit-demo-connect-btn">退出示例 / 连接我的 Canvas</button>
      </div>
    </div>`;
  }

  async function setDemoMode(enabled, { openWizardOnExit = false } = {}) {
    try {
      const { response, value } = await localJSON('/api/demo-mode', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Canvas-Study-Token': S?.token || '' },
        body: JSON.stringify({ enabled: Boolean(enabled) }),
      });
      if (!response.ok) throw Error(value?.error || 'demo_mode_invalid');
      if (enabled && welcomeWizardOpen) {
        await closeWelcomeWizard(false);
      }
      materialLedgerCache.clear();
      materialLedgerExpanded.clear();
      await refresh();
      if (enabled) {
        toast('已进入示例学期（不会写入你的真实文件）');
      } else if (openWizardOnExit) {
        openWelcomeWizard(1);
      } else {
        toast('已退出示例学期');
      }
    } catch (err) {
      toast(humanError(err));
    }
  }

  function renderOnboardingBanner() {
    if (S?.demo_semester) return '';
    const prefs = S?.workspace_preferences || {};
    if (prefs.welcome_dismissed === true) return '';
    const connSaved = hasConfiguredCanvas();
    const hasCourses = courses().length > 0;
    const avail = fileEntries().filter((f) => f.status === 'AVAILABLE').length;
    const total = fileEntries().length;
    // 尚未连接 Canvas 且尚无课程时，优先提供免登录示例学期与连接入口
    if (!connSaved && !hasCourses && total === 0) {
      if (welcomeWizardOpen) return '';
      return `<div class="notice-banner is-plan" id="onboarding-setup-bar">
        <span>尚未连接学校 Canvas，可以先逛示例学期看看效果，或 1 分钟连上自己的课程</span>
        <div class="row-actions">
          <button type="button" class="btn btn-xs btn-primary" id="onboard-try-demo-btn">先看示例学期（免登录）</button>
          <button type="button" class="btn btn-xs btn-soft" data-open-welcome-wizard="1">连接我的 Canvas</button>
          <button type="button" class="btn btn-xs btn-ghost" id="onboard-dismiss">稍后提醒</button>
        </div>
      </div>`;
    }
    const autoMode = S?.auto_sync?.mode || 'manual';
    const cloudType = S?.cloud_sync?.config?.type || 'disabled';
    // 已关闭引导、或已开启自动本地下载/自动同步/云盘同步时，绝不重复打扰
    if (prefs.welcome_dismissed === true || prefs.auto_download_files === true || autoMode !== 'manual' || cloudType !== 'disabled') {
      return '';
    }
    return `<div class="notice-banner is-plan" id="onboarding-sync-bar">
      <span>开启新课件自动下载到本地（${avail}/${total} 已就绪）</span>
      <div class="row-actions">
        <button type="button" class="btn btn-xs btn-primary" id="onboard-enable-auto-dl">开启</button>
        <button type="button" class="btn btn-xs btn-soft" data-go="settings?tab=cloud">云盘同步</button>
        <button type="button" class="btn btn-xs btn-ghost" id="onboard-dismiss">暂不</button>
      </div>
    </div>`;
  }

  function renderStaleSyncBanner() {
    if (S?.demo_semester) return '';
    const ds = S?.desktop_sync || {};
    const fs = S?.file_sync || {};
    const fd = S?.file_download || {};
    if (!ds.available) return '';
    if (ds.status === 'running' || fs.status === 'running' || fd.status === 'running') {
      const msg = fd.status === 'running' ? fd.message : (fs.status === 'running' ? fs.message : ds.message);
      return `<div class="notice-banner is-plan"><span>${E(msg || '正在同步最新 Canvas 数据…')}</span></div>`;
    }
    const pausedReason = S?.auto_sync?.paused_reason;
    const accessErr = ds.connection?.access;
    if (pausedReason || accessErr === 'credential_access_denied' || accessErr === 'authorization_required') {
      return `<div class="notice-banner is-warn" id="stale-sync-bar">
        <span>自动同步已暂停：升级后 macOS 钥匙串需要点一次「始终允许」授权读取 Canvas 凭据。</span>
        <div class="row-actions">
          <button type="button" class="btn btn-xs btn-primary" id="authorize-canvas-btn">授权钥匙串并恢复同步</button>
          <button type="button" class="btn btn-xs btn-soft" id="open-canvas-setup">重新填写凭据</button>
        </div>
      </div>`;
    }
    const lastMs = ts(ds.last_success_at || ds.last_live_success_at);
    const stale = lastMs === null || (Date.now() - lastMs) > 6 * 3600 * 1000;
    if (!stale) return '';
    const autoMode = S?.auto_sync?.mode || 'manual';
    return `<div class="notice-banner is-warn" id="stale-sync-bar">
      <span>${lastMs ? `上次同步于 ${fmtDate(lastMs)}，提交状态与新课件可能已更新` : '尚未完成首次同步，点击拉取最新作业与课件'}</span>
      <div class="row-actions">
        <button type="button" class="btn btn-xs btn-primary" id="quick-full-sync-btn">立即同步最新</button>
        ${autoMode === 'manual' ? '<button type="button" class="btn btn-xs btn-soft" id="enable-launch-sync-btn">开启打开自动同步</button>' : ''}
      </div>
    </div>`;
  }

  function clearSingleUndo(redraw = true) {
    clearTimeout(singleUndoTimer);
    singleUndoTimer = null;
    lastSingleUndo = null;
    // 即使正在输入而延迟整页重绘，也立即移除过期入口。
    document.querySelectorAll('.undo-bar').forEach((bar) => bar.remove());
    if (redraw) renderAll({ background: true });
  }

  function setSingleUndo(item) {
    clearTimeout(singleUndoTimer);
    lastSingleUndo = item;
    singleUndoTimer = setTimeout(() => {
      if (lastSingleUndo === item) clearSingleUndo();
    }, 8000);
  }

  function renderUndoBanner() {
    if (!lastSingleUndo) return '';
    return `<div class="undo-bar" role="status">
      <span>${lastSingleUndo.failed ? '撤销失败，可重试' : (lastSingleUndo.patch.status === 'done' ? '已恢复待交' : '已标为已处理')}『${E(lastSingleUndo.title)}』</span>
      <div class="row-actions">
        <button type="button" id="undo-action" class="btn btn-xs btn-primary" data-single-undo="true"${lastSingleUndo.pending ? ' disabled' : ''}>${lastSingleUndo.pending ? '正在撤销…' : '撤销'}</button>
        <button type="button" id="dismiss-undo-action" class="btn btn-xs btn-ghost" aria-label="关闭撤销通知" title="关闭">×</button>
      </div>
    </div>`;
  }

  function pendingSections(items) {
    const now = new Date();
    const midnight = (days) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + days).getTime();
    const tomorrow = midnight(1);
    const nextMonday = midnight(8 - (now.getDay() || 7));
    const horizon = midnight(7);
    const redo = [], today = [], week = [], next = [], upcoming = [], overdue = [], verify = [], undated = [], plans = [];
    const time = ({info}) => info.goalFirst ?? info.dueMs ?? Infinity;
    for (const item of items) {
      const {info} = item;
      // 老师要求重交的作业即使已过截止或日期待核实，也必须排在最前面。
      if (needsResubmission(item.t) && !info.isDismissed && (info.bucket === 'overdue' || info.needsVerification)) {
        redo.push(item); continue;
      }
      if (info.bucket === 'overdue') overdue.push(item);
      if (info.bucket !== 'upcoming') continue;
      if (!info.goalFirst && (info.resolved || item.t.course_completed && !info.needsVerification)) {
        plans.push(item); continue;
      }
      const at = time(item);
      const demoMs = (S?.demo_semester && item.t?.demo && info.dueMs === null) ? (info.recordedDueMs ?? null) : null;
      const effectiveAt = at < Infinity ? at : (demoMs ?? Infinity);
      if (effectiveAt < tomorrow) today.push(item);
      else if (effectiveAt < nextMonday) week.push(item);
      else if (effectiveAt < horizon) next.push(item);
      else if (info.needsVerification) verify.push(item);
      else if (effectiveAt < Infinity) upcoming.push(item);
      else undated.push(item);
    }
    const byTime = (a, b) => time(a) - time(b) || String(a.t.key).localeCompare(String(b.t.key));
    const overdueLabel = overdue.some((x) => x.t.kind === 'manual') ? '已过期 · 待处理' : '已过截止未提交';
    const near = [...today, ...week, ...next];
    const sections = near.some((x) => x.info.goalFirst || x.t.kind === 'manual')
      ? [['今天', today], ['本周稍后', week], ['下周', next], ['即将截止', upcoming]]
      : [['即将截止', [...near, ...upcoming]]];
    sections.unshift(['老师要求重交', redo]);
    sections.push([overdueLabel, overdue], ['待核实', verify], ['个人计划', plans], ['无截止日期', undated]);
    for (const [, rows] of sections) rows.sort(rows === overdue ? (a, b) => b.info.dueMs - a.info.dueMs : byTime);
    return {sections, overdue};
  }

  const EXAM_FIELDS = { mode: '形式', a4: 'A4 纸', calculator: '计算器', schedule: '日程', date: '日期',
    time: '时间', location: '地点', final_weight: '期末占比', assignment_weight: '作业占比' };

  function renderExamAuthority(course, expanded) {
    const rules = Array.isArray(course?.exam_authority) ? course.exam_authority : [];
    if (!rules.length) return '';
    const kinds = { syllabus: '大纲', announcements: '公告', assignments: '作业说明', calendar: '日历', calendar_events: '日历' };
    // 每个说法都带上原句、来源标题与时间，方便学生自己对照。
    const versionHtml = (rule, v) => {
      const value = rule.field === 'schedule' ? String(v.value || '').split(' – ').map(fmtFullDate).join(' – ') : (v.value || '未提供');
      const when = v.source_at ? `发布于 ${fmtFullDate(v.source_at)}` : v.first_seen ? `${fmtFullDate(v.first_seen)} 首次记录` : '';
      return `<div>${E(value)}
        ${v.quote && v.quote !== v.value ? `<q>${E(v.quote)}</q>` : ''}
        <span>来源：《${E(v.source_title || '未注明')}》${when ? ' · ' + E(when) : ''}${v.observed_at ? ' · 记录于 ' + E(fmtFullDate(v.observed_at)) : ''}</span>
        ${/^https:\/\//.test(v.source_url || '') ? `<a href="${E(v.source_url)}" target="_blank" rel="noopener noreferrer">看原文</a>` : ''}
      </div>`;
    };
    const updateText = (rule) => {
      const latest = rule.versions[rule.versions.length - 1];
      const day = rule.updated_at ? new Date(rule.updated_at) : null;
      const date = day && !Number.isNaN(day.getTime()) ? `${day.getMonth() + 1}月${day.getDate()}日` : '';
      return `${date}${kinds[latest.kind] || '来源'}更新`;
    };
    const missingTokens = new Set(['', '未提供', '未知', '待定', '?', '—', '-']);
    const isRuleMissing = (rule) => {
      const versions = Array.isArray(rule?.versions) ? rule.versions : [];
      if (!versions.length) return true;
      const latestVal = String(versions[versions.length - 1]?.value || '').trim();
      return missingTokens.has(latestVal);
    };
    const hasConflict = rules.some((rule) => rule?.conflict === true);
    const hasMissing = rules.some(isRuleMissing);
    const hasIssue = hasConflict || hasMissing;

    const summaryOrder = ['mode', 'a4', 'calculator'];
    const summaryVals = [];
    for (const key of summaryOrder) {
      const found = rules.find((r) => r?.field === key && !r?.conflict && !isRuleMissing(r));
      if (found) {
        const v = String(found.versions[found.versions.length - 1].value).trim();
        if (v && !summaryVals.includes(v)) summaryVals.push(v);
      }
    }
    if (!summaryVals.length) {
      for (const r of rules) {
        if (r?.conflict || isRuleMissing(r)) continue;
        const v = String(r.versions[r.versions.length - 1].value).trim();
        if (v && !summaryVals.includes(v)) summaryVals.push(v);
        if (summaryVals.length >= 3) break;
      }
    }
    const compactText = summaryVals.join(' · ') || `${rules.length} 项规则`;
    const updated = rules.filter((rule) => !rule?.conflict && rule?.status === 'updated');
    const statusCue = hasConflict
      ? ' · 有冲突，请核对原文'
      : (hasMissing ? ' · 关键项待补充' : updated.length ? ` · ${updateText(updated[0])}` : ' · 展开详情');
    const shouldOpen = hasIssue;

    return `<details class="fact-box exam-authority-card${hasIssue ? ' has-issue' : ''}" ${shouldOpen ? 'open' : ''}>
      <summary class="exam-authority-summary">
        <span class="exam-authority-main"><strong>${E(courseCode(course))} 考试规则</strong>：${E(compactText)}</span>
        <span class="exam-authority-cue${hasIssue ? ' is-warn' : ''}">${E(statusCue.replace(/^ · /, ''))}</span>
      </summary>
      <div class="exam-authority-body">
        <span class="exam-authority-note">本次未重新联网，以上次同步记录为准；重要考规请核对课程原文。</span>
        ${rules.map(rule => {
          const all = Array.isArray(rule?.versions) ? rule.versions : [];
          const versions = rule?.conflict ? all.filter((v) => !v.historical) : all;
          const missing = isRuleMissing(rule);
          const isUpdated = !rule.conflict && versions.length > 1;
          return `<div class="exam-authority-row${rule.conflict ? ' is-conflict' : (missing ? ' is-missing' : '')}">
            <strong>${E([rule.exam, EXAM_FIELDS[rule.field] || rule.field || '规则'].filter(Boolean).join(' · '))}</strong>
            ${rule.conflict ? ' <span class="pill is-danger">记录冲突，请核对原文</span>'
              : missing ? ' <span class="pill is-warn">关键项缺失</span>'
              : isUpdated ? ` <span class="pill is-primary">${E(updateText(rule))}，以最后一条为准</span>` : ''}
            ${versions.length
              ? versions.map((v) => versionHtml(rule, v)).join(`<div class="exam-vs">${rule.conflict ? '或（无法判断先后）' : '↓ 更新为'}</div>`)
              : '<div>暂未提供具体内容，请核对课程大纲或公告。</div>'}
          </div>`;
        }).join('')}
      </div>
    </details>`;
  }

  function renderSubmissionGuard(task) {
    const entries = task.submission_guard;
    if (!entries?.length) return '';
    const current = entries.find(row => row.key === task.key);
    const roles = { main: '主提交入口', backup: '备用入口（Backup）', summary: '计分汇总项',
      upload: '上传入口', unknown: '入口用途未标明' };
    return `<section class="section-block" aria-label="提交前自检清单">
      <div class="section-head"><h2>提交前自检清单</h2></div>
      <small>本次未重新联网，以上次同步记录为准。开放时间与截止时间不同，个人适用日期请核对原页。</small>
      ${entries.map(row => `<div class="fact-box">
        <strong>${row.key === task.key ? '当前 · ' : ''}${E(roles[row.role])} · ${E(row.title)}</strong>
        ${row.observed_at ? `<span>观测 ${E(fmtFullDate(row.observed_at))}</span>` : ''}
        <div>已开放 ${E(fmtFullDate(row.unlock_at))}</div>
        <div>截止记录 ${E(fmtFullDate(row.due_at))}</div>
        ${row.allowed_extensions.length ? `<div>允许格式 ${E(row.allowed_extensions.map(ext => '.' + ext).join('、'))}</div>` : ''}
        ${row.naming.map(line => `<div>命名原文 · ${E(line)}</div>`).join('')}
      </div>`).join('')}
      ${current.role === 'summary' ? '<strong>这是计分汇总项，请核对实际提交入口。</strong>' : `
        ${current.role === 'backup' ? '<strong>当前是备用入口，请先核对老师的启用说明。</strong>' : ''}
        <label>当前入口文件预检
          <input type="file" data-check-submission="${E(task.key)}">
        </label>
        <small>仅在本机检查文件名和大小，不读取内容，不提交文件。</small>
        <output aria-live="polite"></output>`}
    </section>`;
  }

  function navigateTonightItem(item, btn) {
    if (!item || typeof item !== 'object') return;
    const targetView = item.target_view;
    const targetKey = String(item.target_key || '');
    if (targetView === 'tasks' && targetKey && tasks().some((t) => t.key === targetKey)) {
      openTask(targetKey, btn);
      return;
    }
    if (targetView === 'materials' && targetKey) {
      navigateTo(`course?id=${encodeURIComponent(targetKey)}&tab=files`, () => {
        materialLedgerExpanded.add(targetKey);
      });
      loadMaterialLedger(targetKey);
      return;
    }
    if (targetView === 'courses' && targetKey) {
      navigateTo(`course?id=${encodeURIComponent(targetKey)}`);
      return;
    }
    navigateTo('due');
  }

  function buildFoldEl(label, lines, className) {
    const fold = document.createElement('details');
    fold.className = className;
    const summary = document.createElement('summary');
    summary.textContent = label;
    fold.appendChild(summary);
    const list = document.createElement('ul');
    for (const line of lines) {
      const li = document.createElement('li');
      li.textContent = String(line);
      list.appendChild(li);
    }
    fold.appendChild(list);
    return fold;
  }

  // 考试日期按课程时区给出，直接用年月日计算，避免浏览器时区把它挪到另一天。
  function examDayParts(day) {
    const [year, month, date] = String(day || '').split('-').map(Number);
    const now = new Date();
    return {
      label: `${month}月${date}日`,
      weekday: '周' + '日一二三四五六'[new Date(year, month - 1, date).getDay()],
      left: Math.round((Date.UTC(year, month - 1, date) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 86400000),
    };
  }

  function examWhenText(exam) {
    const { label, weekday } = examDayParts(exam.day);
    return `${label} ${weekday} ${exam.clock || '时间待定'}`;
  }

  // 顶部考试带：列出全部未来考试，不受 7 天限制。
  function mountExamBand(tp) {
    const slot = $('#exam-band-slot');
    if (!slot) return;
    while (slot.firstChild) slot.removeChild(slot.firstChild);
    const exams = Array.isArray(tp?.exams) ? tp.exams : [];
    slot.hidden = !exams.length;
    for (const exam of exams) {
      const { left } = examDayParts(exam.day);
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = `exam-chip${exam.date_conflict ? ' is-conflict' : left <= 7 ? ' is-near' : ''}`;
      chip.setAttribute('data-exam-key', String(exam.key || ''));
      const name = document.createElement('strong');
      name.textContent = `${String(exam.course_name || '').split(' · ').pop()}${exam.exam || '考试'}`;
      const count = document.createElement('span');
      count.className = 'exam-chip-count';
      const days = left <= 0 ? '就是今天' : left === 1 ? '就在明天' : `还剩 ${left} 天`;
      const weight = Number.isFinite(exam.weight) ? ` · 占 ${fmtScoreNum(exam.weight)}%` : '';
      const dates = (exam.conflict_days || []).map((day) => examDayParts(day).label);
      count.textContent = !exam.date_conflict ? days + weight
        : dates.length > 1 ? '日期说法不一，请核对' : '时间说法不一，请核对';
      const when = document.createElement('small');
      when.textContent = exam.date_conflict && dates.length > 1 ? dates.join(' 或 ') : examWhenText(exam);
      chip.appendChild(name);
      chip.appendChild(count);
      chip.appendChild(when);
      chip.addEventListener('click', () => navigateTonightItem(exam, chip));
      slot.appendChild(chip);
    }
  }

  // 首页次要提醒：考规变更、课件变更各占一行，不与前三件事抢位置。
  function mountHomeNotes(tp) {
    const slot = $('#home-notes-slot');
    if (!slot) return;
    while (slot.firstChild) slot.removeChild(slot.firstChild);

    const changed = [];
    for (const course of courses()) {
      const rules = (Array.isArray(course.exam_authority) ? course.exam_authority : [])
        .filter((rule) => rule?.conflict || rule?.status === 'updated');
      if (!rules.length) continue;
      const text = rules.map((rule) => `${rule.exam || ''}${EXAM_FIELDS[rule.field] || '规则'}${rule.conflict ? '说法不一' : '有更新'}`);
      changed.push({ scope: scopeOf(course), text: `${courseCode(course)} ${text.slice(0, 2).join('、')}${text.length > 2 ? `等 ${text.length} 处` : ''}` });
    }
    if (changed.length) {
      const line = document.createElement('p');
      line.className = 'home-note';
      const label = document.createElement('strong');
      label.textContent = '考规变更';
      line.appendChild(label);
      for (const entry of changed) {
        const link = document.createElement('a');
        link.setAttribute('href', `#course?id=${encodeURIComponent(entry.scope)}`);
        link.textContent = entry.text;
        line.appendChild(link);
      }
      slot.appendChild(line);
    }

    const groups = Array.isArray(tp?.material_changes) ? tp.material_changes : [];
    const files = groups.flatMap((group) => Array.isArray(group.files) ? group.files : []);
    if (files.length) {
      const fileText = (file) => `${file.name}（${file.change}${file.changed_at ? ' ' + fmtDate(file.changed_at) : ''}）`;
      const fold = document.createElement('details');
      fold.className = 'home-note';
      const summary = document.createElement('summary');
      const label = document.createElement('strong');
      label.textContent = '老师改了什么课件';
      const brief = document.createElement('span');
      const first = files.find((file) => file.changed_at) || files[0];
      brief.textContent = fileText(first) + (files.length > 1 ? ` 等 ${files.length} 个` : '');
      summary.appendChild(label);
      summary.appendChild(brief);
      fold.appendChild(summary);
      for (const group of groups) {
        const row = document.createElement('div');
        row.className = 'home-note-group';
        const lines = (group.files || []).map(fileText);
        const technical = (group.files || []).flatMap((file) => [file.name, ...(file.details || [])]);
        const title = document.createElement('strong');
        title.textContent = String(group.course_name || '');
        const text = document.createElement('span');
        text.textContent = lines.join('；');
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'btn btn-xs btn-soft';
        btn.textContent = '核对课件';
        btn.addEventListener('click', () => navigateTonightItem(group, btn));
        row.appendChild(title);
        row.appendChild(text);
        row.appendChild(btn);
        row.appendChild(buildFoldEl('详情', [...technical, ...(group.reasons || [])], 'tonight-why'));
        fold.appendChild(row);
      }
      slot.appendChild(fold);
    }
    slot.hidden = !changed.length && !files.length;
  }

  function buildTonightRowEl(item, isAttention) {
    const row = document.createElement('article');
    const tierNum = item?.tier === 1 || item?.tier === 2 || item?.tier === 3 ? item.tier : 0;
    row.className = isAttention ? 'tonight-attention-item' : `tonight-item tonight-tier-${tierNum}`;
    row.setAttribute('data-tonight-key', String(item?.key || ''));

    const main = document.createElement('div');
    main.className = 'tonight-item-main';

    const topLine = document.createElement('div');
    topLine.className = 'tonight-item-head';

    if (item?.course_name) {
      const courseChip = document.createElement('span');
      courseChip.className = 'tonight-course-chip';
      courseChip.textContent = String(item.course_name);
      topLine.appendChild(courseChip);
    }

    const titleEl = document.createElement('strong');
    titleEl.className = 'tonight-item-title';
    titleEl.textContent = String(item?.title || '未命名事项');
    topLine.appendChild(titleEl);

    if (item?.due_at || item?.due_epoch != null) {
      const dueEl = document.createElement('span');
      dueEl.className = 'tonight-due';
      dueEl.textContent = item.day ? examWhenText(item) : fmtDate(item.due_at || item.due_epoch);
      topLine.appendChild(dueEl);
    }

    main.appendChild(topLine);

    const headline = document.createElement('p');
    headline.className = 'tonight-headline';
    headline.textContent = String(item?.headline || item?.tier_label || '');
    main.appendChild(headline);

    // 判断依据只在需要追问时展开，默认每行只有一句大白话。
    const reasons = [item?.headline && item?.tier_label, ...(Array.isArray(item?.reasons) ? item.reasons : [])].filter(Boolean);
    if (reasons.length) main.appendChild(buildFoldEl('为什么？', reasons, 'tonight-why'));

    row.appendChild(main);

    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn btn-xs btn-soft tonight-action-btn';
    btn.textContent = String(item?.action_label || '查看');
    btn.setAttribute('data-tonight-jump', String(item?.key || ''));
    btn.addEventListener('click', (ev) => {
      ev?.stopPropagation?.();
      navigateTonightItem(item, btn);
    });
    row.appendChild(btn);

    return row;
  }

  function mountTonightPriorityCard() {
    const slot = $('#tonight-priority-slot');
    if (!slot) return;
    while (slot.firstChild) slot.removeChild(slot.firstChild);
    const tp = S?.tonight_priority;
    mountExamBand(tp);
    mountHomeNotes(tp);
    if (!tp || typeof tp !== 'object') {
      slot.hidden = true;
      return;
    }
    const topItems = Array.isArray(tp.top_items) ? tp.top_items.slice(0, 3) : [];
    const attentionItems = Array.isArray(tp.needs_attention) ? tp.needs_attention : [];
    slot.hidden = false;

    const card = document.createElement('div');
    card.className = 'tonight-card';

    const head = document.createElement('div');
    head.className = 'tonight-head';

    const titleWrap = document.createElement('div');
    titleWrap.className = 'tonight-title-wrap';
    const heading = document.createElement('h2');
    heading.className = 'tonight-title';
    heading.textContent = '今晚先做什么';
    const offlinePill = document.createElement('span');
    offlinePill.className = 'tonight-offline-pill';
    offlinePill.textContent = '本机离线整理 · 不上传数据';
    titleWrap.appendChild(heading);
    titleWrap.appendChild(offlinePill);

    const meta = document.createElement('span');
    meta.className = 'tonight-sync-meta';
    meta.textContent = tp.last_sync_at ? `上次同步 ${fmtDate(tp.last_sync_at)}` : '同步时间未知（离线本地记录）';

    head.appendChild(titleWrap);
    head.appendChild(meta);
    card.appendChild(head);

    if (topItems.length) {
      const list = document.createElement('div');
      list.className = 'tonight-list';
      for (const item of topItems) list.appendChild(buildTonightRowEl(item, false));
      card.appendChild(list);
    } else {
      const empty = document.createElement('p');
      empty.className = 'tonight-empty';
      empty.textContent = '48 小时与 7 天内暂无待处理紧急事项。';
      card.appendChild(empty);
    }

    if (attentionItems.length) {
      const details = document.createElement('details');
      details.className = 'tonight-attention';
      const summary = document.createElement('summary');
      summary.className = 'tonight-attention-summary';
      summary.textContent = `需要留意（已过截止或未标明截止时间） · ${attentionItems.length} 项`;
      details.appendChild(summary);

      const attList = document.createElement('div');
      attList.className = 'tonight-attention-list';
      for (const item of attentionItems) attList.appendChild(buildTonightRowEl(item, true));
      details.appendChild(attList);
      card.appendChild(details);
    }

    slot.appendChild(card);
  }

  function renderDuePage() {
    const q = dueSearch.trim().toLowerCase();
    const filtered = tasks().filter((t) => {
      if (dueCourseFilter && scopeOf(t) !== dueCourseFilter) return false;
      if (q && !`${t.title || ''} ${courseCode(t)} ${courseFullTitle(t)} ${t.note || ''}`.toLowerCase().includes(q)) return false;
      return true;
    }).map((t) => ({ t, info: classifyTask(t) }));

    const {sections, overdue} = pendingSections(filtered);
    const pending = sections.flatMap(([, rows]) => rows);
    const submitted = filtered
      .filter((x) => x.info.isSubmitted)
      .sort((a, b) => (b.info.dueMs ?? 0) - (a.info.dueMs ?? 0));
    const graded = filtered.filter(({t}) => t.canvas_status?.state === 'graded');
    const allSorted = [...pending, ...filtered.filter((x) => x.info.bucket === 'handled'),
      ...submitted.filter((x) => x.info.bucket === 'submitted')];

    let listHtml;
    if (dueTab === 'pending') {
      listHtml = sections.filter(([, rows]) => rows.length).map(([title, rows]) => `
        <section class="section-block" ${rows === overdue ? 'id="overdue-section"' : ''} aria-label="${title}">
          <div class="section-head">
            <div class="section-title-wrap">
              <h2>${title}</h2>
              <span class="section-count${rows === overdue ? ' is-danger' : ''}">${rows.length}</span>
            </div>
          </div>
          <div class="stack-list">${rows.map((x) => renderDueCardHtml(x.t, x.info)).join('')}</div>
        </section>`).join('') || `<div class="empty-card"><strong>${q ? '没有匹配的待办' : '暂无待交作业'}</strong><button type="button" class="btn btn-sm btn-soft" data-new-task>+ 新建待办</button></div>`;
    } else if (dueTab === 'submitted') {
      listHtml = submitted.length
        ? `<div class="stack-list">${submitted.map((x) => renderDueCardHtml(x.t, x.info)).join('')}</div>`
        : '<div class="empty-card"><strong>暂无已提交记录</strong></div>';
    } else if (dueTab === 'graded') {
      for (const row of graded) row.released = visibleGrade(row.t)?.current ? 1 : 0;
      graded.sort((a, b) => b.released - a.released || (b.info.dueMs ?? 0) - (a.info.dueMs ?? 0));
      listHtml = graded.length
        ? `<div class="stack-list">${graded.map((x) => renderDueCardHtml(x.t, x.info)).join('')}</div>`
        : '<div class="empty-card"><strong>暂无已评分项目</strong></div>';
    } else {
      listHtml = allSorted.length
        ? `<div class="stack-list">${allSorted.map((x) => renderDueCardHtml(x.t, x.info)).join('')}</div>`
        : '<div class="empty-card"><strong>暂无作业</strong></div>';
    }

    const tabsHtml = [
      ['pending', '待办', pending.length], ['submitted', '已提交', submitted.length],
      ['graded', '已评分', graded.length], ['all', '全部', filtered.length],
    ].map(([key, label, count]) => `<button type="button" data-due-tab="${key}" class="${dueTab === key ? 'selected' : ''}">${label} <small>${count}</small></button>`).join('');
    return {
      tabsHtml, listHtml,
      title: '待交',
      contextBadge: S?.demo_semester ? { text: '演示模式' } : null,
      actionsHtml: `<button type="button" class="btn btn-primary" data-new-task>+ 待办</button>`,
      html: `
        ${renderStaleSyncBanner()}
        ${renderOnboardingBanner()}
        ${renderUndoBanner()}
        <section id="exam-band-slot" class="exam-band" aria-label="考试倒计时" hidden></section>
        <section id="tonight-priority-slot" aria-label="今晚先做什么"></section>
        <section id="home-notes-slot" class="home-notes" aria-label="考规与课件变更" hidden></section>

        <div class="toolbar-wrap">
          <div class="toolbar">
            <div class="segmented" role="tablist" aria-label="作业分栏">
              ${tabsHtml}
            </div>
            <div class="search-box">
              <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
              <input type="search" id="due-search" value="${E(dueSearch)}" placeholder="搜索作业…">
            </div>
          </div>
          <div class="chip-strip">
            <button type="button" class="filter-chip${dueCourseFilter === '' ? ' selected' : ''}" data-due-course="">全部课程</button>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<button type="button" class="filter-chip${dueCourseFilter === sc ? ' selected' : ''}" data-due-course="${E(sc)}">${E(courseCode(c))}</button>`;
            }).join('')}
          </div>
        </div>

        <div id="due-list-region">${listHtml}</div>
      `,
    };
  }

  // ==================== 页面 2：Finder 级双栏资料库 ====================
  function extBadge(name) {
    const ext = String(name || '').split('.').pop().toLowerCase();
    if (ext === 'pdf') return { label: 'PDF', cls: 'is-pdf' };
    if (['ppt', 'pptx', 'key'].includes(ext)) return { label: ext.toUpperCase(), cls: 'is-slide' };
    if (['md', 'txt', 'doc', 'docx', 'rtf'].includes(ext)) return { label: ext.toUpperCase(), cls: 'is-md' };
    if (['py', 'ipynb', 'js', 'json', 'sql', 'zip', 'tar', 'gz', 'csv', 'xlsx'].includes(ext)) return { label: ext.toUpperCase(), cls: 'is-code' };
    return { label: (ext || 'FILE').slice(0, 4).toUpperCase(), cls: '' };
  }

  function renderFileRowHtml(f) {
    const ext = extBadge(f.filename || f.name);
    const tone = toneFor(f);
    const avail = f.status === 'AVAILABLE';
    const blocked = !avail && downloadBlock(f);
    const receipt = S.file_download?.files?.[f.key];
    const folder = f.folder_path && !['课程文件', 'course files', '历史附件'].includes(f.folder_path) ? f.folder_path : '';
    return `<div class="file-row" data-tone="${tone}">
      <div class="file-left">
        <span class="file-ext-badge ${ext.cls}">${E(ext.label)}</span>
        <div class="file-info">
          <button type="button" class="file-name-btn" data-file="${E(f.key)}" ${blocked ? 'disabled' : ''} title="${E(f.name || f.filename)}">${E(f.name || f.filename || '课程文件')}</button>
          <div class="file-meta">
            <span class="course-badge" data-tone="${tone}">${E(courseCode(f))}</span>
            <span>${fmtSize(f.size)}</span>
            ${folder ? `<span>${E(folder)}</span>` : ''}
            <span class="pill ${avail ? 'is-good' : 'is-warn'}">${blocked || (avail ? '本机' : f.status === 'MISSING_LOCAL' ? '副本失效' : '未下载')}</span>
            ${receipt?.status === 'failed' ? `<span class="pill is-warn" title="${E(receipt.message)}">上次获取失败</span>` : ''}
          </div>
        </div>
      </div>
      <div class="row-actions">
        ${blocked ? safeLink(f.source, 'Canvas 原页') : avail
          ? `<button type="button" class="btn btn-xs btn-primary" data-file="${E(f.key)}">打开</button><button type="button" class="btn btn-xs btn-soft" data-reveal="${E(f.key)}" title="在 ${revealAppName()} 中定位">定位</button>`
          : `<button type="button" class="btn btn-xs btn-soft" data-download="${E(f.key)}">获取</button>`}
      </div>
    </div>`;
  }

  function filteredFiles({scope, folder, category, search, onlyAvailable}) {
    const scoped = fileEntries().filter((f) => (!scope || scopeOf(f) === scope) && (!onlyAvailable || f.status === 'AVAILABLE'));
    const tree = buildFolderTree(scope, scoped);
    const folderSet = folder ? descendantFolderKeys(folder, tree.byKey) : null;
    const terms = search.toLowerCase().split(/\s+/).filter(Boolean);
    const labels = new Map();
    if (terms.length) {
      for (const c of courses()) labels.set(scopeOf(c), `${courseCode(c)} ${courseFullTitle(c)}`);
    }
    const rows = scoped.filter((f) => {
      if (category !== 'all' && classifyFileCategory(f) !== category) return false;
      if (folderSet && !folderSet.has(f.folder_key)) return false;
      if (!terms.length) return true;
      const hay = `${f.name || ''} ${f.filename || ''} ${f.course || ''} ${labels.get(scopeOf(f)) || ''} ${f.folder_path || ''}`.toLowerCase();
      return terms.every((term) => hay.includes(term));
    });
    if (terms.length || category !== 'all') rows.sort(byAvailabilityAndName);
    return { scoped, rows, tree };
  }

  function folderBreadcrumb(folderKey, byKey) {
    const chain = [];
    const seen = new Set();
    let cur = byKey.get(folderKey);
    while (cur && !seen.has(cur.key)) {
      seen.add(cur.key);
      const isShell = !cur.parent_key && /^(course files|课程文件)$/i.test(String(cur.name || '').trim());
      if (!isShell) chain.unshift(cur);
      cur = cur.parent_key ? byKey.get(cur.parent_key) : null;
    }
    return chain;
  }

  function directDirectoryContent(entries, activeFolderKey, tree) {
    // 识别该课程顶层官方目录（自动穿透唯一的 "course files" 外壳）
    const roots = [...tree.byKey.values()].filter((n) => !n.parent_key || !tree.byKey.has(n.parent_key));
    const shell = roots.find((n) => /^(course files|课程文件)$/i.test(String(n.name || '').trim()) && n.children.length > 0);
    let subFolders = [];
    let directFiles = [];
    let parentKey = '';

    if (!activeFolderKey) {
      if (shell) {
        subFolders = shell.children.filter((c) => c.totalCount > 0);
        const otherRoots = roots.filter((r) => r.key !== shell.key && r.totalCount > 0);
        subFolders = [...subFolders, ...otherRoots];
        directFiles = entries.filter((f) => f.folder_key === shell.key);
      } else {
        subFolders = roots.filter((r) => r.totalCount > 0);
        directFiles = entries.filter((f) => !tree.byKey.has(f.folder_key));
      }
    } else {
      const cur = tree.byKey.get(activeFolderKey);
      if (cur) {
        if (!cur.leafOnly) subFolders = cur.children.filter(c => c.totalCount > 0);
        directFiles = entries.filter((f) => f.folder_key === cur.key);
        const p = cur.parent_key ? tree.byKey.get(cur.parent_key) : null;
        parentKey = (p && (!shell || p.key !== shell.key)) ? p.key : '';
      }
    }

    subFolders.sort(byName);
    directFiles.sort(byAvailabilityAndName);
    return { subFolders, directFiles, parentKey, shellKey: shell?.key || '' };
  }

  function renderFileListHtml(rows) {
    return `<div class="files-list">${rows.slice(0, fileListLimit).map(renderFileRowHtml).join('')}</div>${rows.length > fileListLimit ? `<div class="files-load-more"><button type="button" class="btn btn-sm btn-soft" id="files-load-more-btn">显示更多（剩余 ${rows.length - fileListLimit} 份）</button></div>` : ''}`;
  }

  function renderTwoPaneFilesHtml(view = library) {
    const {scope, folder: fileFolderKey, category: fileCategory, search} = view;
    const context = JSON.stringify(view);
    if (context !== fileListContext) {
      fileListContext = context;
      fileListLimit = 200;
    }
    const { scoped, rows, tree } = filteredFiles(view);
    const fd = S?.file_download || {};
    const dlRunning = fd.status === 'running';
    const q = search.trim();
    const isSearchOrCategory = Boolean(q || fileCategory !== 'all');

    const visibleCourses = !scope && view.onlyAvailable
      ? courses().filter((c) => scoped.some((f) => scopeOf(c) === scopeOf(f)))
      : courses();
    const scopedSum = summarizeFileEntries(scoped);
    const catCounts = {
      all: scopedSum.displayTotal,
      lectures: summarizeFileEntries(scoped.filter((f) => classifyFileCategory(f) === 'lectures')).displayTotal,
      assignments: summarizeFileEntries(scoped.filter((f) => classifyFileCategory(f) === 'assignments')).displayTotal,
      exams: summarizeFileEntries(scoped.filter((f) => classifyFileCategory(f) === 'exams')).displayTotal,
    };
    const categories = [
      ['all', '按官方目录浏览', catCounts.all],
      ['lectures', '课件讲义', catCounts.lectures],
      ['assignments', '作业与实验', catCounts.assignments],
      ['exams', '考试与模拟题', catCounts.exams],
    ];

    // 主区内容：默认严格按官方 Canvas 目录层级逐层进入，绝不把所有子目录文件混堆在一起
    let mainHeaderHtml = '';
    let mainBodyHtml = '';
    const missing = rows.filter(f => f.status !== 'AVAILABLE' && !downloadBlock(f));
    const exact = isSearchOrCategory || fileFolderKey;
    // /api/action 上限 100000 字节，每个 SHA-256 键含引号与分隔符占 67 字节。全库和整课由后端分批。
    const batchSize = Math.min(missing.length, exact ? 1491 : 5000);
    const batchTarget = exact
      ? `data-batch-keys="${E(missing.slice(0, batchSize).map((f) => f.key).join(','))}"`
      : `data-batch-scope="${E(scope)}"`;
    const batchCount = batchSize < missing.length ? `本批 ${batchSize} / ${missing.length}` : batchSize;

    if (isSearchOrCategory) {
      const catLabel = categories.find((c) => c[0] === fileCategory)?.[1] || '搜索结果';
      const where = [scope && courseCode({scope}), tree.byKey.get(fileFolderKey)?.name, fileCategory !== 'all' && catLabel].filter(Boolean).join(' / ');
      const rowsSum = summarizeFileEntries(rows);
      const rowsCountText = fileCountMode !== 'raw' && rowsSum.bulkCount
        ? `${rowsSum.displayTotal} 项（含 ${rowsSum.bulkCount} 组数据，共 ${rows.length.toLocaleString()} 份）`
        : `${rows.length.toLocaleString()} 份`;
      mainHeaderHtml = `
        <div class="files-breadcrumb">
          <button type="button" class="crumb-btn" id="reset-file-browse">← 返回目录</button>
          ${scope && view === library ? `<button type="button" class="crumb-btn" data-file-course="">${q ? '搜索全部课程' : '全部课程'}</button>` : ''}
          <span class="crumb-sep">/</span>
          <span class="crumb-btn is-current">${E([where, q && `搜索「${q}」`].filter(Boolean).join(' · '))} · ${rowsCountText}</span>
        </div>
      `;
      mainBodyHtml = rows.length
        ? renderFileListHtml(rows)
        : '<div class="empty-card"><strong>没有匹配文件</strong></div>';
    } else if (!scope) {
      // 未选课程时：展示各门课的官方根目录卡片（像网盘首页，绝不把 2000 个文件堆成平铺列表）
      mainHeaderHtml = `<div class="files-breadcrumb"><span class="crumb-btn is-current">全部课程目录 (${visibleCourses.length})</span></div>`;
      mainBodyHtml = visibleCourses.length
        ? `<div class="course-folder-grid">
            ${visibleCourses.map((c) => {
              const sc = scopeOf(c);
              const tone = toneFor(c);
              const cFiles = scoped.filter((f) => scopeOf(f) === sc);
              const cSum = summarizeFileEntries(cFiles);
              const dirCount = tree.flat.filter((folder) => folder.scope === sc).length;
              const bulkHint = fileCountMode !== 'raw' && cSum.bulkCount ? ` · 含 ${cSum.bulkCount} 组数据（原 ${cSum.rawTotal.toLocaleString()} 份）` : '';
              return `<button type="button" class="course-folder-card" data-tone="${tone}" data-file-course="${E(sc)}">
                <div class="course-folder-head">
                  <span class="course-badge" data-tone="${tone}">${E(courseCode(c))}</span>
                  <span class="pill is-good">${cSum.displayAvail}/${cSum.displayTotal} 本机</span>
                </div>
                <div class="course-folder-title">${E(courseFullTitle(c))}</div>
                <div class="course-folder-meta">${dirCount} 个官方文件夹${bulkHint}</div>
              </button>`;
            }).join('')}
          </div>`
        : '<div class="empty-card"><strong>暂无课程资料</strong></div>';
    } else {
      // 已选定课程：严格按官方 Canvas 目录逐层展示当前层子文件夹 + 当前层直接文件
      const { subFolders, directFiles, parentKey } = directDirectoryContent(rows, fileFolderKey, tree);
      const crumbs = fileFolderKey ? folderBreadcrumb(fileFolderKey, tree.byKey) : [];
      const curNode = fileFolderKey ? tree.byKey.get(fileFolderKey) : null;

      mainHeaderHtml = `
        <div class="files-breadcrumb">
          ${view === library ? `<button type="button" class="crumb-btn" data-file-course="">全部课程</button><span class="crumb-sep">/</span>` : ''}
          <button type="button" class="crumb-btn${!fileFolderKey ? ' is-current' : ''}" data-file-folder="">${E(courseCode({ scope }))}</button>
          ${curNode?.leafOnly ? '<span class="crumb-sep">/</span><span>根目录文件</span>' : ''}
          ${crumbs.map((node, idx) => `
            <span class="crumb-sep">/</span>
            <button type="button" class="crumb-btn${idx === crumbs.length - 1 ? ' is-current' : ''}" data-file-folder="${E(node.key)}">${E(node.name)}</button>
          `).join('')}
          ${fileFolderKey ? `<button type="button" class="btn btn-xs btn-ghost" data-file-folder="${E(parentKey)}">↑ 上一级</button>` : ''}
          ${curNode?.isBulk ? `<span class="folder-bulk-tag">批量数据组 · 含 ${curNode.directCount.toLocaleString()} 份原文件${fileCountMode !== 'raw' ? '（统计计 1 项）' : ''}</span>` : ''}
        </div>
      `;

      const foldersHtml = subFolders.length
        ? `<div class="section-block">
            <div class="folder-grid">
              ${subFolders.map((sub) => {
                const subMeta = sub.isBulk
                  ? `含 ${sub.totalCount.toLocaleString()} 份${fileCountMode !== 'raw' ? ' · 计 1 项' : ''}`
                  : (fileCountMode !== 'raw' && sub.bulkGroupCount > 0
                    ? `${sub.displayCount} 项（含 ${sub.bulkGroupCount} 组数据，共 ${sub.totalCount.toLocaleString()} 份）${sub.children?.length ? ` · ${sub.children.length} 个子目录` : ''}`
                    : `${sub.displayCount} 份文件${sub.children?.length ? ` · ${sub.children.length} 个子目录` : ''}`);
                return `
                <button type="button" class="folder-card${sub.isBulk ? ' is-bulk-folder' : ''}" data-file-folder="${E(sub.key)}" title="${E(sub.name)}">
                  <span class="folder-card-left">
                    <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>
                    <span class="folder-card-copy">
                      <strong>${E(sub.name)}</strong>
                      <small>${subMeta}</small>
                    </span>
                  </span>
                  ${sub.isBulk ? `<span class="folder-bulk-tag">数据组</span>` : ''}
                </button>
              `;
              }).join('')}
            </div>
          </div>`
        : '';

      const filesHtml = directFiles.length
        ? renderFileListHtml(directFiles)
        : '';

      mainBodyHtml = (foldersHtml || filesHtml)
        ? `${foldersHtml}${filesHtml}`
        : `<div class="empty-card"><strong>${view.onlyAvailable ? '此文件夹暂无本地可用文件' : '此文件夹下暂无文件'}</strong></div>`;
    }

    return `
      ${dlRunning ? `<div class="notice-banner is-plan"><span>${E(fd.message || '正在下载课件…')}</span></div>` : ''}
      ${renderBulkCountNoticeHtml(scopedSum)}
      <div class="files-layout">
        <aside class="folder-pane" aria-label="官方目录与快捷筛选">
          <div class="file-categories">
            <div class="pane-section-title">快捷筛选</div>
            <div class="folder-list">
              ${categories.map(([id, label, cnt]) => `
                <button type="button" class="folder-item${fileCategory === id && (!fileFolderKey || id === 'all') ? ' active' : ''}" data-file-cat="${id}">
                  <span class="folder-item-label"><span>${label}</span></span>
                  <small>${cnt}</small>
                </button>
              `).join('')}
            </div>
          </div>

          <div class="file-tree">
            <div class="pane-section-title">官方文件夹树</div>
            <button type="button" id="folder-tree-toggle" class="folder-item" aria-controls="file-tree-list"
              aria-expanded="${openTreeScope === scope}">官方文件夹树</button>
            <div class="folder-list" id="file-tree-list">
              <button type="button" class="folder-item${!fileFolderKey && fileCategory === 'all' ? ' active' : ''}" data-file-folder="">
                <span class="folder-item-label"><span>${scope ? E(courseCode({ scope })) + ' 根目录' : '全部课程'}</span></span>
                <small>${scopedSum.displayTotal}</small>
              </button>
              ${(() => {
                if (scope) {
                  if (fileFolderKey) expandAncestorsFor(fileFolderKey, tree.byKey);
                  const byFlatKey = new Map(tree.flat.map((it) => [it.key, it]));
                  const isVisible = (it) => {
                    let pk = it.parentKey;
                    const seen = new Set();
                    while (pk && !seen.has(pk)) {
                      seen.add(pk);
                      if (!expandedFolders.has(pk)) return false;
                      pk = byFlatKey.get(pk)?.parentKey || '';
                    }
                    return true;
                  };
                  return tree.flat.filter(isVisible).slice(0, 120).map((fdItem) => {
                    const isOpen = expandedFolders.has(fdItem.key);
                    const countLabel = (fdItem.isBulk && fileCountMode !== 'raw') ? '1 组' : String(fdItem.count);
                    const tip = fdItem.isBulk
                      ? `${fdItem.name}（批量数据组 · 含 ${fdItem.rawCount.toLocaleString()} 份文件${fileCountMode !== 'raw' ? '，统计计 1 项' : ''}）`
                      : fdItem.name;
                    return `<div class="folder-tree-row depth-${fdItem.depth}">
                      ${fdItem.hasChildren
                        ? `<button type="button" class="folder-twist" data-toggle-folder="${E(fdItem.key)}" aria-expanded="${isOpen}" aria-label="${isOpen ? '收起' : '展开'} ${E(fdItem.name)}">${isOpen ? '▾' : '▸'}</button>`
                        : '<span class="folder-twist-spacer"></span>'}
                      <button type="button" class="folder-item${fileFolderKey === fdItem.key ? ' active' : ''}" data-file-folder="${E(fdItem.key)}" title="${E(tip)}">
                        <span class="folder-item-label">
                          <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>
                          <span>${E(fdItem.name)}</span>
                        </span>
                        <small class="${fdItem.isBulk && fileCountMode !== 'raw' ? 'is-bulk-count' : ''}">${countLabel}</small>
                      </button>
                    </div>`;
                  }).join('');
                }
                return visibleCourses.map((c) => {
                  const sc = scopeOf(c);
                  const cnt = summarizeFileEntries(scoped.filter((f) => scopeOf(f) === sc)).displayTotal;
                  return `<button type="button" class="folder-item" data-file-course="${E(sc)}">
                    <span class="folder-item-label">
                      <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>
                      <span>${E(courseCode(c))}</span>
                    </span>
                    <small>${cnt}</small>
                  </button>`;
                }).join('');
              })()}
            </div>
          </div>
        </aside>

        <section class="files-main-pane">
          <div class="files-pane-head">
            ${mainHeaderHtml}
            <div class="row-actions">
              ${batchSize && !S?.demo_semester ? `<button type="button" class="btn btn-xs btn-primary" id="batch-download-missing" ${batchTarget} ${dlRunning ? 'disabled' : ''}>下载缺失 (${batchCount})</button>` : ''}
            </div>
          </div>
          ${mainBodyHtml}
        </section>
      </div>
    `;
  }

  function renderFilesPage() {
    const {search: fileSearch, onlyAvailable: fileOnlyAvail} = library;
    const entries = fileEntries();
    const allSum = summarizeFileEntries(entries);
    return {
      title: '资料',
      contextBadge: { text: `${allSum.displayAvail}/${allSum.displayTotal} 本机就绪` },
      actionsHtml: `<button type="button" class="btn btn-soft" id="refresh-files-catalog">更新目录</button>`,
      html: `
        <div class="toolbar-wrap">
          <div class="toolbar">
            <div class="search-box">
              <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
              <input type="search" id="file-search" value="${E(fileSearch)}" placeholder="搜索文件名、讲义、模拟题…">
            </div>
            <label class="filter-chip${fileOnlyAvail ? ' selected' : ''}">
              <input type="checkbox" id="file-only-avail" ${fileOnlyAvail ? 'checked' : ''} hidden>
              ${fileOnlyAvail ? '✓ 仅本地可用' : '仅本地可用'}
            </label>
          </div>
        </div>
        <div id="files-pane-region">${renderTwoPaneFilesHtml()}</div>
      `,
    };
  }

  // ==================== 页面 3：关键动态提炼 + AI 中文总结 ====================
  function renderNewsCardHtml(n) {
    const tone = toneFor(n);
    const info = analyzeNews(n);
    return `<article class="news-card${n.read ? '' : ' unread'}" data-tone="${tone}">
      <button type="button" class="news-card-btn" data-news="${E(n.key)}">
        <div class="news-head-line">
          <span class="course-badge" data-tone="${tone}">${E(courseCode(n))}</span>
          <span class="pill ${info.tagCls}">${E(info.tag)}</span>
          ${info.isAiDigest ? `<span class="pill is-plan">${n.ai_summary.simulation || n.ai_summary.provider === 'mock' ? '本机模拟' : 'AI 摘要'}</span>` : ''}
          <span class="news-title">${E(n.title)}</span>
        </div>
        ${info.digest ? `<div class="news-digest${info.isAiDigest ? ' is-ai' : ''}">${E(info.digest)}</div>` : ''}
        <div class="news-meta-line">
          <span>${fmtDate(n.activity_time || n.published_at)}</span>
          ${info.dueChange ? `<span class="diff-chip"><s>${fmtDate(info.dueChange.date_before)}</s> → ${fmtDate(info.dueChange.date_after)}</span>` : ''}
          ${info.highlights.map((h) => `<span class="pill">${E(h)}</span>`).join('')}
        </div>
      </button>
      <div class="row-actions">
        <button type="button" class="btn btn-xs btn-soft" data-read="${E(n.key)}">${n.read ? '标为未读' : '标为已读'}</button>
      </div>
    </article>`;
  }

  function renderNewsPage() {
    const all = activities().filter((n) => !newsCourseFilter || scopeOf(n) === newsCourseFilter);
    const keyList = all.filter((n) => !n.read || analyzeNews(n).isKey);
    const unreadList = all.filter((n) => !n.read);
    const shown = newsFilter === 'key' ? keyList : (newsFilter === 'unread' ? unreadList : all);

    const ai = S?.ai_settings || {};
    const aiBatch = ai.batch || {};
    const aiReady = Boolean(ai.enabled && ai.provider !== 'mock' && !S?.demo_semester);
    return {
      title: '动态',
      actionsHtml: `${aiReady ? `<button type="button" class="btn btn-soft" id="ai-batch-run-btn" data-ai-batch-scope="announcements" ${aiBatch.status === 'running' ? 'disabled' : ''}>${aiBatch.status === 'running' ? E(aiBatch.message || '批量总结中…') : '批量总结'}</button>` : ''}${unreadList.length ? `<button type="button" class="btn btn-soft" id="read-all-news">全部标为已读 (${unreadList.length})</button>` : ''}<a href="#settings?tab=ai" class="btn btn-soft">AI 设置</a>`,
      html: `
        <div class="toolbar-wrap">
          <div class="segmented" role="tablist">
            <button type="button" data-news-filter="key" class="${newsFilter === 'key' ? 'selected' : ''}">关键动态 <small>${keyList.length}</small></button>
            <button type="button" data-news-filter="all" class="${newsFilter === 'all' ? 'selected' : ''}">全部 <small>${all.length}</small></button>
            <button type="button" data-news-filter="unread" class="${newsFilter === 'unread' ? 'selected' : ''}">未读 <small>${unreadList.length}</small></button>
          </div>
          <div class="chip-strip">
            <button type="button" class="filter-chip${newsCourseFilter === '' ? ' selected' : ''}" data-news-course="">全部课程</button>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<button type="button" class="filter-chip${newsCourseFilter === sc ? ' selected' : ''}" data-news-course="${E(sc)}">${E(courseCode(c))}</button>`;
            }).join('')}
          </div>
        </div>
        ${shown.length
          ? `<div class="stack-list">${shown.map(renderNewsCardHtml).join('')}</div>`
          : '<div class="empty-card"><strong>暂无匹配动态</strong></div>'}
      `,
    };
  }

  // ==================== 页面 4：课程单页（作业 / 成绩 / 资料 / 动态） ====================
  function fmtScoreNum(n) {
    if (typeof n !== 'number' || !Number.isFinite(n)) return '';
    return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(2)));
  }

  function visibleGrade(t) {
    const c = t.canvas_status;
    if (c?.state !== 'graded' || c.grade_visibility !== 'visible') return null;
    const { score, grade } = c.raw || {};
    if (!grade && !Number.isFinite(score)) return null;
    const demo = isDemoTask(t);
    const expired = !demo && (c.current === false || (c.current_until != null && Date.now() > c.current_until * 1000));
    const prefix = expired ? '上次 ' : '';
    return { score, current: demo || (c.current === true && !expired), prefix, text: prefix + (grade || `${fmtScoreNum(score)} 分`) };
  }

  // 目标分反推：只在每组权重、计分规则都明确时计算，否则返回说不清的原因。
  function gradeTargetModel(groups, { problem, useWeights, historical }) {
    if (problem) return { problem };
    if (!useWeights) return { problem: '课程没有按分组计算总评，无法倒推期末。' };
    if (groups.some((g) => g.rules?.drop_lowest > 0 || g.rules?.drop_highest > 0)) return { problem: '课程设有剔除最高或最低分的计分规则。' };
    if (groups.some((g) => !Number.isFinite(g.weight) || g.weight < 0)) return { problem: '部分分组缺少有效权重。' };
    const sum = groups.reduce((n, g) => n + g.weight, 0);
    if (Math.abs(sum - 100) > 0.5) return { problem: `各分组权重合计 ${fmtScoreNum(sum)}%，不是 100%。` };
    if (historical) return { problem: `${historical} 项成绩未确认是否最新，请先同步。` };
    const finals = groups.filter((g) => /期末|\bfinals?\b/i.test(g.name || '')
      && !/期中|mid-?term|项目|论文|报告|展示|作业|project|paper|report|presentation|essay/i.test(g.name));
    if (finals.length !== 1 || !finals[0].weight) return { problem: '没有找到单独的期末考试分组。' };
    if (finals[0].possible > 0) return { problem: '期末分组已经有成绩。' };
    const counted = groups.filter((g) => g.possible > 0 && g.weight > 0);
    if (!counted.length) return { problem: '还没有计入总评的分数。' };
    const countedWeight = counted.reduce((n, g) => n + g.weight, 0);
    const average = counted.reduce((n, g) => n + g.earned / g.possible * g.weight, 0) / countedWeight;
    const finalWeight = finals[0].weight;
    const waiting = groups.filter((g) => g !== finals[0] && g.weight > 0 && !(g.possible > 0));
    return { average, finalWeight, base: average * (sum - finalWeight), waiting: waiting.map((g) => `「${g.name}」`).join('、') };
  }

  function gradeTargetText(base, finalWeight, target) {
    if (!Number.isFinite(target) || target < 0 || target > 100) return '请输入 0 到 100 之间的目标总评。';
    // 先抹掉浮点误差再向上取一位小数，避免把刚好够说成差 0.1 分。
    const needed = Math.ceil(Number(((target - base) / finalWeight * 1000).toFixed(6))) / 10;
    if (needed > 100) return `期末满分也只能到约 ${fmtScoreNum(Number((base + finalWeight).toFixed(1)))}%，达不到 ${fmtScoreNum(target)}%`;
    if (needed <= 0) return `其他部分保持现在的水平，总评就已达到 ${fmtScoreNum(target)}%`;
    return `期末至少需考 ${fmtScoreNum(needed)} 分`;
  }

  function renderGradeTargetHtml(sc, model) {
    if (model.problem) {
      return `<section class="section-card grade-target" aria-label="目标总评">
        <div class="section-head"><h2>目标总评</h2></div>
        <p class="grade-note">无法可靠估算：${E(model.problem)}</p>
      </section>`;
    }
    const target = gradeTargets.get(sc) ?? 85;
    return `<section class="section-card grade-target" aria-label="目标总评" data-grade-target="${E(sc)}" data-target-base="${model.base}" data-target-final="${model.finalWeight}">
      <div class="section-head"><h2>目标总评</h2><span class="pill">期末占 ${fmtScoreNum(model.finalWeight)}%</span></div>
      <div class="grade-target-row">
        <input type="range" min="0" max="100" step="1" value="${target}" aria-label="拖动设置目标总评">
        <label><input type="number" min="0" max="100" step="0.5" value="${target}" aria-label="输入目标总评"> %</label>
      </div>
      <output class="grade-target-result" aria-live="polite">${E(gradeTargetText(model.base, model.finalWeight, target))}</output>
      <p class="grade-note">按百分制计算，假设已出分的部分保持目前平均 ${(model.average * 100).toFixed(1)}%${model.waiting ? `，还没出分的${E(model.waiting)}也按这个平均算` : ''}。只供参考，以 Canvas 为准。</p>
    </section>`;
  }

  function renderCourseGradesHtml(course, cTasks, released) {
    const official = cTasks.filter(({t}) => t.kind !== 'manual');
    const outOfDate = official.some(({t}) => t.index_current === false);
    const sync = course.sync_result;
    const useWeights = course.weighted_groups === true;
    const groupsMap = new Map();
    for (const group of outOfDate ? [] : course.assignment_groups || []) {
      groupsMap.set(String(group.id), {...group, items: [], earned: 0, possible: 0});
    }
    let missingPoints = false;
    let historical = 0;
    for (const {t, info, grade} of official) {
      const a = t.assessment || {};
      const gid = String(a.assignment_group_id ?? 'default');
      if (!groupsMap.has(gid)) {
        groupsMap.set(gid, {name: a.group_name || '考核项目', items: [], earned: 0, possible: 0});
      }
      const g = groupsMap.get(gid);
      const pts = a.points_possible;
      const omit = a.omit_from_final_grade || a.grading_type === 'not_graded';
      g.items.push({t, info, grade, pts, omit});
      if (grade && !grade.current) historical++;
      if (!grade?.current || omit) continue;
      if (Number.isFinite(grade.score) && Number.isFinite(pts) && pts > 0) {
        g.earned += grade.score;
        g.possible += pts;
      } else if (!(pts === 0 && grade.score === 0)) {
        missingPoints = true;
      }
    }

    const groups = [...groupsMap.values()].filter(g => g.items.length || (useWeights && g.weight > 0));
    const counted = groups.filter(g => g.possible > 0);
    let problem = '';
    if (outOfDate) problem = '作业索引尚未更新，请重新同步课程。';
    else if (sync?.grading_warning) {
      problem = sync.grading_warning;
      if (sync.grading_observed_at) problem += ` 上次读取于 ${fmtFullDate(sync.grading_observed_at)}。`;
    } else if (counted.some(g => g.rules?.drop_lowest > 0 || g.rules?.drop_highest > 0)) {
      problem = '课程设有剔除最高或最低分的计分规则。';
    } else if (missingPoints) problem = '部分成绩只有等级、缺少满分或属于额外加分。';
    else if (course.weighted_groups == null) problem = '尚未确认课程是否使用分组权重。';
    else if (useWeights && counted.some(g => !Number.isFinite(g.weight) || g.weight < 0)) {
      problem = '部分已评分组缺少有效权重。';
    } else if (useWeights && counted.length && !counted.some(g => g.weight > 0)) {
      problem = '已评分组的权重均为零。';
    }
    let total = 0, base = 0;
    if (!problem) {
      for (const g of counted) {
        total += useWeights ? g.earned / g.possible * g.weight : g.earned;
        base += useWeights ? g.weight : g.possible;
      }
    }
    const showWeight = useWeights && !sync?.grading_warning && !outOfDate;
    const description = problem ? problem + ' 暂不估算。' : !base ? '暂无可计入估算的分数。'
      : (useWeights ? '按已出分组的相对权重估算。' : '按已出分项目的总得分与总满分估算。') + ' 最终成绩以 Canvas 为准。';
    return `
      <section class="summary-strip" aria-label="成绩概览">
        <div class="stat-tile is-good">
          <span>已评分估算</span>
          <strong>${base ? (total / base * 100).toFixed(1) + '%' : '—'}</strong>
        </div>
        <div class="stat-tile is-primary">
          <span>已出分项目</span>
          <strong>${released}/${official.length}</strong>
        </div>
        <div class="stat-tile">
          <span>${useWeights ? '已评权重' : '累计得分'}</span>
          <strong>${!base ? '—' : useWeights ? fmtScoreNum(base) + '%' : fmtScoreNum(total) + '/' + fmtScoreNum(base)}</strong>
        </div>
      </section>
      ${official.length ? `<div class="grade-note${problem ? ' notice-banner is-warn' : ''}">${E(description)}${historical ? ` ${historical} 项未确认时效的记录未计入。` : ''}</div>` : ''}
      ${renderGradeTargetHtml(scopeOf(course), gradeTargetModel(groups, { problem, useWeights, historical }))}

      ${base ? `
        <section class="section-card">
          <div class="section-head">
            <h2>分数组成</h2>
          </div>
          <div class="grade-group-list">
            ${groups.map((g) => {
              const gPct = g.possible > 0 ? Math.min(100, Math.round((g.earned / g.possible) * 100)) : 0;
              const scoreText = g.possible > 0
                ? `${fmtScoreNum(g.earned)} / ${fmtScoreNum(g.possible)} (${((g.earned / g.possible) * 100).toFixed(1)}%)`
                : '暂无计分项';
              return `<div class="grade-group-bar-row">
                <div class="grade-group-name">
                  <strong>${E(g.name)}</strong>
                  <small>${showWeight && Number.isFinite(g.weight) ? `权重 ${fmtScoreNum(g.weight)}% · ` : ''}${g.items.length} 项</small>
                </div>
                <div class="grade-bar-track"><div class="grade-bar-fill" data-progress-pct="${gPct}"></div></div>
                <span class="grade-score-num">${E(scoreText)}</span>
              </div>`;
            }).join('')}
          </div>
        </section>
      ` : ''}

      ${groups.map((g) => g.items.length ? `
        <section class="section-block">
          <div class="section-head">
            <div class="section-title-wrap">
              <h2>${E(g.name)}</h2>
              ${showWeight && Number.isFinite(g.weight) ? `<span class="pill">本组占 ${fmtScoreNum(g.weight)}%</span>` : ''}
            </div>
            <span class="section-count">${g.items.length}</span>
          </div>
          <div class="stack-list">
            ${g.items.map(({ t, info, grade, pts, omit }) => {
              const text = Number.isFinite(grade?.score) && pts > 0
                ? `${grade.prefix}${fmtScoreNum(grade.score)} / ${fmtScoreNum(pts)}`
                : grade?.text || (t.canvas_status?.state === 'graded' ? '已评 · 未公布分数' : info.pillText);
              const scorePill = `<span class="pill ${grade ? (grade.current ? 'is-good' : '') : info.pillCls}">${E(text)}</span>`;
              return `<button type="button" class="grade-item-row" data-task="${E(t.key)}">
                <span class="grade-item-left">
                  <strong>${E(t.title)}</strong>
                  <small>${E(taskDateText(t, info))}${pts !== null && pts > 0 ? ` · 满分 ${fmtScoreNum(pts)}` : ''}${omit ? ' · 不计总评' : ''}</small>
                </span>
                <span class="grade-item-right">${scorePill}</span>
              </button>`;
            }).join('')}
          </div>
        </section>
      ` : '').join('') || '<div class="empty-card"><strong>暂无评分项目</strong></div>'}
    `;
  }

  // 默认只写文件名和变更时间；文件 ID、版本号和 SHA-256 收进详情。
  function renderMaterialLedgerRow(item, text, technical) {
    const when = ts(item?.updated_at) !== null ? ` · ${fmtDate(item.updated_at)}` : '';
    return `<li><strong>${E(item?.name || '未命名')}</strong> ${E(text + when)}
      <details class="tonight-why"><summary>详情</summary><ul>${technical.map((line) => `<li>${E(line)}</li>`).join('')}</ul></details></li>`;
  }

  function materialLedgerIds(label, item) {
    const parts = [`${label}：${item?.name || '未命名'}`, `ID ${item?.id ?? '?'}`];
    if (item?.version) parts.push(`版本 ${String(item.version).slice(0, 8)}`);
    if (item?.hash8) parts.push(`SHA-256 ${item.hash8}`);
    return parts.join(' · ');
  }

  function renderMaterialLedgerCard(sc) {
    const entry = materialLedgerCache.get(sc);
    const loading = entry?.status === 'loading';
    const expanded = materialLedgerExpanded.has(sc);
    const replaceReasons = { same_name: '同名替换', same_id: '同 ID 新版' };
    const missingReasons = { path_missing: '下载路径已不存在', not_downloaded: '尚未下载到本地' };

    let badge = '<span class="meta">按需核对 · 未运行</span>';
    let detailHtml = '<div class="meta">点击按钮只读核对本地历史与磁盘副本，不会自动联网或修改文件。</div>';
    if (loading) {
      badge = '<span class="meta">正在核对…</span>';
      detailHtml = '<div class="meta">正在核对本地同步历史与磁盘副本…</div>';
    } else if (entry?.status === 'error') {
      badge = '<span class="meta">核对失败</span>';
      detailHtml = `<div class="meta">核对失败：${E(entry.error || '请稍后重试')}</div>`;
    } else if (entry?.status === 'ready') {
      const data = entry.data || {};
      const course = (data.courses || {})[sc] || {};
      const replaced = Array.isArray(course.silently_replaced) ? course.silently_replaced : [];
      const drifts = Array.isArray(course.local_hash_drift) ? course.local_hash_drift : [];
      const missing = Array.isArray(course.missing_local_copy) ? course.missing_local_copy : [];
      const total = replaced.length + drifts.length + missing.length;
      badge = total === 0
        ? '<span class="meta">未发现差异</span>'
        : `<span class="meta">替换 ${replaced.length} · 差异 ${drifts.length} · 缺失 ${missing.length}</span>`;
      const noteHtml = data.note ? `<div class="meta">${E(data.note)}</div>` : '';
      if (total === 0) {
        detailHtml = `${noteHtml}<div class="meta">本次本地核对未发现老师替换或本地缺失</div>`;
      } else {
        const sections = [];
        if (replaced.length) {
          sections.push(`<section class="material-ledger-section">
            <strong>疑似静默替换（${replaced.length}）</strong>
            <ul class="material-ledger-list">${replaced.map((c) => {
              const reason = replaceReasons[c?.reason] || (c?.reason ? String(c.reason) : '版本变动');
              return renderMaterialLedgerRow(c?.new, reason, [materialLedgerIds('旧', c?.old), materialLedgerIds('新', c?.new)]);
            }).join('')}</ul>
          </section>`);
        }
        if (drifts.length) {
          sections.push(`<section class="material-ledger-section">
            <strong>本地批注/文件差异（${drifts.length}）</strong>
            <ul class="material-ledger-list">${drifts.map((item) =>
              renderMaterialLedgerRow(item, '本机文件和下载时不同', [materialLedgerIds('记录', item), `本机 SHA-256 ${item?.actual_hash8 || '未知'}`])
            ).join('')}</ul>
          </section>`);
        }
        if (missing.length) {
          sections.push(`<section class="material-ledger-section">
            <strong>缺失本地副本（${missing.length}）</strong>
            <ul class="material-ledger-list">${missing.map((item) => {
              const reason = missingReasons[item?.reason] || (item?.reason ? String(item.reason) : '本地缺失');
              return renderMaterialLedgerRow(item, reason, [materialLedgerIds('记录', item)]);
            }).join('')}</ul>
          </section>`);
        }
        detailHtml = `${noteHtml}${sections.join('')}`;
      }
    }

    return `<details class="fact-box material-ledger-card" data-material-ledger-panel="${E(sc)}"${expanded ? ' open' : ''}>
      <summary><strong>老师改了哪些课件</strong>${badge}</summary>
      <div class="material-ledger-actions">
        <button type="button" class="btn btn-sm btn-soft" data-check-material-ledger="${E(sc)}"${loading ? ' disabled' : ''}>${loading ? '正在核对…' : '检查课件替换与本地差异'}</button>
      </div>
      ${detailHtml}
    </details>`;
  }

  async function loadMaterialLedger(sc) {
    if (!sc || materialLedgerCache.get(sc)?.status === 'loading') return;
    materialLedgerExpanded.add(sc);
    materialLedgerCache.set(sc, { status: 'loading', data: null, error: '' });
    renderAll({ background: true });
    try {
      const { response, value } = await localJSON('/api/material-ledger?course=' + encodeURIComponent(sc));
      if (!response.ok) throw Error(value?.error || 'material_ledger_failed');
      materialLedgerCache.set(sc, { status: 'ready', data: value, error: '' });
    } catch (err) {
      materialLedgerCache.set(sc, { status: 'error', data: null, error: humanError(err) });
    } finally {
      renderAll({ background: true });
    }
  }

  function renderCoursePage(r) {
    const cid = r.q.get('id') || '';
    const c = courses().find((x) => scopeOf(x) === cid) || courses()[0];
    if (!c) {
      return {
        title: '课程',
        actionsHtml: '<button type="button" class="btn btn-primary" data-open-course-manager>选择课程</button>',
        html: '<div class="empty-card"><strong>暂无已选课程</strong></div>',
      };
    }
    const sc = scopeOf(c);
    const subTab = r.q.get('tab') || 'due';
    const cTasks = tasks().filter((t) => scopeOf(t) === sc).map((t) => ({ t, info: classifyTask(t), grade: visibleGrade(t) }));
    const cPending = pendingSections(cTasks).sections.flatMap(([, rows]) => rows);
    const cRest = cTasks.filter((x) => x.info.bucket !== 'upcoming' && x.info.bucket !== 'overdue');
    const cGradedCount = cTasks.filter(x => x.grade?.current).length;
    const cNews = activities().filter((n) => scopeOf(n) === sc);
    const cFilesCount = summarizeFileEntries(fileEntries().filter((f) => scopeOf(f) === sc)).displayTotal;

    let bodyHtml = '';
    if (subTab === 'grades') {
      bodyHtml = renderCourseGradesHtml(c, cTasks, cGradedCount);
    } else if (subTab === 'files') {
      if (courseFiles.scope !== sc) courseFiles = {...emptyFileView, scope: sc};
      bodyHtml = renderMaterialLedgerCard(sc) + renderTwoPaneFilesHtml(courseFiles);
    } else if (subTab === 'news') {
      bodyHtml = cNews.length
        ? `<div class="stack-list">${cNews.map(renderNewsCardHtml).join('')}</div>`
        : '<div class="empty-card"><strong>暂无课程动态</strong></div>';
    } else {
      bodyHtml = `
        ${cPending.length ? `<div class="stack-list">${cPending.map((x) => renderDueCardHtml(x.t, x.info, sc)).join('')}</div>` : '<div class="empty-card"><strong>本课程暂无待交作业</strong></div>'}
        ${cRest.length ? `<div class="section-block"><div class="section-head"><h2>已提交 / 已处理</h2><span class="section-count">${cRest.length}</span></div><div class="stack-list">${cRest.map((x) => renderDueCardHtml(x.t, x.info, sc)).join('')}</div></div>` : ''}
      `;
    }

    return {
      title: courseFullTitle(c),
      contextBadge: { text: courseCode(c) },
      actionsHtml: `<a class="btn btn-soft" href="/api/course-cheatsheet.html?course=${E(encodeURIComponent(sc))}" target="_blank" rel="noopener noreferrer">考前须知单</a><details class="more-menu"><summary class="btn btn-ghost btn-sm">更多</summary><a class="btn btn-soft btn-sm" href="/api/course-cheatsheet.md?course=${E(encodeURIComponent(sc))}" download>导出 .md 底稿</a></details><button type="button" class="btn btn-primary" data-new-task="${E(sc)}">+ 待办</button>`,
      html: `
        <div class="segmented">
          <a href="#course?id=${E(encodeURIComponent(sc))}&tab=due" class="${subTab === 'due' ? 'selected' : ''}">作业 <small>${cPending.length}/${cTasks.length}</small></a>
          <a href="#course?id=${E(encodeURIComponent(sc))}&tab=grades" class="${subTab === 'grades' ? 'selected' : ''}">成绩 <small>${cGradedCount}</small></a>
          <a href="#course?id=${E(encodeURIComponent(sc))}&tab=files" class="${subTab === 'files' ? 'selected' : ''}">资料 <small>${cFilesCount}</small></a>
          <a href="#course?id=${E(encodeURIComponent(sc))}&tab=news" class="${subTab === 'news' ? 'selected' : ''}">动态 <small>${cNews.length}</small></a>
        </div>
        ${renderExamAuthority(c, true)}
        ${bodyHtml}
      `,
    };
  }

  // ==================== 页面 5：设置（AI 中文翻译 + 本地/云盘同步 + 离线档案） ====================
  async function loadArchivePreview(force = false) {
    if (archivePreviewLoading || (!force && (archivePreviewData || archivePreviewError))) return false;
    archivePreviewLoading = true;
    try {
      const res = await api({ action: 'semester_archive_preview' });
      archivePreviewData = res.preview || res;
      const validScopes = (archivePreviewData.courses || []).map((c) => c.scope).filter(Boolean);
      const validSet = new Set(validScopes);
      if (!archiveSelectedScopes) {
        archiveSelectedScopes = new Set(validScopes);
      } else {
        const kept = [...archiveSelectedScopes].filter((sc) => validSet.has(sc));
        archiveSelectedScopes = new Set(kept.length ? kept : validScopes);
      }
      archivePreviewError = '';
      return true;
    } catch (err) {
      archivePreviewError = humanError(err);
      return false;
    } finally {
      archivePreviewLoading = false;
      renderAll();
    }
  }

  function activeSettingsTab() {
    const valid = new Set(['sync', 'cloud', 'ai', 'appearance', 'updates']);
    const qTab = routeState?.q?.get('tab') || routeState?.q?.get('section') || '';
    if (valid.has(qTab)) settingsTab = qTab;
    return valid.has(settingsTab) ? settingsTab : 'sync';
  }

  function renderSettingsPage() {
    const tab = activeSettingsTab();
    if (tab === 'updates' && !archivePreviewData && !archivePreviewLoading && !archivePreviewError) setTimeout(() => loadArchivePreview(false), 10);
    const p = archivePreviewData;
    const stats = p?.summary || p || {};
    const themeChoice = currentThemeChoice();
    const rawAi = S?.ai_settings || { enabled: false, provider: 'compatible', summary_mode: 'manual_single', enable_summary: true, enable_translate: true, base_url: 'https://api.openai.com/v1', model: '' };
    const isLegacyMock = rawAi.provider === 'mock';
    const ai = isLegacyMock ? { ...rawAi, enabled: false, provider: 'compatible', model: '' } : rawAi;
    const aiBatch = rawAi.batch || {};
    const oauthState = rawAi.oauth || { providers: {}, flow: { status: 'idle' } };
    const oauthProviders = oauthState.providers || {};
    const oauthFlow = oauthState.flow || { status: 'idle' };
    const isOauthProvider = Boolean(oauthProviders[ai.provider]);
    const activeAuthTab = aiAuthTab || (isOauthProvider || Object.values(oauthProviders).some((x) => x.connected || x.local_available) ? 'oauth' : 'apikey');
    const conn = isLegacyMock ? { status: 'untested' } : (ai.connection || {});
    const enSum = ai.enable_summary !== false;
    const enTr = ai.enable_translate !== false;
    const contentMode = (enSum && enTr) ? 'both' : (enTr ? 'translate' : 'summary');
    const summaryMode = ai.summary_mode || 'manual_single';

    const cs = S?.cloud_sync || { status: 'idle', config: { type: 'disabled', auto_upload: false }, last_result: {} };
    const cCfg = cs.config || { type: 'disabled', auto_upload: false };
    const autoDl = S?.workspace_preferences?.auto_download_files !== false;
    const autoUpload = cCfg.type !== 'disabled' && cCfg.auto_upload !== false;
    const setFileSum = summarizeFileEntries(fileEntries());
    const availFiles = setFileSum.displayAvail;
    const totalFiles = setFileSum.displayTotal;

    const currentVersion = S?.application?.version || S?.app_update?.current_version || '';
    const upd = S?.app_update || { current_version: currentVersion, policy: 'auto_check', status: 'idle', available: false, install_target: {} };
    const updBusy = upd.status === 'checking' || upd.status === 'downloading' || upd.status === 'verifying' || upd.status === 'applying';
    const toneMap = courseToneMap();
    const TONE_LABELS = ['雾灰蓝', '鼠尾草青', '丁香紫', '暖茶金', '湖岸青', '森林绿', '靛蓝', '海盐青', '琥珀橘', '柔樱粉', '青柠橄榄', '炭墨灰'];

    const navItems = [
      { id: 'sync', label: 'Canvas 与同步' },
      { id: 'cloud', label: '云盘与外部 AI' },
      { id: 'ai', label: '内置 AI 总结' },
      { id: 'appearance', label: '外观与课程色' },
      { id: 'updates', label: '更新与离线档案', dot: Boolean(upd.available || upd.status === 'ready') },
    ];

    let paneHtml = '';

    if (tab === 'sync') {
      const mode = S?.auto_sync?.mode || 'manual';
      const iv = Number(S?.auto_sync?.interval || 120);
      const isPer = (m) => mode === 'periodic' && iv === m;
      const notifyOn = S?.notifications?.enabled !== false && nativeNotificationEnabled !== false;
      paneHtml = `
        <section class="section-card">
          <div class="section-head">
            <h2>Canvas 自动同步</h2>
            <span class="pill is-good">${availFiles}/${totalFiles} 本机已缓存</span>
          </div>
          ${!S?.demo_semester ? `
            <div class="option-grid-2">
              <button type="button" class="option-card${mode !== 'manual' ? ' selected' : ''}" data-set-auto-sync="auto" data-sync-interval="120"><span>自动${mode === 'launch' ? '（仅打开时）' : mode === 'periodic' ? `（每 ${iv < 120 ? `${iv} 分钟` : `${iv / 60} 小时`}）` : ''}</span>${mode !== 'manual' ? '<span>✓</span>' : ''}</button>
              <button type="button" class="option-card${mode === 'manual' ? ' selected' : ''}" data-set-auto-sync="manual" data-sync-interval="120"><span>仅手动</span>${mode === 'manual' ? '<span>✓</span>' : ''}</button>
            </div>
            <details class="advanced-settings" data-advanced="sync"${advancedOpen.has('sync') ? ' open' : ''}>
            <summary>高级设置</summary>
            <div class="option-grid-3">
              <button type="button" class="option-card${isPer(30) ? ' selected' : ''}" data-set-auto-sync="periodic" data-sync-interval="30"><span>打开 + 每 30 分钟</span>${isPer(30) ? '<span>✓</span>' : ''}</button>
              <button type="button" class="option-card${isPer(60) ? ' selected' : ''}" data-set-auto-sync="periodic" data-sync-interval="60"><span>打开 + 每 60 分钟</span>${isPer(60) ? '<span>✓</span>' : ''}</button>
              <button type="button" class="option-card${isPer(120) ? ' selected' : ''}" data-set-auto-sync="periodic" data-sync-interval="120"><span>打开 + 每 2 小时</span>${isPer(120) ? '<span>✓</span>' : ''}</button>
              <button type="button" class="option-card${isPer(240) ? ' selected' : ''}" data-set-auto-sync="periodic" data-sync-interval="240"><span>打开 + 每 4 小时</span>${isPer(240) ? '<span>✓</span>' : ''}</button>
              <button type="button" class="option-card${mode === 'launch' ? ' selected' : ''}" data-set-auto-sync="launch" data-sync-interval="120"><span>仅打开时同步</span>${mode === 'launch' ? '<span>✓</span>' : ''}</button>
            </div>
            </details>
          ` : '<p class="meta">演示模式</p>'}
          <div class="row-actions">
            <label class="filter-chip${autoDl ? ' selected' : ''}">
              <input type="checkbox" id="pref-auto-dl" ${autoDl ? 'checked' : ''} hidden>
              ${autoDl ? '✓ ' : ''}自动下载新课件到本地
            </label>
            <label class="filter-chip${notifyOn ? ' selected' : ''}">
              <input type="checkbox" id="pref-notify-on" ${notifyOn ? 'checked' : ''} hidden>
              ${notifyOn ? '✓ ' : ''}个人提醒到期系统通知
            </label>
          </div>
          <div class="row-actions">
            <button type="button" class="btn btn-primary" id="quick-full-sync-btn" ${S?.demo_semester ? 'disabled' : ''}>立即同步</button>
            <button type="button" class="btn btn-soft" data-open-course-manager>管理课程</button>
            <button type="button" class="btn btn-soft" id="open-canvas-setup">Canvas 凭据</button>
            <button type="button" class="btn btn-soft" id="trigger-manual-sync-modal">同步中心</button>
            <button type="button" class="btn btn-soft" data-download-ics="both">导出到系统日历</button>
            <button type="button" class="btn btn-ghost" id="test-notify-btn" ${S?.demo_semester ? 'disabled' : ''}>测试通知</button>
            ${systemNotificationPermission === 'denied' ? '<button type="button" class="btn btn-soft" id="notify-settings-btn">系统通知已关闭，打开系统设置</button>' : ''}
          </div>
        </section>

        ${!S?.demo_semester && S?.storage ? (() => {
          const st = S.storage;
          const badgeClass = st.needs_restart ? 'is-warn' : (st.is_custom ? 'is-good' : '');
          const badgeText = st.needs_restart ? '待重启生效' : (st.is_custom ? '已自定义' : '默认位置');
          return `
            <section class="section-card" id="storage-location-section">
              <div class="section-head">
                <h2>本地存储位置</h2>
                <span class="pill ${badgeClass}">${badgeText}</span>
              </div>
              ${st.needs_restart && st.pending_dir ? `
                <div class="notice-banner is-plan">
                  <span>已保存新位置：<code>${E(st.pending_dir)}</code>，重启后立即生效（原目录已保留作备份）。</span>
                  <button type="button" class="btn btn-xs btn-primary" data-restart-storage>立即重启生效</button>
                </div>
              ` : (st.is_windows_c_drive ? `
                <div class="notice-banner is-warn">
                  <span>当前课件与数据库保存在系统盘（C 盘），建议改到 D 盘、E 盘或外接硬盘以节省系统空间。</span>
                </div>
              ` : '')}
              <div class="storage-path-box">
                <span class="storage-path-label">当前目录</span>
                <code class="storage-path-value">${E(st.current_dir || '')}</code>
              </div>
              <div class="storage-meta-row">
                <span>已占用空间：<strong>${fmtSize(st.used_bytes || 0)}</strong></span>
                <span>所在磁盘剩余：<strong>${fmtSize(st.disk_free_bytes || 0)}</strong></span>
              </div>
              <div class="row-actions">
                ${st.can_relocate ? `<button type="button" class="btn btn-soft" data-open-storage-modal>更改存放位置…</button>` : ''}
                <button type="button" class="btn btn-ghost" id="open-courses-folder-btn">打开课件目录</button>
              </div>
            </section>
          `;
        })() : ''}

        <section class="section-card" id="welcome-guide-settings-section">
          <div class="settings-guide-row">
            <div class="settings-guide-copy">
              <strong>欢迎页与新手配置引导</strong>
              <span>随时重新查看欢迎介绍，或按步骤完成 Canvas 连接、课程选择与云盘/AI 进阶设置。</span>
            </div>
            <button type="button" class="btn btn-soft" id="reopen-welcome-guide-btn" data-open-welcome-wizard="0">重新打开配置引导</button>
          </div>
        </section>
      `;
    } else if (tab === 'cloud') {
      const qc = cs.quick_connect || {};
      const qcBusy = qc.status === 'installing' || qc.status === 'authorizing' || qc.status === 'verifying';
      const cloudEnabled = cCfg.type === 'folder' || cCfg.type === 'rclone';
      const folderHint = cs.readable_folder_hint || (cs.remote_folder_name ? `${cs.remote_folder_name} / 我的课程` : 'CampusKeep / 我的课程');
      const webUrl = cs.provider_web_url || '';
      const pStats = cs.progress?.stats;
      const cloudProgText = (cs.status === 'running' && pStats && pStats.totalTransfers > 0)
        ? `上传中 ${pStats.transfers || 0}/${pStats.totalTransfers} (${Math.min(99, Math.round((Number(pStats.transfers || 0) / Number(pStats.totalTransfers)) * 100))}%)`
        : (cs.status === 'running' ? '正在按课名整理课件并增量上传到云盘…' : '');
      const isCloudWarn = cloudEnabled && ['warning', 'error'].includes(cs.health);
      const verified = cCfg.type === 'rclone' && cs.health === 'ok';
      const mirrored = cCfg.type === 'folder' && cs.health === 'local';
      const statusPillClass = isCloudWarn ? 'is-warn' : (verified ? 'is-good' : '');
      const statusPillText = !cloudEnabled ? '仅本地' : cloudProgText ? '同步中' : isCloudWarn ? '需处理'
        : verified ? '上次远端校验通过' : mirrored ? '已写入本地目录' : '待同步';
      const cloudDetail = verified ? '上次上传已通过远端校验'
        : mirrored ? '本地目录已更新，上传进度请查看云盘客户端'
        : '当前目标暂无完成记录，点击「立即同步」开始';
      if (!S?.demo_semester && cloudDetectedFolders === null && !cloudDetectBusy) {
        setTimeout(() => { loadDetectedCloudFolders(false); }, 0);
      }
      const cloudCards = [
        { id: 'google_drive', name: 'Google Drive', tags: '推荐 · 适配 NotebookLM / Gemini / ChatGPT / Claude（大陆需代理）' },
        { id: 'onedrive', name: 'OneDrive', tags: '学校 Microsoft 365 邮箱自带 · 内地通常可直连' },
        { id: 'dropbox', name: 'Dropbox', tags: '适配 ChatGPT · Perplexity · Notion' },
        { id: 'box', name: 'Box', tags: '适配 ChatGPT · Claude · Perplexity' },
      ];
      paneHtml = `
        <section class="section-card" id="cloud-section">
          <div class="section-head">
            <h2>云盘同步（给手机与外部 AI 读课件）</h2>
            <span class="pill ${statusPillClass}">${statusPillText}</span>
          </div>

          <div class="cloud-guide-steps">
            <div class="cloud-step-pill"><strong>1. 一键授权云盘</strong><span>不用装命令行，浏览器点允许即可</span></div>
            <div class="cloud-step-pill"><strong>2. 自动整理「我的课程」</strong><span>按课程名归类 PDF/PPT，绝不删旧文件</span></div>
            <div class="cloud-step-pill"><strong>3. 交给 AI 整门课答疑</strong><span>在 NotebookLM / ChatGPT 中选中即可提问</span></div>
          </div>

          ${!S?.demo_semester ? `
            ${cloudEnabled ? `
              <div class="notice-banner ${isCloudWarn ? 'is-warn' : 'is-plan'}">
                <div class="cloud-banner-copy">
                  ${isCloudWarn ? `
                    <strong>${E(cs.warning_message || '上次云盘同步尚未完成，点击「立即续传」即可增量补齐。')}</strong>
                    <span class="meta">云盘目录：<code>${E(folderHint)}</code>${cs.last_result?.at ? ' · 上次记录 ' + fmtDate(cs.last_result.at) : ''}</span>
                  ` : `
                    <strong>${E(cloudProgText || cloudDetail)}</strong>
                    <span class="meta">目标目录：<code>${E(folderHint)}</code>${(verified || mirrored) && cs.last_result?.at ? ' · ' + fmtDate(cs.last_result.at) : ''}</span>
                  `}
                </div>
                <div class="row-actions">
                  ${webUrl ? `<a class="btn btn-xs btn-soft" href="${E(webUrl)}" target="_blank" rel="noopener noreferrer">打开云盘 ↗</a>` : ''}
                  <button type="button" id="cloud-sync-run-btn" class="btn btn-xs ${isCloudWarn ? 'btn-primary' : 'btn-soft'}" ${cs.status === 'running' ? 'disabled' : ''}>${cs.status === 'running' ? '同步中…' : (isCloudWarn ? '立即续传' : '立即同步')}</button>
                  <button type="button" class="btn btn-xs btn-soft" id="cloud-disable-btn" ${cloudSaveBusy ? 'disabled' : ''}>关闭</button>
                </div>
              </div>
            ` : ''}

            <div class="provider-card-grid">
              ${cloudCards.map((cc) => {
                const activeProv = cs.active_provider || '';
                const isActive = cloudEnabled && (
                  activeProv === cc.id
                  || (!activeProv && cCfg.type === 'rclone' && String(cCfg.remote || '').toLowerCase().includes(cc.id === 'google_drive' ? 'drive' : cc.id))
                );
                if (isActive) {
                  return `<button type="button" class="provider-card is-active is-static" data-active-cloud-card="${E(cc.name)}">
                    <span class="provider-card-copy">
                      <strong>${E(cc.name)}</strong>
                      <small>${E(cc.tags)}</small>
                    </span>
                    <span class="pill is-good">已授权</span>
                  </button>`;
                }
                return `<button type="button" class="provider-card is-clickable" data-quick-oauth="${cc.id}" ${qcBusy || cloudSaveBusy ? 'disabled' : ''}>
                  <span class="provider-card-copy">
                    <strong>${E(cc.name)}</strong>
                    <small>${E(cc.tags)}</small>
                  </span>
                  <span class="pill">授权</span>
                </button>`;
              }).join('')}
            </div>

            ${qcBusy || qc.status === 'failed' || qc.status === 'success' ? `
              <div class="notice-banner${qc.status === 'failed' ? ' is-warn' : ' is-plan'}">
                <span>${E(qc.status === 'failed' ? humanError({ message: qc.message }) : (qc.message || ''))}</span>
                <div class="row-actions">
                  ${qc.auth_url ? `<button type="button" class="btn btn-xs btn-soft" data-copy-auth-url="${E(qc.auth_url)}">复制授权链接</button>` : ''}
                  ${qcBusy ? '<button type="button" class="btn btn-xs btn-soft" id="cloud-quick-cancel-btn">取消</button>' : ''}
                </div>
              </div>
            ` : ''}

            <div id="cloud-folders">${cloudFoldersHtml()}</div>
          ` : ''}

          <details class="settings-stack">
            <summary class="meta">高级云盘配置（普通用户无需修改）</summary>
            <form id="cloud-settings-form" class="settings-stack">
              <div class="form-grid-2">
                <div class="field-group">
                  <label for="cloud-type">同步方式</label>
                  <select id="cloud-type" name="type" class="field-input">
                    <option value="disabled"${cCfg.type === 'disabled' ? ' selected' : ''}>仅本地</option>
                    <option value="folder"${cCfg.type === 'folder' ? ' selected' : ''}>本地云盘目录</option>
                    <option value="rclone"${cCfg.type === 'rclone' ? ' selected' : ''}>rclone 远端</option>
                  </select>
                </div>
                <div class="field-group">
                  <label for="cloud-remote">rclone 远端目标</label>
                  <input id="cloud-remote" name="remote" class="field-input" value="${E(cCfg.remote || '')}" placeholder="remote:CampusKeep">
                </div>
              </div>
              <div class="form-grid-2">
                <div class="field-group">
                  <label for="cloud-folder">本地云盘路径</label>
                  <input id="cloud-folder" name="folder" class="field-input" value="${E(cCfg.folder || '')}" placeholder="~/Library/CloudStorage/.../CampusKeep">
                </div>
                <div class="field-group">
                  <label for="cloud-rclone-bin">rclone 路径</label>
                  <input id="cloud-rclone-bin" name="rclone_bin" class="field-input" value="${E(cCfg.rclone_bin || '')}" placeholder="留空自动查找">
                </div>
              </div>
              <div class="row-actions">
                <label class="filter-chip${autoUpload ? ' selected' : ''}">
                  <input type="checkbox" name="auto_upload" ${cCfg.auto_upload !== false ? 'checked' : ''} hidden>
                  ${cCfg.auto_upload !== false ? '✓ ' : ''}同步后自动上传
                </label>
                <button type="submit" class="btn btn-primary" ${cloudSaveBusy ? 'disabled' : ''}>保存</button>
              </div>
            </form>
          </details>
        </section>

        <section class="section-card" id="ai-connectors-section">
          <div class="section-head">
            <h2>如何让外部 AI 通读整门课讲义（零基础 3 步）</h2>
          </div>
          <p class="meta">完成上方云盘同步后，所有 PDF 讲义和 PPT 都已按课名放在 <code>${E(folderHint)}</code>。按下面任选一个 AI 照做即可：</p>
          <div class="ai-howto-grid">
            <a class="ai-howto-card" href="https://notebooklm.google.com/" target="_blank" rel="noopener noreferrer">
              <div class="ai-howto-head"><strong>NotebookLM</strong><span class="pill is-good">新手最推荐 · 免费</span></div>
              <span>打开网页 → 点「新建笔记本」→ 选「Google 云端硬盘」→ 进入「我的课程」勾选要复习的 PDF，就能自动生成复习提纲与播客。</span>
            </a>
            <a class="ai-howto-card" href="https://chatgpt.com/settings/plugins-settings" target="_blank" rel="noopener noreferrer">
              <div class="ai-howto-head"><strong>ChatGPT</strong><span>↗</span></div>
              <span>在设置里打开 Google Drive 或 OneDrive 连接 → 回到对话点「+」选中「我的课程」里的课件，再粘贴下方开场提示词。</span>
            </a>
            <a class="ai-howto-card" href="https://gemini.google.com/customize/connectors" target="_blank" rel="noopener noreferrer">
              <div class="ai-howto-head"><strong>Gemini</strong><span>↗</span></div>
              <span>开启 Google Workspace 扩展 → 直接在对话里让它读取你 Google Drive 中「${E(folderHint)}」对应课程的讲义。</span>
            </a>
            <a class="ai-howto-card" href="https://claude.ai/settings/connectors" target="_blank" rel="noopener noreferrer">
              <div class="ai-howto-head"><strong>Claude</strong><span>↗</span></div>
              <span>在连接器里绑定 Google Drive → 在项目或对话中直接添加「我的课程」文件夹里的 PDF 讲义与作业说明。</span>
            </a>
          </div>
          <div class="row-actions">
            <button type="button" class="btn btn-sm btn-primary" id="copy-ai-study-prompt-btn">一键复制「读整门课」提示词</button>
            <button type="button" class="btn btn-sm btn-soft" id="open-courses-folder-for-ai-btn">打开本地课程目录</button>
            <a class="btn btn-sm btn-ghost" href="https://www.perplexity.ai/settings/connectors" target="_blank" rel="noopener noreferrer">Perplexity ↗</a>
            <a class="btn btn-sm btn-ghost" href="https://grok.com/" target="_blank" rel="noopener noreferrer">Grok ↗</a>
            <a class="btn btn-sm btn-ghost" href="https://www.notion.so/" target="_blank" rel="noopener noreferrer">Notion AI ↗</a>
          </div>
        </section>

        <section class="section-card" id="school-email-tip-section">
          <details class="settings-stack">
            <summary class="section-head" style="cursor:pointer;">
              <h2>进阶小贴士：想让 AI 同时读教授邮件与教务通知？</h2>
              <span class="pill">3 步免密码</span>
            </summary>
            <p class="meta">不同高校的邮箱安全策略（SSO / 二次验证）各异，为保护你的校园账号安全，CampusKeep 不索取你的学校邮箱密码。只需 3 步把学校邮箱自动转发到个人 Gmail，就能让 AI 同时读取讲义 + 教授邮件：</p>
            <div class="cloud-guide-steps">
              <div class="cloud-step-pill">
                <strong>1. 学校邮箱开启自动转发</strong>
                <span>打开学校 Outlook 网页版 → 设置 → 邮件 → 转发 → 填入个人 Gmail，并勾选「保留副本」。</span>
              </div>
              <div class="cloud-step-pill">
                <strong>2. 在 Gmail 自动打标签（可选）</strong>
                <span>建一条按收件人（学校邮箱）的过滤器，自动贴上 <code>学校邮件</code> 标签，避免和私人邮件混在一起。</span>
              </div>
              <div class="cloud-step-pill">
                <strong>3. 在 AI 中开启 Gmail 连接</strong>
                <span>在 Gemini（Google Workspace）、ChatGPT 或 Claude 连接器里绑定个人 Gmail，即可与「我的课程」讲义一起问答。</span>
              </div>
            </div>
            <div class="row-actions">
              <a class="btn btn-xs btn-soft" href="https://github.com/537Lab/campuskeep/blob/main/docs/school-email-to-ai.md" target="_blank" rel="noopener noreferrer">查看完整图文小贴士 ↗</a>
            </div>
          </details>
        </section>
      `;
    } else if (tab === 'ai') {
      const oauthOrder = ['openai_oauth', 'openrouter_oauth', 'xai_oauth', 'minimax_oauth', 'qwen_oauth'];
      const oauthBusy = oauthFlow.status === 'authorizing' || oauthFlow.status === 'device_code';
      const activeOauthMeta = isOauthProvider ? (oauthProviders[ai.provider] || {}) : null;
      const modelChips = isOauthProvider
        ? (activeOauthMeta?.models || [])
        : (conn.models || []).slice(0, 8);

      paneHtml = `
        <section class="section-card" id="ai-section">
          <div class="section-head">
            <h2>内置 AI 总结与翻译</h2>
            <span class="pill ${ai.enabled ? 'is-good' : ''}">${ai.enabled ? (conn.status === 'connected' ? '已连通' : '已启用') : '未启用'}</span>
          </div>

          <div class="segmented" role="tablist">
            <button type="button" class="${activeAuthTab === 'oauth' ? 'selected' : ''}" data-ai-auth-tab="oauth">账号登录 (OAuth)</button>
            <button type="button" class="${activeAuthTab === 'apikey' ? 'selected' : ''}" data-ai-auth-tab="apikey">API Key / 本地模型</button>
          </div>

          ${activeAuthTab === 'oauth' ? `
            <div class="provider-card-grid">
              ${oauthOrder.map((pid) => {
                const info = oauthProviders[pid] || { id: pid, label: pid, connected: false, supports_login: true };
                const active = ai.enabled && ai.provider === pid;
                const sub = info.connected
                  ? [info.account || info.vendor, info.plan].filter(Boolean).join(' · ')
                  : (info.local_available ? `检测到 ${info.local_label}` : info.vendor || '');
                return `<div class="provider-card${active ? ' is-active' : ''}">
                  <div class="provider-card-copy">
                    <strong>${E(info.label)}</strong>
                    <small>${E(sub || 'OAuth')}</small>
                  </div>
                  <div class="provider-card-actions">
                    ${info.connected ? `
                      ${active ? '<span class="pill is-good">使用中</span>' : `<button type="button" class="btn btn-xs btn-primary" data-ai-oauth-use="${pid}">启用</button>`}
                      <button type="button" class="btn btn-xs btn-ghost" data-ai-oauth-disconnect="${pid}">断开</button>
                    ` : `
                      ${info.local_available ? `<button type="button" class="btn btn-xs btn-primary" data-ai-oauth-import="${pid}" ${oauthBusy || S?.demo_semester ? 'disabled' : ''}>导入本机</button>` : ''}
                      ${info.supports_login ? `<button type="button" class="btn btn-xs ${info.local_available ? 'btn-soft' : 'btn-primary'}" data-ai-oauth-login="${pid}" ${oauthBusy || S?.demo_semester ? 'disabled' : ''}>登录</button>` : (!info.local_available ? '<span class="meta">本机 CLI</span>' : '')}
                    `}
                  </div>
                </div>`;
              }).join('')}
            </div>

            ${oauthBusy || oauthFlow.status === 'failed' || oauthFlow.status === 'success' ? `
              <div class="notice-banner${oauthFlow.status === 'failed' ? ' is-warn' : ' is-plan'}">
                <div class="row-actions">
                  <span>${E(humanError(oauthFlow.message || ''))}</span>
                  ${oauthFlow.user_code ? `<span class="oauth-code-pill">${E(oauthFlow.user_code)}</span>` : ''}
                </div>
                <div class="row-actions">
                  ${oauthFlow.user_code ? `<button type="button" class="btn btn-xs btn-soft" data-copy-text="${E(oauthFlow.user_code)}">复制验证码</button>` : ''}
                  ${oauthFlow.auth_url ? `<button type="button" class="btn btn-xs btn-soft" data-copy-auth-url="${E(oauthFlow.auth_url)}">复制链接</button>` : ''}
                  ${oauthBusy ? '<button type="button" class="btn btn-xs btn-soft" id="ai-oauth-cancel-btn">取消</button>' : ''}
                </div>
              </div>
            ` : ''}
          ` : ''}

          <form id="ai-settings-form" class="settings-stack">
            <input type="hidden" name="provider" value="${E(activeAuthTab === 'oauth' && isOauthProvider ? ai.provider : 'compatible')}">
            ${activeAuthTab === 'apikey' ? `
              <div class="chip-strip">
                <label class="filter-chip${ai.enabled ? ' selected' : ''}">
                  <input type="checkbox" name="enabled" ${ai.enabled ? 'checked' : ''}> 启用
                </label>
                <button type="button" class="btn btn-xs btn-soft" data-ai-preset="openai">OpenAI</button>
                <button type="button" class="btn btn-xs btn-soft" data-ai-preset="deepseek">DeepSeek</button>
                <button type="button" class="btn btn-xs btn-soft" data-ai-preset="gemini">Gemini</button>
                <button type="button" class="btn btn-xs btn-soft" data-ai-preset="openrouter">OpenRouter</button>
                <button type="button" class="btn btn-xs btn-soft" data-ai-preset="ollama">Ollama</button>
              </div>
              <div class="form-grid-2">
                <div class="field-group">
                  <label for="ai-base-url">API Base URL</label>
                  <input id="ai-base-url" name="base_url" class="field-input" value="${E(isOauthProvider ? 'https://api.openai.com/v1' : (ai.base_url || 'https://api.openai.com/v1'))}" placeholder="https://api.openai.com/v1">
                </div>
                <div class="field-group">
                  <label for="ai-model">模型</label>
                  <input id="ai-model" name="model" class="field-input" value="${E(aiSettingsDraft?.model ?? (isOauthProvider ? '' : (ai.model || '')))}" placeholder="gpt-4o-mini / deepseek-chat">
                </div>
              </div>
              <div class="field-group">
                <label for="ai-api-key">API Key</label>
                <input id="ai-api-key" name="api_key" type="password" autocomplete="off" class="field-input" placeholder="${ai.credential_status === 'present' && !isOauthProvider ? '已保存，留空沿用' : 'sk-...'}">
              </div>
            ` : `
              <input type="hidden" name="enabled" value="${ai.enabled ? 'true' : 'false'}">
              <input type="hidden" name="base_url" value="${E(ai.base_url || '')}">
              <input type="hidden" name="api_key" value="">
              <div class="field-group">
                <label for="ai-model">当前模型</label>
                <input id="ai-model" name="model" class="field-input" value="${E(aiSettingsDraft?.model ?? (ai.model || activeOauthMeta?.default_model || ''))}" placeholder="模型名称">
              </div>
            `}

            ${(() => {
              const curModelVal = aiSettingsDraft?.model ?? (ai.model || activeOauthMeta?.default_model || '');
              return modelChips.length ? `<div class="chip-strip">
                ${modelChips.map((m) => `<button type="button" class="filter-chip${curModelVal === m ? ' selected' : ''}" data-pick-ai-model="${E(m)}">${E(m)}</button>`).join('')}
              </div>` : '';
            })()}

            <div class="field-group">
              <label>输出内容</label>
              <input type="hidden" name="content_mode" value="${E(contentMode)}">
              <div class="option-grid-3">
                <button type="button" class="option-card${contentMode === 'both' ? ' selected' : ''}" data-ai-content-mode="both"><span>总结 + 翻译</span>${contentMode === 'both' ? '<span>✓</span>' : ''}</button>
                <button type="button" class="option-card${contentMode === 'summary' ? ' selected' : ''}" data-ai-content-mode="summary"><span>仅总结</span>${contentMode === 'summary' ? '<span>✓</span>' : ''}</button>
                <button type="button" class="option-card${contentMode === 'translate' ? ' selected' : ''}" data-ai-content-mode="translate"><span>仅翻译</span>${contentMode === 'translate' ? '<span>✓</span>' : ''}</button>
              </div>
            </div>

            <div class="field-group">
              <label>触发方式</label>
              <input type="hidden" name="summary_mode" value="${E(summaryMode)}">
              <div class="option-grid-2">
                <button type="button" class="option-card${summaryMode.startsWith('manual') ? ' selected' : ''}" data-ai-trigger="manual"><span>手动</span></button>
                <button type="button" class="option-card${summaryMode.startsWith('auto') ? ' selected' : ''}" data-ai-trigger="auto"><span>自动</span></button>
              </div>
            </div>

            <details class="advanced-settings" data-advanced="ai"${advancedOpen.has('ai') ? ' open' : ''}>
            <summary>高级设置</summary>
            ${(() => {
              const eff = aiSettingsDraft?.reasoning_effort ?? (ai.reasoning_effort || 'auto');
              const tier = aiSettingsDraft?.service_tier ?? (ai.service_tier || 'default');
              const effOpts = [
                ['auto', '自动'], ['none', '关闭'], ['low', '低'],
                ['medium', '中'], ['high', '高'], ['xhigh', '极高'],
              ];
              return `
                <div class="field-group">
                  <label>思考强度</label>
                  <input type="hidden" name="reasoning_effort" value="${E(eff)}">
                  <div class="option-grid-6">
                    ${effOpts.map(([v, lbl]) => `<button type="button" class="option-card${eff === v ? ' selected' : ''}" data-ai-effort="${v}"><span>${lbl}</span></button>`).join('')}
                  </div>
                </div>
                <div class="field-group">
                  <label>推理速度</label>
                  <input type="hidden" name="service_tier" value="${E(tier)}">
                  <div class="option-grid-2">
                    <button type="button" class="option-card${tier === 'default' ? ' selected' : ''}" data-ai-tier="default"><span>标准</span>${tier === 'default' ? '<span>✓</span>' : ''}</button>
                    <button type="button" class="option-card${tier === 'fast' ? ' selected' : ''}" data-ai-tier="fast"><span>Fast 极速</span>${tier === 'fast' ? '<span>✓</span>' : ''}</button>
                  </div>
                </div>
              `;
            })()}

            <div class="field-group">
              <label>触发范围</label>
              <div class="option-grid-2">
                <button type="button" class="option-card${summaryMode === 'manual_single' ? ' selected' : ''}" data-ai-summary-mode="manual_single"><span>手动单条</span>${summaryMode === 'manual_single' ? '<span>✓</span>' : ''}</button>
                <button type="button" class="option-card${summaryMode === 'manual_batch' ? ' selected' : ''}" data-ai-summary-mode="manual_batch"><span>手动批量</span>${summaryMode === 'manual_batch' ? '<span>✓</span>' : ''}</button>
                <button type="button" class="option-card${summaryMode === 'auto_announcements' ? ' selected' : ''}" data-ai-summary-mode="auto_announcements"><span>自动总结新公告</span>${summaryMode === 'auto_announcements' ? '<span>✓</span>' : ''}</button>
                <button type="button" class="option-card${summaryMode === 'auto_all' ? ' selected' : ''}" data-ai-summary-mode="auto_all"><span>自动总结公告与作业</span>${summaryMode === 'auto_all' ? '<span>✓</span>' : ''}</button>
              </div>
            </div>
            </details>

            ${conn.message ? `<div class="meta">${E(humanError(conn.message))}</div>` : ''}
            ${aiBatch.message ? `<div class="meta">${E(aiBatch.message)}</div>` : ''}

            <div class="row-actions">
              <button type="submit" class="btn btn-primary" ${aiSaveBusy ? 'disabled' : ''}>${aiSaveBusy ? '保存中…' : '保存设置'}</button>
              <button type="button" id="ai-test-btn" class="btn btn-soft" ${aiTestBusy || S?.demo_semester ? 'disabled' : ''}>${aiTestBusy ? '测试中…' : '测试连接'}</button>
              <button type="button" id="ai-batch-run-btn" data-ai-batch-scope="announcements" class="btn btn-soft" ${!ai.enabled || aiBatch.status === 'running' || S?.demo_semester ? 'disabled' : ''}>${aiBatch.status === 'running' ? E(aiBatch.message || '批量处理中…') : '批量总结未读通知'}</button>
            </div>
          </form>
        </section>
      `;
    } else if (tab === 'appearance') {
      paneHtml = `
        <section class="section-card">
          <div class="section-head"><h2>外观模式</h2></div>
          <div class="theme-cards">
            <button type="button" class="theme-card${themeChoice === 'light' ? ' selected' : ''}" data-set-theme="light"><strong>浅色</strong></button>
            <button type="button" class="theme-card${themeChoice === 'dark' ? ' selected' : ''}" data-set-theme="dark"><strong>深色</strong></button>
            <button type="button" class="theme-card${themeChoice === 'system' ? ' selected' : ''}" data-set-theme="system"><strong>跟随系统</strong></button>
          </div>
        </section>

        <section class="section-card">
          <div class="section-head">
            <h2>课程主题色</h2>
          </div>
          <div class="settings-stack">
            ${courses().length ? courses().map((c) => {
              const sc = scopeOf(c);
              const curTone = toneMap.get(sc) || '0';
              const isCustomHex = curTone.startsWith('#');
              return `<div class="tone-picker-row">
                <span class="tone-picker-label"><strong>${E(courseCode(c))}</strong><span class="meta" title="${E(courseFullTitle(c))}">${E(courseFullTitle(c))}</span></span>
                <div class="tone-dots">
                  ${TONE_LABELS.map((lbl, idx) => `<button type="button" class="tone-dot-btn${curTone === String(idx) ? ' selected' : ''}" data-tone="${idx}" data-set-course-tone="${idx}" data-tone-scope="${E(sc)}" title="${E(lbl)}" aria-label="${E(lbl)}"></button>`).join('')}
                  <label class="tone-custom-wrap${isCustomHex ? ' selected' : ''}" ${isCustomHex ? `data-tone="${E(curTone)}"` : ''} title="自定义颜色">
                    +
                    <input type="color" value="${E(isCustomHex ? curTone : '#3b82f6')}" data-custom-course-tone="${E(sc)}" aria-label="自定义课程颜色">
                  </label>
                </div>
              </div>`;
            }).join('') : '<p class="meta">暂无课程</p>'}
          </div>
        </section>
      `;
    } else {
      const pol = upd.policy || 'auto_check';
      const canInplace = Boolean(upd.install_target?.supported);
      paneHtml = `
        <section class="section-card" id="update-section">
          <div class="section-head">
            <h2>软件更新</h2>
            <span class="pill ${upd.available ? 'is-warn' : 'is-good'}">${currentVersion ? `v${E(currentVersion)}` : 'CampusKeep'}</span>
          </div>

          <div class="option-grid-3">
            <button type="button" class="option-card${pol === 'auto_check' ? ' selected' : ''}" data-set-update-policy="auto_check"><span>自动检测提醒</span>${pol === 'auto_check' ? '<span>✓</span>' : ''}</button>
            <button type="button" class="option-card${pol === 'auto_install' ? ' selected' : ''}" data-set-update-policy="auto_install"><span>自动下载新版本</span>${pol === 'auto_install' ? '<span>✓</span>' : ''}</button>
            <button type="button" class="option-card${pol === 'manual' ? ' selected' : ''}" data-set-update-policy="manual"><span>仅手动检查</span>${pol === 'manual' ? '<span>✓</span>' : ''}</button>
          </div>

          ${upd.message ? `<div class="meta">${E(upd.message)}</div>` : ''}
          ${(upd.status === 'downloading' || upd.status === 'verifying') ? `<div class="update-progress-track"><div class="update-progress-fill" data-progress-pct="${Number(upd.progress_percent || 0)}"></div></div>` : ''}

          <div class="row-actions">
            <button type="button" class="btn btn-soft" id="check-update-btn" ${updBusy || S?.demo_semester ? 'disabled' : ''}>${upd.status === 'checking' ? '检查中…' : '检查更新'}</button>
            ${upd.status === 'ready' ? `<button type="button" class="btn btn-primary" id="apply-update-btn">重启更新 (v${E(upd.latest_version || '')})</button>` : ''}
            ${upd.available && upd.status !== 'ready' && canInplace ? `<button type="button" class="btn btn-primary" id="install-update-btn" ${updBusy ? 'disabled' : ''}>更新到 v${E(upd.latest_version || '')}</button>` : ''}
            <button type="button" class="btn btn-soft" data-open-welcome-wizard="0">欢迎与配置引导</button>
            <a class="btn btn-soft" href="${E(safeUrl(upd.release_url) || 'https://github.com/537Lab/campuskeep/releases/latest')}" target="_blank" rel="noopener noreferrer">发行说明 ↗</a>
          </div>
        </section>

        <section class="section-card" id="archive-section">
          <div class="section-head">
            <h2>离线学期档案</h2>
            <button type="button" id="archive-refresh-preview" class="btn btn-xs btn-soft" ${archivePreviewLoading ? 'disabled' : ''}>刷新</button>
          </div>
          ${archivePreviewError ? `<div class="notice-banner is-warn" role="alert"><span>档案预览失败：${E(archivePreviewError)}。请点击“刷新”重试。</span></div>` : ''}
          <div class="archive-stats-grid">
            <div class="archive-stat"><span>课程</span><strong>${stats.courses_count ?? courses().length}</strong></div>
            <div class="archive-stat"><span>本机原件</span><strong>${stats.files_available_count ?? availFiles}</strong></div>
            <div class="archive-stat"><span>未下载</span><strong>${stats.gaps_count ?? Math.max(0, totalFiles - availFiles)}</strong></div>
            <div class="archive-stat"><span>体积</span><strong>${fmtSize(stats.files_available_bytes ?? 0)}</strong></div>
          </div>
          <div class="chip-strip">
            <label class="filter-chip${archiveIncludeFiles ? ' selected' : ''}"><input type="checkbox" id="archive-opt-files" ${archiveIncludeFiles ? 'checked' : ''} hidden>${archiveIncludeFiles ? '✓ ' : ''}课程原件</label>
            <label class="filter-chip${archiveIncludeNotes ? ' selected' : ''}"><input type="checkbox" id="archive-opt-notes" ${archiveIncludeNotes ? 'checked' : ''} hidden>${archiveIncludeNotes ? '✓ ' : ''}个人笔记</label>
            <label class="filter-chip${archiveCreateZip ? ' selected' : ''}"><input type="checkbox" id="archive-opt-zip" ${archiveCreateZip ? 'checked' : ''} hidden>${archiveCreateZip ? '✓ ' : ''}ZIP 打包</label>
          </div>
          <div class="row-actions">
            <button type="button" id="archive-export-btn" class="btn btn-primary" ${archiveExportBusy ? 'disabled' : ''}>${archiveExportBusy ? '打包中…' : '导出离线档案'}</button>
            ${archiveLastResult?.archive_id ? `<button type="button" class="btn btn-soft" data-reveal-archive="${E(archiveLastResult.archive_id)}">在 ${revealAppName()} 中打开</button>` : ''}
          </div>
          ${archiveLastResult ? `<div class="notice-banner is-plan"><span>已导出 ${E(archiveLastResult.archive_id)} · ${archiveLastResult.files_copied ?? 0} 份原件</span></div>` : ''}
        </section>
      `;
    }

    return {
      title: '设置',
      contextBadge: { text: currentVersion ? `v${currentVersion}` : '' },
      html: `
        <div class="settings-layout">
          <nav class="settings-subnav" aria-label="设置分类">
            ${navItems.map((it) => `<button type="button" class="settings-subnav-item${tab === it.id ? ' active' : ''}" data-settings-tab="${it.id}"><span>${E(it.label)}</span>${it.dot ? '<span class="settings-subnav-dot" aria-label="有新版本"></span>' : ''}</button>`).join('')}
          </nav>
          <div class="settings-pane">${paneHtml}</div>
        </div>
      `,
    };
  }

  // ==================== AI 摘要卡片渲染与执行 ====================
  function aiPDFCandidates(item) {
    const all = new Map();
    for (const [files, origin] of [[item.local_files?.entries || [], '作业正文'], [fileEntries(), '课程资料库']]) {
      for (const file of files) {
        if (!file.key || scopeOf(file) !== scopeOf(item) || ![file.name, file.filename].some(name => /\.pdf$/i.test(name))) continue;
        const id = file.file_id && file.version ? JSON.stringify([String(file.file_id), file.version]) : file.key;
        const previous = all.get(id);
        if (previous) {
          if (!previous.origins.includes(origin)) previous.origins.push(origin);
        } else {
          all.set(id, { ...file, linked: origin === '作业正文', origins: [origin] });
        }
      }
    }
    return [...all.values()];
  }

  function aiSources(item) {
    const key = item.source_key || item.key;
    const files = aiPDFCandidates(item);
    const available = files.filter(f => f.status === 'AVAILABLE');
    const picked = aiSelectedPdfs.get(key) || new Set();
    if (!aiSelectedPdfs.has(key)) {
      const text = String(item.work_entry?.original_text || item.text || '').trim();
      const first = available.find(f => f.linked && (!f.size || Number(f.size) <= 10 * 1024 * 1024));
      if (text.length < 120 && first) picked.add(first.key);
      aiSelectedPdfs.set(key, picked);
    }
    for (const id of picked) {
      if (!available.some(f => f.key === id)) picked.delete(id);
    }
    if (!files.length) return '';
    const selected = available.filter(f => picked.has(f.key)).map(f => f.name || f.filename);
    return `<details class="ai-pdfs" ${picked.size ? 'open' : ''}>
      <summary>${picked.size ? '附读 ' + E(selected.join('、')) : '仅正文 · 选择同课 PDF'}</summary>
      <p class="meta">最多选 4 份，合计 60 页。发送前可预览原文。</p>
      <div class="ai-pdf-list">${files.map(f => {
        const status = f.status === 'AVAILABLE' ? '' : f.status === 'MISSING_LOCAL' ? '缓存文件已丢失' : '当前不可读取';
        const label = [f.course || f.scope, f.folder_path, f.file_id && '文件编号 ' + f.file_id,
          '关联：' + f.origins.join('、'), status].filter(Boolean).join(' · ');
        return `<label><input type="checkbox" data-ai-pdf="${E(key)}" value="${E(f.key)}"
          ${picked.has(f.key) ? 'checked' : ''} ${status || aiBusyKey === key ? 'disabled' : ''}>
          <span>${E(f.name || f.filename)}<small class="meta">${E(label)}</small></span></label>`;
      }).join('')}</div>
    </details>`;
  }

  function aiCopyText(item) {
    const summary = item.ai_summary;
    const title = summary.simulation || summary.provider === 'mock' ? 'Mock 演示 · 本机模拟' : 'AI 辅助整理 · 请核对原文';
    if (summary.edited_text) return [title, '我的整理稿', summary.edited_text].join('\n\n');
    const lines = [title];
    for (const [field, rows] of Object.entries(summary.result)) {
      for (const row of rows) {
        if (field === 'uncertain') lines.push('待确认 · ' + row);
        else lines.push(row.text + '\n' + (row.evidence_label || row.source || '原文') + ' · ' + row.quote);
      }
    }
    return lines.join('\n\n');
  }

  function renderAiPanelHtml(item, kind, contentsOnly = false) {
    const sourceKey = item.source_key || item.key;
    const supported = /^course_[1-9][0-9]*\/(?:assignments|announcements)\/[1-9][0-9]*$/.test(String(sourceKey));
    if (!supported) return '';

    const aiCfg = S?.ai_settings || {};
    const summary = item.ai_summary || {};
    const busy = aiBusyKey === sourceKey;
    const sectionLabels = kind === 'task'
      ? [['translation', '全文中文译文'], ['summary', '中文摘要'], ['deliverables', '需提交内容'], ['constraints', '限制与格式'], ['steps', '执行步骤'], ['submission', '提交方式']]
      : [['translation', '全文中文译文'], ['summary', '中文核心摘要'], ['actions', '需要做的事'], ['dates', '关键日期'], ['materials', '关联材料']];
    const aiRealOn = Boolean(aiCfg.enabled && aiCfg.provider !== 'mock');
    const once = aiOnceOverrides.get(sourceKey) || {};
    const defContentMode = (aiCfg.enable_summary !== false && aiCfg.enable_translate !== false)
      ? 'both' : (aiCfg.enable_translate !== false ? 'translate' : 'summary');
    const curContentMode = once.content_mode || defContentMode;
    const curModel = once.model || '';
    const curEffort = once.reasoning_effort || (aiCfg.reasoning_effort || 'auto');
    const curTier = once.service_tier || (aiCfg.service_tier || 'default');
    const runBtnLabel = curContentMode === 'both' ? '一键总结 + 翻译' : (curContentMode === 'translate' ? '一键仅翻译' : '一键仅总结');
    const oauthMeta = aiCfg.oauth?.providers?.[aiCfg.provider];
    const availModels = (oauthMeta?.models?.length ? oauthMeta.models : (aiCfg.connection?.models || [])).slice(0, 20);
    const optsOpen = aiOnceOpenKey === sourceKey;
    const hasCustomOnce = Boolean(once.content_mode || once.model || once.reasoning_effort || once.service_tier);

    let bodyHtml = '';
    if (summary.status === 'ready' && summary.result) {
      bodyHtml = sectionLabels.map(([sec, lbl]) => {
        const rows = summary.result[sec] || [];
        if (!rows.length) return '';
        return `<div class="ai-section">
          <h4>${lbl}</h4>
          <ul>${rows.map((r) => `<li>${E(r.text)}<span class="ai-quote">${E(r.evidence_label || r.source || '原文')} · ${E(r.quote)}</span></li>`).join('')}</ul>
        </div>`;
      }).join('');
      if (summary.result.uncertain?.length) {
        bodyHtml += `<div class="meta">${E(summary.result.uncertain.join(' · '))}</div>`;
      }
      if (summary.refresh_error) {
        bodyHtml = `<p class="meta">重新生成失败，保留上次结果。 ${E(humanError(summary.refresh_error))}</p>` + bodyHtml;
      }
      if (summary.simulation || summary.provider === 'mock') {
        bodyHtml = '<strong>Mock 演示 · 本机模拟</strong>' + bodyHtml;
      }
    } else if (summary.status === 'failed') {
      bodyHtml = `<div class="meta">上次整理未完成：${E(humanError(summary.error || 'ai_generation_failed'))}</div>`;
    } else if (!aiRealOn) {
      bodyHtml = `<div class="row-actions">
        ${S?.demo_semester ? '<span class="meta">演示模式下不调用外部 AI</span>' : `<a href="#settings?tab=ai" class="btn btn-xs btn-soft" data-close-drawer>配置大模型 API 开启总结 / 翻译</a>`}
      </div>`;
    }

    const pdfSelectorHtml = kind === 'task' && aiRealOn && !S?.demo_semester ? aiSources(item) : '';

    const oncePanelHtml = (optsOpen && aiRealOn && !S?.demo_semester) ? `
      <div class="ai-opts-panel" data-ai-once-panel="${E(sourceKey)}">
        <div class="ai-opts-row">
          <span class="ai-opts-label">本次内容</span>
          ${[['both', '总结 + 翻译'], ['summary', '仅总结'], ['translate', '仅翻译']].map(([val, lbl]) =>
            `<button type="button" class="filter-chip${curContentMode === val ? ' selected' : ''}" data-ai-once-key="${E(sourceKey)}" data-ai-once-field="content_mode" data-ai-once-val="${val}">${lbl}</button>`
          ).join('')}
        </div>
        <div class="ai-opts-row">
          <span class="ai-opts-label">模型</span>
          <select class="ai-opt-select" data-ai-once-select="${E(sourceKey)}" data-ai-once-field="model">
            <option value="">默认（${E(aiCfg.model || '自动')}）</option>
            ${availModels.map((m) => `<option value="${E(m)}"${curModel === m ? ' selected' : ''}>${E(m)}</option>`).join('')}
          </select>
          <select class="ai-opt-select" data-ai-once-select="${E(sourceKey)}" data-ai-once-field="reasoning_effort">
            ${[['auto', '思考：自动'], ['none', '思考：关闭'], ['low', '思考：低'], ['medium', '思考：中'], ['high', '思考：高'], ['xhigh', '思考：极高']].map(([v, l]) =>
              `<option value="${v}"${curEffort === v ? ' selected' : ''}>${l}</option>`
            ).join('')}
          </select>
          <button type="button" class="filter-chip${curTier === 'fast' ? ' selected' : ''}" data-ai-once-key="${E(sourceKey)}" data-ai-once-field="service_tier" data-ai-once-val="${curTier === 'fast' ? 'default' : 'fast'}">Fast 极速</button>
        </div>
      </div>
    ` : '';

    const contents = `
      <div class="ai-panel-head">
        <div class="row-actions">
          <strong>AI 总结与翻译</strong>
          ${summary.status === 'ready' && summary.model ? `<span class="meta">${E(summary.model)}</span>` : ''}
        </div>
        <div class="row-actions">
          ${aiRealOn && !S?.demo_semester ? `<button type="button" class="btn btn-xs ${optsOpen || hasCustomOnce ? 'btn-soft is-active' : 'btn-ghost'}" data-toggle-ai-opts="${E(sourceKey)}" title="本次调用参数">本次选项</button>` : ''}
          ${aiRealOn && !S?.demo_semester ? `<button type="button" class="btn btn-xs btn-ai" data-run-ai="${E(sourceKey)}" data-ai-retry="${summary.status === 'ready' || summary.status === 'failed' || hasCustomOnce ? 'true' : 'false'}" ${busy ? 'disabled' : ''}>${busy ? '处理中…' : (summary.status === 'ready' && !hasCustomOnce ? '重新生成' : runBtnLabel)}</button>` : ''}
          ${summary.status === 'ready' && summary.result ? `<button type="button" class="btn btn-xs btn-soft" data-copy-text="${E(aiCopyText(item))}">${summary.edited_text ? '复制整理稿' : '复制含出处的结果'}</button>` : ''}
          ${summary.status === 'ready' && !S?.demo_semester ? `<button type="button" class="btn btn-xs btn-ghost" data-clear-ai="${E(sourceKey)}">清除</button>` : ''}
        </div>
      </div>
      ${oncePanelHtml}
      ${pdfSelectorHtml}
      ${bodyHtml}`;
    return contentsOnly ? contents : `<section class="ai-panel" aria-label="AI 总结与翻译">${contents}</section>`;
  }

  async function runAiSummarize(sourceKey, retry = false) {
    if (aiBusyKey) return;
    const requestingDrawer = drawer?.key;
    aiBusyKey = sourceKey;
    renderDrawer();
    try {
      const pdfs = Array.from(aiSelectedPdfs.get(sourceKey) || [], key => ({ key }));
      const once = aiOnceOverrides.get(sourceKey) || {};
      const override = {};
      if (once.model) override.model = once.model;
      if (once.reasoning_effort) override.reasoning_effort = once.reasoning_effort;
      if (once.service_tier) override.service_tier = once.service_tier;
      if (once.content_mode) {
        override.enable_summary = once.content_mode === 'both' || once.content_mode === 'summary';
        override.enable_translate = once.content_mode === 'both' || once.content_mode === 'translate';
      }
      const hasOv = Object.keys(override).length > 0;
      const prev = await api({ action: 'ai_preview', key: sourceKey, pdfs, ...(hasOv ? { override } : {}) });
      const previewId = prev?.ai_preview?.id;
      if (!previewId) throw Error('ai_preview_expired');
      if (pdfs.length) {
        const preview = prev.ai_preview;
        if (drawer?.key !== requestingDrawer || $('#modal').open) return;
        const modal = showModalHtml('确认附读内容', `
          <p>将正文与以下 PDF 提取文字发送给 ${E(preview.model)} · ${E(preview.base_url)}</p>
          <details><summary>Canvas 正文</summary><p class="ai-source-text">${E(preview.canvas_body)}</p></details>
          ${preview.documents.map(doc => `<details>
            <summary>${E(doc.name)} · 第 ${doc.start}–${doc.end} 页，共 ${doc.total_pages} 页</summary>
            ${doc.pages.map(page => `<p class="ai-source-text">第 ${page.page} 页\n${E(page.text || '未提取到文字')}</p>`).join('')}
          </details>`).join('')}
          <div class="row-actions">
            <button type="button" class="btn btn-ghost" data-close-modal>取消</button>
            <button type="button" class="btn btn-primary" id="ai-confirm-pdfs">确认发送</button>
          </div>`);
        const confirmed = await new Promise(resolve => {
          let settled = false;
          const finish = (val) => {
            if (settled) return;
            settled = true;
            modal.removeEventListener('close', onClose);
            resolve(val);
          };
          const onClose = () => finish(false);
          activeModalDispose = onClose;
          modal.addEventListener('close', onClose, { once: true });
          $('#ai-confirm-pdfs').addEventListener('click', () => {
            finish(true);
            closeModal();
          }, { once: true });
        });
        if (!confirmed) return;
      }
      const res = await api({ action: 'ai_summarize', key: sourceKey, consent: true, preview_id: previewId, pdfs, retry: Boolean(retry || hasOv), ...(hasOv ? { override } : {}) });
      await confirmLocalMutation();
      await refresh();
      toast(res?.ok ? 'AI 整理已完成' : humanError(res?.ai_summary?.refresh_error || res?.ai_summary?.error || 'ai_generation_failed'));
    } catch (err) {
      toast(humanError(err));
    } finally {
      aiBusyKey = '';
      renderDrawer();
    }
  }

  // ==================== 右侧详情抽屉 ====================
  function drawerFocusStops(panel) {
    return [...panel.querySelectorAll('a[href],button,input,select,textarea,summary,[tabindex]')].filter((node) => {
      if (Number(node.getAttribute('tabindex') || 0) < 0 || node.getAttribute('type') === 'hidden') return false;
      for (let parent = node; parent && parent !== panel.parentElement; parent = parent.parentElement) {
        if (parent.hasAttribute('hidden') || parent.hasAttribute('inert') || parent.hasAttribute('disabled')) return false;
        if (parent.tagName === 'DETAILS' && !parent.open) {
          const summary = [...parent.children].find(child => child.tagName === 'SUMMARY');
          if (node !== parent && !summary?.contains(node)) return false;
        }
        if (typeof getComputedStyle === 'function') {
          const style = getComputedStyle(parent);
          if (style.display === 'none' || style.visibility === 'hidden') return false;
        }
      }
      return typeof node.getClientRects !== 'function' || node.getClientRects().length > 0;
    });
  }

  function renderDrawer() {
    const layer = $('#drawer-layer');
    if (!layer) return;
    if (!drawer) {
      layer.innerHTML = '';
      const trigger = drawerTrigger;
      drawerTrigger = null;
      const current = trigger?.isConnected ? trigger : [...document.querySelectorAll('[data-task],[data-news]')]
        .find(node => trigger?.dataset.task ? node.dataset.task === trigger.dataset.task
          : trigger?.dataset.news && node.dataset.news === trigger.dataset.news);
      current?.focus({ preventScroll: true });
      return;
    }

    if (drawer.kind === 'task') {
      const t = tasks().find((x) => x.key === drawer.key);
      // AI 选项和异步结果只更新自己的区域，保留编辑节点、输入法状态和保存队列。
      if (draftState?.dirty && $('#task-edit')?.dataset.key === drawer.key) {
        const panel = $('#drawer-layer .ai-panel');
        if (t && panel) panel.innerHTML = renderAiPanelHtml(t, 'task', true);
        return;
      }
      if (!t) { drawer = null; layer.innerHTML = ''; return; }
      const info = classifyTask(t);
      const tone = toneFor(t);
      const { notices: refNotices, files } = taskAttachments(t);
      const combinedAtts = [...files.values()];
      const related = matchRelatedCourseFiles(t, files);
      const isDirty = draftState?.key === t.key && draftState.dirty;
      const grade = visibleGrade(t);

      layer.innerHTML = `<div class="drawer" role="dialog" aria-modal="true" aria-label="${E(t.title)}" data-tone="${tone}">
        <div class="drawer-top">
          <button type="button" class="btn btn-sm btn-soft" data-close-drawer>← 返回</button>
          <span class="course-badge" data-tone="${tone}">${E(courseCode(t))}</span>
        </div>

        <div class="drawer-header-block">
          <h2>${E(t.title)}</h2>
          <div class="row-actions">
            <span class="pill ${info.pillCls}">${E(info.pillText)}</span>
            ${info.sourcePillText ? `<span class="pill ${info.sourcePillCls}">${E(info.sourcePillText)}</span>` : ''}
            ${grade ? `<span class="pill ${grade.current ? 'is-good' : ''}">${E(grade.text)}</span>` : ''}
            ${safeLink(t.source, 'Canvas 原页')}
          </div>
        </div>

        <div class="drawer-body">
          ${(() => {
            const unlockMs = ts(t.source_unlock_at ?? t.unlock_at);
            const lockMs = ts(t.source_lock_at ?? t.lock_at);
            const isManual = t.kind === 'manual';
            const dateLabel = isManual ? '个人目标时间' : (info.needsVerification || t.deadline_authoritative === false ? '记录截止时间' : 'Due（官方截止）');
            const date = info.recordedDueMs ?? info.dueMs;
            const dateValue = date !== null ? fmtFullDate(date) : taskDateText(t, info);
            return `<div class="facts-grid">
              <div class="fact-box">
                <span>${dateLabel}</span>
                <strong>${E(dateValue)}</strong>
              </div>
              <div class="fact-box">
                <span>${isManual ? '处理状态' : '提交状态'}</span>
                <strong>${E(info.sourcePillText ? `${info.sourcePillText}（${info.pillText}）` : info.pillText)}</strong>
              </div>
              ${!isManual && unlockMs !== null ? `<div class="fact-box">
                <span>Available from（开放提交）</span>
                <strong>${E(fmtFullDate(unlockMs))}</strong>
              </div>` : ''}
              ${!isManual && lockMs !== null ? `<div class="fact-box">
                <span>Available until（通道关闭）</span>
                <strong>${E(fmtFullDate(lockMs))}</strong>
              </div>` : ''}
            </div>`;
          })()}

          ${renderSubmissionGuard(t)}
          ${renderAiPanelHtml(t, 'task')}

          ${refNotices.length ? `<div class="section-block">
            <div class="section-head"><h2>关联公告 (${refNotices.length})</h2></div>
            <div class="stack-list">
              ${refNotices.map((n) => {
                const nInfo = analyzeNews(n);
                return `<article class="news-card" data-tone="${tone}">
                  <button type="button" class="news-card-btn" data-news="${E(n.key)}">
                    <div class="news-head-line">
                      <span class="pill ${nInfo.tagCls}">${E(nInfo.tag)}</span>
                      <span class="news-title">${E(n.title)}</span>
                    </div>
                    ${nInfo.digest ? `<div class="news-digest">${E(nInfo.digest)}</div>` : ''}
                  </button>
                </article>`;
              }).join('')}
            </div>
          </div>` : ''}

          ${combinedAtts.length ? `<div class="section-block">
            <div class="section-head"><h2>Canvas 附件 (${combinedAtts.length})</h2></div>
            <div class="files-list">${combinedAtts.map(renderFileRowHtml).join('')}</div>
          </div>` : ''}

          ${related.files.length ? `<div class="section-block">
            <div class="section-head">
              <h2>课程目录匹配的相关资料 (${related.files.length})</h2>
              ${related.assignmentFolderKey ? `<button type="button" class="btn btn-xs btn-soft" data-jump-course-folder="${E(scopeOf(t))}" data-jump-folder-key="${E(related.assignmentFolderKey)}">打开 ${E(related.assignmentFolderName)} →</button>` : ''}
            </div>
            <div class="files-list">${related.files.map(renderFileRowHtml).join('')}</div>
          </div>` : (related.assignmentFolderKey ? `<div class="row-actions">
            <button type="button" class="btn btn-sm btn-soft" data-jump-course-folder="${E(scopeOf(t))}" data-jump-folder-key="${E(related.assignmentFolderKey)}">前往课程「${E(related.assignmentFolderName)}」目录 →</button>
          </div>` : (scopeOf(t) ? `<div class="row-actions">
            <button type="button" class="btn btn-sm btn-soft" data-jump-course-folder="${E(scopeOf(t))}" data-jump-folder-key="">浏览本课资料目录 →</button>
          </div>` : ''))}

          <div class="section-block">
            <div class="section-head"><h2>作业要求</h2></div>
            <div class="requirement-box">${E((t.work_entry?.original_text || t.text || '').trim() || '暂无正文要求。')}</div>
          </div>

          <form id="task-edit" class="task-edit-layout" data-key="${E(t.key)}" data-dirty="${isDirty ? 'true' : 'false'}">
            <section class="section-card drawer-task-actions" aria-label="任务操作">
              <div class="section-head"><h2>任务操作</h2></div>
              <div class="row-actions">
                <button type="button" class="btn btn-soft" data-complete="${E(t.key)}">${t.status === 'done' ? '恢复待交' : '标为已处理'}</button>
                <button type="button" class="btn btn-ghost" data-add-task-cal="${E(t.key)}">${isWindowsPlatform() ? '加入系统日历' : '加入 Apple 日历'}</button>
              </div>
            </section>
            <section class="section-card" aria-label="个人备注">
            <div class="section-head">
              <h2>个人备注</h2>
              <span id="save-state" class="save-badge${isDirty ? ' is-dirty' : ''}">${isDirty ? '未保存' : '已保存'}</span>
            </div>
            <input type="hidden" name="status" value="${E(t.status || 'todo')}">
            <div class="field-group">
              <label for="personal-due-input">${t.kind === 'manual' ? '个人目标 / 提醒时间（可选）' : '个人提醒时间（可选）'}</label>
              <input id="personal-due-input" class="field-input" type="datetime-local" name="personal_due" aria-describedby="personal-due-hint" value="${E(fmtDateInputValue(ts(personalDueOf(t))))}">
              <small id="personal-due-hint" class="meta">${t.kind === 'manual' ? '与上方个人目标时间为同一设置；保存后用于本地提醒弹窗，需开启应用通知。' : '保存后用于本地提醒弹窗，需开启应用通知；不改变 Canvas 来源日期。'}</small>
            </div>
            <div class="field-group">
              <label for="personal-note-input">笔记</label>
              <textarea id="personal-note-input" class="field-textarea" name="note" placeholder="记录思路、注意事项…">${E(t.note || '')}</textarea>
            </div>
            <div class="row-actions">
              <button type="submit" class="btn btn-primary">保存笔记</button>
            </div>
            </section>
          </form>
        </div>
      </div>`;
      const form = $('#task-edit');
      form.baseline = taskEditFields(t);
      form.initialValues = { note: form.elements.note.value, personal_due: form.elements.personal_due.value };
    } else if (drawer.kind === 'news') {
      const n = activities().find((x) => x.key === drawer.key);
      if (!n) { drawer = null; layer.innerHTML = ''; return; }
      const tone = toneFor(n);
      const info = analyzeNews(n);
      const atts = attachmentsFor(n);

      layer.innerHTML = `<div class="drawer" role="dialog" aria-modal="true" aria-label="${E(n.title)}" data-tone="${tone}">
        <div class="drawer-top">
          <button type="button" class="btn btn-sm btn-soft" data-close-drawer>← 返回</button>
          <span class="course-badge" data-tone="${tone}">${E(courseCode(n))}</span>
        </div>

        <div class="drawer-header-block">
          <h2>${E(n.title)}</h2>
          <div class="row-actions">
            <span class="pill ${info.tagCls}">${E(info.tag)}</span>
            <span class="meta">${fmtFullDate(n.activity_time || n.published_at)}</span>
            ${info.dueChange ? `<span class="diff-chip"><s>${fmtFullDate(info.dueChange.date_before)}</s> → ${fmtFullDate(info.dueChange.date_after)}</span>` : ''}
          </div>
        </div>

        <div class="drawer-body">
          <div class="row-actions">
            ${safeLink(n.source, 'Canvas 原页')}
            <button type="button" class="btn btn-sm btn-soft" data-read="${E(n.key)}">${n.read ? '标为未读' : '标为已读'}</button>
          </div>

          ${renderAiPanelHtml(n, 'news')}

          ${atts.length ? `<div class="section-block">
            <div class="section-head"><h2>关联附件 (${atts.length})</h2></div>
            <div class="files-list">${atts.map(renderFileRowHtml).join('')}</div>
          </div>` : ''}

          <div class="section-block">
            <div class="section-head"><h2>原文</h2></div>
            <div class="requirement-box">${E((n.text || n.work_entry?.original_text || '').trim() || '暂无正文。')}</div>
          </div>
        </div>
      </div>`;
    }
    applyCustomVisualProps(layer);
  }

  // ==================== 周课表页面 ====================
  const WEEK_MS = 7 * 86400000;
  // iso 是按首节投影推算的周次锚点。跨时区系列的实际日期可能落在相邻周。
  function timetableMeets(item, iso) {
    if (!item.start_date) return true;
    return iso >= item.start_date && (!item.end_date || iso <= item.end_date)
      && (Date.parse(iso) - Date.parse(item.start_date)) % ((item.interval_weeks || 1) * WEEK_MS) === 0
      && !item.excluded_dates?.includes(iso);
  }

  function timetableInstant(item, iso) {
    const wall = Date.parse(item.source_start + 'Z') + Date.parse(iso) - Date.parse(item.start_date);
    const clock = new Intl.DateTimeFormat('en-GB', {
      timeZone: item.tzid, hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric',
      hour: 'numeric', minute: 'numeric', second: 'numeric',
    });
    const offset = ms => {
      const p = Object.fromEntries(clock.formatToParts(ms).map(x => [x.type, Number(x.value)]));
      return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - ms;
    };
    // 与 ZoneInfo 的 fold=0 一致，重叠时取第一次，跳时缺口沿用切换前偏移。
    const before = offset(wall - 86400000);
    const start = wall - before;
    const actual = offset(start);
    if (actual === before) return start;
    const corrected = wall - actual;
    return offset(corrected) === actual ? corrected : start;
  }

  function canvasEventRange(ev) {
    const start = Date.parse(ev.start_at);
    const end = Date.parse(ev.end_at);
    // 结束时刻不占下一天；未提供时长的事件只占开始时刻。
    return { start, end, last: end > start ? end - 1 : start };
  }

  function nearestTimetableWeekOffset() {
    // 以本地日历日期计算周数，避免夏令时改变一周的实际时长。
    const today = new Date();
    const monday = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate() - (today.getDay() + 6) % 7);
    const weeks = [];
    const weekOf = (date) => Math.floor((Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) - monday) / WEEK_MS);
    for (const ev of S.timetable.canvas_events || []) {
      const { start, last } = canvasEventRange(ev);
      if (!Number.isFinite(start)) continue;
      const firstWeek = weekOf(new Date(start));
      weeks.push(firstWeek >= 0 ? firstWeek : Math.min(0, weekOf(new Date(last))));
    }
    for (const item of S.timetable.entries || []) {
      if (!item.start_date) return 0;
      const first = Math.floor((Date.parse(item.start_date) - monday) / WEEK_MS);
      const step = item.interval_weeks || 1;
      const last = item.end_date ? Math.floor((Date.parse(item.end_date) - monday) / WEEK_MS) : Infinity;
      // 已知的首末周都属于这个系列，只向两侧跳过停课日期。
      const before = first + Math.floor((Math.min(0, last) - first) / step) * step;
      for (const direction of [-1, 1]) {
        let week = direction < 0 ? before : Math.max(first, before + step);
        while (week >= first && week <= last) {
          const date = new Date(Date.parse(item.start_date) + (week - first) * WEEK_MS);
          const iso = date.toISOString().slice(0, 10);
          if (timetableMeets(item, iso)) {
            weeks.push(item.tzid ? weekOf(new Date(timetableInstant(item, iso))) : week);
            break;
          }
          week += direction * step;
        }
      }
    }
    return weeks.length ? weeks.reduce((a, b) => Math.abs(a) <= Math.abs(b) ? a : b) : null;
  }

  function renderTimetablePage() {
    const tt = S?.timetable || { entries: [], canvas_events: [] };
    const entries = Array.isArray(tt.entries) ? tt.entries : [];
    const canvasEvents = Array.isArray(tt.canvas_events) ? tt.canvas_events : [];

    // 计算当前显示周的周一到周日日期
    const today = new Date();
    const todayIso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
    const dow = today.getDay() === 0 ? 7 : today.getDay();
    const monday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - (dow - 1) + ttWeekOffset * 7);
    const weekDays = Array.from({ length: 7 }, (_, i) => {
      const d = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i);
      const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
      return {
        startMs: d.getTime(),
        endMs: new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + i + 1).getTime(),
        label: ['周一', '周二', '周三', '周四', '周五', '周六', '周日'][i],
        shortDate: `${d.getMonth() + 1}/${d.getDate()}`,
        iso,
        isToday: iso === todayIso,
        blocks: [],
        outside: [],
      };
    });
    const rangeLabel = `${weekDays[0].shortDate} – ${weekDays[6].shortDate}`;

    const START_HOUR = 8;
    const END_HOUR = 22;
    const HOUR_PX = 52;
    const parseMin = (hhmm) => {
      const [h, m] = String(hhmm || '09:00').split(':').map(Number);
      return (Number.isFinite(h) ? h : 9) * 60 + (Number.isFinite(m) ? m : 0);
    };

    const tones = courseToneMap();
    const addBlock = (item, kind, day, startTime, endTime) => {
      const sMin = parseMin(startTime);
      const eMin = endTime ? parseMin(endTime) : sMin;
      const top = Math.round((sMin - START_HOUR * 60) / 60 * HOUR_PX);
      const height = Math.max(50, Math.round((eMin - sMin) / 60 * HOUR_PX) - 2);
      const target = item.all_day || top < 0 || eMin > END_HOUR * 60 || top + height > (END_HOUR - START_HOUR) * HOUR_PX
        ? day.outside : day.blocks;
      target.push({
        kind,
        id: item.id,
        title: item.title,
        time: item.all_day ? '全天' : endTime ? `${startTime}–${endTime}` : startTime,
        location: item.location || '',
        course_scope: item.course_scope || '',
        tone: tones.get(item.course_scope) || (kind === 'canvas' ? '4' : '0'),
        top,
        height,
      });
    };
    let weekCount = 0;
    // 跨日事件只在本周的各个本地日期内分段，周计数仍按原事件计算。
    const addRange = (item, kind, { start, end, last }) => {
      if (!(start < weekDays[6].endMs && last >= weekDays[0].startMs)) return;
      weekCount++;
      for (const day of weekDays) {
        if (start >= day.endMs || last < day.startMs) continue;
        const startTime = start < day.startMs ? '00:00' : fmtDateInputValue(start).slice(-5);
        const endTime = end >= day.endMs ? '24:00' : end > start ? fmtDateInputValue(end).slice(-5) : '';
        addBlock(item, kind, day, startTime, endTime);
      }
    };
    for (const item of entries) {
      const day = weekDays[item.weekday - 1];
      if (!day) continue;
      if (item.tzid) {
        for (const shift of [-WEEK_MS, 0, WEEK_MS]) {
          const iso = new Date(Date.parse(day.iso) + shift).toISOString().slice(0, 10);
          if (!timetableMeets(item, iso)) continue;
          const start = timetableInstant(item, iso);
          const end = start + item.duration_seconds * 1000;
          addRange(item, 'entry', { start, end, last: end - 1 });
        }
      } else if (timetableMeets(item, day.iso)) {
        addBlock(item, 'entry', day, item.start_time, item.end_time);
        weekCount++;
      }
    }
    for (const ev of canvasEvents) addRange(ev, 'canvas', canvasEventRange(ev));

    const renderBlock = (b, day, outside) => {
      const action = b.kind === 'entry' ? `data-tt-edit="${E(b.id)}"` : b.course_scope ? `data-go="course?id=${encodeURIComponent(b.course_scope)}"` : '';
      const tag = action ? 'button' : 'div';
      const label = [day.label, day.shortDate, b.time, b.title, b.location].filter(Boolean).join(' · ');
      // 6 行文字和上下边距共 92px，足够显示三行地点。
      const layout = outside ? 'class="tt-allday-chip"' :
        `class="tt-block${b.height >= 92 ? ' is-long' : ''}" data-tt-top="${b.top}" data-tt-height="${b.height}"`;
      const content = outside ? `${E(b.time)} · ${E(b.title)}` :
        `<span class="tt-block-title">${E(b.title)}</span><span class="tt-block-meta">${E(b.time)}</span>`;
      return `<${tag} ${layout} data-tone="${E(b.tone)}" ${action ? `type="button" ${action}` : 'tabindex="0"'} aria-label="${E(label)}">
        ${content}${b.location ? `<span class="tt-room">${E(b.location)}</span>` : ''}
      </${tag}>`;
    };
    const renderDay = (day) => {
      // 按卡片实际高度复用空列，短课也不会遮住下一节。
      const lanes = [];
      for (const block of day.blocks.sort((a, b) => a.top - b.top)) {
        const lane = lanes.find(items => items.at(-1).top + items.at(-1).height <= block.top);
        if (lane) lane.push(block);
        else lanes.push([block]);
      }
      return `<div class="tt-day-col${day.isToday ? ' is-today' : ''}">
        ${lanes.map(items => `<div class="tt-lane">${items.map(b => renderBlock(b, day, false)).join('')}</div>`).join('')}
      </div>`;
    };
    const hours = Array.from({ length: END_HOUR - START_HOUR + 1 }, (_, i) => START_HOUR + i);
    const totalCount = entries.length + canvasEvents.length;
    const nearestWeek = weekCount === 0 && totalCount ? nearestTimetableWeekOffset() : null;
    const sync = S.desktop_sync;
    const warnings = new Set((sync?.course_scope || []).map(id => sync.course_results?.[id]?.calendar_warning).filter(Boolean));

    return {
      title: '课表',
      contextBadge: weekCount ? { text: `${weekCount} 项日程` } : null,
      actionsHtml: `
        <button type="button" class="btn btn-soft btn-sm" id="tt-import-ics-btn">导入 .ics</button>
        <button type="button" class="btn btn-primary btn-sm" id="tt-add-btn">+ 添加课程</button>
      `,
      html: `
        <div class="tt-toolbar">
          <div class="tt-week-nav">
            <button type="button" class="btn btn-xs btn-soft" data-tt-week="-1">‹ 上周</button>
            <span class="tt-week-label" aria-live="polite">${E(rangeLabel)}${ttWeekOffset === 0 ? ' · 本周' : ''}</span>
            <button type="button" class="btn btn-xs btn-soft" data-tt-week="1">下周 ›</button>
            ${ttWeekOffset !== 0 ? '<button type="button" class="btn btn-xs btn-ghost" data-tt-week="0">回本周</button>' : ''}
          </div>
          ${canvasEvents.length ? `<span class="meta">已同步 ${canvasEvents.length} 条 Canvas 日程</span>` : ''}
        </div>

        ${warnings.size ? `<div class="notice-banner is-warn" role="status">${E([...warnings].join(' '))}</div>` : ''}
        ${totalCount === 0 ? `
          <div class="tt-empty-hint">
            <span>导入学校教务 .ics 课表，或手动添加每周上课时间</span>
            <div class="row-actions">
              <button type="button" class="btn btn-xs btn-primary" id="tt-import-ics-inline">导入 .ics 课表</button>
              <button type="button" class="btn btn-xs btn-soft" id="tt-add-inline">手动添加</button>
            </div>
          </div>
        ` : ''}

        ${weekCount === 0 && totalCount ? `
          <div class="tt-empty-hint">
            <span>${ttWeekOffset ? '该周' : '本周'}暂无日程</span>
            ${nearestWeek !== null ? '<button type="button" class="btn btn-xs btn-soft" id="tt-nearest-week">跳到最近有日程的一周</button>' : ''}
          </div>
        ` : ''}

        <div class="tt-board" role="region" aria-label="每周时间网格" tabindex="0">
          <div class="tt-head-row">
            <div class="tt-head-cell"></div>
            ${weekDays.map((d) => `<div class="tt-head-cell${d.isToday ? ' is-today' : ''}"><strong>${d.label}</strong><span>${d.shortDate}</span></div>`).join('')}
          </div>
          ${weekDays.some(day => day.outside.length) ? `
            <div class="tt-allday-row tt-head-row">
              <div class="tt-head-cell">全天<br>早晚</div>
              ${weekDays.map(day => `<div class="tt-allday-cell">
                ${day.outside.map(b => renderBlock(b, day, true)).join('')}
              </div>`).join('')}
            </div>
          ` : ''}
          <div class="tt-body">
            <div class="tt-axis">
              ${hours.slice(0, -1).map((h, idx) => `<div class="tt-hour-label" data-tt-top="${idx * HOUR_PX}" data-tt-height="16">${String(h).padStart(2, '0')}:00</div>`).join('')}
            </div>
            ${weekDays.map(renderDay).join('')}
          </div>
        </div>
      `,
    };
  }

  function openTimetableEditModal(entry = null) {
    const isEdit = Boolean(entry?.id);
    const curScope = entry?.course_scope || '';
    const wd = Number(entry?.weekday || 1);
    showModalHtml(isEdit ? '编辑课程安排' : '添加课程安排', `
      <form id="tt-entry-form" class="settings-stack">
        <input type="hidden" name="entry_id" value="${E(entry?.id || '')}">
        <div class="field-group">
          <label for="tt-course-scope">关联课程（自动同步主题色）</label>
          <select id="tt-course-scope" name="course_scope" class="field-input">
            <option value="">不关联 / 自定义</option>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<option value="${E(sc)}"${curScope === sc ? ' selected' : ''}>${E(courseCode(c))} · ${E(courseFullTitle(c))}</option>`;
            }).join('')}
          </select>
        </div>
        <div class="field-group">
          <label for="tt-title">课程名称</label>
          <input id="tt-title" name="title" class="field-input" required value="${E(entry?.title || '')}" placeholder="例如 CS5187 Lecture">
        </div>
        <div class="form-grid-2">
          <div class="field-group">
            <label for="tt-weekday">星期</label>
            <select id="tt-weekday" name="weekday" class="field-input">
              ${['周一', '周二', '周三', '周四', '周五', '周六', '周日'].map((lbl, idx) =>
                `<option value="${idx + 1}"${wd === idx + 1 ? ' selected' : ''}>${lbl}</option>`
              ).join('')}
            </select>
          </div>
          <div class="field-group">
            <label for="tt-location">教室 / 地点</label>
            <input id="tt-location" name="location" class="field-input" value="${E(entry?.location || '')}" placeholder="例如 YEUNG LT-12">
          </div>
        </div>
        <div class="form-grid-2">
          <div class="field-group">
            <label for="tt-start">上课时间</label>
            <input id="tt-start" name="start_time" type="time" class="field-input" required value="${E(entry?.start_time || '09:00')}">
          </div>
          <div class="field-group">
            <label for="tt-end">下课时间</label>
            <input id="tt-end" name="end_time" type="time" class="field-input" required value="${E(entry?.end_time || '11:50')}">
          </div>
        </div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">保存</button>
          ${isEdit ? `<button type="button" class="btn btn-danger" id="tt-delete-btn" data-tt-delete="${E(entry.id)}">删除</button>` : ''}
          ${curScope ? `<button type="button" class="btn btn-soft" data-go="course?id=${encodeURIComponent(curScope)}" data-close-modal>进入课程</button>` : ''}
        </div>
      </form>
    `);
  }

  function openTimetableImportModal() {
    if (ttImportBusy) { toast('课表正在导入，请稍候'); return; }
    showModalHtml('导入 .ics 课表', `
      <form id="tt-import-form" class="settings-stack">
        <p>默认合并同名、同星期且起止时间相同的课程。含手动课程共可保存 150 节。</p>
        <div class="field-group">
          <label for="tt-ics-file">选择学校教务导出的 .ics 文件（最多 1 MiB）</label>
          <input id="tt-ics-file" type="file" accept=".ics,text/calendar" class="field-input">
        </div>
        <div class="field-group">
          <label for="tt-ics-text">或直接粘贴 .ics 内容</label>
          <textarea id="tt-ics-text" name="ics_text" class="field-textarea" rows="5" placeholder="BEGIN:VCALENDAR&#10;..."></textarea>
        </div>
        <label class="filter-chip">
          <input type="checkbox" name="replace_ics" value="1"> 替换所有旧导入课程，保留手动课程
        </label>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">导入课表</button>
        </div>
      </form>
    `);
  }

  function contentHasInputFocus() {
    const active = document.activeElement;
    return Boolean(active?.matches('input, textarea, select') && $('#content')?.contains(active));
  }

  function drawerHasInputFocus() {
    const active = document.activeElement;
    return Boolean(drawer && active?.closest('input, textarea, select, [contenteditable]') && $('#drawer-layer')?.contains(active));
  }

  function mainScrollContainer(content) {
    if (typeof getComputedStyle === 'function') {
      for (let node = content; node && node !== document.body; node = node.parentElement) {
        if (/(auto|scroll|overlay)/.test(getComputedStyle(node).overflowY) && node.scrollHeight > node.clientHeight) return node;
      }
    }
    return document.scrollingElement || document.documentElement || { scrollTop: 0 };
  }

  function flushDeferredRender() {
    // 等焦点真正离开与组合输入最终提交后再绘制，避免在失焦事件中抢走新焦点。
    setTimeout(() => {
      if (deferredContentRender && !isComposing && !contentHasInputFocus()) renderAll({ background: true });
    }, 0);
  }

  function localCalendar() {
    const now = new Date();
    return now.toDateString() + now.getTimezoneOffset();
  }

  function renderAll({ background = false } = {}) {
    if (!S) return;
    routeState = parseRoute();
    renderSidebar();
    let nextRouteKey = `${routeState.page}?${routeState.q.toString()}`;
    const routeChanged = Boolean(lastRenderedRouteKey && lastRenderedRouteKey !== nextRouteKey);
    const dirtySettings = $('#ai-settings-form[data-dirty="true"], #cloud-settings-form[data-dirty="true"]');
    if (isComposing || (background && (contentHasInputFocus() || (!routeChanged && dirtySettings)))) {
      deferredContentRender = true;
      return;
    }
    deferredContentRender = false;
    renderedCalendar = localCalendar();
    const content = $('#content');
    const scrollContainer = mainScrollContainer(content);
    const scrollTop = routeChanged ? 0 : (scrollContainer.scrollTop || 0);
    const timetableLeft = !routeChanged && background && $('.tt-board')?.scrollLeft;

    let view;
    if (routeState.page === 'files') view = renderFilesPage();
    else if (routeState.page === 'news') view = renderNewsPage();
    else if (routeState.page === 'timetable') view = renderTimetablePage();
    else if (routeState.page === 'course') view = renderCoursePage(routeState);
    else if (routeState.page === 'settings') view = renderSettingsPage();
    else view = renderDuePage();

    const title = $('#title');
    const badge = $('#context-badge');
    const headerActions = $('#header-actions');
    const banner = $('#banner');

    if (title) title.textContent = view.title || 'CampusKeep';
    if (badge) {
      if (view.contextBadge?.text) {
        badge.hidden = false;
        badge.textContent = view.contextBadge.text;
      } else {
        badge.hidden = true;
      }
    }
    if (headerActions) headerActions.innerHTML = view.actionsHtml || '';
    const upd = S?.app_update || {};
    const showUpdBanner = !S?.demo_semester && dismissedUpdateKey !== `${upd.latest_version}:${upd.status}`
      && (upd.available || upd.status === 'downloading' || upd.status === 'verifying' || upd.status === 'ready');
    const updBannerHtml = showUpdBanner ? `<div class="update-banner">
      <div class="update-banner-text">
        <span>${E(upd.message || `发现新版本 v${upd.latest_version || ''}`)}</span>
      </div>
      <div class="row-actions">
        ${upd.status === 'ready' ? `<button type="button" class="btn btn-xs btn-primary" id="apply-update-btn">立即重启更新</button>` : (upd.install_target?.supported && upd.status === 'available' ? `<button type="button" class="btn btn-xs btn-primary" id="install-update-btn">一键更新</button>` : `<a class="btn btn-xs btn-soft" href="${E(safeUrl(upd.release_url) || 'https://github.com/537Lab/campuskeep/releases/latest')}" target="_blank" rel="noopener noreferrer">去下载 ↗</a>`)}
        <a class="btn btn-xs btn-soft" href="#settings?tab=updates">更新设置</a>
        <button type="button" class="btn btn-xs btn-ghost" id="dismiss-update-banner">暂不提醒</button>
      </div>
    </div>` : '';
    if (banner && !startupRenderFailed) banner.innerHTML = renderDemoBanner();
    if (content) content.innerHTML = `<div class="page">${updBannerHtml}${view.html}</div>`;
    if (routeState.page === 'due') mountTonightPriorityCard();
    if (timetableLeft) $('.tt-board').scrollLeft = timetableLeft;

    // 启动后延迟 3 秒，仅在用户策略允许（auto_check / auto_install）时静默检测一次新版本；manual 策略绝不自动联网
    if (!autoUpdateCheckedOnce && !S?.demo_semester && (upd.policy === 'auto_check' || upd.policy === 'auto_install')) {
      autoUpdateCheckedOnce = true;
      setTimeout(() => {
        api({ action: 'check_app_update', manual: false }).then(() => refresh()).catch(() => {});
      }, 3000);
    }

    if (lastRenderedRouteKey !== nextRouteKey) {
      if (routeState.page === 'settings' && !S.demo_semester) {
        window.webkit?.messageHandlers?.campuskeepNotifications?.postMessage({ action: 'status' });
      }
      const key = activeRouteHash.startsWith('#tasks?') && routeState.q.get('key');
      if (key && tasks().some(t => t.key === key)) {
        drawer = {kind: 'task', key};
        draftState = {key, dirty: false};
        // 消费一次通知后恢复普通地址，同一任务下次提醒仍能触发导航。
        if (routeHistory) {
          activeRouteHash = '#due';
          nextRouteKey = 'due?';
          routeHistory.replaceState(routeHistory.state, '', activeRouteHash);
        }
      }
    }
    // 若用户正在作业抽屉内编辑未保存的笔记/提醒时间，后台轮询刷新时不覆写抽屉输入框
    if (!(background && drawerHasInputFocus()) && !(drawer?.kind === 'task' && draftState?.dirty && $('#task-edit'))) {
      renderDrawer();
    } else if (drawer?.kind === 'task') {
      const task = tasks().find(t => t.key === drawer.key);
      if (task) syncTaskFormStatus(task.key, task.status || 'todo');
    }
    if (!welcomeWizardAutoChecked && S) {
      welcomeWizardAutoChecked = true;
      if (shouldAutoOpenWelcomeWizard()) {
        openWelcomeWizard(0);
      }
    } else if (welcomeWizardOpen) {
      const activeEl = document.activeElement;
      const activeId = activeEl?.id || '';
      const wizardFocused = Boolean($('#welcome-wizard')?.contains(activeEl));
      if (!isComposing && !(background && wizardFocused)
          && activeId !== 'wizard-origin-input' && activeId !== 'wizard-token-input' && activeId !== 'wizard-school-search') {
        renderWelcomeWizard();
      }
    }
    applyCustomVisualProps(document);
    lastRenderedRouteKey = nextRouteKey;
    const targetScrollContainer = mainScrollContainer(content);
    targetScrollContainer.scrollTop = routeChanged ? 0 : scrollTop;
  }

  // ==================== 新用户欢迎与配置引导 ====================
  function shouldAutoOpenWelcomeWizard() {
    if (!S || S.demo_semester || welcomeWizardDismissedSession) return false;
    const prefs = S.workspace_preferences || {};
    if (prefs.setup_wizard_completed === true) return false;
    const connSaved = hasConfiguredCanvas();
    const hasCourses = courses().length > 0;
    const hasTasks = (S.tasks || []).length > 0;
    return !connSaved && !hasCourses && !hasTasks;
  }

  function openWelcomeWizard(step = 0) {
    welcomeWizardStep = Math.max(0, Math.min(3, Number(step) || 0));
    welcomeWizardOpen = true;
    welcomeWizardError = '';
    welcomeWizardCourseDraft = null;
    const ds = S?.desktop_sync || {};
    const currentOrigin = ds.origin && !ds.origin.includes('.invalid') ? ds.origin : '';
    if (!welcomeWizardOriginDraft && currentOrigin) welcomeWizardOriginDraft = currentOrigin;
    renderWelcomeWizard();
    const dlg = $('#welcome-wizard');
    if (dlg && !dlg.open) dlg.showModal();
  }

  async function closeWelcomeWizard(markCompleted = true) {
    welcomeWizardOpen = false;
    welcomeWizardDismissedSession = true;
    welcomeWizardBusy = false;
    welcomeWizardError = '';
    const dlg = $('#welcome-wizard');
    if (dlg?.open) dlg.close();
    if (markCompleted && !S?.demo_semester && S?.workspace_preferences?.setup_wizard_completed !== true) {
      try {
        await api({ action: 'workspace_preferences', setup_wizard_completed: true });
        if (S) {
          S.workspace_preferences = { ...(S.workspace_preferences || {}), setup_wizard_completed: true };
        }
      } catch {}
    }
    if (S) renderAll();
  }

  function renderWelcomeWizard() {
    const dlg = $('#welcome-wizard');
    if (!dlg || !welcomeWizardOpen) return;
    const version = S?.application?.version || S?.app_update?.current_version || '';
    const ds = S?.desktop_sync || {};
    const connSaved = hasConfiguredCanvas();
    const savedOrigin = ds.origin && !ds.origin.includes('.invalid') ? ds.origin : '';
    const originVal = welcomeWizardOriginDraft || savedOrigin;
    const originLocked = Boolean(ds.available && savedOrigin && ds.account_bound);
    const normOrigin = normalizeCanvasOrigin(originVal);
    const jumpUrl = normOrigin ? `${normOrigin}/profile/settings` : '';
    const catalog = ds.course_catalog || [];
    const selectedIds = new Set((ds.course_scope || []).map(Number).filter(Boolean));
    const themeChoice = currentThemeChoice();
    const isDemo = Boolean(S?.demo_semester);

    const stepsMeta = [
      { idx: 0, label: '欢迎' },
      { idx: 1, label: '连接 Canvas' },
      { idx: 2, label: '选择课程' },
      { idx: 3, label: '准备就绪' },
    ];

    const stepsHtml = `<div class="wizard-steps" role="tablist" aria-label="配置步骤">
      ${stepsMeta.map((st) => {
        const active = welcomeWizardStep === st.idx;
        const done = (st.idx === 0 && welcomeWizardStep > 0)
          || (st.idx === 1 && connSaved)
          || (st.idx === 2 && (selectedIds.size > 0 || courses().length > 0));
        return `<button type="button" class="wizard-step-pill${active ? ' is-active' : ''}${!active && done ? ' is-done' : ''}" data-wizard-step="${st.idx}" role="tab" aria-selected="${active ? 'true' : 'false'}">
          <span class="wizard-step-num">${!active && done ? '✓' : (st.idx + 1)}</span>
          <span class="wizard-step-label">${E(st.label)}</span>
        </button>`;
      }).join('')}
    </div>`;

    let bodyHtml = '';
    let footLeftHtml = '';
    let footRightHtml = '';

    if (welcomeWizardStep === 0) {
      bodyHtml = `
        <div class="wizard-hero">
          <h2>欢迎使用 CampusKeep</h2>
          <p>把分散在网页版 Canvas 里的作业截止、课件文件与课程通知，整理进一个清爽、可离线打开的本机学习工作台。</p>
        </div>
        <div class="wizard-pillars">
          <div class="wizard-pillar">
            <span class="wizard-pillar-badge" aria-hidden="true">
              <svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
            </span>
            <strong>待交与截止一览</strong>
            <p>跨课程汇集未交、已提交与已评分作业，截止临近自动置顶提醒。</p>
          </div>
          <div class="wizard-pillar">
            <span class="wizard-pillar-badge" aria-hidden="true">
              <svg class="ico" viewBox="0 0 24 24"><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>
            </span>
            <strong>课件自动落盘本地</strong>
            <p>按课程与官方目录归档 PDF 与讲义，断网也能秒开查阅、不丢版本。</p>
          </div>
          <div class="wizard-pillar">
            <span class="wizard-pillar-badge" aria-hidden="true">
              <svg class="ico" viewBox="0 0 24 24"><path d="M12 2a4 4 0 0 0-4 4v2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8a2 2 0 0 0-2-2h-2V6a4 4 0 0 0-4-4Z"/></svg>
            </span>
            <strong>云盘联动与按需总结</strong>
            <p>可选将课程目录镜像至本机云盘配合外部工具复习，或按需提炼长通知。</p>
          </div>
        </div>
        <div class="wizard-privacy-note">
          <span><strong>纯本机运行：</strong>你的 Canvas Token 与所有课件资料仅保存在当前电脑的系统钥匙串与本地目录中，不经过第三方服务器。</span>
        </div>
      `;
      footLeftHtml = `<button type="button" class="btn btn-soft" data-wizard-step="1">连接我的 Canvas</button>`;
      footRightHtml = `<button type="button" class="btn btn-primary" id="wizard-try-demo-btn">先看示例学期（免登录）</button>`;
    } else if (welcomeWizardStep === 1) {
      const matchedSchool = findSchoolByOrigin(normOrigin);
      const jumpLabel = matchedSchool ? `打开 ${matchedSchool.name} Token 申请页 ↗` : '打开学校 Token 申请页 ↗';
      bodyHtml = `
        <div class="wizard-hero">
          <h2>连接学校 Canvas</h2>
          <p>选择你的学校，点按钮直达学校 Token 申请页，复制粘贴一次即可自动同步课程与课件。</p>
        </div>
        ${connSaved && savedOrigin ? `
          <div class="wizard-status-card">
            <div class="wizard-status-copy">
              <strong>${welcomeWizardError ? '凭据已保存，但连接尚未验证通过' : '已连接 Canvas'}</strong>
              <span>${E(savedOrigin)} · ${welcomeWizardError ? '请核对下方报错并重试，或先体验示例学期' : '凭据已安全保存'}</span>
            </div>
            <span class="pill ${welcomeWizardError ? 'is-warn' : 'is-good'}">${welcomeWizardError ? '待验证' : '已就绪'}</span>
          </div>
        ` : ''}
        <div class="wizard-howto">
          <div class="wizard-howto-title">30 秒完成连接</div>
          <ol>
            <li>在下方选择你的学校（未收录可直接粘贴任意 Canvas 课程页链接）。</li>
            <li>点下方按钮打开 Canvas 设置页，找到 <strong>Account</strong> → <strong>Settings</strong> → <strong>Approved Integrations</strong>，然后点 <strong>New Access Token</strong>（生成一串只给本软件读取用的钥匙）。</li>
            <li>将生成的一串字符粘贴到下方输入框，点击「保存并获取课程」。</li>
          </ol>
          <ul class="wizard-safety-notes">
            <li>密钥只存在你电脑的系统钥匙串 / 本地安全存储里，绝不上传第三方；</li>
            <li>随时可以在 Canvas 页面一键撤销该密钥，立刻收回读取权限；</li>
            <li>若学校禁用了个人 Token，可<button type="button" class="btn-link" id="wizard-try-demo-btn">先体验示例学期</button>，或等待后续手动导入方式。</li>
          </ul>
        </div>
        ${welcomeWizardError ? `<div class="wizard-error-bar">${E(welcomeWizardError)}</div>` : ''}
        <form id="wizard-canvas-form" class="settings-stack">
          ${!originLocked && !isDemo ? renderSchoolPickerHtml('wizard', normOrigin, welcomeWizardSchoolQuery) : ''}
          <div class="field-group">
            <label for="wizard-origin-input">学校 Canvas 网址 <span class="field-hint">选校后自动填入，也支持粘贴任意 Canvas 课程页链接</span></label>
            <input id="wizard-origin-input" class="field-input" name="origin" type="text" placeholder="选学校自动填入，或直接粘贴任意 Canvas 课程链接" value="${E(originVal)}" ${originLocked || isDemo ? 'readonly' : ''}>
          </div>
          <div class="row-actions">
            <a id="wizard-token-jump-link" class="btn btn-sm ${jumpUrl ? 'btn-primary' : 'btn-soft is-disabled'}" href="${E(jumpUrl || '#')}" target="_blank" rel="noopener noreferrer">${E(jumpLabel)}</a>
            ${!connSaved && !isDemo ? '<button type="button" class="btn btn-sm btn-soft" id="wizard-reuse-canvas-btn">复用本机已有凭据</button>' : ''}
          </div>
          <div class="field-group">
            <label for="wizard-token-input">Access Token</label>
            <input id="wizard-token-input" class="field-input" name="token" type="password" autocomplete="off" placeholder="${connSaved ? '留空沿用已保存凭据，或粘贴新 Token 更新' : '粘贴从 Canvas 生成的 Access Token'}" ${isDemo ? 'disabled' : ''}>
          </div>
        </form>
      `;
      footLeftHtml = `<button type="button" class="btn btn-ghost" data-wizard-step="0">← 上一步</button>`;
      footRightHtml = `
        <button type="button" class="btn btn-soft" data-wizard-step="2">${connSaved ? '下一步：选择课程' : '暂不连接，跳过'}</button>
        ${!isDemo ? `<button type="submit" form="wizard-canvas-form" class="btn btn-primary" ${welcomeWizardBusy ? 'disabled' : ''}>${welcomeWizardBusy ? '正在连接并拉取课程…' : (connSaved ? '更新并获取课程 →' : '保存并获取课程 →')}</button>` : ''}
      `;
    } else if (welcomeWizardStep === 2) {
      const listCourses = catalog.length ? catalog : courses();
      const hasList = listCourses.length > 0;
      bodyHtml = `
        <div class="wizard-hero">
          <h2>选择本学期课程与同步习惯</h2>
          <p>勾选你当前正在修读的课程，我们会自动同步作业截止并把课件归档到本机目录。</p>
        </div>
        ${welcomeWizardError ? `<div class="wizard-error-bar">${E(welcomeWizardError)}</div>` : ''}
        ${hasList ? `
          <form id="wizard-courses-form" class="settings-stack">
            <div class="row-actions">
              <button type="button" class="btn btn-xs btn-soft" id="wizard-courses-select-all">全选</button>
              <button type="button" class="btn btn-xs btn-soft" id="wizard-courses-clear-all">全不选</button>
              ${!isDemo ? `<button type="button" class="btn btn-xs btn-ghost" id="wizard-refresh-courses-btn" ${welcomeWizardBusy ? 'disabled' : ''}>${welcomeWizardBusy ? '拉取中…' : '重新拉取课程'}</button>` : ''}
            </div>
            <div class="wizard-course-list">
              ${listCourses.map((c) => {
                const id = Number(c.id || c.course_id);
                const checked = welcomeWizardCourseDraft !== null
                  ? welcomeWizardCourseDraft.has(id)
                  : (selectedIds.size ? selectedIds.has(id) : true);
                const code = cleanCourseCode(c.code || c.course_code || '');
                const name = c.name || c.course_name || code;
                return `<label class="wizard-course-item">
                  <input type="checkbox" name="wizard_course" value="${E(id)}" ${checked ? 'checked' : ''}>
                  <strong>${E(code || `课程 ${id}`)}</strong>
                  <span>${E(name)}</span>
                </label>`;
              }).join('')}
            </div>
            <div class="wizard-pref-grid">
              <label class="filter-chip${welcomeWizardAutoSync ? ' selected' : ''}">
                <input type="checkbox" id="wizard-opt-auto-sync" ${welcomeWizardAutoSync ? 'checked' : ''} hidden>
                ${welcomeWizardAutoSync ? '✓ ' : ''}打开应用 + 每 2 小时自动同步
              </label>
              <label class="filter-chip${welcomeWizardAutoDl ? ' selected' : ''}">
                <input type="checkbox" id="wizard-opt-auto-dl" ${welcomeWizardAutoDl ? 'checked' : ''} hidden>
                ${welcomeWizardAutoDl ? '✓ ' : ''}自动下载新课件到本地
              </label>
            </div>
          </form>
        ` : `
          <div class="wizard-howto">
            <div class="wizard-howto-title">${connSaved ? '尚未拉取到课程列表' : '尚未连接 Canvas'}</div>
            <p class="meta">${connSaved ? '点击下方「立即拉取课程」，从 Canvas 读取你本学期的在修课程。' : '你可以先返回上一步填写 Canvas 域名与 Token，也可以先跳过，随时通过左侧栏「+」或「设置」再配置。'}</p>
            ${connSaved && !isDemo ? `<div class="row-actions"><button type="button" class="btn btn-sm btn-primary" id="wizard-refresh-courses-btn" ${welcomeWizardBusy ? 'disabled' : ''}>${welcomeWizardBusy ? '正在拉取课程…' : '立即拉取课程'}</button></div>` : ''}
          </div>
        `}
        ${!isDemo && S?.storage?.can_relocate ? (() => {
          const st = S.storage;
          const displayDir = st.pending_dir || st.current_dir || '';
          return `
            <div class="storage-wizard-row">
              <div class="storage-wizard-copy">
                <div class="storage-wizard-title">
                  <strong>课件与数据存放位置</strong>
                  ${st.needs_restart ? '<span class="pill is-warn">待重启生效</span>' : (st.is_windows_c_drive ? '<span class="pill is-warn">位于 C 盘，建议更换</span>' : '')}
                </div>
                <code class="storage-wizard-path">${E(displayDir)}</code>
              </div>
              <div class="row-actions">
                ${st.needs_restart ? '<button type="button" class="btn btn-xs btn-primary" data-restart-storage>立即重启生效</button>' : ''}
                <button type="button" class="btn btn-xs btn-soft" data-open-storage-modal>更改位置…</button>
              </div>
            </div>
          `;
        })() : ''}
      `;
      footLeftHtml = `<button type="button" class="btn btn-ghost" data-wizard-step="1">← 上一步</button>`;
      footRightHtml = hasList && !isDemo
        ? `<button type="button" class="btn btn-soft" data-wizard-step="3">稍后选择</button>
           <button type="submit" form="wizard-courses-form" class="btn btn-primary" ${welcomeWizardBusy ? 'disabled' : ''}>${welcomeWizardBusy ? '保存并启动同步…' : '保存并开始同步 →'}</button>`
        : `<button type="button" class="btn btn-primary" data-wizard-step="3">下一步 →</button>`;
    } else {
      bodyHtml = `
        <div class="wizard-hero">
          <h2>一切就绪，随时按需扩展</h2>
          <p>日常打开 CampusKeep 即可查看待交与课件；以下进阶功能可按需启用，也随时可以在「设置」中重新打开本向导。</p>
        </div>
        <div class="wizard-theme-row">
          <div class="wizard-theme-copy">
            <strong>界面外观</strong>
            <span>选择你偏好的明暗风格，立即生效</span>
          </div>
          <div class="wizard-theme-pills">
            <button type="button" class="btn btn-xs ${themeChoice === 'light' ? 'btn-primary' : 'btn-soft'}" data-set-theme="light">浅色</button>
            <button type="button" class="btn btn-xs ${themeChoice === 'dark' ? 'btn-primary' : 'btn-soft'}" data-set-theme="dark">深色</button>
            <button type="button" class="btn btn-xs ${themeChoice === 'system' ? 'btn-primary' : 'btn-soft'}" data-set-theme="system">跟随系统</button>
          </div>
        </div>
        <div class="wizard-extras">
          <button type="button" class="wizard-extra-card" data-wizard-goto="settings?tab=cloud">
            <strong>云盘同步 · 配合外部 AI</strong>
            <span>把课程目录镜像到本机云盘，方便交给外部学习工具通读整门课讲义。</span>
          </button>
          <button type="button" class="wizard-extra-card" data-wizard-goto="timetable">
            <strong>导入周课表（.ics）</strong>
            <span>导入学校教务 .ics 日历文件或手动排课，一眼看清本周上课安排。</span>
          </button>
          <button type="button" class="wizard-extra-card" data-wizard-goto="settings?tab=ai">
            <strong>按需 AI 摘要与翻译</strong>
            <span>按需提炼英文长通知与作业要求，支持附带 PDF 讲义定位要点。</span>
          </button>
          <button type="button" class="wizard-extra-card" data-wizard-goto="settings?tab=appearance">
            <strong>课程主题色</strong>
            <span>为每门课挑选专属配色，待交、资料与课表全站同步高亮区分。</span>
          </button>
        </div>
      `;
      footLeftHtml = `<button type="button" class="btn btn-ghost" data-wizard-step="2">← 上一步</button>`;
      footRightHtml = `<button type="button" class="btn btn-primary" id="wizard-finish-btn">进入工作台</button>`;
    }

    dlg.innerHTML = `<div class="wizard-shell">
      <div class="wizard-top">
        <div class="wizard-brand">
          <img class="wizard-brand-logo" src="/favicon.svg" alt="CampusKeep">
          <span class="wizard-brand-name">CampusKeep</span>
          ${version ? `<span class="wizard-version-tag">v${E(version)}</span>` : ''}
        </div>
        <button type="button" class="modal-close-btn" data-wizard-close aria-label="关闭欢迎引导">×</button>
      </div>
      ${stepsHtml}
      <div class="wizard-body">${bodyHtml}</div>
      <div class="wizard-foot">
        <div>${footLeftHtml}</div>
        <div class="wizard-foot-right">${footRightHtml}</div>
      </div>
    </div>`;
  }

  // ==================== 弹窗与交互动作 ====================
  let activeModalDispose = null;

  function showModalHtml(title, bodyHtml, headRightHtml = '') {
    const m = $('#modal');
    if (!m) return null;
    if (typeof activeModalDispose === 'function') {
      const dispose = activeModalDispose;
      activeModalDispose = null;
      try { dispose(); } catch {}
    }
    m.innerHTML = `<div class="modal-shell">
      <div class="modal-head">
        <h2>${E(title)}</h2>
        <div class="modal-head-right">
          ${headRightHtml}
          <button type="button" class="modal-close-btn" data-close-modal aria-label="关闭">×</button>
        </div>
      </div>
      ${bodyHtml}
    </div>`;
    if (!m.open) m.showModal();
    return m;
  }

  function closeModal() {
    const m = $('#modal');
    activeModalDispose = null;
    if (m?.open) m.close();
  }

  function openNewTaskModal(defaultScope = '') {
    showModalHtml('新建待办', `
      <form id="new-task-form" class="settings-stack">
        <div class="field-group">
          <label for="new-task-title">标题</label>
          <input id="new-task-title" class="field-input" name="title" required placeholder="输入待办事项…">
        </div>
        <div class="field-group">
          <label for="new-task-course">课程</label>
          <select id="new-task-course" class="field-input" name="course_scope">
            <option value="">个人</option>
            ${courses().map((c) => {
              const sc = scopeOf(c);
              return `<option value="${E(sc)}"${defaultScope === sc ? ' selected' : ''}>${E(courseCode(c))} · ${E(courseFullTitle(c))}</option>`;
            }).join('')}
          </select>
        </div>
        <div class="field-group">
          <label for="new-task-due">截止时间</label>
          <input id="new-task-due" class="field-input" type="datetime-local" name="personal_due" value="${E(fmtDateInputValue(new Date().setHours(23, 59, 0, 0)))}">
        </div>
        <div class="field-group">
          <label for="new-task-note">备注</label>
          <textarea id="new-task-note" class="field-textarea" name="note" placeholder="补充记录…"></textarea>
        </div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">创建</button>
        </div>
      </form>
    `);
  }

  function openCourseManagerModal() {
    const catalog = S?.desktop_sync?.course_catalog || [];
    const selectedIds = new Set(S?.desktop_sync?.course_scope || courses().map((c) => Number(c.course_id)).filter(Boolean));
    showModalHtml('管理课程', `
      <form id="course-select-form" class="settings-stack">
        <div class="stack-list">
          ${(catalog.length ? catalog : courses()).map((c) => {
            const id = c.id || c.course_id;
            const checked = selectedIds.size ? selectedIds.has(Number(id)) : true;
            return `<label class="file-row"><span class="file-left"><input type="checkbox" name="selected_course" value="${E(id)}" ${checked ? 'checked' : ''}><strong>${E(cleanCourseCode(c.code || c.course_code || ''))} · ${E(c.name || c.course_name || c.code)}</strong></span></label>`;
          }).join('') || '<p class="meta">暂无课程列表</p>'}
        </div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary" ${(catalog.length || courses().length) ? '' : 'disabled'}>保存</button>
        </div>
      </form>
    `, S?.demo_semester ? '' : '<button type="button" class="btn btn-xs btn-soft" id="discover-courses-btn">发现课程</button>');
  }

  // 常见高校官方 Canvas LMS 域名目录（全部为公开官方入口，仅用于便捷选校与自动拼装 /profile/settings）
  const CANVAS_SCHOOL_PRESETS = [
    // 港澳与内地
    { name: '香港城市大学', short: 'CityU', region: '港澳内地', origin: 'https://canvas.cityu.edu.hk', aliases: 'cityu hk 城大 香港城市' },
    { name: '香港科技大学', short: 'HKUST', region: '港澳内地', origin: 'https://canvas.ust.hk', aliases: 'hkust ust 科大 港科大 港科广 gz' },
    { name: '上海交通大学', short: 'SJTU', region: '港澳内地', origin: 'https://oc.sjtu.edu.cn', aliases: 'sjtu 交大 上交 上海交大' },
    { name: '复旦大学', short: 'Fudan', region: '港澳内地', origin: 'https://elearning.fudan.edu.cn', aliases: 'fudan 复旦 elearning' },
    { name: '昆山杜克大学', short: 'DKU', region: '港澳内地', origin: 'https://canvas.duke.edu', aliases: 'dku duke kunshan 昆山杜克' },
    // 新加坡与澳新
    { name: '新加坡国立大学', short: 'NUS', region: '新加坡/澳新', origin: 'https://canvas.nus.edu.sg', aliases: 'nus 新加坡国立 国大' },
    { name: '墨尔本大学', short: 'UniMelb', region: '新加坡/澳新', origin: 'https://canvas.lms.unimelb.edu.au', aliases: 'unimelb melbourne 墨大 墨尔本' },
    { name: '悉尼大学', short: 'USYD', region: '新加坡/澳新', origin: 'https://canvas.sydney.edu.au', aliases: 'usyd sydney 悉大 悉尼' },
    { name: '皇家墨尔本理工大学', short: 'RMIT', region: '新加坡/澳新', origin: 'https://rmit.instructure.com', aliases: 'rmit' },
    { name: '悉尼科技大学', short: 'UTS', region: '新加坡/澳新', origin: 'https://uts.instructure.com', aliases: 'uts' },
    { name: '奥克兰大学', short: 'UoA', region: '新加坡/澳新', origin: 'https://canvas.auckland.ac.nz', aliases: 'auckland uoa 奥克兰' },
    // 英国与加拿大
    { name: '牛津大学', short: 'Oxford', region: '英国/加拿大', origin: 'https://canvas.ox.ac.uk', aliases: 'oxford ox 牛津' },
    { name: '曼彻斯特大学', short: 'Manchester', region: '英国/加拿大', origin: 'https://canvas.manchester.ac.uk', aliases: 'manchester uom 曼大 曼彻斯特' },
    { name: '利物浦大学', short: 'Liverpool', region: '英国/加拿大', origin: 'https://canvas.liverpool.ac.uk', aliases: 'liverpool 利物浦' },
    { name: '多伦多大学', short: 'UofT', region: '英国/加拿大', origin: 'https://q.utoronto.ca', aliases: 'uoft utoronto quercus 多大 多伦多' },
    { name: '不列颠哥伦比亚大学', short: 'UBC', region: '英国/加拿大', origin: 'https://canvas.ubc.ca', aliases: 'ubc 英属哥伦比亚' },
    // 美国
    { name: '斯坦福大学', short: 'Stanford', region: '美国', origin: 'https://canvas.stanford.edu', aliases: 'stanford 斯坦福' },
    { name: '麻省理工学院', short: 'MIT', region: '美国', origin: 'https://canvas.mit.edu', aliases: 'mit 麻省理工' },
    { name: '哈佛大学', short: 'Harvard', region: '美国', origin: 'https://canvas.harvard.edu', aliases: 'harvard 哈佛' },
    { name: '耶鲁大学', short: 'Yale', region: '美国', origin: 'https://canvas.yale.edu', aliases: 'yale 耶鲁' },
    { name: '哥伦比亚大学', short: 'Columbia', region: '美国', origin: 'https://courseworks.columbia.edu', aliases: 'columbia courseworks 哥大 哥伦比亚' },
    { name: '宾夕法尼亚大学', short: 'UPenn', region: '美国', origin: 'https://canvas.upenn.edu', aliases: 'upenn penn 宾大 宾夕法尼亚' },
    { name: '康奈尔大学', short: 'Cornell', region: '美国', origin: 'https://canvas.cornell.edu', aliases: 'cornell 康奈尔' },
    { name: '卡内基梅隆大学', short: 'CMU', region: '美国', origin: 'https://canvas.cmu.edu', aliases: 'cmu 卡内基梅隆' },
    { name: '加州大学伯克利分校', short: 'UC Berkeley', region: '美国', origin: 'https://bcourses.berkeley.edu', aliases: 'ucb berkeley bcourses 伯克利' },
    { name: '加州大学洛杉矶分校', short: 'UCLA', region: '美国', origin: 'https://bruinlearn.ucla.edu', aliases: 'ucla bruinlearn 洛杉矶' },
    { name: '加州大学圣地亚哥分校', short: 'UCSD', region: '美国', origin: 'https://canvas.ucsd.edu', aliases: 'ucsd 圣地亚哥' },
    { name: '加州大学尔湾分校', short: 'UCI', region: '美国', origin: 'https://canvas.eee.uci.edu', aliases: 'uci irvine 尔湾' },
    { name: '加州大学戴维斯分校', short: 'UC Davis', region: '美国', origin: 'https://canvas.ucdavis.edu', aliases: 'ucd ucdavis 戴维斯' },
    { name: '华盛顿大学', short: 'UW', region: '美国', origin: 'https://canvas.uw.edu', aliases: 'uw washington 华大 华盛顿' },
    { name: '密歇根大学', short: 'UMich', region: '美国', origin: 'https://umich.instructure.com', aliases: 'umich michigan 密歇根' },
    { name: '伊利诺伊大学香槟分校', short: 'UIUC', region: '美国', origin: 'https://canvas.illinois.edu', aliases: 'uiuc illinois 香槟' },
    { name: '佐治亚理工学院', short: 'Georgia Tech', region: '美国', origin: 'https://canvas.gatech.edu', aliases: 'gatech gt 佐治亚理工' },
    { name: '得克萨斯大学奥斯汀分校', short: 'UT Austin', region: '美国', origin: 'https://canvas.utexas.edu', aliases: 'utexas ut austin 奥斯汀' },
    { name: '杜克大学', short: 'Duke', region: '美国', origin: 'https://canvas.duke.edu', aliases: 'duke 杜克' },
    { name: '约翰斯·霍普金斯大学', short: 'JHU', region: '美国', origin: 'https://canvas.jhu.edu', aliases: 'jhu hopkins 霍普金斯' },
  ];

  const selectedSchoolNames = { wizard: '', canvas: '' };

  function findSchoolByOrigin(origin, preferredName = '') {
    const norm = normalizeCanvasOrigin(origin);
    if (!norm) return null;
    if (preferredName) {
      const exact = CANVAS_SCHOOL_PRESETS.find(
        (s) => s.origin.toLowerCase() === norm.toLowerCase() && s.name === preferredName
      );
      if (exact) return exact;
    }
    return CANVAS_SCHOOL_PRESETS.find((s) => s.origin.toLowerCase() === norm.toLowerCase()) || null;
  }

  function filterSchoolPresets(query) {
    const q = String(query || '').trim().toLowerCase();
    if (!q) return CANVAS_SCHOOL_PRESETS;
    return CANVAS_SCHOOL_PRESETS.filter((s) => {
      const hay = `${s.name} ${s.short} ${s.region} ${s.origin} ${s.aliases}`.toLowerCase();
      return hay.includes(q);
    });
  }

  function renderSchoolChipsHtml(prefix, currentOrigin, query, preferredName = '') {
    const normCurrent = normalizeCanvasOrigin(currentOrigin);
    const activeName = preferredName || selectedSchoolNames[prefix] || '';
    const matches = filterSchoolPresets(query);
    if (!matches.length) {
      const parsedFromSearch = normalizeCanvasOrigin(query);
      if (parsedFromSearch) {
        return `<div class="school-empty">
          <button type="button" class="school-chip is-selected" data-school-pick="${E(prefix)}" data-school-origin="${E(parsedFromSearch)}">
            <strong>使用已识别网址</strong>
            <span>${E(parsedFromSearch)}</span>
          </button>
        </div>`;
      }
      return `<div class="school-empty">暂未收录该校？直接把你平时打开 Canvas 的任意课程链接粘贴到下方「学校 Canvas 网址」框即可，系统会自动提取域名。</div>`;
    }
    const originMatches = normCurrent
      ? CANVAS_SCHOOL_PRESETS.filter((s) => s.origin.toLowerCase() === normCurrent.toLowerCase())
      : [];
    const exactHit = activeName && originMatches.some((s) => s.name === activeName);
    return matches.map((s) => {
      const originMatch = normCurrent && normCurrent.toLowerCase() === s.origin.toLowerCase();
      const selected = originMatch && (exactHit ? s.name === activeName : originMatches.length === 1);
      return `<button type="button" class="school-chip${selected ? ' is-selected' : ''}" data-school-pick="${E(prefix)}" data-school-origin="${E(s.origin)}" data-school-name="${E(s.name)}" title="${E(s.origin)}">
        <span class="school-chip-top"><strong>${E(s.name)}</strong><span class="school-chip-tag">${E(s.short)}</span></span>
        <span class="school-chip-host">${E(s.origin.replace(/^https:\/\//, ''))}</span>
      </button>`;
    }).join('');
  }

  function renderSchoolPickerHtml(prefix, currentOrigin, query = '') {
    return `
      <div class="school-picker" data-school-picker="${E(prefix)}">
        <div class="school-picker-head">
          <label for="${E(prefix)}-school-search">快速选择学校</label>
          <span class="school-picker-tip">内置 36 所高校官方域名，搜中文名或缩写（如 HKUST / SJTU / NUS / UCLA），未收录可直接粘贴链接</span>
        </div>
        <input id="${E(prefix)}-school-search" class="field-input school-search-input" type="search" autocomplete="off" placeholder="搜索学校名称或缩写，找不到可直接粘贴下方网址…" value="${E(query)}">
        <div id="${E(prefix)}-school-grid" class="school-grid" role="listbox" aria-label="学校列表">
          ${renderSchoolChipsHtml(prefix, currentOrigin, query, selectedSchoolNames[prefix])}
        </div>
      </div>
    `;
  }

  function syncTokenJumpButton(prefix, rawOrigin, preferredName = '') {
    const link = $(`#${prefix}-token-jump-link`);
    if (!link) return;
    const norm = normalizeCanvasOrigin(rawOrigin);
    const school = findSchoolByOrigin(norm, preferredName || selectedSchoolNames[prefix] || '');
    link.href = norm ? `${norm}/profile/settings` : '#';
    link.classList.toggle('is-disabled', !norm);
    link.classList.toggle('btn-primary', Boolean(norm));
    link.classList.toggle('btn-soft', !norm);
    link.textContent = school ? `打开 ${school.name} Token 申请页 ↗` : '打开学校 Token 申请页 ↗';
  }

  function normalizeCanvasOrigin(raw) {
    const s = String(raw || '').trim();
    if (!s) return '';
    try {
      const candidate = /^https?:\/\//i.test(s) ? s : `https://${s}`;
      const u = new URL(candidate);
      if (u.protocol !== 'https:' || !u.hostname || !u.hostname.includes('.')) return '';
      return `${u.protocol}//${u.host}`;
    } catch {
      return '';
    }
  }

  function cloudFoldersHtml() {
    if (!cloudDetectedFolders?.length) return '';
    const config = S.cloud_sync?.config;
    const curFolder = config?.type === 'folder' ? config.folder : '';
    return `
      <div class="settings-stack">
        <div class="section-head">
          <span class="meta">或直接同步到本机已安装的云盘桌面客户端</span>
          <button type="button" class="btn btn-xs btn-ghost" id="cloud-rescan-btn" ${cloudDetectBusy ? 'disabled' : ''}>${cloudDetectBusy ? '扫描中…' : '重新扫描'}</button>
        </div>
        <div class="chip-strip">
          ${cloudDetectedFolders.map((item) => {
            const active = curFolder && curFolder === item.folder;
            return `<button type="button" class="filter-chip${active ? ' selected' : ''}" data-quick-cloud-folder="${E(item.folder)}" data-quick-cloud-label="${E(item.label)}" ${cloudSaveBusy ? 'disabled' : ''}>${active ? '✓ ' : ''}${E(item.label)}</button>`;
          }).join('')}
        </div>
      </div>
    `;
  }

  async function loadDetectedCloudFolders(showToast) {
    if (cloudDetectBusy || S?.demo_semester) return;
    cloudDetectBusy = true;
    const button = $('#cloud-rescan-btn');
    if (button) { button.disabled = true; button.textContent = '扫描中…'; }
    try {
      const res = await api({ action: 'detect_cloud_folders' });
      cloudDetectedFolders = Array.isArray(res?.folders) ? res.folders : [];
      if (showToast) {
        toast(cloudDetectedFolders.length ? `已自动识别 ${cloudDetectedFolders.length} 个本机云盘目录` : '暂未检测到桌面版云盘客户端');
      }
    } catch {
      cloudDetectedFolders = [];
    } finally {
      cloudDetectBusy = false;
      const folders = $('#cloud-folders');
      if (folders) folders.innerHTML = cloudFoldersHtml();
    }
  }

  function openCanvasSetupModal() {
    const ds = S?.desktop_sync || {};
    const currentOrigin = ds.origin && !ds.origin.includes('.invalid') ? ds.origin : '';
    const originLocked = Boolean(ds.available && currentOrigin && ds.account_bound);
    const normOrigin = normalizeCanvasOrigin(currentOrigin);
    const jumpUrl = normOrigin ? `${normOrigin}/profile/settings` : '';
    const matchedSchool = findSchoolByOrigin(normOrigin);
    const jumpLabel = matchedSchool ? `打开 ${matchedSchool.name} Token 申请页 ↗` : '打开学校 Token 申请页 ↗';
    showModalHtml('Canvas 连接', `
      <form id="canvas-setup-form" class="settings-stack">
        ${!originLocked ? renderSchoolPickerHtml('canvas', normOrigin, '') : ''}
        <div class="field-group">
          <label for="canvas-origin-input">学校 Canvas 网址 <span class="field-hint">选校后自动填入，或直接粘贴任意 Canvas 课程页链接</span></label>
          <input id="canvas-origin-input" class="field-input" name="origin" type="text" required placeholder="选学校自动填入，或粘贴任意 Canvas 课程链接" value="${E(currentOrigin)}" ${originLocked ? 'readonly' : ''}>
        </div>
        <div class="row-actions">
          <a id="canvas-token-jump-link" class="btn btn-sm ${jumpUrl ? 'btn-primary' : 'btn-soft is-disabled'}" href="${E(jumpUrl || '#')}" target="_blank" rel="noopener noreferrer">${E(jumpLabel)}</a>
        </div>
        <div class="field-group">
          <label for="canvas-token-input">Access Token <span class="field-hint">在打开的页面找到 Approved Integrations，点 New Access Token（生成一串只给本软件读取用的钥匙）</span></label>
          <input id="canvas-token-input" class="field-input" name="token" type="password" autocomplete="off" placeholder="粘贴生成的 Access Token（留空沿用现存凭据）">
        </div>
        <ul class="wizard-safety-notes">
          <li>密钥只存在你电脑的系统钥匙串 / 本地安全存储里，绝不上传第三方；</li>
          <li>随时可以在 Canvas 页面一键撤销；</li>
          <li>若学校禁用了个人 Token，可<button type="button" class="btn-link" id="canvas-modal-try-demo-btn">先体验示例学期</button>，或等待后续手动导入方式。</li>
        </ul>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">保存并同步</button>
          <button type="button" class="btn btn-soft" id="reuse-canvas-btn">复用本机凭据</button>
        </div>
      </form>
    `);
  }

  function syncModalBodyHtml() {
    const ds = S?.desktop_sync || {};
    const fs = S?.file_sync || {};
    const fd = S?.file_download || {};
    const cs = S?.cloud_sync || {};
    const conn = ds.connection || {};
    const connSaved = conn.status === 'saved' || conn.status === 'legacy';
    const isRunning = ds.status === 'running' || fs.status === 'running' || fd.status === 'running' || cs.status === 'running';
    const selectedCount = (ds.course_scope || []).length;
    const stages = [ds, fs, fd];
    const progress = stages.find(stage => stage.status === 'running');
    const warnings = stages.filter(stage => ['failed', 'partial', 'interrupted'].includes(stage.status));
    const messages = progress ? [progress] : warnings.length ? warnings : [stages.find(stage => stage.message)];
    const isDemo = Boolean(S?.demo_semester);
    const originDisplay = ds.origin && !ds.origin.includes('.invalid') ? ds.origin : '未配置域名';
    const syncFileSum = summarizeFileEntries(fileEntries());
    const availFiles = syncFileSum.displayAvail;
    const totalFiles = syncFileSum.displayTotal;
    const syncFilesText = (fileCountMode !== 'raw' && syncFileSum.bulkCount)
      ? `${availFiles} / ${totalFiles} 项（原 ${syncFileSum.rawAvail}/${syncFileSum.rawTotal} 份）`
      : `${availFiles} / ${totalFiles} 份`;

    return `
      <div class="sync-panel-box">
        ${isDemo ? `
          <div class="sync-status-row"><span>模式</span><strong>离线演示</strong></div>
          <div class="sync-status-row"><span>课程</span><strong>${courses().length} 门</strong></div>
        ` : `
          <div class="sync-status-row"><span>Canvas 域名</span><strong>${E(originDisplay)}</strong></div>
          <div class="sync-status-row"><span>凭据</span><span class="pill ${connSaved ? 'is-good' : 'is-warn'}">${connSaved ? '已关联' : '未关联'}</span></div>
          <div class="sync-status-row"><span>已选课程</span><strong>${selectedCount} 门</strong></div>
          <div class="sync-status-row"><span>本地课件</span><strong>${syncFilesText}</strong></div>
          ${ds.last_success_at ? `<div class="sync-status-row"><span>上次同步</span><strong>${E(fmtFullDate(ds.last_success_at))}</strong></div>` : ''}
          ${messages.map(stage => stage?.message ? `<div class="sync-message-bar">${E(stage.message)}</div>` : '').join('')}
        `}
      </div>
      ${isDemo ? '' : `
        <div class="modal-btn-grid">
          <button type="button" class="btn btn-primary" id="sync-run-live" ${isRunning ? 'disabled' : ''}>${ds.status === 'running' ? '同步中…' : '同步作业与动态'}</button>
          <button type="button" class="btn btn-soft" id="sync-run-files" ${isRunning ? 'disabled' : ''}>${fs.status === 'running' ? '更新中…' : '更新课件目录'}</button>
          <button type="button" class="btn btn-soft" id="sync-batch-download-all" ${isRunning ? 'disabled' : ''}>下载缺失课件</button>
        </div>
        <hr class="modal-divider">
        <div class="row-actions">
          <button type="button" class="btn btn-sm btn-soft" data-open-course-manager>管理课程</button>
          <button type="button" class="btn btn-sm btn-soft" id="open-canvas-setup">配置凭据</button>
          ${!connSaved ? '<button type="button" class="btn btn-sm btn-soft" id="reuse-canvas-btn">复用本机凭据</button>' : ''}
          ${conn.access?.status === 'authorization_required' ? '<button type="button" class="btn btn-sm btn-soft" id="authorize-canvas-btn">授权钥匙串</button>' : ''}
        </div>
      `}
    `;
  }

  function renderSyncModalInner() {
    const box = $('#sync-modal-body');
    if (box) box.innerHTML = syncModalBodyHtml();
  }

  function openSyncModal() {
    showModalHtml('同步中心', `<div id="sync-modal-body" class="settings-stack">${syncModalBodyHtml()}</div>`);
  }

  function openCloudOAuthPrepModal(provider) {
    const names = {
      google_drive: 'Google Drive',
      onedrive: 'OneDrive',
      dropbox: 'Dropbox',
      box: 'Box',
    };
    const label = names[provider] || provider;
    const isGoogle = provider === 'google_drive';
    showModalHtml(`连接 ${label}（授权前 10 秒说明）`, `
      <div class="settings-stack">
        <div class="notice-banner is-plan">
          <span><strong>看到「rclone」请放心点击允许：</strong>浏览器接下来会打开 ${E(label)} 官方登录页，授权页里显示的应用名是运行在你自己电脑上的开源同步组件 <code>rclone</code>（不经过任何第三方服务器），只用来读写专属 <code>CampusKeep</code> 文件夹，看不到你的其他私人文件。</span>
        </div>
        ${isGoogle ? `
          <div class="notice-banner is-warn">
            <span><strong>网络小贴士：</strong>如果你当前在大陆校园网或普通 Wi-Fi 下，请先开启可访问 Google 的网络代理再继续；如果你的学校提供 Microsoft 365 邮箱，也可以直接返回改选 <strong>OneDrive</strong>（内地通常可直连）。</span>
          </div>
        ` : ''}
        <div class="storage-path-box">
          <span class="storage-path-label">授权完成后去哪找课件？</span>
          <span class="meta">打开你的 ${E(label)} 网页或 App，进入 <code>CampusKeep / 我的课程</code> 文件夹，所有讲义 PDF 和 PPT 都会按课名整齐排好，绝不删除你原有文件。</span>
        </div>
        <div class="row-actions">
          <button type="button" class="btn btn-primary" data-confirm-quick-oauth="${E(provider)}">明白，打开浏览器授权</button>
          <button type="button" class="btn btn-ghost" data-close-modal>取消</button>
        </div>
      </div>
    `);
  }

  function openStorageLocationModal() {
    const st = S?.storage || {};
    const curDir = st.current_dir || '';
    const defaultDir = st.default_dir || '';
    const suggested = st.pending_dir || '';
    const isWin = st.platform === 'win32';
    const placeholder = isWin ? '例如 D:\\CampusKeep 或 E:\\CampusKeep' : '例如 /Volumes/MySSD/CampusKeep 或 ~/Documents/CampusKeep';
    showModalHtml('更改课件与数据存放位置', `
      <form id="storage-location-form" class="settings-stack">
        <div class="storage-path-box">
          <span class="storage-path-label">当前目录（已占用 ${fmtSize(st.used_bytes || 0)}）</span>
          <code class="storage-path-value">${E(curDir)}</code>
        </div>
        <div class="field-group">
          <label for="storage-target-input">新存放文件夹 <span class="field-hint">选择磁盘根目录（如 D:\\、E:\\ 或外接盘）会自动创建 CampusKeep 子文件夹</span></label>
          <div class="storage-input-row">
            <input id="storage-target-input" class="field-input" name="target_dir" type="text" required placeholder="${E(placeholder)}" value="${E(suggested)}">
            <button type="button" class="btn btn-soft" id="storage-pick-folder-btn">选择文件夹…</button>
          </div>
        </div>
        <label class="file-row">
          <span class="file-left">
            <input type="checkbox" name="migrate_existing" checked>
            同时迁移现有课件与数据库到新位置（原目录保留作备份，绝不删除）
          </span>
        </label>
        <div id="storage-modal-error" class="wizard-error-bar" hidden></div>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary" id="storage-save-btn">保存并迁移</button>
          ${st.is_custom && defaultDir ? `<button type="button" class="btn btn-soft" id="storage-fill-default-btn" data-default-dir="${E(defaultDir)}">填入默认位置</button>` : ''}
          <button type="button" class="btn btn-ghost" data-close-modal>取消</button>
        </div>
      </form>
    `);
  }

  async function restartAppForStorage(triggerBtn) {
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = '正在重启…';
    }
    try {
      const res = await api({ action: 'restart_app_for_storage' });
      if (res?.restarting) {
        toast('正在重启 CampusKeep，新存储位置即将生效…');
      } else {
        toast(res?.message || '请手动关闭并重新打开 CampusKeep 以使用新位置');
        if (triggerBtn) {
          triggerBtn.disabled = false;
          triggerBtn.textContent = '立即重启生效';
        }
      }
    } catch (err) {
      toast(`重启失败：${humanError(err)}`);
      if (triggerBtn) {
        triggerBtn.disabled = false;
        triggerBtn.textContent = '立即重启生效';
      }
    }
  }

  function openDownloadConsentModal(f, reason) {
    if (downloadBlock(f)) return toast('请在同步中心选择课程，或前往 Canvas 获取原件');
    showModalHtml(reason ? '重新获取课件原件' : '获取课件原件', `
      <div class="file-info">
        <strong>${E(f.name || f.filename)}</strong>
        <span class="meta">${E(courseCode(f))} · ${fmtSize(f.size)}</span>
      </div>
      ${reason ? `<div>${E(humanError(reason))}重新获取原件会保留现有的本机文件。</div>` : ''}
      <form id="download-consent-form" data-key="${E(f.key)}" class="settings-stack">
        <label class="file-row"><span class="file-left"><input type="checkbox" name="consent" checked required> 确认联网获取该课件到本地</span></label>
        <div class="row-actions">
          <button type="submit" class="btn btn-primary">获取</button>
          ${safeLink(f.source, 'Canvas 原页')}
        </div>
      </form>
    `);
  }

  function guardDirtyAndRun(fn) {
    if (draftState?.dirty) {
      if ($('#modal')?.open && $('#discard-draft-confirm')) return;
      const input = document.activeElement;
      const selection = input && typeof input.selectionStart === 'number'
        ? [input.selectionStart, input.selectionEnd, input.selectionDirection] : null;
      showModalHtml('放弃未保存的笔记？', `
        <div class="row-actions">
          <button type="button" class="btn btn-danger" id="discard-draft-confirm">放弃</button>
          <button type="button" class="btn btn-primary" data-close-modal>留下</button>
        </div>
      `);
      const onCloseDraftModal = () => {
        if (draftState?.dirty && input?.isConnected && selection) {
          input.focus({ preventScroll: true });
          input.setSelectionRange(...selection);
        }
      };
      const draftModal = $('#modal');
      activeModalDispose = () => { draftModal?.removeEventListener('close', onCloseDraftModal); };
      draftModal?.addEventListener('close', onCloseDraftModal, { once: true });
      $('#discard-draft-confirm').addEventListener('click', () => { draftState = null; closeModal(); fn(); }, { once: true });
      return;
    }
    fn();
  }

  function navigateTo(hash, prepare = () => {}) {
    if (restoringRoute) return;
    guardDirtyAndRun(() => {
      prepare();
      const nextHash = `#${String(hash).replace(/^#/, '')}`;
      if (location.hash !== nextHash) location.hash = nextHash;
      else commitRoute(location.hash, activeRouteIndex);
    });
  }

  function commitRoute(hash, index) {
    activeRouteHash = hash;
    activeRouteIndex = index;
    clearSingleUndo(false);
    drawerTrigger = null;
    drawer = null;
    draftState = null;
    if (S) renderAll();
  }

  function openTask(key, trigger = document.activeElement) {
    guardDirtyAndRun(() => {
      drawerTrigger = trigger;
      drawer = { kind: 'task', key };
      draftState = { key, dirty: false };
      renderDrawer();
      $('#drawer-layer [data-close-drawer]')?.focus({ preventScroll: true });
    });
  }

  function openNews(key, trigger = document.activeElement) {
    guardDirtyAndRun(() => {
      drawerTrigger = trigger;
      drawer = { kind: 'news', key };
      const item = activities().find((n) => n.key === key);
      if (item && item.read !== true) {
        // 乐观标记已读，一帧内刷新未读角标，后台静默落盘不闪屏
        item.read = true;
        api({ action: 'activity_read', key, read: true }).catch(() => {
          const liveItem = activities().find((n) => n.key === key);
          if (liveItem) liveItem.read = false;
          renderAll({ background: true });
        });
      }
      renderAll();
    });
  }

  async function openFile(key, reveal = false) {
    const f = fileEntries().find((x) => x.key === key);
    if (!f) return toast('找不到该文件记录');
    if (fileBlock[f.status]) return toast(fileBlock[f.status] + '，请前往 Canvas 核对');
    if (f.status !== 'AVAILABLE') {
      return openDownloadConsentModal(f, f.status === 'MISSING_LOCAL' && 'local_file_missing_local');
    }
    try {
      await api({ action: reveal ? 'reveal_local_file' : 'open_local_file', key });
      toast(reveal ? `已在 ${revealAppName()} 中定位` : `已请求打开 ${f.name || '本地文件'}`);
    } catch (err) {
      if (['local_file_changed', 'local_file_missing', 'local_file_missing_local'].includes(err.message)) {
        openDownloadConsentModal(f, err);
      } else toast(humanError(err));
    }
  }

  async function openCoursesFolder() {
    try {
      await api({ action: 'open_courses_folder' });
      toast(`已在 ${revealAppName()} 打开本地课程文件夹`);
    } catch (err) {
      toast(`未能打开文件夹：${humanError(err)}`);
    }
  }

  function genOperationId() {
    if (window.crypto?.randomUUID) return window.crypto.randomUUID().replace(/-/g, '').toLowerCase();
    let out = '';
    while (out.length < 32) out += Math.floor(Math.random() * 16).toString(16);
    return out.slice(0, 32);
  }

  const taskOpSeq = new Map();
  const taskSaveChains = new Map();
  const taskStatusRecovery = new Map();
  // key -> 当前已发出但尚未返回的个人字段补丁；refresh() 只能更新确认快照，
  // 不能覆盖这些仍在飞行中的本地意图。
  const taskPatchRecovery = new Map();

  function taskEditFields(task) {
    return {
      note: task.note ?? '',
      personal_due: personalDueOf(task) ?? null,
      status: taskStatusRecovery.get(task.key)?.confirmed ?? task.status ?? 'todo',
    };
  }

  function taskPatchBaseline(task, patch) {
    return Object.fromEntries(Object.keys(patch).filter((field) => field !== 'status')
      .map((field) => [field, { present: Object.prototype.hasOwnProperty.call(task || {}, field), value: task?.[field] }]));
  }

  function overlayInFlightTaskState(nextState) {
    if (!nextState || !Array.isArray(nextState.tasks)) return nextState;
    const byKey = new Map(nextState.tasks.map((task) => [task.key, task]));
    // 必须在任何乐观补丁写入前读取服务器状态；叠加后的 S 不是确认基线。
    for (const [key, recovery] of taskStatusRecovery) {
      const current = byKey.get(key);
      if (current) recovery.confirmed = current.status || 'todo';
    }
    for (const [key, patches] of taskPatchRecovery) {
      const current = byKey.get(key);
      if (!current) continue;
      for (const entry of patches) {
        entry.confirmed = taskPatchBaseline(current, entry.patch);
        entry.fields = taskEditFields(current);
      }
      for (const entry of patches) Object.assign(current, entry.patch);
    }
    for (const [key, recovery] of taskStatusRecovery) {
      const latestSeq = taskOpSeq.get(key);
      const latest = recovery.pending.get(latestSeq);
      const current = byKey.get(key);
      if (current && latest?.optimistic) current.status = latest.status;
    }
    return nextState;
  }

  function beginTaskStatus(key, seq, status, optimistic = true) {
    let recovery = taskStatusRecovery.get(key);
    if (!recovery) {
      recovery = { confirmed: tasks().find((x) => x.key === key)?.status || 'todo', pending: new Map() };
      taskStatusRecovery.set(key, recovery);
    }
    recovery.pending.set(seq, { status, optimistic });
  }

  function finishTaskStatus(key, seq) {
    const recovery = taskStatusRecovery.get(key);
    if (!recovery || !recovery.pending.delete(seq)) return;
    // 失败帧不能成为基线；只在最后确认值上叠加仍有效的最新乐观操作。
    const pending = recovery.pending.get(taskOpSeq.get(key));
    const status = pending?.optimistic ? pending.status : recovery.confirmed;
    const current = tasks().find((x) => x.key === key);
    if (current) current.status = status;
    syncTaskFormStatus(key, status);
    syncNativeReminders();
    if (!recovery.pending.size) taskStatusRecovery.delete(key);
  }

  function enqueueTaskSave(key, fn) {
    const prev = taskSaveChains.get(key) || Promise.resolve();
    const next = prev.catch(() => {}).then(fn);
    taskSaveChains.set(key, next);
    const cleanup = () => {
      if (taskSaveChains.get(key) === next) taskSaveChains.delete(key);
    };
    next.then(cleanup, cleanup);
    return next;
  }

  async function saveTaskPatch(key, patch, retried = false, expectedSeq = null, form = null) {
    return enqueueTaskSave(key, async () => {
      if (expectedSeq !== null && taskOpSeq.get(key) !== expectedSeq) {
        return { ok: true, superseded: true };
      }
      const t = tasks().find((x) => x.key === key);
      if (!t) throw Error('task_not_found');
      const inFlight = taskPatchRecovery.get(key) || [];
      const entry = { patch, confirmed: taskPatchBaseline(t, patch), fields: taskEditFields(t) };
      const baseline = form?.baseline ?? entry.fields;
      let saved = false;
      inFlight.push(entry);
      taskPatchRecovery.set(key, inFlight);
      try {
        // 刷新会把本地补丁叠加到 S，冲突检查必须使用叠加前的字段。
        for (;;) {
          const current = tasks().find((x) => x.key === key);
          const revision = current?.personal_revision;
          if (!/^[0-9a-f]{64}$/.test(revision)) throw Error('invalid_task_revision');
          const previous = form?.pendingSave;
          const fields = Object.keys(patch);
          const replay = previous && JSON.stringify(previous.patch) === JSON.stringify(patch)
            && (previous.expected_revision === revision || fields.every(k => entry.fields[k] === patch[k]));
          if (!replay && fields.some(k => entry.fields[k] !== baseline[k])) {
            throw Error('task_revision_conflict');
          }
          const body = replay ? previous : { action: 'task', key, operation_id: genOperationId(), patch, expected_revision: revision };
          if (form) form.pendingSave = body;
          let res;
          try {
            res = await api(body);
          } catch (err) {
            if (err?.message !== 'task_revision_conflict') throw err;
            if (form) delete form.pendingSave;
            if (retried || !await refresh()) throw err;
            if (expectedSeq !== null && taskOpSeq.get(key) !== expectedSeq) return { ok: true, superseded: true };
            retried = true;
            continue;
          }
          stateObservationWatermark = ++stateRequestSequence;
          if (patch.status !== undefined && taskStatusRecovery.has(key)) taskStatusRecovery.get(key).confirmed = patch.status;
          const latest = tasks().find((x) => x.key === key);
          if (latest && /^[0-9a-f]{64}$/.test(res?.personal_revision)) {
            latest.personal_revision = res.personal_revision;
          }
          if (form) Object.assign(form.baseline, patch);
          saved = true;
          return res;
        }
      } finally {
        const currentPatches = taskPatchRecovery.get(key);
        if (saved && form) delete form.pendingSave;
        if (currentPatches) {
          const index = currentPatches.indexOf(entry);
          if (index >= 0) currentPatches.splice(index, 1);
          if (!currentPatches.length) taskPatchRecovery.delete(key);
        }
        if (!saved) {
          const current = tasks().find((x) => x.key === key);
          if (current) {
            for (const [field, baseline] of Object.entries(entry.confirmed)) {
              if (baseline.present) current[field] = baseline.value;
              else delete current[field];
            }
          }
          // 只恢复任务投影，不重绘或覆盖失败后仍在编辑的表单。
          syncNativeReminders();
        }
      }
    });
  }

  function syncTaskFormStatus(key, status) {
    const form = $('#task-edit');
    if (form?.dataset.key !== key) return;
    // 脏草稿不能整表重绘，但独立完成操作仍须同步隐藏状态与按钮。
    form.elements.status.value = status;
    const button = form.querySelector('[data-complete]');
    if (button) button.textContent = status === 'done' ? '恢复待交' : '标为已处理';
  }

  async function togglePersonalComplete(key) {
    const t = tasks().find((x) => x.key === key);
    if (!t) return;
    const prevStatus = t.status || 'todo';
    const nextStatus = prevStatus === 'done' ? 'todo' : 'done';
    const mySeq = (taskOpSeq.get(key) || 0) + 1;
    taskOpSeq.set(key, mySeq);
    beginTaskStatus(key, mySeq, nextStatus);
    // 乐观更新：一帧内立刻反馈勾选状态与撤销条，按 key 串行化提交且仅最新操作允许回滚
    t.status = nextStatus;
    syncTaskFormStatus(key, nextStatus);
    const undoItem = { key, title: t.title, patch: { status: prevStatus } };
    setSingleUndo(undoItem);
    renderAll();
    try {
      await saveTaskPatch(key, { status: nextStatus }, false, mySeq);
      if (taskOpSeq.get(key) === mySeq) syncNativeReminders();
    } catch (err) {
      if (taskOpSeq.get(key) === mySeq) {
        finishTaskStatus(key, mySeq);
        if (lastSingleUndo === undoItem) clearSingleUndo(false);
        renderAll();
        toast(`更新失败：${humanError(err)}`);
      }
    } finally {
      finishTaskStatus(key, mySeq);
    }
  }

  async function downloadCalendar(mode = 'both') {
    try {
      const res = await api({ action: 'export_calendar_ics', mode });
      toast(res?.display_path ? `已导出至 ${res.display_path}，双击可导入系统日历` : '已导出至「下载」文件夹，双击可导入系统日历');
    } catch (err) {
      toast(`导出失败：${humanError(err)}`);
    }
  }

  function markFormDirty() {
    const form = $('#task-edit');
    if (!form) return;
    form.dataset.dirty = 'true';
    draftState = { key: form.dataset.key, dirty: true };
    const badge = $('#save-state');
    if (badge) { badge.className = 'save-badge is-dirty'; badge.textContent = '未保存'; }
  }

  // ==================== 事件委派 ====================
  document.addEventListener('click', async (e) => {
    const el = e.target;

    if (el.closest('#theme-toggle')) { toggleTheme(); return; }

    const setThemeBtn = el.closest('[data-set-theme]');
    if (setThemeBtn) {
      const theme = setThemeBtn.dataset.setTheme;
      localThemeOverride = theme;
      applyTheme(theme);
      renderAll();
      try {
        await api({ action: 'workspace_preferences', theme });
        await confirmLocalMutation();
        await refresh();
      } catch { /* 静默 */ }
      return;
    }

    if (el.closest('#refresh')) { refresh(); return; }

    const goBtn = el.closest('[data-go]');
    if (goBtn) {
      e?.preventDefault?.();
      navigateTo(goBtn.dataset.go, () => {
        if (goBtn.hasAttribute('data-close-modal')) closeModal();
      });
      return;
    }

    const routeLink = el.closest('a[href^="#"]');
    if (routeLink && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey && (!routeLink.target || routeLink.target === '_self')) {
      e?.preventDefault?.();
      navigateTo(routeLink.getAttribute('href'));
      return;
    }

    // Windows 独立桌面窗口内点击外部链接，显式交给系统默认浏览器打开，避免在应用窗口内套娃弹窗
    const extLink = el.closest('a[target="_blank"][href^="http"]');
    if (extLink && window.pywebview?.api?.open_external) {
      const href = extLink.getAttribute('href') || '';
      if (href.startsWith('https://') || href.startsWith('http://')) {
        e.preventDefault();
        window.pywebview.api.open_external(href).catch(() => {});
        return;
      }
    }

    if (el.closest('[data-close-modal]')) { closeModal(); return; }
    const modalEl = $('#modal');
    if (modalEl?.open && el === modalEl) { closeModal(); return; }

    // 示例学期进入 / 退出事件
    if (el.closest('#wizard-try-demo-btn, #onboard-try-demo-btn, #canvas-modal-try-demo-btn')) {
      e?.preventDefault?.();
      closeModal();
      await setDemoMode(true);
      return;
    }
    if (el.closest('#exit-demo-connect-btn')) {
      e?.preventDefault?.();
      await setDemoMode(false, { openWizardOnExit: true });
      return;
    }

    // 欢迎与配置引导事件
    const openWizBtn = el.closest('[data-open-welcome-wizard]');
    if (openWizBtn) {
      openWelcomeWizard(Number(openWizBtn.dataset.openWelcomeWizard || 0));
      return;
    }
    if (el.closest('[data-wizard-close],#wizard-finish-btn')) {
      const finished = Boolean(el.closest('#wizard-finish-btn'));
      await closeWelcomeWizard(true);
      if (finished) toast('欢迎使用 CampusKeep，随时可在设置中重新打开引导');
      return;
    }
    const wizardEl = $('#welcome-wizard');
    if (wizardEl?.open && el === wizardEl) {
      await closeWelcomeWizard(true);
      return;
    }
    const wizStepBtn = el.closest('[data-wizard-step]');
    if (wizStepBtn && welcomeWizardOpen) {
      welcomeWizardError = '';
      welcomeWizardStep = Math.max(0, Math.min(3, Number(wizStepBtn.dataset.wizardStep) || 0));
      renderWelcomeWizard();
      return;
    }
    const wizGotoBtn = el.closest('[data-wizard-goto]');
    if (wizGotoBtn) {
      const dest = wizGotoBtn.dataset.wizardGoto;
      await closeWelcomeWizard(true);
      if (dest) navigateTo(dest);
      return;
    }
    const schoolPickBtn = el.closest('[data-school-pick]');
    if (schoolPickBtn) {
      const prefix = schoolPickBtn.dataset.schoolPick;
      const pickedOrigin = schoolPickBtn.dataset.schoolOrigin || '';
      const pickedName = schoolPickBtn.dataset.schoolName || '';
      const originInp = $(`#${prefix}-origin-input`);
      if (originInp && !originInp.readOnly) {
        originInp.value = pickedOrigin;
        if (prefix === 'wizard') welcomeWizardOriginDraft = pickedOrigin;
      }
      selectedSchoolNames[prefix] = pickedName;
      syncTokenJumpButton(prefix, pickedOrigin, pickedName);
      const grid = $(`#${prefix}-school-grid`);
      if (grid) {
        grid.querySelectorAll('[data-school-pick]').forEach((btn) => {
          const sameOrigin = (btn.dataset.schoolOrigin || '').toLowerCase() === pickedOrigin.toLowerCase();
          const sameName = !pickedName || (btn.dataset.schoolName || '') === pickedName;
          btn.classList.toggle('is-selected', sameOrigin && sameName);
        });
      }
      if (pickedName) toast(`已选择 ${pickedName}，可点击下方按钮直达 Token 申请页`);
      return;
    }

    if (el.closest('#wizard-token-jump-link')) {
      const jump = el.closest('#wizard-token-jump-link');
      const inp = $('#wizard-origin-input');
      const norm = normalizeCanvasOrigin(inp?.value || '');
      if (!norm) {
        e.preventDefault();
        welcomeWizardError = '请先在上方选择你的学校，或粘贴任意 Canvas 课程页链接';
        renderWelcomeWizard();
      } else {
        jump.href = `${norm}/profile/settings`;
      }
      return;
    }
    if (el.closest('#wizard-reuse-canvas-btn')) {
      welcomeWizardBusy = true;
      welcomeWizardError = '';
      renderWelcomeWizard();
      try {
        await api({ action: 'reuse_canvas_connection', confirm: true });
        await api({ action: 'discover_courses', consent: true }).catch(() => {});
        await refresh();
        welcomeWizardStep = 2;
        toast('已关联本机已有 Canvas 凭据');
      } catch (err) {
        welcomeWizardError = humanError(err);
      } finally {
        welcomeWizardBusy = false;
        renderWelcomeWizard();
      }
      return;
    }
    if (el.closest('#wizard-courses-select-all')) {
      const next = new Set();
      document.querySelectorAll('#wizard-courses-form input[name="wizard_course"]').forEach((c) => { c.checked = true; next.add(Number(c.value)); });
      welcomeWizardCourseDraft = next;
      return;
    }
    if (el.closest('#wizard-courses-clear-all')) {
      document.querySelectorAll('#wizard-courses-form input[name="wizard_course"]').forEach((c) => { c.checked = false; });
      welcomeWizardCourseDraft = new Set();
      return;
    }
    if (el.closest('#wizard-refresh-courses-btn')) {
      welcomeWizardBusy = true;
      welcomeWizardError = '';
      renderWelcomeWizard();
      try {
        await api({ action: 'discover_courses', consent: true });
        await refresh();
        toast('已刷新 Canvas 课程列表');
      } catch (err) {
        welcomeWizardError = humanError(err);
      } finally {
        welcomeWizardBusy = false;
        renderWelcomeWizard();
      }
      return;
    }

    if (el.closest('[data-close-drawer]') || el.id === 'drawer-layer') {
      e?.preventDefault?.();
      guardDirtyAndRun(() => { drawer = null; draftState = null; renderDrawer(); });
      return;
    }

    // 附件按钮优先于整行点击
    const fileBtn = el.closest('[data-file],[data-download],[data-reveal]');
    if (fileBtn) {
      e.stopPropagation();
      const { file, download, reveal } = fileBtn.dataset;
      await openFile(file || download || reveal, !!reveal);
      return;
    }

    const completeBtn = el.closest('[data-complete]');
    if (completeBtn) {
      e.stopPropagation();
      completeBtn.disabled = true;
      await togglePersonalComplete(completeBtn.dataset.complete);
      if (completeBtn.isConnected) completeBtn.disabled = false;
      return;
    }

    const taskCard = el.closest('[data-card-task]');
    const taskTrigger = el.closest('[data-task]');
    if (taskCard ? !el.closest('button, a, input, label, select, textarea, .due-check, [data-action]') : taskTrigger) {
      openTask(taskCard ? taskCard.dataset.cardTask : taskTrigger.dataset.task, taskTrigger || taskCard.querySelector('[data-task]'));
      return;
    }

    const newsTrigger = el.closest('[data-news]');
    if (newsTrigger) { openNews(newsTrigger.dataset.news, newsTrigger); return; }

    const readBtn = el.closest('[data-read]');
    if (readBtn) {
      const k = readBtn.dataset.read;
      const item = activities().find((n) => n.key === k);
      if (!item) return;
      const prevRead = Boolean(item.read);
      const nextRead = !prevRead;
      item.read = nextRead;
      renderAll();
      try {
        await api({ action: 'activity_read', key: k, read: nextRead });
      } catch (err) {
        const liveItem = activities().find((n) => n.key === k);
        if (liveItem) liveItem.read = prevRead;
        renderAll({ background: true });
        toast(humanError(err));
      }
      return;
    }

    const readAllBtn = el.closest('#read-all-news');
    if (readAllBtn) {
      const scopedList = activities().filter((n) => (!newsCourseFilter || scopeOf(n) === newsCourseFilter) && !n.read);
      const keys = scopedList.map((n) => n.key);
      if (!keys.length) return;
      scopedList.forEach((n) => { n.read = true; });
      renderAll();
      toast(`已标 ${keys.length} 条动态为已读`);
      try {
        await api({ action: 'activity_read', keys, read: true });
      } catch (err) {
        const keySet = new Set(keys);
        activities().forEach((n) => { if (keySet.has(n.key)) n.read = false; });
        renderAll({ background: true });
        toast(humanError(err));
      }
      return;
    }

    if (el.closest('#dismiss-undo-action')) {
      clearSingleUndo();
      return;
    }

    if (el.closest('#undo-action') && lastSingleUndo) {
      const item = lastSingleUndo;
      if (item.pending) return;
      clearTimeout(singleUndoTimer);
      singleUndoTimer = null;
      item.pending = true;
      item.failed = false;
      const mySeq = (taskOpSeq.get(item.key) || 0) + 1;
      taskOpSeq.set(item.key, mySeq);
      beginTaskStatus(item.key, mySeq, item.patch.status, false);
      renderAll();
      try {
        const result = await saveTaskPatch(item.key, item.patch, false, mySeq);
        if (!result?.superseded && taskOpSeq.get(item.key) === mySeq) {
          const current = tasks().find((x) => x.key === item.key);
          if (current && item.patch?.status !== undefined) current.status = item.patch.status;
          if (current) syncTaskFormStatus(item.key, current.status || 'todo');
          syncNativeReminders();
        }
        if (lastSingleUndo === item) clearSingleUndo();
        toast(result?.superseded ? '已有更新操作，保留最新状态' : '已撤销');
      } catch (err) {
        if (lastSingleUndo === item) {
          // 请求失败时保留重试入口，不再自动倒计时；新操作、关闭或换页仍会收起。
          item.pending = false;
          item.failed = true;
          renderAll({ background: true });
        }
        toast(`撤销失败，请重试：${humanError(err)}`);
      } finally {
        finishTaskStatus(item.key, mySeq);
        renderAll({ background: true });
      }
      return;
    }

    if (el.closest('#onboard-enable-auto-dl')) {
      try {
        await api({ action: 'workspace_preferences', welcome_dismissed: true, auto_download_files: true });
        await confirmLocalMutation();
        await refresh();
        toast('已开启自动本地课件同步（已存在文件不会重复下载）');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#onboard-dismiss')) {
      try {
        await api({ action: 'workspace_preferences', welcome_dismissed: true });
        await confirmLocalMutation();
        await refresh();
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const newTaskTrigger = el.closest('[data-new-task]');
    if (newTaskTrigger) { openNewTaskModal(newTaskTrigger.dataset.newTask || ''); return; }

    const ledgerTrigger = el.closest('[data-check-material-ledger]');
    if (ledgerTrigger) { loadMaterialLedger(ledgerTrigger.dataset.checkMaterialLedger || ''); return; }

    if (el.closest('#manage-courses,[data-open-course-manager]')) { openCourseManagerModal(); return; }
    if (el.closest('#open-canvas-setup')) { openCanvasSetupModal(); return; }
    if (el.closest('#sync-open,#trigger-manual-sync-modal,[data-open-sync-modal]')) { openSyncModal(); return; }
    if (el.closest('#open-courses-folder-btn')) { openCoursesFolder(); return; }
    if (el.closest('[data-open-storage-modal]')) { openStorageLocationModal(); return; }
    const restartStorageBtn = el.closest('[data-restart-storage]');
    if (restartStorageBtn) { restartAppForStorage(restartStorageBtn); return; }
    const fillDefBtn = el.closest('#storage-fill-default-btn');
    if (fillDefBtn) {
      const inp = $('#storage-target-input');
      if (inp) { inp.value = fillDefBtn.dataset.defaultDir || ''; inp.focus(); }
      return;
    }
    const pickFolderBtn = el.closest('#storage-pick-folder-btn');
    if (pickFolderBtn) {
      pickFolderBtn.disabled = true;
      const origTxt = pickFolderBtn.textContent;
      pickFolderBtn.textContent = '等待选择…';
      try {
        const res = await api({ action: 'pick_storage_folder' });
        if (res?.path) {
          const inp = $('#storage-target-input');
          if (inp) inp.value = res.path;
          const errBox = $('#storage-modal-error');
          if (errBox) { errBox.hidden = true; errBox.textContent = ''; }
        }
      } catch (err) {
        toast(humanError(err));
      } finally {
        pickFolderBtn.disabled = false;
        pickFolderBtn.textContent = origTxt;
      }
      return;
    }

    const icsBtn = el.closest('[data-download-ics]');
    if (icsBtn) { downloadCalendar(icsBtn.dataset.downloadIcs || 'both'); return; }

    // 待交页切换
    const dueTabBtn = el.closest('[data-due-tab]');
    if (dueTabBtn) { dueTab = dueTabBtn.dataset.dueTab; renderAll(); return; }

    const dueCourseBtn = el.closest('[data-due-course]');
    if (dueCourseBtn) { dueCourseFilter = dueCourseBtn.dataset.dueCourse; renderAll(); return; }

    // 资料页双栏切换
    if (el.closest('#files-load-more-btn')) {
      fileListLimit += 200;
      renderAll();
      return;
    }

    const fileView = routeState.page === 'course' ? courseFiles : library;
    const treeToggle = el.closest('#folder-tree-toggle');
    if (treeToggle) {
      openTreeScope = openTreeScope === fileView.scope ? null : fileView.scope;
      treeToggle.setAttribute('aria-expanded', openTreeScope !== null);
      return;
    }
    if (el.closest('#reset-file-browse')) {
      fileView.search = '';
      fileView.category = 'all';
      renderAll();
      return;
    }
    const jumpFolderBtn = el.closest('[data-jump-course-folder]');
    if (jumpFolderBtn) {
      navigateTo('files', () => {
        library = {...emptyFileView, scope: jumpFolderBtn.dataset.jumpCourseFolder, folder: jumpFolderBtn.dataset.jumpFolderKey};
      });
      return;
    }
    const fcBtn = el.closest('[data-file-course]');
    if (fcBtn) {
      library.scope = fcBtn.dataset.fileCourse;
      library.folder = '';
      if (library.scope) library.category = 'all';
      renderAll();
      return;
    }
    const fCatBtn = el.closest('[data-file-cat]');
    if (fCatBtn) {
      fileView.category = fCatBtn.dataset.fileCat;
      if (fileView.category !== 'all') fileView.folder = '';
      renderAll();
      $('.file-categories .active')?.focus({ preventScroll: true });
      return;
    }
    const toggleFolderBtn = el.closest('[data-toggle-folder]');
    if (toggleFolderBtn) {
      e.stopPropagation();
      const fk = toggleFolderBtn.dataset.toggleFolder;
      if (fk) {
        if (expandedFolders.has(fk)) expandedFolders.delete(fk);
        else expandedFolders.add(fk);
        renderAll();
        document.querySelector(`[data-toggle-folder="${CSS.escape(fk)}"]`)?.focus({ preventScroll: true });
      }
      return;
    }
    if (el.closest('[data-toggle-bulk-notice]')) {
      bulkNoticeExpanded = !bulkNoticeExpanded;
      renderAll();
      return;
    }
    const modeBtn = el.closest('[data-file-count-mode]');
    if (modeBtn) {
      const nextMode = modeBtn.dataset.fileCountMode === 'raw' ? 'raw' : 'grouped';
      if (fileCountMode !== nextMode) {
        fileCountMode = nextMode;
        try { localStorage.setItem('ck_file_count_mode', nextMode); } catch {}
        renderAll();
      }
      return;
    }
    const jumpBulkBtn = el.closest('[data-jump-bulk-folder]');
    if (jumpBulkBtn) {
      fileView.scope = jumpBulkBtn.dataset.jumpBulkScope;
      fileView.folder = jumpBulkBtn.dataset.jumpBulkFolder;
      fileView.category = 'all';
      fileView.search = '';
      renderAll();
      return;
    }
    const fFolderBtn = el.closest('[data-file-folder]');
    if (fFolderBtn) {
      fileView.folder = fFolderBtn.dataset.fileFolder;
      fileView.category = 'all';
      renderAll();
      if (fFolderBtn.closest('#file-tree-list')) $('#file-tree-list .active')?.focus({ preventScroll: true });
      return;
    }

    // 一键完整串联同步（作业提交状态 -> 官方目录 -> 可选自动下载缺失课件）
    if (el.closest('#quick-full-sync-btn')) {
      const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
      if (!selected.length) { toast('请先在管理课程中勾选至少一门课程'); return; }
      try {
        await startSyncChain(selected);
        toast('已启动全量同步：将依次更新提交状态与官方课件目录');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    // 配置自动同步（打开+定时 30/60/120/240 分钟 / 仅打开自动同步 / 仅手动）
    const autoSyncBtn = el.closest('[data-set-auto-sync],#enable-launch-sync-btn');
    if (autoSyncBtn) {
      const choice = autoSyncBtn.dataset.setAutoSync || 'periodic';
      // 已经是自动时再点「自动」不能把用户在高级设置里选的频率改回默认值。
      if (choice === 'auto' && (S?.auto_sync?.mode || 'manual') !== 'manual') return;
      const mode = choice === 'auto' ? 'periodic' : choice;
      const interval = Number(autoSyncBtn.dataset.syncInterval || 120);
      const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
      if (mode !== 'manual' && !selected.length) { toast('请先勾选至少一门课程'); return; }
      try {
        await api({
          action: 'configure_auto_sync',
          mode,
          courses: mode === 'manual' ? [] : selected,
          interval,
          consent: mode !== 'manual',
          recovery_consent: mode !== 'manual',
        });
        await confirmLocalMutation();
        await refresh();
        const label = mode === 'manual'
          ? '已切换为仅手动同步'
          : (mode === 'launch' ? '已开启：每次打开自动同步与上传' : `已开启：打开 + 每 ${interval} 分钟自动同步与上传`);
        toast(label);
      } catch (err) { toast(humanError(err)); }
      return;
    }

    // 批量下载缺失文件
    const batchDlBtn = el.closest('#batch-download-missing,#sync-batch-download-all');
    if (batchDlBtn) {
      const payload = { action: 'download_course_files', consent: true };
      if (batchDlBtn.dataset.batchScope) payload.scope = batchDlBtn.dataset.batchScope;
      if (batchDlBtn.dataset.batchKeys) payload.keys = batchDlBtn.dataset.batchKeys.split(',');
      try {
        const res = await api(payload);
        await refresh();
        if (res.status === 'available') toast('当前范围内文件已全部在本地就绪');
        else toast(`已启动批量下载（共 ${res.total || ''} 份，已有文件自动跳过）`);
      } catch (err) { toast(humanError(err)); }
      return;
    }

    // 动态筛选
    const nfBtn = el.closest('[data-news-filter]');
    if (nfBtn) { newsFilter = nfBtn.dataset.newsFilter; renderAll(); return; }

    const ncBtn = el.closest('[data-news-course]');
    if (ncBtn) { newsCourseFilter = ncBtn.dataset.newsCourse; renderAll(); return; }

    // AI 操作
    const quickAiBtn = el.closest('[data-ai-quick-enable]');
    if (quickAiBtn) {
      const key = quickAiBtn.dataset.aiQuickEnable;
      try {
        await api({ action: 'ai_settings', enabled: true, provider: 'mock', model: 'offline-extractive' });
        await confirmLocalMutation();
        await refresh();
        await runAiSummarize(key, false);
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const runAiBtn = el.closest('[data-run-ai]');
    if (runAiBtn) {
      await runAiSummarize(runAiBtn.dataset.runAi, runAiBtn.dataset.aiRetry === 'true');
      return;
    }

    const clearAiBtn = el.closest('[data-clear-ai]');
    if (clearAiBtn) {
      try {
        await api({ action: 'ai_clear', key: clearAiBtn.dataset.clearAi });
        await confirmLocalMutation();
        await refresh();
        toast('已清除该条 AI 总结缓存');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const presetAiBtn = el.closest('[data-ai-preset]');
    if (presetAiBtn) {
      const form = $('#ai-settings-form');
      if (!form) return;
      const presets = {
        openai: { base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
        deepseek: { base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
        gemini: { base_url: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-flash' },
        openrouter: { base_url: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4o-mini' },
        ollama: { base_url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b' },
      };
      const p = presets[presetAiBtn.dataset.aiPreset];
      if (p) {
        form.elements.enabled.checked = true;
        form.elements.base_url.value = p.base_url;
        form.elements.model.value = p.model;
        form.dispatchEvent(new Event('input', { bubbles: true }));
        toast(presetAiBtn.dataset.aiPreset === 'ollama' ? '已填入本地 Ollama 预设（无需 API Key），点击保存即可' : '已填入预设，填写 API Key 后点击保存');
      }
      return;
    }

    const aiAuthTabBtn = el.closest('[data-ai-auth-tab]');
    if (aiAuthTabBtn) {
      aiAuthTab = aiAuthTabBtn.dataset.aiAuthTab || 'oauth';
      renderAll();
      return;
    }

    const aiOauthLoginBtn = el.closest('[data-ai-oauth-login]');
    if (aiOauthLoginBtn) {
      const provider = aiOauthLoginBtn.dataset.aiOauthLogin;
      try {
        await api({ action: 'ai_oauth_start', provider, consent: true });
        await refresh();
        toast('请在浏览器中完成账号授权');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const aiOauthImportBtn = el.closest('[data-ai-oauth-import]');
    if (aiOauthImportBtn) {
      const provider = aiOauthImportBtn.dataset.aiOauthImport;
      try {
        await api({ action: 'ai_oauth_import_local', provider, consent: true });
        await confirmLocalMutation();
        await refresh();
        toast('已导入本机账号并启用');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const aiOauthUseBtn = el.closest('[data-ai-oauth-use]');
    if (aiOauthUseBtn) {
      const provider = aiOauthUseBtn.dataset.aiOauthUse;
      const meta = S?.ai_settings?.oauth?.providers?.[provider] || {};
      try {
        await api({
          action: 'ai_settings',
          enabled: true,
          provider,
          model: meta.default_model || '',
          summary_mode: S?.ai_settings?.summary_mode || 'manual_single',
          enable_summary: S?.ai_settings?.enable_summary !== false,
          enable_translate: S?.ai_settings?.enable_translate !== false,
        });
        await confirmLocalMutation();
        await refresh();
        toast(`已切换至 ${meta.label || provider}`);
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const aiOauthDiscBtn = el.closest('[data-ai-oauth-disconnect]');
    if (aiOauthDiscBtn) {
      const provider = aiOauthDiscBtn.dataset.aiOauthDisconnect;
      try {
        await api({ action: 'ai_oauth_disconnect', provider });
        await confirmLocalMutation();
        await refresh();
        toast('已断开账号连接');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#ai-oauth-cancel-btn')) {
      try {
        await api({ action: 'ai_oauth_cancel' });
        await refresh();
        toast('已取消授权');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const copyTextBtn = el.closest('[data-copy-text]');
    if (copyTextBtn) {
      try {
        await navigator.clipboard.writeText(copyTextBtn.dataset.copyText || '');
        toast('已复制');
      } catch { toast('复制失败'); }
      return;
    }

    const aiContentBtn = el.closest('[data-ai-content-mode]');
    if (aiContentBtn) {
      const form = $('#ai-settings-form');
      if (form?.elements.content_mode) {
        const mode = aiContentBtn.dataset.aiContentMode;
        form.elements.content_mode.value = mode;
        form.dispatchEvent(new Event('input', { bubbles: true }));
        form.querySelectorAll('[data-ai-content-mode]').forEach((b) => {
          const on = b.dataset.aiContentMode === mode;
          b.classList.toggle('selected', on);
          const spans = b.querySelectorAll('span');
          if (spans.length > 1) spans[1].remove();
          if (on) b.insertAdjacentHTML('beforeend', '<span>✓</span>');
        });
      }
      return;
    }

    const aiSummaryModeBtn = el.closest('[data-ai-summary-mode]');
    if (aiSummaryModeBtn) {
      const form = $('#ai-settings-form');
      if (form?.elements.summary_mode) {
        const mode = aiSummaryModeBtn.dataset.aiSummaryMode;
        form.elements.summary_mode.value = mode;
        form.dispatchEvent(new Event('input', { bubbles: true }));
        form.querySelectorAll('[data-ai-summary-mode]').forEach((b) => {
          const on = b.dataset.aiSummaryMode === mode;
          b.classList.toggle('selected', on);
          const spans = b.querySelectorAll('span');
          if (spans.length > 1) spans[1].remove();
          if (on) b.insertAdjacentHTML('beforeend', '<span>✓</span>');
        });
      }
      return;
    }

    const aiBatchBtn = el.closest('#ai-batch-run-btn');
    if (aiBatchBtn) {
      try {
        await api({ action: 'ai_summarize_batch', scope: aiBatchBtn.dataset.aiBatchScope || 'announcements', consent: true });
        await refresh();
        toast('已启动批量 AI 总结/翻译（跳过已缓存条目）');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const settingsTabBtn = el.closest('[data-settings-tab]');
    if (settingsTabBtn) {
      navigateTo(`settings?tab=${settingsTabBtn.dataset.settingsTab}`, () => {
        settingsTab = settingsTabBtn.dataset.settingsTab;
      });
      return;
    }

    const toneBtn = el.closest('[data-set-course-tone]');
    if (toneBtn) {
      const sc = toneBtn.dataset.toneScope;
      const tone = toneBtn.dataset.setCourseTone;
      if (sc && tone !== undefined) {
        try {
          await api({ action: 'workspace_preferences', course_tones: { [sc]: tone } });
          await confirmLocalMutation();
          await refresh();
          toast('课程主题色已更新');
        } catch (err) { toast(humanError(err)); }
      }
      return;
    }

    const updPolBtn = el.closest('[data-set-update-policy]');
    if (updPolBtn) {
      try {
        await api({ action: 'app_update_policy', policy: updPolBtn.dataset.setUpdatePolicy });
        await confirmLocalMutation();
        await refresh();
        toast('软件更新策略已保存');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#check-update-btn')) {
      try {
        await api({ action: 'check_app_update', manual: true });
        await refresh();
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#install-update-btn')) {
      try {
        await api({ action: 'install_app_update', consent: true, auto_apply: true });
        await refresh();
        toast('正在下载并校验新版本，校验通过后将自动重启…');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#apply-update-btn')) {
      try {
        await api({ action: 'apply_app_update', consent: true });
        await refresh();
        toast('正在应用新版本并重启 CampusKeep…');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#dismiss-update-banner')) {
      const upd = S?.app_update || {};
      dismissedUpdateKey = `${upd.latest_version}:${upd.status}`;
      renderAll();
      return;
    }

    const pickModelBtn = el.closest('[data-pick-ai-model]');
    if (pickModelBtn) {
      const m = pickModelBtn.dataset.pickAiModel;
      aiSettingsDraft = { ...(aiSettingsDraft || {}), model: m };
      const form = $('#ai-settings-form');
      const inp = $('#ai-model');
      if (inp) inp.value = m;
      if (form) {
        form.dispatchEvent(new Event('input', { bubbles: true }));
        form.querySelectorAll('[data-pick-ai-model]').forEach((b) => {
          b.classList.toggle('selected', b.dataset.pickAiModel === m);
        });
      }
      return;
    }

    const aiEffortBtn = el.closest('[data-ai-effort]');
    if (aiEffortBtn) {
      const form = $('#ai-settings-form');
      if (form?.elements.reasoning_effort) {
        const eff = aiEffortBtn.dataset.aiEffort;
        aiSettingsDraft = { ...(aiSettingsDraft || {}), reasoning_effort: eff };
        form.elements.reasoning_effort.value = eff;
        form.dispatchEvent(new Event('input', { bubbles: true }));
        form.querySelectorAll('[data-ai-effort]').forEach((b) => {
          b.classList.toggle('selected', b.dataset.aiEffort === eff);
        });
      }
      return;
    }

    const aiTierBtn = el.closest('[data-ai-tier]');
    if (aiTierBtn) {
      const form = $('#ai-settings-form');
      if (form?.elements.service_tier) {
        const tier = aiTierBtn.dataset.aiTier;
        aiSettingsDraft = { ...(aiSettingsDraft || {}), service_tier: tier };
        form.elements.service_tier.value = tier;
        form.dispatchEvent(new Event('input', { bubbles: true }));
        form.querySelectorAll('[data-ai-tier]').forEach((b) => {
          const on = b.dataset.aiTier === tier;
          b.classList.toggle('selected', on);
          const spans = b.querySelectorAll('span');
          if (spans.length > 1) spans[1].remove();
          if (on) b.insertAdjacentHTML('beforeend', '<span>✓</span>');
        });
      }
      return;
    }

    const toggleAiOptsBtn = el.closest('[data-toggle-ai-opts]');
    if (toggleAiOptsBtn) {
      const sk = toggleAiOptsBtn.dataset.toggleAiOpts;
      aiOnceOpenKey = aiOnceOpenKey === sk ? '' : sk;
      renderDrawer();
      return;
    }

    const aiOnceBtn = el.closest('[data-ai-once-key]');
    if (aiOnceBtn) {
      const sk = aiOnceBtn.dataset.aiOnceKey;
      const field = aiOnceBtn.dataset.aiOnceField;
      const val = aiOnceBtn.dataset.aiOnceVal;
      const next = { ...(aiOnceOverrides.get(sk) || {}), [field]: val };
      aiOnceOverrides.set(sk, next);
      renderDrawer();
      return;
    }

    if (el.closest('#ai-test-btn')) {
      if (aiTestBusy || aiSaveBusy) return;
      const testBtn = $('#ai-test-btn');
      const form = $('#ai-settings-form');
      const editVersion = form?.dataset.editVersion;
      let settingsSaved = false;
      aiTestBusy = true;
      if (testBtn) { testBtn.disabled = true; testBtn.textContent = '测试中…'; }
      try {
        // 先读取表单最新选择并保存，防止测试后弹回旧模型或测的不是刚选的模型
        const testBody = { action: 'ai_test', consent: true };
        if (form) {
          const cm = form.elements.content_mode?.value || 'both';
          const prov = form.elements.provider?.value || 'compatible';
          const enabledVal = form.elements.enabled?.type === 'checkbox'
            ? form.elements.enabled.checked
            : (form.elements.enabled?.value === 'true');
          const curModel = (form.elements.model?.value || '').trim();
          const curEffort = form.elements.reasoning_effort?.value || 'auto';
          const curTier = form.elements.service_tier?.value || 'default';
          const saveBody = {
            action: 'ai_settings',
            enabled: enabledVal,
            provider: prov,
            summary_mode: form.elements.summary_mode?.value || 'manual_single',
            enable_summary: cm === 'both' || cm === 'summary',
            enable_translate: cm === 'both' || cm === 'translate',
            reasoning_effort: curEffort,
            service_tier: curTier,
            base_url: (form.elements.base_url?.value || '').trim(),
            model: curModel,
          };
          const enteredKey = (form.elements['api_key']?.value || '').trim();
          if (enteredKey && prov === 'compatible') Object.assign(saveBody, { ['api' + '_key']: enteredKey });
          if (enabledVal) {
            await api(saveBody);
            settingsSaved = true;
            await confirmLocalMutation();
          }
          if (curModel) testBody.model = curModel;
          testBody.reasoning_effort = curEffort;
          testBody.service_tier = curTier;
        }
        const res = await api(testBody);
        if (settingsSaved && form.dataset.editVersion === editVersion) {
          form.dataset.dirty = 'false';
          aiSettingsDraft = null;
        }
        await refresh();
        toast(res?.ok ? `连接成功（${res?.ai_settings?.model || ''}）` : humanError(res?.ai_settings?.connection?.message || 'ai_connection_failed'));
      } catch (err) {
        toast(humanError(err));
      } finally {
        aiTestBusy = false;
        if (testBtn) { testBtn.disabled = false; testBtn.textContent = '测试连接'; }
        renderAll({ background: true });
      }
      return;
    }

    const activeCloudBtn = el.closest('[data-active-cloud-card]');
    if (activeCloudBtn) {
      toast(`${activeCloudBtn.dataset.activeCloudCard || '该云盘'} 已授权并生效；如需更换账号请先点上方「关闭」`);
      return;
    }

    const addTaskCalBtn = el.closest('[data-add-task-cal]');
    if (addTaskCalBtn) {
      const key = addTaskCalBtn.dataset.addTaskCal;
      const form = $('#task-edit');
      const dueStr = form?.elements?.personal_due?.value || '';
      const parsedMs = dueStr ? Date.parse(dueStr) : null;
      const note = form?.elements?.note?.value;
      try {
        await api({
          action: 'add_task_to_apple_calendar',
          key,
          ...(parsedMs ? { personal_due: Math.floor(parsedMs / 1000) } : {}),
          ...(note !== undefined ? { note } : {}),
        });
        toast(isWindowsPlatform() ? '已生成日程并唤起系统日历' : '已生成日程并打开 Apple 日历');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#notify-settings-btn')) {
      window.webkit.messageHandlers.campuskeepNotifications.postMessage({action: 'settings'});
      return;
    }
    if (el.closest('#test-notify-btn')) {
      const bridge = window.webkit?.messageHandlers?.campuskeepNotifications;
      if (bridge) {
        notificationRequest = 'test';
        try { bridge.postMessage({action: 'test'}); }
        catch { window.campuskeepNotificationStatus('error'); }
        return;
      }
      try {
        const res = await api({ action: 'test_notification' });
        toast(res?.delivered === false ? '测试通知发送失败，请检查系统通知权限' : '已发送测试通知');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const ttWeekBtn = el.closest('[data-tt-week], #tt-nearest-week');
    if (ttWeekBtn) {
      const delta = Number(ttWeekBtn.dataset.ttWeek || 0);
      ttWeekOffset = ttWeekBtn.id === 'tt-nearest-week' ? nearestTimetableWeekOffset()
        : delta === 0 ? 0 : ttWeekOffset + delta;
      renderAll();
      $(`[data-tt-week="${delta || 1}"]`).focus({ preventScroll: true });
      return;
    }

    if (el.closest('#tt-add-btn,#tt-add-inline')) {
      openTimetableEditModal(null);
      return;
    }

    if (el.closest('#tt-import-ics-btn,#tt-import-ics-inline')) {
      openTimetableImportModal();
      return;
    }

    const ttEditBtn = el.closest('[data-tt-edit]');
    if (ttEditBtn) {
      const id = ttEditBtn.dataset.ttEdit;
      const found = (S?.timetable?.entries || []).find((r) => r.id === id);
      if (found) openTimetableEditModal(found);
      return;
    }

    const ttDelBtn = el.closest('[data-tt-delete]');
    if (ttDelBtn) {
      try {
        await api({ action: 'timetable_delete', id: ttDelBtn.dataset.ttDelete });
        closeModal();
        await confirmLocalMutation();
        await refresh();
        toast('已删除该课程安排');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const quickOauthBtn = el.closest('[data-quick-oauth]');
    if (quickOauthBtn) {
      openCloudOAuthPrepModal(quickOauthBtn.dataset.quickOauth);
      return;
    }

    const confirmOauthBtn = el.closest('[data-confirm-quick-oauth]');
    if (confirmOauthBtn) {
      const provider = confirmOauthBtn.dataset.confirmQuickOauth;
      confirmOauthBtn.disabled = true;
      confirmOauthBtn.textContent = '正在准备授权…';
      try {
        await api({ action: 'cloud_quick_connect_start', provider, consent: true });
        closeModal();
        await refresh();
        toast('正在准备浏览器授权登录，请留意弹出的登录页…');
      } catch (err) {
        confirmOauthBtn.disabled = false;
        confirmOauthBtn.textContent = '明白，打开浏览器授权';
        toast(humanError(err));
      }
      return;
    }

    if (el.closest('#cloud-quick-cancel-btn')) {
      try {
        await api({ action: 'cloud_quick_connect_cancel' });
        await refresh();
        toast('已取消云盘授权');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    const copyAuthBtn = el.closest('[data-copy-auth-url]');
    if (copyAuthBtn) {
      try {
        await navigator.clipboard.writeText(copyAuthBtn.dataset.copyAuthUrl);
        toast('已复制授权链接，请粘贴到浏览器地址栏打开完成登录');
      } catch {
        toast('复制失败');
      }
      return;
    }

    if (el.closest('#cloud-disable-btn,#cloud-disable-btn-secondary')) {
      if (cloudSaveBusy) return;
      cloudSaveBusy = true;
      renderAll();
      try {
        await api({ action: 'cloud_sync_settings', type: 'disabled', auto_upload: false });
        await confirmLocalMutation();
        await refresh();
        toast('已关闭云盘同步（课件仅保存在本机）');
      } catch (err) {
        toast(humanError(err));
      } finally {
        cloudSaveBusy = false;
        renderAll();
      }
      return;
    }

    if (el.closest('#cloud-rescan-btn')) {
      await loadDetectedCloudFolders(true);
      return;
    }

    const quickCloudBtn = el.closest('[data-quick-cloud-folder]');
    if (quickCloudBtn) {
      const folder = quickCloudBtn.dataset.quickCloudFolder;
      const label = quickCloudBtn.dataset.quickCloudLabel || '本机云盘';
      if (!folder || cloudSaveBusy) return;
      cloudSaveBusy = true;
      renderAll();
      try {
        await api({
          action: 'cloud_sync_settings',
          type: 'folder',
          folder,
          auto_upload: true,
        });
        await confirmLocalMutation();
        await refresh();
        if (!S?.demo_semester && (S?.desktop_sync?.course_scope || []).length) {
          let syncErr = '';
          await api({ action: 'cloud_sync_run', consent: true }).catch((err) => { syncErr = humanError(err); });
          await refresh();
          toast(syncErr ? `已保存 ${label} 设置，但立即同步未启动：${syncErr}` : `已一键启用 ${label} 自动同步，并开始镜像课件`);
        } else {
          toast(`已一键启用 ${label} 自动同步（拉取课程后将自动镜像）`);
        }
      } catch (err) {
        toast(humanError(err));
      } finally {
        cloudSaveBusy = false;
        renderAll();
      }
      return;
    }

    const tokenJump = el.closest('#canvas-token-jump-link');
    if (tokenJump) {
      const inp = $('#canvas-origin-input');
      const norm = normalizeCanvasOrigin(inp?.value || '');
      if (!norm) {
        e.preventDefault();
        toast('请先在上方选择你的学校，或粘贴任意 Canvas 课程页链接');
      } else {
        tokenJump.href = `${norm}/profile/settings`;
      }
      return;
    }

    if (el.closest('#cloud-sync-run-btn')) {
      try {
        await api({ action: 'cloud_sync_run', consent: true });
        await refresh();
        toast('已启动云盘同步');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#open-courses-folder-for-ai-btn')) {
      await openCoursesFolder();
      return;
    }

    if (el.closest('#copy-ai-study-prompt-btn')) {
      const csNow = S?.cloud_sync || {};
      const folderHint = csNow.readable_folder_hint || 'CampusKeep / 我的课程';
      const promptText = `请先在我的云盘（或本地目录）中打开 "${folderHint}" 文件夹（如需查看全学期作业与公告索引，也可参考同级 assistant_shared/GPT_START_HERE.md）。然后帮我梳理本门课的核心知识脉络、历次作业考点和近期截止任务，回答时请标注对应的原始课件文件名与页码。`;
      try {
        await navigator.clipboard.writeText(promptText);
        toast('已复制「读整门课」提示词，直接粘贴给 NotebookLM / ChatGPT / Gemini / Claude 即可');
      } catch {
        toast('复制失败，请手动查看使用教程中的提示词');
      }
      return;
    }

    // 同步中心按钮
    if (el.closest('#sync-run-live')) {
      const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
      if (!selected.length) { toast('请先勾选至少一门课程'); return; }
      try {
        await api({ action: 'manual_sync', mode: 'live', consent: true, courses: selected });
        await refresh();
        renderSyncModalInner();
        toast('已启动作业与动态同步');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#sync-run-files,#refresh-files-catalog')) {
      if (S?.demo_semester) { toast('演示模式不联网更新目录'); return; }
      const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
      if (!selected.length) { toast('请先勾选至少一门课程'); return; }
      try {
        await api({ action: 'sync_files', consent: true, courses: selected });
        await refresh();
        renderSyncModalInner();
        toast('已启动课件目录更新');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#discover-courses-btn')) {
      try {
        await api({ action: 'discover_courses', consent: true });
        await refresh();
        renderSyncModalInner();
        toast('正在拉取 Canvas 课程清单…');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#reuse-canvas-btn')) {
      try {
        await api({ action: 'reuse_canvas_connection', confirm: true });
        await refresh();
        if ($('#sync-modal-body')) renderSyncModalInner();
        toast('已关联本机已有凭据');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (el.closest('#authorize-canvas-btn')) {
      try {
        await api({ action: 'authorize_canvas_access', confirm: true });
        const selected = (S?.desktop_sync?.course_scope || []).map(Number).filter(Boolean);
        const mode = S?.auto_sync?.mode || 'periodic';
        const iv = Number(S?.auto_sync?.interval || 120);
        const stepErrs = [];
        if (selected.length && mode !== 'manual') {
          await api({ action: 'configure_auto_sync', mode, courses: selected, interval: iv, consent: true, recovery_consent: true }).catch((err) => { stepErrs.push(humanError(err)); });
        }
        if (selected.length) {
          await startSyncChain(selected).catch((err) => { stepErrs.push(humanError(err)); });
        }
        await refresh();
        if ($('#sync-modal-body')) renderSyncModalInner();
        toast(stepErrs.length ? `钥匙串已授权，但后续同步未完全启动：${stepErrs[0]}` : '已获得钥匙串授权，自动同步已恢复并开始同步最新数据');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    // 离线档案
    if (el.closest('#archive-refresh-preview')) {
      if (await loadArchivePreview(true)) toast('统计已刷新');
      return;
    }

    if (el.closest('#archive-export-btn')) {
      archiveExportBusy = true;
      renderAll();
      try {
        const scopes = archiveSelectedScopes ? [...archiveSelectedScopes] : undefined;
        const res = await api({
          action: 'semester_archive_export',
          scopes,
          include_files: archiveIncludeFiles,
          include_notes: archiveIncludeNotes,
          create_zip: archiveCreateZip,
        });
        archiveLastResult = res.archive || res.result || res;
        toast(`已导出 ${archiveLastResult.archive_id || '离线档案'}`);
      } catch (err) {
        toast(`导出失败：${humanError(err)}`);
      } finally {
        archiveExportBusy = false;
        renderAll();
      }
      return;
    }

    const revArchBtn = el.closest('[data-reveal-archive]');
    if (revArchBtn) {
      try {
        await api({ action: 'reveal_archive_export', archive_id: revArchBtn.dataset.revealArchive });
        toast(`已在 ${revealAppName()} 打开档案目录`);
      } catch (err) { toast(humanError(err)); }
      return;
    }
  });

  document.addEventListener('compositionstart', () => { isComposing = true; });
  document.addEventListener('compositionend', () => {
    isComposing = false;
    flushDeferredRender();
  });
  document.addEventListener('focusout', flushDeferredRender);

  for (const type of ['input', 'change']) {
    document.addEventListener(type, (e) => {
      const form = e.target.closest('#ai-settings-form, #cloud-settings-form');
      if (!form) return;
      form.dataset.dirty = 'true';
      form.dataset.editVersion = String(Number(form.dataset.editVersion || 0) + 1);
    });
  }

  document.addEventListener('input', (e) => {
    const t = e.target;
    if (t.id === 'tt-ics-text') {
      const f = t.form;
      f.pendingFile = null;
      $('#tt-ics-file').value = '';
      f.querySelector('button[type="submit"]').disabled = ttImportBusy;
      return;
    }
    if (t.id === 'course-search') { renderSidebar(); return; }
    const targetPanel = t.closest?.('[data-grade-target]');
    if (targetPanel) {
      const value = t.value === '' ? NaN : Number(t.value);
      if (value >= 0 && value <= 100) {
        gradeTargets.set(targetPanel.dataset.gradeTarget, value);
        for (const input of targetPanel.querySelectorAll('input')) if (input !== t) input.value = String(value);
      }
      targetPanel.querySelector('output').textContent = gradeTargetText(
        Number(targetPanel.dataset.targetBase), Number(targetPanel.dataset.targetFinal), value);
      return;
    }
    if (t.id === 'due-search') {
      dueSearch = t.value;
      const {tabsHtml, listHtml} = renderDuePage();
      $('#content .segmented').innerHTML = tabsHtml;
      $('#due-list-region').innerHTML = listHtml;
      return;
    }
    if (t.id === 'file-search') {
      library.search = t.value;
      const batch = $('#batch-download-missing');
      if (batch) batch.disabled = true;
      clearTimeout(fileSearchTimer);
      fileSearchTimer = setTimeout(() => {
        const reg = $('#files-pane-region');
        if (reg) reg.innerHTML = renderTwoPaneFilesHtml();
      }, 120);
      return;
    }
    const form = t.closest('#task-edit');
    if (form) markFormDirty(form);
  });

  document.addEventListener('toggle', (e) => {
    const panel = e.target;
    if (panel?.matches?.('[data-advanced]')) {
      if (panel.open) advancedOpen.add(panel.dataset.advanced);
      else advancedOpen.delete(panel.dataset.advanced);
    }
    if (panel?.matches?.('[data-material-ledger-panel]')) {
      const sc = panel.dataset.materialLedgerPanel || '';
      if (sc) {
        if (panel.open) materialLedgerExpanded.add(sc);
        else materialLedgerExpanded.delete(sc);
      }
    }
  }, true);

  document.addEventListener('change', async (e) => {
    const t = e.target;
    if (t.matches('[data-check-submission]')) {
      const file = t.files[0];
      const result = t.closest('section').querySelector('output');
      result.textContent = file ? '正在预检…' : '';
      if (!file) return;
      try {
        const check = await api({ action: 'check_submission_candidate', key: t.dataset.checkSubmission,
          filename: file.name, size_bytes: file.size });
        if (t.files[0] !== file) return;
        result.textContent = check.ok ? '未发现上述文件风险，请自行核对命名和内容。' : check.warnings.join(' ');
      } catch (err) {
        if (t.files[0] === file) result.textContent = '预检未完成，请核对原页。' + humanError(err);
      }
      return;
    }
    if (t.id === 'file-only-avail') { library.onlyAvailable = t.checked; renderAll(); return; }
    if (t.id === 'archive-opt-files') { archiveIncludeFiles = t.checked; renderAll(); return; }
    if (t.id === 'archive-opt-notes') { archiveIncludeNotes = t.checked; renderAll(); return; }
    if (t.id === 'archive-opt-zip') { archiveCreateZip = t.checked; renderAll(); return; }
    if (t.name === 'wizard_course') {
      const next = new Set();
      document.querySelectorAll('#wizard-courses-form input[name="wizard_course"]:checked').forEach((c) => next.add(Number(c.value)));
      welcomeWizardCourseDraft = next;
      return;
    }
    if (t.id === 'wizard-opt-auto-sync') { welcomeWizardAutoSync = t.checked; renderWelcomeWizard(); return; }
    if (t.id === 'wizard-opt-auto-dl') { welcomeWizardAutoDl = t.checked; renderWelcomeWizard(); return; }
    if (t.id === 'pref-auto-dl') {
      try {
        await api({ action: 'workspace_preferences', auto_download_files: t.checked, welcome_dismissed: true });
        await confirmLocalMutation();
        await refresh();
        toast(t.checked ? '已开启自动本地下载' : '已切换为手动按需下载');
      } catch (err) { toast(humanError(err)); }
      return;
    }
    if (t.id === 'pref-notify-on') {
      try {
        const { enabled } = await api({ action: 'notification_settings', enabled: t.checked });
        await confirmLocalMutation();
        // 宿主可能在 postMessage 返回前立刻回调，先提交页面上的已确认设置。
        S.notifications = { ...S.notifications, enabled };
        const bridge = window.webkit?.messageHandlers?.campuskeepNotifications;
        if (bridge && enabled) {
          notificationRequest = 'enable';
          bridge.postMessage({ action: 'enable' });
        } else {
          notificationRequest = '';
          if (bridge) nativeNotificationEnabled = false;
          syncNativeReminders();
          toast(enabled ? '已开启 CampusKeep 原生应用通知' : '已关闭到期应用通知');
        }
        renderAll({ background: true });
      } catch (err) { toast(humanError(err)); }
      return;
    }
    if (t.dataset.aiOnceSelect) {
      const sk = t.dataset.aiOnceSelect;
      const field = t.dataset.aiOnceField;
      const next = { ...(aiOnceOverrides.get(sk) || {}), [field]: t.value };
      if (!t.value) delete next[field];
      aiOnceOverrides.set(sk, next);
      renderDrawer();
      return;
    }
    if (t.id === 'tt-course-scope') {
      const titleInp = $('#tt-title');
      if (titleInp && !titleInp.value.trim() && t.value) {
        const cObj = courses().find((c) => scopeOf(c) === t.value);
        if (cObj) titleInp.value = `${courseCode(cObj)} ${courseFullTitle(cObj)}`.trim();
      }
      return;
    }
    if (t.id === 'tt-ics-file') {
      const f = t.form;
      const area = f.elements.ics_text;
      const button = f.querySelector('button[type="submit"]');
      area.value = '';
      const file = t.files?.[0];
      f.pendingFile = file;
      button.disabled = Boolean(file) || ttImportBusy;
      if (!file) return;
      try {
        if (file.size > 1048576) { toast('课表文件不能超过 1 MiB'); return; }
        const txt = await file.text();
        if (f === $('#tt-import-form') && f.pendingFile === file) area.value = txt;
      } catch {
        if (f === $('#tt-import-form') && f.pendingFile === file) toast('读取 .ics 文件失败');
      } finally {
        if (f === $('#tt-import-form') && f.pendingFile === file) {
          f.pendingFile = null;
          button.disabled = ttImportBusy;
        }
      }
      return;
    }
    if (t.dataset.customCourseTone) {
      const sc = t.dataset.customCourseTone;
      const hex = String(t.value || '').trim().toLowerCase();
      if (sc && /^#[0-9a-f]{6}$/.test(hex)) {
        try {
          await api({ action: 'workspace_preferences', course_tones: { [sc]: hex } });
          await confirmLocalMutation();
          await refresh();
          toast('课程主题色已更新');
        } catch (err) { toast(humanError(err)); }
      }
      return;
    }
    if (t.dataset.aiPdf) {
      const sk = t.dataset.aiPdf;
      const set = aiSelectedPdfs.get(sk);
      if (t.checked && set.size >= 4) {
        t.checked = false;
        toast('最多选择 4 份 PDF');
        return;
      }
      if (t.checked) set.add(t.value); else set.delete(t.value);
      renderDrawer();
    }
  });

  document.addEventListener('submit', async (e) => {
    const f = e.target;

    if (f.id === 'task-edit') {
      e.preventDefault();
      const key = f.dataset.key;
      const submittedForm = f;
      const liveValues = () => ({ personal_due: f.elements.personal_due.value, note: f.elements.note.value });
      const submittedValues = liveValues();
      const patch = {};
      if (submittedValues.note !== f.initialValues.note) patch.note = submittedValues.note;
      if (submittedValues.personal_due !== f.initialValues.personal_due) {
        patch.personal_due = submittedValues.personal_due ? Math.floor(Date.parse(submittedValues.personal_due) / 1000) : null;
      }
      if (!Object.keys(patch).length) {
        if (!f.savingPatch) { draftState = null; renderAll(); }
        return;
      }
      if (f.savingPatch && f.savingPatch.note === patch.note && f.savingPatch.personal_due === patch.personal_due) return;
      f.savingPatch = patch;
      try {
        const result = await saveTaskPatch(key, patch, false, null, submittedForm);
        f.initialValues = submittedValues;
        const current = tasks().find((x) => x.key === key);
        if (current) Object.assign(current, patch);
        if (patch.personal_due >= Date.now() / 1000 && patch.personal_due < (S.next_task_change_at ?? Infinity)) {
          S.next_task_change_at = patch.personal_due;
          scheduleTaskChange();
        }
        syncNativeReminders();
        const sameDraft = submittedForm.isConnected && $('#task-edit') === submittedForm
          && JSON.stringify(liveValues()) === JSON.stringify(submittedValues);
        if (sameDraft) {
          draftState = null;
          renderAll();
          toast('已保存到本机');
        } else if (submittedForm.isConnected && $('#task-edit') === submittedForm) {
          draftState = { key, dirty: true };
          submittedForm.dataset.dirty = 'true';
          const badge = $('#save-state');
          if (badge) { badge.className = 'save-badge is-dirty'; badge.textContent = '后续修改尚未保存'; }
          toast(result?.superseded ? '已保留最新修改，较早保存已完成' : '已保存当前版本，后续修改尚未保存');
        }
      } catch (err) {
        // 不 refresh/renderAll，也不回滚表单；失败必须保留节点、焦点、选区和 dirty。
        if (submittedForm.isConnected && $('#task-edit') === submittedForm) {
          submittedForm.dataset.dirty = 'true';
          draftState = { key, dirty: true };
          const badge = $('#save-state');
          if (badge) { badge.className = 'save-badge is-dirty'; badge.textContent = '未保存'; }
        }
        toast(humanError(err));
      } finally {
        if (f.savingPatch === patch) delete f.savingPatch;
      }
      return;
    }

    if (f.id === 'new-task-form') {
      e.preventDefault();
      if (f.dataset.saving === 'true') return;
      f.dataset.saving = 'true';
      const button = f.querySelector('button[type="submit"]');
      button.disabled = true;
      const dueStr = f.elements.personal_due.value;
      const parsedMs = dueStr ? Date.parse(dueStr) : null;
      try {
        await api({
          action: 'add_task',
          title: f.elements.title.value.trim(),
          course_scope: f.elements.course_scope.value || '',
          due_at: parsedMs ? Math.floor(parsedMs / 1000) : null,
          note: f.elements.note.value.trim(),
        });
        if (f === $('#new-task-form')) closeModal();
        await confirmLocalMutation();
        await refresh();
        toast('已新建待办');
      } catch (err) { toast(humanError(err)); } finally {
        f.dataset.saving = 'false';
        button.disabled = false;
      }
      return;
    }

    if (f.id === 'download-consent-form') {
      e.preventDefault();
      try {
        await api({ action: 'download_file', key: f.dataset.key, consent: true });
        closeModal();
        await refresh();
        toast('已开始下载课件到本地');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (f.id === 'course-select-form') {
      e.preventDefault();
      const ids = [...f.querySelectorAll('input[name="selected_course"]:checked')].map((i) => Number(i.value)).filter(Boolean);
      try {
        const wasManual = (S?.auto_sync?.mode || 'manual') === 'manual' && !(S?.desktop_sync?.course_scope || []).length;
        await api({ action: 'select_courses', courses: ids });
        const stepErrs = [];
        if (wasManual && ids.length) {
          // 新用户首次选课：自动启用最合理的默认策略（打开 + 每 2 小时自动同步，并默认增量下载本地课件）
          await api({ action: 'configure_auto_sync', mode: 'periodic', courses: ids, interval: 120, consent: true, recovery_consent: true }).catch((err) => { stepErrs.push(humanError(err)); });
          await api({ action: 'workspace_preferences', auto_download_files: true, welcome_dismissed: true }).catch((err) => { stepErrs.push(humanError(err)); });
          await startSyncChain(ids).catch((err) => { stepErrs.push(humanError(err)); });
        }
        closeModal();
        await confirmLocalMutation();
        await refresh();
        toast(stepErrs.length
          ? `课程已保存，但自动同步初始化未完成：${stepErrs[0]}`
          : (wasManual && ids.length ? '已保存课程并开启默认自动同步（打开 + 每 2 小时）' : '课程范围已更新'));
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (f.id === 'wizard-canvas-form') {
      e.preventDefault();
      if (welcomeWizardBusy) return;
      const rawOrigin = (f.elements.origin?.value || '').trim();
      const normOrigin = normalizeCanvasOrigin(rawOrigin);
      const token = (f.elements.token?.value || '').replace(/[\r\n]+/g, '').trim();
      const connSaved = hasConfiguredCanvas();
      if (!f.elements.origin?.readOnly && !normOrigin) {
        welcomeWizardError = '请输入有效的 HTTPS 学校 Canvas 网址（例如 https://canvas.university.edu）';
        renderWelcomeWizard();
        return;
      }
      if (!connSaved && !token) {
        welcomeWizardError = '请粘贴从学校 Canvas 生成的 Access Token，或点击「复用本机已有凭据」';
        renderWelcomeWizard();
        return;
      }
      welcomeWizardBusy = true;
      welcomeWizardError = '';
      welcomeWizardOriginDraft = normOrigin || rawOrigin;
      renderWelcomeWizard();
      try {
        if (normOrigin && !f.elements.origin?.readOnly) {
          const setupPayload = { action: 'setup_canvas', origin: normOrigin, confirm: true };
          if (S?.desktop_sync?.available && !S?.desktop_sync?.account_bound) setupPayload.allow_edit_unverified = true;
          await api(setupPayload);
        }
        if (token) {
          await api({ action: 'canvas_credential', token });
        }
        await confirmLocalMutation();
        let discoverErr = '';
        await api({ action: 'discover_courses', consent: true }).catch((err) => { discoverErr = humanError(err); });
        await refresh();
        if (discoverErr) {
          welcomeWizardError = `连接已保存，但拉取课程暂未成功：${discoverErr}（请检查网址、Token 或网络后重试）`;
        } else {
          welcomeWizardStep = 2;
          toast('Canvas 连接已保存，正在后台拉取课程列表…');
        }
      } catch (err) {
        welcomeWizardError = humanError(err);
      } finally {
        welcomeWizardBusy = false;
        renderWelcomeWizard();
      }
      return;
    }

    if (f.id === 'wizard-courses-form') {
      e.preventDefault();
      if (welcomeWizardBusy) return;
      const ids = [...f.querySelectorAll('input[name="wizard_course"]:checked')].map((i) => Number(i.value)).filter(Boolean);
      if (!ids.length) {
        welcomeWizardError = '请至少勾选一门要同步的课程，或点击「稍后选择」跳过';
        renderWelcomeWizard();
        return;
      }
      welcomeWizardBusy = true;
      welcomeWizardError = '';
      renderWelcomeWizard();
      try {
        await api({ action: 'select_courses', courses: ids });
        const stepErrs = [];
        if (welcomeWizardAutoSync) {
          await api({ action: 'configure_auto_sync', mode: 'periodic', courses: ids, interval: 120, consent: true, recovery_consent: true }).catch((err) => { stepErrs.push(humanError(err)); });
        } else if (S?.auto_sync?.mode && S.auto_sync.mode !== 'manual') {
          await api({ action: 'configure_auto_sync', mode: 'manual', courses: [], interval: 120 }).catch((err) => { stepErrs.push(humanError(err)); });
        }
        await api({ action: 'workspace_preferences', auto_download_files: welcomeWizardAutoDl, welcome_dismissed: true }).catch((err) => { stepErrs.push(humanError(err)); });
        await startSyncChain(ids).catch((err) => { stepErrs.push(humanError(err)); });
        await confirmLocalMutation();
        await refresh();
        welcomeWizardStep = 3;
        if (stepErrs.length) {
          welcomeWizardError = `已保存 ${ids.length} 门课程，但自动同步未完全启动：${stepErrs[0]}`;
        }
        toast(stepErrs.length ? `已保存 ${ids.length} 门课程，但后台同步启动失败` : `已保存 ${ids.length} 门课程并开始后台同步`);
      } catch (err) {
        welcomeWizardError = humanError(err);
      } finally {
        welcomeWizardBusy = false;
        renderWelcomeWizard();
      }
      return;
    }

    if (f.id === 'storage-location-form') {
      e.preventDefault();
      const targetDir = (f.elements.target_dir?.value || '').trim();
      const migrateExisting = Boolean(f.elements.migrate_existing?.checked);
      const saveBtn = $('#storage-save-btn');
      const errBox = $('#storage-modal-error');
      if (errBox) { errBox.hidden = true; errBox.textContent = ''; }
      if (saveBtn) {
        saveBtn.disabled = true;
        saveBtn.textContent = migrateExisting ? '正在迁移并保存…' : '正在保存…';
      }
      try {
        const res = await api({
          action: 'set_storage_location',
          target_dir: targetDir,
          migrate_existing: migrateExisting,
        });
        await confirmLocalMutation();
        await refresh();
        if (welcomeWizardOpen) renderWelcomeWizard();
        showModalHtml('新存储位置已就绪', `
          <div class="settings-stack">
            <div class="notice-banner is-plan">
              <span>${res?.migrated ? '现有课件与数据库已安全复制到新目录，原目录已保留作为备份。' : '已绑定新的存放位置，重启后将从该目录读取并保存数据。'}</span>
            </div>
            <div class="storage-path-box">
              <span class="storage-path-label">生效后的新目录</span>
              <code class="storage-path-value">${E(res?.target_dir || targetDir)}</code>
            </div>
            <div class="row-actions">
              <button type="button" class="btn btn-primary" data-restart-storage>立即重启生效</button>
              <button type="button" class="btn btn-soft" data-close-modal>稍后手动重启</button>
            </div>
          </div>
        `);
      } catch (err) {
        if (errBox) {
          errBox.textContent = humanError(err);
          errBox.hidden = false;
        } else {
          toast(humanError(err));
        }
        if (saveBtn) {
          saveBtn.disabled = false;
          saveBtn.textContent = '保存并迁移';
        }
      }
      return;
    }

    if (f.id === 'canvas-setup-form') {
      e.preventDefault();
      const rawOrigin = f.elements.origin.value.trim();
      const origin = normalizeCanvasOrigin(rawOrigin) || rawOrigin;
      const token = f.elements.token.value.replace(/[\r\n]+/g, '').trim();
      try {
        if (origin && !f.elements.origin.readOnly) {
          const setupPayload = { action: 'setup_canvas', origin, confirm: true };
          if (S?.desktop_sync?.available && !S?.desktop_sync?.account_bound) setupPayload.allow_edit_unverified = true;
          await api(setupPayload);
        }
        if (token) {
          await api({ action: 'canvas_credential', token });
        }
        closeModal();
        await confirmLocalMutation();
        await refresh();
        toast('Canvas 连接已保存，正在获取课程列表…');
        if (!(S?.desktop_sync?.course_scope || []).length) {
          api({ action: 'discover_courses', consent: true }).then(() => refresh()).catch((err) => {
            toast(humanError(err));
          });
        }
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (f.getAttribute('id') === 'ai-settings-form') {
      e.preventDefault();
      if (aiSaveBusy || aiTestBusy) return;
      f.dataset.dirty = 'true';
      const editVersion = f.dataset.editVersion;
      // 先提取表单全部最新字段，再切换按钮禁用态，避免重绘覆盖用户输入
      const cm = f.elements.content_mode?.value || 'both';
      const prov = f.elements.provider?.value || 'compatible';
      const enabledVal = f.elements.enabled?.type === 'checkbox'
        ? f.elements.enabled.checked
        : (f.elements.enabled?.value === 'true');
      const body = {
        action: 'ai_settings',
        enabled: enabledVal,
        provider: prov,
        summary_mode: f.elements.summary_mode?.value || 'manual_single',
        enable_summary: cm === 'both' || cm === 'summary',
        enable_translate: cm === 'both' || cm === 'translate',
        reasoning_effort: f.elements.reasoning_effort?.value || 'auto',
        service_tier: f.elements.service_tier?.value || 'default',
        base_url: (f.elements.base_url?.value || '').trim(),
        model: (f.elements.model?.value || '').trim(),
      };
      const enteredKey = (f.elements['api_key']?.value || '').trim();
      if (enteredKey && prov === 'compatible') Object.assign(body, { ['api' + '_key']: enteredKey });
      aiSaveBusy = true;
      const subBtn = f.querySelector('button[type="submit"]');
      if (subBtn) { subBtn.disabled = true; subBtn.textContent = '保存中…'; }
      try {
        await api(body);
        if (f.dataset.editVersion === editVersion) {
          f.dataset.dirty = 'false';
          aiSettingsDraft = null;
        }
        await confirmLocalMutation();
        await refresh();
        toast('AI 设置已保存');
      } catch (err) {
        toast(humanError(err));
      } finally {
        aiSaveBusy = false;
        if (subBtn) { subBtn.disabled = false; subBtn.textContent = '保存设置'; }
        renderAll({ background: true });
      }
      return;
    }

    if (f.getAttribute('id') === 'tt-entry-form') {
      e.preventDefault();
      try {
        await api({
          action: 'timetable_save',
          id: f.elements.entry_id?.value || undefined,
          course_scope: f.elements.course_scope.value || '',
          title: f.elements.title.value.trim(),
          weekday: Number(f.elements.weekday.value),
          start_time: f.elements.start_time.value,
          end_time: f.elements.end_time.value,
          location: f.elements.location.value.trim(),
        });
        closeModal();
        await confirmLocalMutation();
        await refresh();
        toast('课程安排已保存');
      } catch (err) { toast(humanError(err)); }
      return;
    }

    if (f.getAttribute('id') === 'tt-import-form') {
      e.preventDefault();
      if (ttImportBusy) return;
      if (f.pendingFile) { toast('正在读取 .ics 文件，请稍候'); return; }
      const text = (f.elements.ics_text?.value || '').trim();
      if (!text) { toast('请先选择或粘贴 .ics 课表内容'); return; }
      if (new Blob([text]).size > 1048576) { toast('课表内容不能超过 1 MiB'); return; }
      ttImportBusy = true;
      const button = f.querySelector('button[type="submit"]');
      button.disabled = true;
      try {
        const res = await api({
          action: 'timetable_import_ics',
          ics_text: text,
          replace_ics: Boolean(f.elements.replace_ics?.checked),
        });
        if (f.isConnected) closeModal();
        await confirmLocalMutation();
        await refresh();
        const skipped = res.parsed - res.imported;
        toast(`已导入 ${res.imported} 节${skipped ? `，跳过 ${skipped} 节已有课程` : ''}。课表共 ${res.total} 节`);
      } catch (err) { toast(humanError(err)); } finally {
        ttImportBusy = false;
        button.disabled = Boolean(f.pendingFile);
      }
      return;
    }

    if (f.id === 'cloud-settings-form') {
      e.preventDefault();
      if (cloudSaveBusy) return;
      f.dataset.dirty = 'true';
      const editVersion = f.dataset.editVersion;
      cloudSaveBusy = true;
      const button = f.querySelector('button[type="submit"]');
      button.disabled = true;
      try {
        await api({
          action: 'cloud_sync_settings',
          type: f.elements.type.value,
          remote: f.elements.remote.value.trim(),
          folder: f.elements.folder.value.trim(),
          rclone_bin: f.elements.rclone_bin.value.trim(),
          auto_upload: Boolean(f.elements.auto_upload?.checked),
        });
        if (f.dataset.editVersion === editVersion) f.dataset.dirty = 'false';
        await confirmLocalMutation();
        await refresh();
        toast('云盘同步设置已保存');
      } catch (err) {
        toast(humanError(err));
      } finally {
        cloudSaveBusy = false;
        button.disabled = false;
        renderAll({ background: true });
      }
      return;
    }
  });

  document.addEventListener('keydown', (e) => {
    if (isComposing || e.isComposing) return;
    if (e.key === 'Tab' && drawer && !$('#modal')?.open && !$('#welcome-wizard')?.open && !$('#cmdk-dialog')?.open) {
      const panel = $('#drawer-layer .drawer');
      if (panel) {
        const stops = drawerFocusStops(panel);
        const active = document.activeElement;
        if (stops.length && (!panel.contains(active) || (e.shiftKey ? active === stops[0] : active === stops[stops.length - 1]))) {
          e.preventDefault();
          (e.shiftKey ? stops[stops.length - 1] : stops[0]).focus({ preventScroll: true });
        }
      }
    }
    if (e.key === 'Escape' && drawer && !$('#modal')?.open && !$('#welcome-wizard')?.open && !$('#cmdk-dialog')?.open) {
      guardDirtyAndRun(() => { drawer = null; draftState = null; renderDrawer(); });
    }
  });

  $('#welcome-wizard')?.addEventListener('cancel', (e) => {
    e.preventDefault();
    closeWelcomeWizard(true);
  });

  document.addEventListener('input', (e) => {
    const inp = e.target;
    if (inp && (inp.id === 'canvas-school-search' || inp.id === 'wizard-school-search')) {
      const prefix = inp.id === 'wizard-school-search' ? 'wizard' : 'canvas';
      if (prefix === 'wizard') welcomeWizardSchoolQuery = inp.value;
      const originVal = $(`#${prefix}-origin-input`)?.value || '';
      const grid = $(`#${prefix}-school-grid`);
      if (grid) grid.innerHTML = renderSchoolChipsHtml(prefix, originVal, inp.value);
      return;
    }
    if (inp && inp.id === 'canvas-origin-input') {
      selectedSchoolNames.canvas = '';
      syncTokenJumpButton('canvas', inp.value);
      const grid = $('#canvas-school-grid');
      if (grid) {
        const norm = normalizeCanvasOrigin(inp.value).toLowerCase();
        const uniqueOrigin = Boolean(norm) && CANVAS_SCHOOL_PRESETS.filter((s) => s.origin.toLowerCase() === norm).length === 1;
        grid.querySelectorAll('[data-school-pick]').forEach((btn) => {
          btn.classList.toggle('is-selected', uniqueOrigin && (btn.dataset.schoolOrigin || '').toLowerCase() === norm);
        });
      }
    }
    if (inp && inp.id === 'wizard-origin-input') {
      selectedSchoolNames.wizard = '';
      welcomeWizardOriginDraft = inp.value;
      syncTokenJumpButton('wizard', inp.value);
      const grid = $('#wizard-school-grid');
      if (grid) {
        const norm = normalizeCanvasOrigin(inp.value).toLowerCase();
        const uniqueOrigin = Boolean(norm) && CANVAS_SCHOOL_PRESETS.filter((s) => s.origin.toLowerCase() === norm).length === 1;
        grid.querySelectorAll('[data-school-pick]').forEach((btn) => {
          btn.classList.toggle('is-selected', uniqueOrigin && (btn.dataset.schoolOrigin || '').toLowerCase() === norm);
        });
      }
    }
  });

  // 已知连续历史项按位置恢复；未知项或无响应遍历使用下方安全兜底。
  routeHistory?.replaceState({ ...routeHistory.state, ckRouteIndex: activeRouteIndex, ckRouteEpoch: routeHistoryEpoch }, '');
  function clearRouteRestore() {
    if (!restoringRoute) return;
    clearTimeout(restoringRoute.timer);
    clearTimeout(restoringRoute.fallbackTimer);
    restoringRoute = null;
  }
  function trustedRouteIndex() {
    const state = routeHistory.state;
    return (state?.ckRouteEpoch || null) === routeHistoryEpoch && Number.isSafeInteger(state?.ckRouteIndex)
      ? state.ckRouteIndex : null;
  }
  function rebaseRouteHistory(hash) {
    // 未知项打断了位置编号的连续性；新分组不能再用旧编号计算遍历距离。
    routeHistoryEpoch = genOperationId();
    activeRouteIndex = 0;
    const url = new URL(location.href);
    url.hash = hash;
    routeHistory.replaceState({ ...routeHistory.state, ckRouteIndex: 0, ckRouteEpoch: routeHistoryEpoch }, '', url.href);
  }
  function fallbackRouteRestore(hash) {
    clearRouteRestore();
    // 无法证明方向/距离时仅恢复当前项的地址，保留当前 UI 与草稿，再显式询问。
    rebaseRouteHistory(activeRouteHash);
    guardDirtyAndRun(() => {
      if (location.hash !== hash) location.hash = hash;
      else commitRoute(hash, activeRouteIndex);
    });
  }
  function scheduleRouteRestore() {
    const target = restoringRoute;
    clearTimeout(target.timer);
    // 合并连续遍历，执行前按真实当前位置重算偏移，不能重用首次后退的偏移。
    target.timer = setTimeout(() => {
      if (restoringRoute !== target) return;
      const index = trustedRouteIndex();
      if (index === null) fallbackRouteRestore(target.hash);
      else if (index !== activeRouteIndex) {
        routeHistory.go(activeRouteIndex - index);
      }
    }, 0);
  }
  function handleRouteNavigation(event) {
    const nextHash = location.hash;
    // 重复点开当前作业的提醒时没有离开草稿，保留原表单和焦点。
    if (draftState?.dirty && nextHash === '#tasks?key=' + encodeURIComponent(draftState.key)) {
      if (routeHistory) rebaseRouteHistory(activeRouteHash);
      return;
    }
    if (!routeHistory) {
      if (nextHash !== activeRouteHash) guardDirtyAndRun(() => commitRoute(nextHash, activeRouteIndex));
      return;
    }
    let nextIndex = trustedRouteIndex();
    if (nextIndex === null && (event?.type === 'popstate' || restoringRoute)) {
      if (draftState?.dirty || restoringRoute) fallbackRouteRestore(restoringRoute?.hash || nextHash);
      else {
        rebaseRouteHistory(nextHash);
        commitRoute(nextHash, activeRouteIndex);
      }
      return;
    }
    if (nextIndex === null) {
      // 仅普通 hash 导航明确创建了新项；popstate 的未知项绝不猜测方向。
      nextIndex = activeRouteIndex + 1;
      routeHistory.replaceState({ ...routeHistory.state, ckRouteIndex: nextIndex, ckRouteEpoch: routeHistoryEpoch }, '');
    }
    if (restoringRoute) {
      if (nextIndex === activeRouteIndex && nextHash === activeRouteHash) {
        const target = restoringRoute;
        clearRouteRestore();
        // 先恢复原历史位置再询问；确认只重放原遍历，不创建新历史项。
        guardDirtyAndRun(() => routeHistory.go(target.index - activeRouteIndex));
      } else scheduleRouteRestore();
      return;
    }
    if (nextHash === activeRouteHash && nextIndex === activeRouteIndex) return;
    if (draftState?.dirty) {
      const target = { index: nextIndex, hash: nextHash };
      restoringRoute = target;
      // 原生 go 越界、被宿主忽略或不派发事件时也必须解除导航锁。
      target.fallbackTimer = setTimeout(() => {
        if (restoringRoute === target) fallbackRouteRestore(target.hash);
      }, 1000);
      scheduleRouteRestore();
      return;
    }
    commitRoute(nextHash, nextIndex);
  }
  window.addEventListener('popstate', handleRouteNavigation);
  window.addEventListener('hashchange', handleRouteNavigation);
  window.matchMedia?.('(prefers-color-scheme: dark)').addEventListener?.('change', () => {
    if (currentThemeChoice() === 'system') applyTheme('system');
  });

  // 轻量常驻保活心跳：只要桌面窗口/浏览器标签页保持打开，每 15 秒刷新一次本机服务活动时间，
  // 防止 Windows 端切去浏览器获取 Canvas Token 或长时间停留期间本机服务提前退出导致 Failed to fetch。
  function sendKeepAlivePing() {
    if (typeof fetch !== 'function') return;
    if (S?.next_task_change_at && Date.now() > S.next_task_change_at * 1000) return refresh();
    if (S && localCalendar() !== renderedCalendar) renderAll({ background: true });
    else for (const badge of document.querySelectorAll('[data-countdown-at]')) {
      const { text, cls } = countdownAt(Number(badge.dataset.countdownAt), badge.dataset.manual === 'true');
      if (badge.textContent !== text) {
        badge.textContent = text;
        badge.className = 'countdown-badge ' + cls;
      }
    }
    fetch('/api/ping', { cache: 'no-store' }).catch(() => {});
  }
  setInterval(sendKeepAlivePing, 15000);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') sendKeepAlivePing();
  });
  window.addEventListener('focus', sendKeepAlivePing);

  window.CK = {
    state: () => S,
    isWindowsPlatform,
    classifyTask,
    fmtDate,
    openNewTask: openNewTaskModal,
    openWelcomeWizard,
    openTask,
    openNews,
    openFile,
    openCoursesFolder,
    toggleTheme,
    downloadCalendar,
    refresh,
  };

  refresh();
})();
