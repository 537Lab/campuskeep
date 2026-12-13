import AppKit
import WebKit
import UserNotifications

final class DesktopHost: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, NSWindowDelegate, UNUserNotificationCenterDelegate, NSMenuItemValidation, WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!
    var route = "overview"
    private(set) var statusView: NSStackView!
    private(set) var statusLabel: NSTextField!
    private(set) var retryButton: NSButton!
    private var statusCover: NSView!
    private var statusBanner: NSView!
    private var coverStatusConstraints: [NSLayoutConstraint] = []
    private var bannerStatusConstraints: [NSLayoutConstraint] = []

    private let localService = LocalService()
    private var wakeObserver: NSObjectProtocol?
    private var serviceTimer: Timer?
    private var connectionGeneration = 0
    private var connectionDeadline: DispatchWorkItem?
    private var hasLoadedPage = false
    private(set) var hasEverLoadedPage = false
    private var loadedPort = 0
    private var activeNavigation: WKNavigation?
    private var pendingDestination: String?
    private var navigationFinished = false
    private var pagePresented = false
    private var serviceNeedsRefresh = false
    private var serviceRefreshRevision = 0
    private var pageRecoveryInFlight = false
    private var serviceRecheckInFlight: Int?
    private var pageRecoveryToken: UUID?
    private var contentProcessRetryCount = 0
    private let maxContentProcessRetries = 3
    private var contentProcessRecoveryInFlight = false
    private var contentProcessRetryWork: DispatchWorkItem?
    private let appearanceDefaults: UserDefaults
    private let appearanceDefaultsKey = "CampusKeep.DesktopAppearance"
    // 只读测试观测；恢复仍由真实生命周期入口驱动。
    var recoveryStatus: (covered: Bool, needsRefresh: Bool, recovering: Bool, errorVisible: Bool) {
        (statusCover?.isHidden != true, serviceNeedsRefresh, pageRecoveryInFlight, statusBanner?.isHidden == false)
    }
    private let launchedAt = ProcessInfo.processInfo.systemUptime
    private var windowClosed = false
    private let injectedNotificationCenter:NotificationCenterAdapter?
    private let notificationDefaults:UserDefaults
    private let notificationCapable:Bool
    init(notificationCenter:NotificationCenterAdapter?=nil,notificationDefaults:UserDefaults = .standard,notificationCapable:Bool?=nil,appearanceDefaults:UserDefaults?=nil) {
        self.injectedNotificationCenter=notificationCenter
        self.notificationDefaults=notificationDefaults
        self.notificationCapable=notificationCapable ?? DesktopProfile.notificationsEnabled
        self.appearanceDefaults=appearanceDefaults ?? notificationDefaults
        super.init()
    }
    private lazy var notifications=NativeNotificationCoordinator(center:injectedNotificationCenter ?? SystemNotificationCenterAdapter(),
        defaults:notificationDefaults,capable:notificationCapable) { [weak self] state in
            self?.notificationState(state)
        }

    private func showStatus(_ message: String, canRetry: Bool, cover: Bool? = nil) {
        statusLabel.stringValue = message
        retryButton.isHidden = !canRetry
        // 首次页面成功展示后，全屏状态层永久退出常规恢复路径。
        let showsCover = cover ?? !hasEverLoadedPage
        statusCover.isHidden = !showsCover
        statusBanner.isHidden = showsCover || !canRetry
        statusView.removeFromSuperview()
        if showsCover {
            statusCover.addSubview(statusView)
            NSLayoutConstraint.deactivate(bannerStatusConstraints)
            NSLayoutConstraint.activate(coverStatusConstraints)
        } else {
            statusBanner.addSubview(statusView)
            NSLayoutConstraint.deactivate(coverStatusConstraints)
            NSLayoutConstraint.activate(bannerStatusConstraints)
        }
    }
    private func applyNativeAppearance(_ mode: String, persist: Bool = true) {
        guard ["light", "dark", "system"].contains(mode) else { return }
        let appearance: NSAppearance? = mode == "system" ? nil : NSAppearance(named: mode == "dark" ? .darkAqua : .aqua)
        NSApp.appearance = appearance
        window?.appearance = appearance
        let effectiveName = (NSApp.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua) ? "dark" : "light"
        let color = effectiveName == "dark"
            ? NSColor(calibratedRed: 17.0 / 255, green: 19.0 / 255, blue: 23.0 / 255, alpha: 1)
            : NSColor(calibratedRed: 247.0 / 255, green: 248.0 / 255, blue: 250.0 / 255, alpha: 1)
        window?.backgroundColor = color
        window?.contentView?.wantsLayer = true
        window?.contentView?.layer?.backgroundColor = color.cgColor
        web?.underPageBackgroundColor = color
        statusCover?.layer?.backgroundColor = color.cgColor
        if persist { appearanceDefaults.set(mode, forKey: appearanceDefaultsKey) }
    }
    private func finishConnection() {
        connectionDeadline?.cancel(); connectionDeadline = nil
        pageRecoveryInFlight = false
        pageRecoveryToken = nil
        serviceRecheckInFlight = nil
    }
    private func rememberCurrentRoute() {
        // 显式跳转优先；换端口前仍读取旧页面，避免丢失日常导航位置。
        guard pendingDestination == nil, let url = web?.url,
              url.host == "127.0.0.1", url.port == loadedPort,
              let fragment = url.fragment, !fragment.isEmpty else { return }
        route = fragment
    }
    @objc func reconnect(_ sender: Any? = nil) {
        beginReconnect(userInitiated: sender != nil)
    }
    private func beginReconnect(userInitiated: Bool) {
        guard !windowClosed else { return }
        contentProcessRetryWork?.cancel(); contentProcessRetryWork=nil
        contentProcessRecoveryInFlight=false; contentProcessRetryCount=0
        // Reopen/deep-link events can arrive during the same initial connection.
        guard connectionDeadline == nil else { return }
        connectionGeneration += 1; let generation = connectionGeneration
        finishConnection()
        showStatus("正在连接本地服务…", canRetry: false)
        let deadline = DispatchWorkItem { [weak self] in
            guard let self = self, self.connectionGeneration == generation, !self.windowClosed else { return }
            self.connectionGeneration += 1
            self.web.stopLoading(); self.showConnectionError("connection_timeout", showRetryCover: userInitiated)
        }
        connectionDeadline = deadline
        DispatchQueue.main.asyncAfter(deadline: .now() + (DesktopProfile.offlineRC ? 65 : 45), execute: deadline)
        localService.connect(allowStart:true) { [weak self] good,code in
            guard let self=self,self.connectionGeneration==generation,!self.windowClosed else {return}
            guard good else {self.showConnectionError(code, showRetryCover: userInitiated);return}
            self.recordPresentation("service_verified")
            if self.hasLoadedPage && self.loadedPort == DesktopProfile.port && self.web.url?.port == DesktopProfile.port {
                self.rememberCurrentRoute()
                self.recoverLoadedPage(generation, showRetryCover: userInitiated)
                return
            }
            self.rememberCurrentRoute()
            var comps = URLComponents()
            comps.scheme = "http"
            comps.host = "127.0.0.1"
            comps.port = DesktopProfile.port
            comps.path = "/"
            comps.fragment = self.route
            // 换端口保留原始片段编码，避免 %2F 等标识被再次编码或解码。
            if self.hasLoadedPage, self.pendingDestination == nil, let current=self.web.url,
               current.scheme == "http",current.host == "127.0.0.1",current.port == self.loadedPort {
                comps.percentEncodedFragment = URLComponents(url:current,resolvingAgainstBaseURL:false)?.percentEncodedFragment
            }
            guard let url = comps.url else { self.showConnectionError("invalid_local_url", showRetryCover: userInitiated); return }
            self.navigationFinished = false; self.hasLoadedPage = false; self.pagePresented = false; self.loadedPort = DesktopProfile.port
            self.showStatus("正在打开已保存的课程… / Opening saved courses…", canRetry:false)
            self.activeNavigation = self.web.load(URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:10))
        }
    }
    private func isTrustedPage() -> Bool {
        guard let url = web?.url else { return false }
        return url.scheme == "http" && url.host == "127.0.0.1" && url.port == DesktopProfile.port
    }
    private func recoverLoadedPage(_ generation: Int, showRetryCover: Bool = false) {
        guard !windowClosed, connectionGeneration == generation, hasLoadedPage, !pageRecoveryInFlight else { return }
        guard isTrustedPage() else { showConnectionError("page_origin_changed", showRetryCover: showRetryCover); return }
        serviceNeedsRefresh = true
        let refreshRevision = serviceRefreshRevision
        pageRecoveryInFlight = true
        let token = UUID(); pageRecoveryToken = token
        if connectionDeadline == nil {
            let deadline = DispatchWorkItem { [weak self] in
                guard let self=self,self.connectionGeneration == generation,!self.windowClosed,
                      self.pageRecoveryToken == token else { return }
                self.showConnectionError("connection_timeout", showRetryCover: showRetryCover)
            }
            connectionDeadline = deadline
            DispatchQueue.main.asyncAfter(deadline: .now() + (DesktopProfile.offlineRC ? 65 : 45), execute: deadline)
        }
        // 已加载页面的后台刷新与唤醒复核必须静默无感进行，绝不弹出全屏灰幕遮挡用户视线；仅在失败时才展示重试错误层。
        // 不重载当前文档，保留 hash、表单节点、未保存输入和输入法状态。
        // callAsyncJavaScript 会等待 async refresh 的 Promise；脚本无异常不等于页面已就绪。
        let script = """
        const fn = typeof window.refresh === 'function' ? window.refresh :
            (window.CK && typeof window.CK.refresh === 'function' ? window.CK.refresh : null);
        if (!fn) return 'page_refresh_missing';
        window.campuskeepPageReady = false;
        try { await fn(); } catch (error) { return 'page_refresh_failed'; }
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        if (window.campuskeepPageReady !== true || document.readyState !== 'complete') return 'page_not_ready';
        if(typeof advanceReminderClock==='function')advanceReminderClock();
        notificationStatusRequested=false;
        if(typeof requestNotificationStatus==='function')requestNotificationStatus();
        return 'ready';
        """
        web.callAsyncJavaScript(script, arguments: [:], in: nil, in: .page) { [weak self] result in
            guard let self=self,self.connectionGeneration==generation,!self.windowClosed,
                  self.pageRecoveryToken == token else {return}
            self.pageRecoveryToken=nil
            self.pageRecoveryInFlight=false
            guard self.isTrustedPage() else {self.showConnectionError("page_origin_changed", showRetryCover: showRetryCover);return}
            switch result {
            case .success(let value):
                guard value as? String == "ready" else {
                    self.showConnectionError(value as? String ?? "page_not_ready", showRetryCover: showRetryCover);return
                }
                self.finishConnection()
                // 本次回执只能消费启动恢复时已有的意图；期间的新唤醒合并为下一次复核。
                if self.serviceRefreshRevision != refreshRevision {
                    self.recheckService();return
                }
                self.serviceNeedsRefresh=false
                self.statusCover.isHidden=true
                self.statusBanner.isHidden=true
                self.window.contentView?.layoutSubtreeIfNeeded()
                self.web.needsDisplay=true
                self.recordPresentation("page_recovered")
                // 换端口或首次就绪后的补恢复可能是新文档第一次真正展示。
                if !self.pagePresented {
                    self.pagePresented=true
                    self.recordPresentation("page_presented")
                }
            case .failure:
                self.showConnectionError("page_refresh_failed", showRetryCover: showRetryCover)
            }
        }
    }
    private func showConnectionError(_ code: String = "", showRetryCover: Bool = false) {
        // 新错误使在途回调失效，旧成功不能清除新错误。
        connectionGeneration += 1
        serviceNeedsRefresh = true
        finishConnection()
        let effectiveCode = code.isEmpty ? localService.diagnostic : code
        let codeLine = effectiveCode.isEmpty || effectiveCode == "not_checked" ? "" : "\n诊断码 / Code: \(effectiveCode)"
        let addrLine = DesktopProfile.port > 0 ? "\n本机地址：http://127.0.0.1:\(DesktopProfile.port)/" : ""
        let hint: String
        if effectiveCode == "channel_in_use_or_upgrading" {
            hint = "\n检测到另一个 CampusKeep 实例正在运行，请按 ⌘Q 完全退出旧应用（仅关闭窗口不会退出）后再重试。"
        } else if effectiveCode == "external_drive_missing" {
            hint = "\n未检测到您自定义数据目录所在的外接硬盘，请先插好硬盘（确认卷名一致）后再点击重新连接。"
        } else {
            hint = "\n若开启了代理工具，请确认 127.0.0.1 已在系统代理绕过列表中。"
        }
        let needsCover = !hasEverLoadedPage || showRetryCover
        showStatus("无法连接 CampusKeep 本地页面。现有资料保留。\n请点击重新连接以重试；未经验证的服务不会加载。\(addrLine)\(codeLine)\(hint)\n\nLocal service unavailable. Reconnect retries the trusted local service.", canRetry: true, cover: needsCover)
    }
    func createWindow() {
        let savedAppearance = appearanceDefaults.string(forKey: appearanceDefaultsKey) ?? "light"
        applyNativeAppearance(savedAppearance, persist: false)
        window=NSWindow(contentRect:NSRect(x:0,y:0,width:1180,height:820),styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        window.isReleasedWhenClosed=false
        window.delegate=self
        window.title=DesktopProfile.name;window.center();window.minSize=NSSize(width:420,height:550)
        let configuration=WKWebViewConfiguration()
        if DesktopProfile.offlineRC {
            // Business preferences persist in the isolated Store, never WebKit caches.
            configuration.websiteDataStore = .nonPersistent()
            window.isRestorable = false
        }
        configuration.userContentController.add(self,name:"campuskeepReconnect")
        configuration.userContentController.add(self,name:"campuskeepNotifications")
        configuration.userContentController.add(self,name:"campuskeepAppearance")
        configuration.userContentController.add(self,name:"campuskeepPage")
        let appearanceScript = """
        (() => {
          const send = theme => {
            if (!['light','dark','system'].includes(theme)) return;
            try { window.webkit.messageHandlers.campuskeepAppearance.postMessage({theme}); } catch (_) {}
          };
          document.addEventListener('click', event => {
            const target = event.target;
            const choice = target.closest && target.closest('[data-set-theme]');
            if (choice) { send(choice.dataset.setTheme); return; }
            if (target.closest && target.closest('#theme-toggle')) {
              send(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
            }
          }, true);
          const observeTheme = () => {
            const root = document.documentElement;
            if (!root) return;
            new MutationObserver(() => setTimeout(() => {
              const state = window.CK && typeof window.CK.state === 'function' ? window.CK.state() : null;
              const choice = state && (state.workspace_preferences?.theme || state.ui_preferences?.appearance);
              send(['light','dark','system'].includes(choice) ? choice : (root.dataset.theme === 'dark' ? 'dark' : 'light'));
            }, 0)).observe(root, {attributes:true, attributeFilter:['data-theme']});
          };
          if (document.documentElement) observeTheme();
          else document.addEventListener('DOMContentLoaded', observeTheme, {once:true});
        })();
        """
        configuration.userContentController.addUserScript(WKUserScript(source:appearanceScript,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        // Capture the existing visible retry/refresh controls before the page's
        // refresh handler: native identity/start checks run first, preserving DOM.
        let reconnectScript="""
        document.addEventListener('click',function(event){
          const button=event.target.closest && event.target.closest('button');
          if(!button || !(button.dataset.action==='retry_service' || button.id==='refresh'))return;
          event.preventDefault();event.stopImmediatePropagation();
          window.webkit.messageHandlers.campuskeepReconnect.postMessage('reconnect');
        },true);
        """
        configuration.userContentController.addUserScript(WKUserScript(source:reconnectScript,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        let routeScript = """
        window.addEventListener('hashchange', function(){
          window.webkit.messageHandlers.campuskeepPage.postMessage('route:' + location.hash.slice(1));
        });
        """
        configuration.userContentController.addUserScript(WKUserScript(source:routeScript,injectionTime:.atDocumentStart,forMainFrameOnly:true))
        web=WKWebView(frame:.zero,configuration:configuration);web.navigationDelegate=self;web.uiDelegate=self
        applyNativeAppearance(savedAppearance, persist: false)
        let content=NSView()
        window.contentView=content
        web.translatesAutoresizingMaskIntoConstraints=false
        content.addSubview(web)
        // A hidden WKWebView can defer compositing. Keep it attached and visible
        // under a native loading surface until the data-backed page has painted.
        statusCover=NSView();statusCover.wantsLayer=true
        statusCover.layer?.backgroundColor=NSColor.windowBackgroundColor.cgColor
        statusCover.translatesAutoresizingMaskIntoConstraints=false
        content.addSubview(statusCover)
        statusLabel=NSTextField(wrappingLabelWithString: "")
        statusLabel.alignment = .center
        statusLabel.font = NSFont.systemFont(ofSize: 18)
        retryButton=NSButton(title:"重新连接 / Reconnect",target:self,action:#selector(reconnect(_:)))
        statusView=NSStackView(views:[statusLabel,retryButton])
        statusView.orientation = .vertical
        statusView.spacing = 20
        statusView.translatesAutoresizingMaskIntoConstraints=false
        statusCover.addSubview(statusView)
        statusBanner=NSView();statusBanner.wantsLayer=true
        statusBanner.layer?.backgroundColor=NSColor.windowBackgroundColor.withAlphaComponent(0.96).cgColor
        statusBanner.translatesAutoresizingMaskIntoConstraints=false
        content.addSubview(statusBanner)
        coverStatusConstraints=[
            statusView.centerXAnchor.constraint(equalTo:content.centerXAnchor),
            statusView.centerYAnchor.constraint(equalTo:content.centerYAnchor),
            statusView.widthAnchor.constraint(lessThanOrEqualTo:content.widthAnchor,constant:-80)
        ]
        bannerStatusConstraints=[
            statusView.leadingAnchor.constraint(equalTo:statusBanner.leadingAnchor,constant:12),
            statusView.trailingAnchor.constraint(equalTo:statusBanner.trailingAnchor,constant:-12),
            statusView.topAnchor.constraint(equalTo:statusBanner.topAnchor,constant:8),
            statusView.bottomAnchor.constraint(equalTo:statusBanner.bottomAnchor,constant:-8)
        ]
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo:content.leadingAnchor),
            web.trailingAnchor.constraint(equalTo:content.trailingAnchor),
            web.topAnchor.constraint(equalTo:content.topAnchor),
            web.bottomAnchor.constraint(equalTo:content.bottomAnchor),
            statusCover.leadingAnchor.constraint(equalTo:content.leadingAnchor),
            statusCover.trailingAnchor.constraint(equalTo:content.trailingAnchor),
            statusCover.topAnchor.constraint(equalTo:content.topAnchor),
            statusCover.bottomAnchor.constraint(equalTo:content.bottomAnchor),
            statusBanner.leadingAnchor.constraint(equalTo:content.leadingAnchor,constant:16),
            statusBanner.trailingAnchor.constraint(equalTo:content.trailingAnchor,constant:-16),
            statusBanner.topAnchor.constraint(equalTo:content.topAnchor,constant:12),
            statusLabel.widthAnchor.constraint(lessThanOrEqualToConstant:620)
        ])
        statusBanner.isHidden=true
        showStatus("正在连接本地服务… / Connecting to the local service…", canRetry: false)
    }
    func show(_ destination: String) {
        // Notification callbacks can arrive off the AppKit main thread.
        guard Thread.isMainThread else {
            DispatchQueue.main.async { self.show(destination) }; return
        }
        let allowed = ["overview", "due", "course", "tasks", "news", "changes", "classroom", "health", "files", "settings", "timetable"]
        route = allowed.contains(destination.components(separatedBy: "?")[0]) ? destination : "overview"
        // An inflight navigation may already carry an earlier fragment. Retain
        // the latest cold destination until the existing data-ready transition.
        if !hasLoadedPage { pendingDestination = route }
        guard window != nil else {return} // Cold notification callbacks retain route until launch.
        windowClosed = false
        // Give WebKit a visible, active window before starting navigation.
        window?.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        if hasLoadedPage {
            // A warm reopen preserves the document, scroll position and unsaved
            // form. Only an explicit refresh reloads local data.
            if web.url?.fragment != route,
               let data = try? JSONSerialization.data(withJSONObject: [route]), let json = String(data: data, encoding: .utf8) {
                web.evaluateJavaScript("location.hash=" + json + "[0]")
            }
            recheckService()
        } else { reconnect() }
    }
    @objc func openSettings(_ sender: Any? = nil) { show("settings") }
    @objc func searchPage(_ sender: Any? = nil) {
        let script = """
        (() => {
          const fields = Array.from(document.querySelectorAll('#due-search, #file-search, #news-search, input[type="search"], input.search-input'));
          const field = fields.find(input => {
            if (input.disabled || input.hidden || input.closest('[hidden],[aria-hidden="true"]')) return false;
            const style = getComputedStyle(input);
            return style.display !== 'none' && style.visibility !== 'hidden' && input.getClientRects().length > 0;
          });
          if (!field) return false;
          field.focus({preventScroll:true});
          field.select();
          return true;
        })();
        """
        web.evaluateJavaScript(script)
    }
    @objc func addPersonalTask(_ sender: Any? = nil) {
        web.evaluateJavaScript("document.querySelector('[data-action=new_task]')?.click()")
    }
    @objc func openHelp(_ sender: Any? = nil) {
        guard !DesktopProfile.demo else {return}
        localService.connect(allowStart:false) { good,_ in
            if good { NSWorkspace.shared.open(URL(string:"http://127.0.0.1:\(DesktopProfile.port)/docs/modules")!) }
        }
    }
    @objc func showDiagnostics(_ sender: Any? = nil) {
        let alert=NSAlert();alert.messageText="本地服务诊断 / Local service diagnostics"
        alert.informativeText="State: "+localService.diagnostic+"\nLoopback: 127.0.0.1:\(DesktopProfile.port)\nBackground integrations: disabled"
        alert.runModal()
    }
    private func recheckService(refresh:Bool=false) {
        guard !windowClosed else {return}
        // 唤醒可能发生在首个页面就绪回执之前；先记下意图，不能让加载门禁吞掉它。
        if refresh {serviceNeedsRefresh=true;serviceRefreshRevision += 1}
        // 尚未成功打开页面前，绝不用 allowStart:false 覆盖首次启动状态或抹掉诊断码。
        guard hasLoadedPage else {return}
        guard connectionDeadline == nil,!localService.isChecking,
              !pageRecoveryInFlight,serviceRecheckInFlight == nil else {return}
        connectionGeneration += 1; let generation = connectionGeneration
        serviceRecheckInFlight = generation
        localService.connect(allowStart:false) { [weak self] good,code in
            guard let self=self,!self.windowClosed,self.connectionGeneration == generation,
                  self.serviceRecheckInFlight == generation else {return}
            self.serviceRecheckInFlight = nil
            if !good {self.showConnectionError(code)}
            else if self.loadedPort != DesktopProfile.port || self.web.url?.port != DesktopProfile.port {
                self.reconnect()
            }
            else if self.hasLoadedPage && self.serviceNeedsRefresh {
                self.rememberCurrentRoute()
                self.recoverLoadedPage(generation)
            }
        }
    }
    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        if item.action == #selector(searchPage(_:)) { return hasLoadedPage }
        let page = (web.url?.fragment ?? route).components(separatedBy: "?")[0]
        if item.action == #selector(addPersonalTask(_:)) { return hasLoadedPage && ["overview","tasks","due"].contains(page) }
        return true
    }
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        let menu=NSMenu(); let root=NSMenuItem(); menu.addItem(root);let sub=NSMenu();root.submenu=sub
        let settingsItem=sub.addItem(withTitle:"设置…",action:#selector(openSettings(_:)),keyEquivalent:",");settingsItem.target=self
        sub.addItem(NSMenuItem.separator())
        sub.addItem(withTitle:"退出 CampusKeep",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let edit=NSMenuItem(title:"编辑",action:nil,keyEquivalent:"");menu.addItem(edit);let em=NSMenu(title:"编辑");edit.submenu=em
        em.addItem(withTitle:"撤销",action:Selector(("undo:")),keyEquivalent:"z")
        let redo = em.addItem(withTitle:"重做",action:Selector(("redo:")),keyEquivalent:"z"); redo.keyEquivalentModifierMask = [.command,.shift]
        em.addItem(NSMenuItem.separator())
        em.addItem(withTitle:"剪切",action:#selector(NSText.cut(_:)),keyEquivalent:"x")
        em.addItem(withTitle:"拷贝",action:#selector(NSText.copy(_:)),keyEquivalent:"c")
        em.addItem(withTitle:"粘贴",action:#selector(NSText.paste(_:)),keyEquivalent:"v")
        em.addItem(withTitle:"全选",action:#selector(NSText.selectAll(_:)),keyEquivalent:"a")
        let viewItem=NSMenuItem(title:"显示",action:nil,keyEquivalent:"");menu.addItem(viewItem);let viewMenu=NSMenu(title:"显示");viewItem.submenu=viewMenu
        let searchItem=viewMenu.addItem(withTitle:"搜索当前页面",action:#selector(searchPage(_:)),keyEquivalent:"f");searchItem.target=self
        let refreshItem=viewMenu.addItem(withTitle:"刷新本机资料",action:#selector(reconnect(_:)),keyEquivalent:"r");refreshItem.target=self
        let addItem=viewMenu.addItem(withTitle:"添加个人待办",action:#selector(addPersonalTask(_:)),keyEquivalent:"n");addItem.target=self
        let windowItem=NSMenuItem(title:"窗口",action:nil,keyEquivalent:"");menu.addItem(windowItem);let windowMenu=NSMenu(title:"窗口");windowItem.submenu=windowMenu
        windowMenu.addItem(withTitle:"关闭窗口",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        windowMenu.addItem(withTitle:"最小化",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m");NSApp.windowsMenu=windowMenu
        let helpItem=NSMenuItem(title:"帮助",action:nil,keyEquivalent:"");menu.addItem(helpItem);let helpMenu=NSMenu(title:"帮助");helpItem.submenu=helpMenu
        let guide=helpMenu.addItem(withTitle:"CampusKeep 使用指南",action:#selector(openHelp(_:)),keyEquivalent:"");guide.target=self
        let diagnostics=helpMenu.addItem(withTitle:"本地服务诊断…",action:#selector(showDiagnostics(_:)),keyEquivalent:"");diagnostics.target=self
        NSApp.mainMenu=menu
        createWindow()
        if !DesktopProfile.demo {let center=UNUserNotificationCenter.current();center.delegate=self}
        // Opening the workbench does not request notification permission.
        show(route)
        wakeObserver=NSWorkspace.shared.notificationCenter.addObserver(forName:NSWorkspace.didWakeNotification,object:nil,queue:.main) { [weak self] event in self?.workspaceDidWake(event) }
        serviceTimer=Timer.scheduledTimer(withTimeInterval:30,repeats:true) { [weak self] _ in
            self?.recheckService()
        }
    }
    func workspaceDidWake(_ notification:Notification) {
        recheckService(refresh:true)
    }
    func applicationDidBecomeActive(_ notification:Notification) {
        recheckService(refresh:true)
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows:Bool)->Bool {
        if !hasVisibleWindows { show(route) }
        return false // This delegate handles the explicit reopen itself.
    }
    func windowWillClose(_ notification: Notification) {
        rememberCurrentRoute()
        windowClosed = true; connectionGeneration += 1; finishConnection()
        contentProcessRetryWork?.cancel(); contentProcessRetryWork=nil
        web.stopLoading()
    }
    func applicationWillTerminate(_ notification: Notification) {
        windowClosed = true
        connectionGeneration += 1; finishConnection()
        contentProcessRetryWork?.cancel(); contentProcessRetryWork=nil
        serviceTimer?.invalidate()
        if let observer=wakeObserver {NSWorkspace.shared.notificationCenter.removeObserver(observer)}
        web.configuration.userContentController.removeScriptMessageHandler(forName:"campuskeepReconnect")
        for name in ["campuskeepPage","campuskeepNotifications","campuskeepAppearance"] {
            web.configuration.userContentController.removeScriptMessageHandler(forName:name)
        }
        localService.shutdown()
    }
    func userContentController(_ controller:WKUserContentController,didReceive message:WKScriptMessage) {
        let origin=message.frameInfo.securityOrigin
        if message.name == "campuskeepPage" {
            guard message.frameInfo.isMainFrame,origin.protocol == "http",origin.host == "127.0.0.1",origin.port == DesktopProfile.port,
                  let current=web.url,current.host == "127.0.0.1",current.port == DesktopProfile.port,!windowClosed else {return}
            if message.body as? String == "ready" { presentPageIfReady() }
            else if message.body as? String == "failed" { showConnectionError("page_init_failed") }
            else if let body = message.body as? String, body.hasPrefix("route:"), pendingDestination == nil {
                // 只接受受控主页面的同步消息，保留查询参数等完整路由内容。
                let fragment = String(body.dropFirst("route:".count))
                route = fragment.isEmpty ? "overview" : fragment
            }
            return
        }
        if message.name == "campuskeepAppearance" {
            guard message.frameInfo.isMainFrame, origin.protocol == "http", origin.host == "127.0.0.1", origin.port == DesktopProfile.port,
                  let mode = (message.body as? String) ?? ((message.body as? [String:Any])?["theme"] as? String) ?? ((message.body as? [String:Any])?["mode"] as? String),
                  ["light","dark","system"].contains(mode) else {return}
            applyNativeAppearance(mode)
            return
        }
        if message.name == "campuskeepNotifications" {
            guard message.frameInfo.isMainFrame, origin.protocol == "http", origin.host == "127.0.0.1", origin.port == DesktopProfile.port,
                  let current = web.url, current.host == "127.0.0.1", current.port == DesktopProfile.port,
                  let body = message.body as? [String:Any] else { return }
            handleReminders(body); return
        }
        guard message.name=="campuskeepReconnect",message.frameInfo.isMainFrame,
              origin.protocol=="http",origin.host=="127.0.0.1",origin.port==DesktopProfile.port,
              message.body as? String=="reconnect",
              let current=web.url,current.scheme=="http",current.host=="127.0.0.1",current.port==DesktopProfile.port,
              !windowClosed else {return}
        beginReconnect(userInitiated:true)
    }
    private func notificationState(_ value: String) {
        DispatchQueue.main.async { [weak self] in
            self?.web.evaluateJavaScript("window.campuskeepNotificationStatus && window.campuskeepNotificationStatus('" + value + "')")
        }
    }
    private func handleReminders(_ body: [String:Any]) {
        guard !DesktopProfile.demo else {notificationState("channel_disabled");return}
        let action=body["action"] as? String ?? ""
        if action == "status" {
            notifications.status { [weak self] permission in
                self?.web.evaluateJavaScript("window.campuskeepSystemNotificationStatus && window.campuskeepSystemNotificationStatus('"+permission+"')")
            }
            return
        }
        if action == "settings" {
            NSWorkspace.shared.open(URL(string:"x-apple.systempreferences:com.apple.Notifications-Settings.extension")!);return
        }
        if action == "disable" {notifications.disable();return}
        if action == "enable" {
            notifications.enable { [weak self] in self?.web.evaluateJavaScript("window.campuskeepSyncNativeReminders && window.campuskeepSyncNativeReminders()") };return
        }
        if action == "test" {notifications.test();return}
        if action == "send_now" {
            let title = (body["title"] as? String ?? "CampusKeep").prefix(120)
            let msg = (body["body"] as? String ?? "").prefix(300)
            let nid = (body["id"] as? String ?? ("ck-now-" + UUID().uuidString)).prefix(120)
            let center = UNUserNotificationCenter.current()
            center.requestAuthorization(options: [.alert, .sound, .badge]) { [weak self] granted, _ in
                guard granted else { self?.notificationState("denied"); return }
                let content = UNMutableNotificationContent()
                content.title = String(title)
                content.body = String(msg)
                content.sound = .default
                content.threadIdentifier = "campuskeep-learning-goals"
                content.userInfo = ["route": "tasks"]
                let req = UNNotificationRequest(identifier: String(nid), content: content, trigger: UNTimeIntervalNotificationTrigger(timeInterval: 1, repeats: false))
                center.add(req) { err in self?.notificationState(err == nil ? "delivered" : "error") }
            }
            return
        }
        guard action == "plans",let rows=body["plans"] as? [[String:Any]],rows.count<=300 else {return}
        notifications.reconcile(rows.compactMap(NativeNotificationPlan.decode))
    }
    func application(_ app:NSApplication,open urls:[URL]) {
        if let u=urls.first, u.scheme==DesktopProfile.scheme { show((u.host ?? "tasks")+(u.query.map{"?"+$0} ?? "")) }
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard navigationAction.targetFrame == nil, let url = navigationAction.request.url else { return nil }
        if url.scheme == "http", url.host == "127.0.0.1", url.port == DesktopProfile.port {
            webView.load(navigationAction.request)
        } else if ["http", "https"].contains(url.scheme?.lowercased() ?? ""), url.host != "127.0.0.1" {
            NSWorkspace.shared.open(url)
        }
        return nil
    }
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "CampusKeep 提示"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        if let window = webView.window {
            alert.beginSheetModal(for: window) { _ in completionHandler() }
        } else {
            alert.runModal()
            completionHandler()
        }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "CampusKeep 确认"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        if let window = webView.window {
            alert.beginSheetModal(for: window) { response in completionHandler(response == .alertFirstButtonReturn) }
        } else {
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }
    }
    func webView(_ webView:WKWebView,decidePolicyFor action:WKNavigationAction,decisionHandler:@escaping(WKNavigationActionPolicy)->Void) {
        guard let url=action.request.url else {decisionHandler(.cancel);return}
        // 新窗口请求统一交给界面代理，避免外链重复打开或在此提前被取消。
        if action.targetFrame == nil {
            let local = url.scheme == "http" && url.host == "127.0.0.1" && url.port == DesktopProfile.port
            let external = ["http", "https"].contains(url.scheme?.lowercased() ?? "") && url.host != "127.0.0.1"
            decisionHandler(local || external ? .allow : .cancel); return
        }
        if url.scheme=="http" && url.host=="127.0.0.1" && url.port==DesktopProfile.port {decisionHandler(.allow)}
        else {
            let manualSource = DesktopProfile.manualSyncRC && action.navigationType == .linkActivated && url.scheme == "https"
            if manualSource || (!DesktopProfile.offlineRC && ["https","http","x-apple-reminderkit"].contains(url.scheme ?? "")) {NSWorkspace.shared.open(url)}
            decisionHandler(.cancel)
        }
    }
    func webView(_ webView:WKWebView,didFinish navigation:WKNavigation!) {
        guard !windowClosed, activeNavigation == nil || navigation === activeNavigation else { return }
        navigationFinished = true
        recordPresentation("navigation_finished")
        presentPageIfReady()
    }
    private func recordPresentation(_ event:String) {
        localService.recordLifecycle(event, milliseconds:Int((ProcessInfo.processInfo.systemUptime-launchedAt)*1000))
    }
    private func presentPageIfReady() {
        guard navigationFinished,!windowClosed,!hasLoadedPage else {return}
        let generation=connectionGeneration
        let refreshRevision=serviceRefreshRevision
        web.evaluateJavaScript("window.campuskeepPageReady === true") { [weak self] value,_ in
            guard let self=self,self.connectionGeneration==generation,!self.windowClosed,!self.hasLoadedPage,
                  self.isTrustedPage(),value as? Bool == true else {return}
            self.hasLoadedPage=true
            self.hasEverLoadedPage=true
            self.finishConnection()
            self.contentProcessRetryCount=0
            self.contentProcessRecoveryInFlight=false
            self.contentProcessRetryWork?.cancel(); self.contentProcessRetryWork=nil
            if let destination=self.pendingDestination {
                self.pendingDestination=nil
                if self.web.url?.fragment != destination,
                   let data=try? JSONSerialization.data(withJSONObject:[destination]),let json=String(data:data,encoding:.utf8) {
                    // Hash navigation preserves the document and the product's
                    // normal route handling; it never reloads/restarts service.
                    self.web.evaluateJavaScript("location.hash=" + json + "[0]")
                }
            }
            self.statusCover.isHidden=true
            self.statusBanner.isHidden=true
            self.window.contentView?.layoutSubtreeIfNeeded()
            self.web.needsDisplay=true
            self.pagePresented=true
            self.recordPresentation("page_presented")
            // 首次就绪立即展示页面；等待期间新增的唤醒仍需后台补恢复，不能消费其意图或重新遮挡页面。
            if self.serviceNeedsRefresh || self.serviceRefreshRevision != refreshRevision {
                self.serviceNeedsRefresh=true
                self.recheckService()
                return
            }
        }
    }
    func webView(_ webView:WKWebView,decidePolicyFor response:WKNavigationResponse,decisionHandler:@escaping(WKNavigationResponsePolicy)->Void) {
        if response.isForMainFrame, let http=response.response as? HTTPURLResponse,
           !(200..<300).contains(http.statusCode) {
            decisionHandler(.cancel)
            if contentProcessRecoveryInFlight { scheduleContentProcessRecovery() }
            else { showConnectionError("http_status_\(http.statusCode)") }
            return
        }
        decisionHandler(.allow)
    }
    private func navigationFailed(_ error: Error) {
        guard !windowClosed else { return }
        let failure=error as NSError
        // Closing the window or replacing a navigation deliberately cancels it.
        if failure.domain == NSURLErrorDomain && failure.code == NSURLErrorCancelled { return }
        if contentProcessRecoveryInFlight {
            activeNavigation=nil
            scheduleContentProcessRecovery()
            return
        }
        showConnectionError("navigation_\(failure.code)")
    }
    func webView(_ webView:WKWebView,didFailProvisionalNavigation navigation:WKNavigation!,withError error:Error) {
        guard activeNavigation == nil || navigation === activeNavigation else { return }
        navigationFailed(error)
    }
    func webView(_ webView:WKWebView,didFail navigation:WKNavigation!,withError error:Error) {
        guard activeNavigation == nil || navigation === activeNavigation else { return }
        navigationFailed(error)
    }
    func webViewWebContentProcessDidTerminate(_ webView:WKWebView) {
        // The document may have navigated since the last native menu action.
        if let fragment=webView.url?.fragment {route=fragment}
        connectionGeneration += 1; finishConnection()
        hasLoadedPage=false;navigationFinished=false;activeNavigation=nil
        guard !windowClosed else { return }
        contentProcessRecoveryInFlight=true
        scheduleContentProcessRecovery()
    }
    private func scheduleContentProcessRecovery() {
        guard !windowClosed, contentProcessRecoveryInFlight else { return }
        contentProcessRetryWork?.cancel(); contentProcessRetryWork=nil
        guard contentProcessRetryCount < maxContentProcessRetries else {
            contentProcessRecoveryInFlight=false
            showConnectionError("web_content_terminated", showRetryCover:true)
            return
        }
        contentProcessRetryCount += 1
        let attempt=contentProcessRetryCount
        let generation=connectionGeneration
        let delay=min(0.5 * pow(2.0, Double(attempt - 1)), 2.0)
        let work=DispatchWorkItem { [weak self] in
            guard let self=self,!self.windowClosed,self.connectionGeneration==generation,
                  self.contentProcessRecoveryInFlight else { return }
            var components=URLComponents()
            components.scheme="http";components.host="127.0.0.1";components.port=DesktopProfile.port
            components.path="/"
            components.fragment=self.route
            if let current=self.web.url,current.host=="127.0.0.1",current.port==self.loadedPort,
               let encoded=URLComponents(url:current,resolvingAgainstBaseURL:false)?.percentEncodedFragment {
                components.percentEncodedFragment=encoded
            }
            guard let url=components.url else {
                self.scheduleContentProcessRecovery();return
            }
            self.loadedPort=DesktopProfile.port
            self.activeNavigation=self.web.load(URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:10))
        }
        contentProcessRetryWork=work
        DispatchQueue.main.asyncAfter(deadline:.now()+delay,execute:work)
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,didReceive response:UNNotificationResponse,withCompletionHandler completion:@escaping()->Void) {
        show(NativeNotificationCoordinator.destination(response.notification.request.content.userInfo));completion()
    }
    func userNotificationCenter(_ center:UNUserNotificationCenter,willPresent notification:UNNotification,withCompletionHandler completion:@escaping(UNNotificationPresentationOptions)->Void) { completion([.banner,.list,.sound]) }
}
func runDesktop() -> Never {
    let delegate=DesktopHost();let app=NSApplication.shared;app.delegate=delegate
    withExtendedLifetime(delegate) { app.run() };exit(0)
}
func sendDesktopNotification() -> Never {
    let raw=FileHandle.standardInput.readDataToEndOfFile()
    guard let data=(try? JSONSerialization.jsonObject(with:raw)) as? [String:Any] else {emit(["status":"invalid_input"]);exit(2)}
    let center=UNUserNotificationCenter.current()
    let settings:UNNotificationSettings?=waitFor { center.getNotificationSettings(completionHandler:$0) }
    guard settings?.authorizationStatus == .authorized || settings?.authorizationStatus == .provisional else {emit(["status":"notification_permission_required"]);exit(2)}
    let content=UNMutableNotificationContent();content.title=data["title"] as? String ?? "CampusKeep";content.body=data["body"] as? String ?? ""
    content.threadIdentifier="canvas-study";content.userInfo=["route":data["route"] as? String ?? "news"]
    // A fixed identifier replaces a duplicate in Notification Center.
    let request=UNNotificationRequest(identifier:data["id"] as? String ?? "canvas-study-health",content:content,trigger:UNTimeIntervalNotificationTrigger(timeInterval:1,repeats:false))
    let ok:Bool?=waitFor { callback in center.add(request) { callback($0 == nil) } }
    emit(["status":ok == true ? "accepted" : "notification_failed","screen_delivery":"unverified"]);exit(ok == true ? 0 : 3)
}

func notificationStatus() -> Never {
    let center=UNUserNotificationCenter.current()
    let settings:UNNotificationSettings?=waitFor { center.getNotificationSettings(completionHandler:$0) }
    let delivered:[UNNotification]?=waitFor { center.getDeliveredNotifications(completionHandler:$0) }
    let pending:[UNNotificationRequest]?=waitFor { center.getPendingNotificationRequests(completionHandler:$0) }
    let rows=(delivered ?? []).map { ["id":$0.request.identifier,"title":$0.request.content.title,"route":$0.request.content.userInfo["route"] as? String ?? "", "delivered_at":$0.date.description] }
    emit(["status":"notification_status","authorization":settings?.authorizationStatus.rawValue ?? -1,"alert_setting":settings?.alertSetting.rawValue ?? -1,"delivered":rows,"pending":(pending ?? []).map{$0.identifier},"screen_delivery":"unverified"]);exit(0)
}
