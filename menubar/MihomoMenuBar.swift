import AppKit
import Foundation

struct SourcesConfig: Decodable {
    let mixed_port: Int?
    let controller: String?
}

struct UsageEntry: Decodable {
    let id: String
    let label: String?
    let primary: Bool?
    let upload: Int64?
    let download: Int64?
    let total: Int64?
    let expire: Int64?
    let updated_at: Int64?
}

struct UsageCache: Decodable {
    let updated_at: Int64?
    let subscriptions: [String: UsageEntry]?
}

struct ProxyEntry {
    let name: String
    let type: String
    let now: String?
    let all: [String]
    let lastDelay: Int?
}

struct SystemProxySnapshot {
    let enabled: Bool
    let matchesPort: Bool
    let conflict: Bool
    let summary: String
}

struct AppSnapshot {
    let mixedPort: Int
    let controller: String
    let coreOnline: Bool
    let sysProxy: SystemProxySnapshot
    let proxyGroup: ProxyEntry?
    let finalGroup: ProxyEntry?
    let usageItems: [UsageEntry]
    let usageUpdatedAt: Int64?
    let statusMessage: String?
}

@MainActor
final class MihomoMenuBarApp: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private var statusItem: NSStatusItem!
    private let menu = NSMenu()
    private var refreshTimer: Timer?
    private var latest: AppSnapshot?
    private var busy = false

    private let configDir = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config/mihomo")
    private let mihomoctlPath = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".local/bin/mihomoctl").path

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "○ Mihomo"
        menu.delegate = self
        statusItem.menu = menu

        refreshState()
        refreshTimer = Timer.scheduledTimer(withTimeInterval: 5.0, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.refreshState()
            }
        }
    }

    func menuWillOpen(_ menu: NSMenu) {
        rebuildMenu()
        refreshState()
    }

    nonisolated private func loadRuntimeConfig() -> (mixedPort: Int, controller: String, secret: String) {
        var mixedPort = 7890
        var controller = "127.0.0.1:9090"
        let sourcesURL = configDir.appendingPathComponent("sources.json")
        if let data = try? Data(contentsOf: sourcesURL),
           let cfg = try? JSONDecoder().decode(SourcesConfig.self, from: data) {
            if let p = cfg.mixed_port, p > 0 { mixedPort = p }
            if let c = cfg.controller, !c.isEmpty { controller = c }
        }
        let secretURL = configDir.appendingPathComponent("secret")
        let secret = ((try? String(contentsOf: secretURL, encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return (mixedPort, controller, secret)
    }

    nonisolated private func controllerBaseURL(_ controller: String) -> String {
        let trimmed = controller.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.hasPrefix("0.0.0.0:") {
            let port = trimmed.dropFirst("0.0.0.0:".count)
            return "http://127.0.0.1:\(port)"
        }
        if trimmed.hasPrefix("[::]:") {
            let port = trimmed.dropFirst("[::]:".count)
            return "http://127.0.0.1:\(port)"
        }
        if trimmed.hasPrefix("[") {
            return "http://\(trimmed)"
        }
        return "http://\(trimmed)"
    }

    nonisolated private func readSystemProxy(expectedPort: Int) -> SystemProxySnapshot {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/sbin/scutil")
        proc.arguments = ["--proxy"]
        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = Pipe()
        guard (try? proc.run()) != nil else {
            return SystemProxySnapshot(enabled: false, matchesPort: false, conflict: false, summary: "scutil unavailable")
        }
        proc.waitUntilExit()
        let out = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        var kv: [String: String] = [:]
        for line in out.split(separator: "\n") {
            let s = line.trimmingCharacters(in: .whitespaces)
            guard let idx = s.firstIndex(of: ":") else { continue }
            let key = s[..<idx].trimmingCharacters(in: .whitespaces)
            let val = s[s.index(after: idx)...].trimmingCharacters(in: .whitespaces)
            kv[key] = val
        }

        let loopback: Set<String> = ["127.0.0.1", "localhost", "::1"]
        var endpoints: [(String, Int)] = []
        var labels: [String] = []
        for (label, prefix) in [("HTTP", "HTTP"), ("HTTPS", "HTTPS"), ("SOCKS", "SOCKS")] {
            if kv["\(prefix)Enable"] == "1",
               let host = kv["\(prefix)Proxy"],
               let portStr = kv["\(prefix)Port"],
               let port = Int(portStr) {
                endpoints.append((host, port))
                labels.append("\(label)=\(host):\(port)")
            }
        }
        let pacEnabled = kv["ProxyAutoConfigEnable"] == "1"
        if pacEnabled { labels.append("PAC") }

        let enabled = !endpoints.isEmpty || pacEnabled
        if !enabled {
            return SystemProxySnapshot(enabled: false, matchesPort: false, conflict: false, summary: "Direct")
        }
        let allMatch = !pacEnabled && !endpoints.isEmpty && endpoints.allSatisfy { loopback.contains($0.0.lowercased()) && $0.1 == expectedPort }
        let conflict = !allMatch
        return SystemProxySnapshot(enabled: true, matchesPort: allMatch, conflict: conflict, summary: labels.joined(separator: ", "))
    }

    nonisolated private func loadUsageCache() -> (items: [UsageEntry], updatedAt: Int64?) {
        let usageURL = configDir.appendingPathComponent("usage.json")
        guard let data = try? Data(contentsOf: usageURL),
              let cache = try? JSONDecoder().decode(UsageCache.self, from: data),
              let subs = cache.subscriptions else {
            return ([], nil)
        }
        let ordered = subs.values.sorted { lhs, rhs in
            let lp = lhs.primary ?? false
            let rp = rhs.primary ?? false
            if lp != rp { return lp }
            return (lhs.label ?? lhs.id) < (rhs.label ?? rhs.id)
        }
        return (ordered, cache.updated_at)
    }

    private func formatBytes(_ bytes: Int64) -> String {
        var value = Double(max(0, bytes))
        let units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
        var idx = 0
        while value >= 1024.0 && idx < units.count - 1 {
            value /= 1024.0
            idx += 1
        }
        if idx == 0 {
            return "\(Int64(value)) B"
        }
        if idx <= 2 {
            return String(format: "%.1f %@", value, units[idx])
        }
        return String(format: "%.2f %@", value, units[idx])
    }

    private func formatShortTimestamp(_ ts: Int64) -> String {
        let date = Date(timeIntervalSince1970: TimeInterval(ts))
        let fmt = DateFormatter()
        fmt.dateFormat = "MM-dd HH:mm"
        return fmt.string(from: date)
    }

    private func formatDateOnly(_ ts: Int64) -> String {
        let date = Date(timeIntervalSince1970: TimeInterval(ts))
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        return fmt.string(from: date)
    }

    nonisolated private func fetchSnapshot() -> AppSnapshot {
        let cfg = loadRuntimeConfig()
        let sysProxy = readSystemProxy(expectedPort: cfg.mixedPort)
        let usage = loadUsageCache()

        let urlStr = controllerBaseURL(cfg.controller) + "/proxies"
        guard let url = URL(string: urlStr) else {
            return AppSnapshot(mixedPort: cfg.mixedPort, controller: cfg.controller, coreOnline: false, sysProxy: sysProxy, proxyGroup: nil, finalGroup: nil, usageItems: usage.items, usageUpdatedAt: usage.updatedAt, statusMessage: "Invalid controller URL")
        }

        let sessionCfg = URLSessionConfiguration.ephemeral
        sessionCfg.connectionProxyDictionary = [:]
        sessionCfg.timeoutIntervalForRequest = 2.0
        sessionCfg.timeoutIntervalForResource = 2.5
        let session = URLSession(configuration: sessionCfg)

        var req = URLRequest(url: url)
        req.httpMethod = "GET"
        if !cfg.secret.isEmpty {
            req.setValue("Bearer \(cfg.secret)", forHTTPHeaderField: "Authorization")
        }

        let sem = DispatchSemaphore(value: 0)
        var coreOnline = false
        var proxyGroup: ProxyEntry?
        var finalGroup: ProxyEntry?
        var statusMsg: String?

        session.dataTask(with: req) { data, resp, err in
            defer { sem.signal() }
            if let err = err {
                statusMsg = err.localizedDescription
                return
            }
            guard let http = resp as? HTTPURLResponse, http.statusCode == 200, let data = data else {
                let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                statusMsg = "Controller HTTP \(code)"
                return
            }
            coreOnline = true
            guard let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let proxies = root["proxies"] as? [String: Any] else {
                return
            }

            func parseGroup(_ name: String) -> ProxyEntry? {
                guard let dict = proxies[name] as? [String: Any] else { return nil }
                let type = (dict["type"] as? String) ?? ""
                let now = dict["now"] as? String
                let all = (dict["all"] as? [String]) ?? []
                return ProxyEntry(name: name, type: type, now: now, all: all, lastDelay: nil)
            }

            func extractDelay(_ name: String) -> Int? {
                guard let dict = proxies[name] as? [String: Any],
                      let hist = dict["history"] as? [[String: Any]],
                      let last = hist.last,
                      let delay = last["delay"] as? Int,
                      delay > 0 else { return nil }
                return delay
            }

            if let raw = parseGroup("PROXY") {
                let d = raw.now.flatMap { extractDelay($0) }
                proxyGroup = ProxyEntry(name: raw.name, type: raw.type, now: raw.now, all: raw.all, lastDelay: d)
            }
            finalGroup = parseGroup("FINAL")
        }.resume()
        sem.wait()

        return AppSnapshot(
            mixedPort: cfg.mixedPort,
            controller: cfg.controller,
            coreOnline: coreOnline,
            sysProxy: sysProxy,
            proxyGroup: proxyGroup,
            finalGroup: finalGroup,
            usageItems: usage.items,
            usageUpdatedAt: usage.updatedAt,
            statusMessage: statusMsg
        )
    }

    private func refreshState() {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self = self else { return }
            let snap = self.fetchSnapshot()
            DispatchQueue.main.async {
                self.latest = snap
                self.updateTitle(snap)
                if self.menu.highlightedItem == nil {
                    self.rebuildMenu()
                }
            }
        }
    }

    private func updateTitle(_ snap: AppSnapshot) {
        if snap.sysProxy.conflict {
            statusItem.button?.title = "⚠ Conflict"
        } else if !snap.coreOnline {
            statusItem.button?.title = "⚠ Off"
        } else if snap.sysProxy.matchesPort {
            let activeNode = snap.proxyGroup?.now ?? "PROXY"
            statusItem.button?.title = "● \(activeNode)"
        } else {
            statusItem.button?.title = "○ Direct"
        }
    }

    private func rebuildMenu() {
        menu.removeAllItems()
        guard let snap = latest else {
            menu.addItem(withTitle: "Loading…", action: nil, keyEquivalent: "")
            menu.addItem(.separator())
            menu.addItem(makeItem("Quit", action: #selector(quitApp)))
            return
        }

        let headerTitle: String
        if snap.sysProxy.conflict {
            headerTitle = "Status: Conflict (\(snap.sysProxy.summary))"
        } else if !snap.coreOnline {
            headerTitle = "Status: Core offline"
        } else if snap.sysProxy.matchesPort {
            let node = snap.proxyGroup?.now ?? "unknown"
            let delayStr = snap.proxyGroup?.lastDelay.map { " · \($0) ms" } ?? ""
            headerTitle = "Status: Active · \(node)\(delayStr)"
        } else {
            headerTitle = "Status: Direct (core ready on :\(snap.mixedPort))"
        }
        let header = NSMenuItem(title: headerTitle, action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())

        if snap.sysProxy.matchesPort {
            menu.addItem(makeItem("Disable System Proxy", action: #selector(disableProxy)))
        } else {
            let enableItem = makeItem("Enable System Proxy (:\(snap.mixedPort))", action: #selector(enableProxy))
            enableItem.isEnabled = snap.coreOnline && !snap.sysProxy.conflict && !busy
            menu.addItem(enableItem)
        }

        if let pg = snap.proxyGroup {
            let sub = NSMenu()
            for node in pg.all {
                let item = NSMenuItem(title: node, action: #selector(selectProxyNode(_:)), keyEquivalent: "")
                item.target = self
                item.representedObject = ["group": "PROXY", "node": node]
                item.state = (pg.now == node) ? .on : .off
                sub.addItem(item)
            }
            let parent = NSMenuItem(title: "PROXY: \(pg.now ?? "-")", action: nil, keyEquivalent: "")
            parent.submenu = sub
            menu.addItem(parent)
        }

        if let fg = snap.finalGroup {
            let sub = NSMenu()
            for node in fg.all {
                let item = NSMenuItem(title: node, action: #selector(selectProxyNode(_:)), keyEquivalent: "")
                item.target = self
                item.representedObject = ["group": "FINAL", "node": node]
                item.state = (fg.now == node) ? .on : .off
                sub.addItem(item)
            }
            let parent = NSMenuItem(title: "FINAL: \(fg.now ?? "-")", action: nil, keyEquivalent: "")
            parent.submenu = sub
            menu.addItem(parent)
        }

        if !snap.usageItems.isEmpty {
            menu.addItem(.separator())
            let updatedSuffix = snap.usageUpdatedAt.flatMap { $0 > 0 ? " (\(formatShortTimestamp($0)))" : nil } ?? ""
            let usageHeader = NSMenuItem(title: "Subscription Usage\(updatedSuffix)", action: nil, keyEquivalent: "")
            usageHeader.isEnabled = false
            menu.addItem(usageHeader)

            for item in snap.usageItems {
                let name = item.label ?? item.id
                let up = item.upload ?? 0
                let down = item.download ?? 0
                let used = up + down
                let total = item.total ?? 0
                let line: String
                if total > 0 {
                    let pct = min(999.9, (Double(used) / Double(total)) * 100.0)
                    line = "\(name): \(formatBytes(used)) / \(formatBytes(total)) (\(String(format: "%.1f", pct))%)"
                } else {
                    line = "\(name): \(formatBytes(used)) used"
                }

                let detailMenu = NSMenu()
                let upItem = NSMenuItem(title: "Upload: \(formatBytes(up))", action: nil, keyEquivalent: "")
                upItem.isEnabled = false
                detailMenu.addItem(upItem)

                let downItem = NSMenuItem(title: "Download: \(formatBytes(down))", action: nil, keyEquivalent: "")
                downItem.isEnabled = false
                detailMenu.addItem(downItem)

                if total > 0 {
                    let rem = max(0, total - used)
                    let remItem = NSMenuItem(title: "Remaining: \(formatBytes(rem))", action: nil, keyEquivalent: "")
                    remItem.isEnabled = false
                    detailMenu.addItem(remItem)
                }
                if let exp = item.expire, exp > 0 {
                    let expItem = NSMenuItem(title: "Expires: \(formatDateOnly(exp))", action: nil, keyEquivalent: "")
                    expItem.isEnabled = false
                    detailMenu.addItem(expItem)
                }
                detailMenu.addItem(.separator())
                detailMenu.addItem(makeItem("Refresh Usage", action: #selector(refreshUsage)))

                let row = NSMenuItem(title: line, action: nil, keyEquivalent: "")
                row.submenu = detailMenu
                menu.addItem(row)
            }
        }

        menu.addItem(.separator())
        menu.addItem(makeItem("Refresh Usage", action: #selector(refreshUsage)))
        menu.addItem(makeItem("Test Latency", action: #selector(testLatency)))
        menu.addItem(makeItem("Open MetaCubeXD Panel", action: #selector(openPanel)))
        menu.addItem(makeItem("Copy Panel Secret", action: #selector(copyPanelSecret)))
        menu.addItem(makeItem("Reload Config", action: #selector(reloadConfig)))
        menu.addItem(makeItem("Sync & Reload", action: #selector(syncAndReload)))
        menu.addItem(makeItem("View Core Logs", action: #selector(openLogs)))
        menu.addItem(.separator())
        menu.addItem(makeItem("Rescue (Reset to Direct)", action: #selector(runRescue)))
        menu.addItem(makeItem("Quit", action: #selector(quitApp), key: "q"))
    }

    private func makeItem(_ title: String, action: Selector, key: String = "") -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = self
        return item
    }

    private func runCLI(_ args: [String], onDone: ((Int32, String) -> Void)? = nil) {
        busy = true
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: self.mihomoctlPath)
            proc.arguments = args
            var env = ProcessInfo.processInfo.environment
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            proc.environment = env
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe
            var code: Int32 = -1
            var combined = ""
            do {
                try proc.run()
                proc.waitUntilExit()
                code = proc.terminationStatus
                let out = String(data: outPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                let err = String(data: errPipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
                combined = [out, err].filter { !$0.isEmpty }.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
            } catch {
                combined = error.localizedDescription
            }
            DispatchQueue.main.async {
                self.busy = false
                if let cb = onDone {
                    cb(code, combined)
                } else if code != 0 {
                    self.showAlert(title: "Mihomo", message: combined.isEmpty ? "Command failed (\(code))" : combined)
                }
                self.refreshState()
            }
        }
    }

    private func showAlert(title: String, message: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = .informational
        alert.addButton(withTitle: "OK")
        NSApp.activate(ignoringOtherApps: true)
        alert.runModal()
    }

    @objc private func enableProxy() { runCLI(["proxy", "on"]) }
    @objc private func disableProxy() { runCLI(["proxy", "off"]) }

    @objc private func selectProxyNode(_ sender: NSMenuItem) {
        guard let info = sender.representedObject as? [String: String],
              let group = info["group"],
              let node = info["node"] else { return }
        runCLI(["group", "select", group, node])
    }

    @objc private func testLatency() {
        runCLI(["delay", "PROXY"]) { [weak self] code, msg in
            let title = code == 0 ? "Latency Test" : "Latency Test Failed"
            self?.showAlert(title: title, message: msg.isEmpty ? "No results" : msg)
        }
    }

    @objc private func refreshUsage() {
        runCLI(["usage", "--refresh"]) { [weak self] code, msg in
            if code != 0 {
                self?.showAlert(title: "Usage Refresh Failed", message: msg.isEmpty ? "Failed to refresh usage" : msg)
            }
        }
    }

    private func copyToPasteboard(_ text: String) {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(text, forType: .string)
    }

    @objc private func openPanel() {
        let cfg = loadRuntimeConfig()
        // Never embed secret in the URL/browser history; copy to clipboard for one-time Cmd+V setup.
        if !cfg.secret.isEmpty {
            copyToPasteboard(cfg.secret)
        }
        if let url = URL(string: controllerBaseURL(cfg.controller) + "/ui") {
            NSWorkspace.shared.open(url)
        }
    }

    @objc private func copyPanelSecret() {
        let cfg = loadRuntimeConfig()
        if cfg.secret.isEmpty {
            showAlert(title: "Mihomo", message: "No secret found in ~/.config/mihomo/secret. Run `mihomoctl build` first.")
            return
        }
        copyToPasteboard(cfg.secret)
        showAlert(title: "Mihomo", message: "Controller secret copied to clipboard. Press Cmd+V in MetaCubeXD Endpoint Setup.")
    }

    @objc private func reloadConfig() {
        runCLI(["service", "reload"]) { [weak self] code, msg in
            if code != 0 {
                self?.showAlert(title: "Reload Failed", message: msg)
            }
        }
    }

    @objc private func syncAndReload() {
        runCLI(["sync"]) { [weak self] code, msg in
            guard let self = self else { return }
            if code != 0 {
                self.showAlert(title: "Sync Failed", message: msg)
                return
            }
            self.runCLI(["build"]) { bCode, bMsg in
                if bCode != 0 {
                    self.showAlert(title: "Build Failed", message: bMsg)
                    return
                }
                self.runCLI(["service", "reload"]) { rCode, rMsg in
                    if rCode != 0 {
                        self.showAlert(title: "Reload Failed", message: rMsg)
                    }
                }
            }
        }
    }

    @objc private func openLogs() {
        let logURL = configDir.appendingPathComponent("mihomo.log")
        if FileManager.default.fileExists(atPath: logURL.path) {
            NSWorkspace.shared.open(logURL)
        } else {
            showAlert(title: "Logs", message: "No log file found at \(logURL.path)")
        }
    }

    @objc private func runRescue() {
        runCLI(["rescue"]) { [weak self] _, msg in
            self?.showAlert(title: "Rescue Complete", message: msg)
        }
    }

    @objc private func quitApp() {
        NSApp.terminate(nil)
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = MihomoMenuBarApp()
    app.delegate = delegate
    app.run()
}
