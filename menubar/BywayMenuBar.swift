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
    let mode: String
    let sysProxy: SystemProxySnapshot
    let selectorGroups: [ProxyEntry]
    let autoGroups: [ProxyEntry]
    let globalGroup: ProxyEntry?
    let nodeDelays: [String: Int]
    let allGroupNames: Set<String>
    let usageItems: [UsageEntry]
    let usageUpdatedAt: Int64?
    let statusMessage: String?

    var proxyGroup: ProxyEntry? {
        selectorGroups.first { $0.name == "PROXY" }
    }
}

private struct TrafficSample: Decodable {
    let up: Int64
    let down: Int64
}

/// Lightweight streaming reader for Mihomo's `GET /traffic` NDJSON endpoint.
/// Only active when the dropdown menu is open or the user enables status-bar speed.
final class TrafficStreamClient: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private let queue = DispatchQueue(label: "dev.byway.traffic")
    private var session: URLSession?
    private var task: URLSessionDataTask?
    private var buffer = Data()
    private var currentKey: String?
    private var onUpdate: ((Int64, Int64) -> Void)?

    func start(baseURL: String, secret: String, onUpdate: @escaping (Int64, Int64) -> Void) {
        queue.async { [weak self] in
            guard let self = self else { return }
            let key = "\(baseURL)|\(secret)"
            if self.task != nil && self.currentKey == key {
                self.onUpdate = onUpdate
                return
            }
            self.stopLocked()
            guard let url = URL(string: baseURL + "/traffic") else { return }

            let cfg = URLSessionConfiguration.ephemeral
            cfg.connectionProxyDictionary = [:]
            cfg.timeoutIntervalForRequest = 60
            cfg.timeoutIntervalForResource = 0

            let delegateQueue = OperationQueue()
            delegateQueue.underlyingQueue = self.queue
            let sess = URLSession(configuration: cfg, delegate: self, delegateQueue: delegateQueue)

            var req = URLRequest(url: url)
            req.httpMethod = "GET"
            if !secret.isEmpty {
                req.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
            }

            let dataTask = sess.dataTask(with: req)
            self.session = sess
            self.task = dataTask
            self.currentKey = key
            self.buffer = Data()
            self.onUpdate = onUpdate
            dataTask.resume()
        }
    }

    func stop() {
        queue.async { [weak self] in
            self?.stopLocked()
        }
    }

    private func stopLocked() {
        task?.cancel()
        task = nil
        session?.invalidateAndCancel()
        session = nil
        currentKey = nil
        buffer.removeAll(keepingCapacity: false)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        guard dataTask === self.task else { return }
        buffer.append(data)
        while let newlineIdx = buffer.firstIndex(of: 0x0A) {
            let lineData = buffer.subdata(in: buffer.startIndex..<newlineIdx)
            buffer.removeSubrange(buffer.startIndex...newlineIdx)
            guard !lineData.isEmpty,
                  let sample = try? JSONDecoder().decode(TrafficSample.self, from: lineData) else {
                continue
            }
            let cb = self.onUpdate
            DispatchQueue.main.async {
                cb?(sample.up, sample.down)
            }
        }
        // Prevent unbounded growth on malformed streams.
        if buffer.count > 65_536 {
            buffer.removeAll(keepingCapacity: false)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard task === self.task else { return }
        self.task = nil
        self.currentKey = nil
        self.session?.finishTasksAndInvalidate()
        self.session = nil
    }
}

@MainActor
final class MihomoMenuBarApp: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private static let showSpeedKey = "showSpeedInMenuBar"
    private static let defaultTestURL = "https://www.gstatic.com/generate_204"
    private static let specialNames: Set<String> = ["DIRECT", "REJECT", "REJECT-DROP", "PASS", "COMPATIBLE"]

    private var statusItem: NSStatusItem!
    private let menu = NSMenu()
    private var refreshTimer: Timer?
    private var latest: AppSnapshot?
    private var busy = false
    private var isMenuOpen = false

    private let trafficClient = TrafficStreamClient()
    private var lastUpSpeed: Int64 = 0
    private var lastDownSpeed: Int64 = 0
    private var hasTrafficSample = false
    private weak var trafficMenuItem: NSMenuItem?

    private var measuredDelays: [String: Int] = [:]
    private var testingGroups: Set<String> = []

    private var showSpeedInMenuBar: Bool {
        get { UserDefaults.standard.bool(forKey: Self.showSpeedKey) }
        set { UserDefaults.standard.set(newValue, forKey: Self.showSpeedKey) }
    }

    private let configDir: URL = {
        let fm = FileManager.default
        let env = ProcessInfo.processInfo.environment
        if let custom = env["BYWAY_CONFIG_DIR"] ?? env["MIHOMO_CONFIG_DIR"], !custom.isEmpty {
            return URL(fileURLWithPath: (custom as NSString).expandingTildeInPath)
        }
        let home = fm.homeDirectoryForCurrentUser
        let primary = home.appendingPathComponent(".config/byway")
        if fm.fileExists(atPath: primary.path) { return primary }
        let legacy = home.appendingPathComponent(".config/mihomo")
        if fm.fileExists(atPath: legacy.path) { return legacy }
        return primary
    }()

    private let cliPath: String = {
        let fm = FileManager.default
        let home = fm.homeDirectoryForCurrentUser
        let primary = home.appendingPathComponent(".local/bin/byway").path
        if fm.isExecutableFile(atPath: primary) { return primary }
        return home.appendingPathComponent(".local/bin/mihomoctl").path
    }()

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        statusItem.button?.title = "○ Byway"
        menu.delegate = self
        statusItem.menu = menu

        refreshState()
        refreshTimer = Timer.scheduledTimer(withTimeInterval: 5.0, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.refreshState()
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        trafficClient.stop()
    }

    func menuWillOpen(_ menu: NSMenu) {
        isMenuOpen = true
        rebuildMenu()
        syncTrafficStream()
        refreshState()
    }

    func menuDidClose(_ menu: NSMenu) {
        isMenuOpen = false
        trafficMenuItem = nil
        syncTrafficStream()
    }

    private func syncTrafficStream() {
        let shouldRun = (isMenuOpen || showSpeedInMenuBar) && (latest?.coreOnline == true)
        if shouldRun {
            let cfg = loadRuntimeConfig()
            let base = controllerBaseURL(cfg.controller)
            trafficClient.start(baseURL: base, secret: cfg.secret) { [weak self] up, down in
                guard let self = self else { return }
                self.lastUpSpeed = up
                self.lastDownSpeed = down
                self.hasTrafficSample = true
                if let item = self.trafficMenuItem {
                    item.title = "Traffic: ↑ \(self.formatRate(up))  ↓ \(self.formatRate(down))"
                }
                if self.showSpeedInMenuBar, let snap = self.latest {
                    self.updateTitle(snap)
                }
            }
        } else {
            trafficClient.stop()
            if !showSpeedInMenuBar {
                hasTrafficSample = false
                lastUpSpeed = 0
                lastDownSpeed = 0
            }
        }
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

    private func formatRate(_ bytesPerSec: Int64) -> String {
        var value = Double(max(0, bytesPerSec))
        let units = ["B/s", "KB/s", "MB/s", "GB/s"]
        var idx = 0
        while value >= 1024.0 && idx < units.count - 1 {
            value /= 1024.0
            idx += 1
        }
        if idx == 0 {
            return "\(Int64(value)) \(units[idx])"
        }
        return String(format: value >= 100 ? "%.0f %@" : "%.1f %@", value, units[idx])
    }

    private func formatCompactRate(_ bytesPerSec: Int64) -> String {
        var value = Double(max(0, bytesPerSec))
        let units = ["B", "K", "M", "G"]
        var idx = 0
        while value >= 1024.0 && idx < units.count - 1 {
            value /= 1024.0
            idx += 1
        }
        if idx == 0 {
            return "\(Int64(value))\(units[idx])"
        }
        return String(format: value >= 10 ? "%.0f%@" : "%.1f%@", value, units[idx])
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

    nonisolated private func apiRequestSync(
        baseURL: String,
        secret: String,
        method: String,
        path: String,
        body: Data? = nil,
        timeout: TimeInterval = 2.5
    ) -> (status: Int, data: Data?, error: String?) {
        guard let url = URL(string: baseURL + path) else {
            return (0, nil, "Invalid URL")
        }
        let sessionCfg = URLSessionConfiguration.ephemeral
        sessionCfg.connectionProxyDictionary = [:]
        sessionCfg.timeoutIntervalForRequest = timeout
        sessionCfg.timeoutIntervalForResource = timeout + 1.0
        let session = URLSession(configuration: sessionCfg)
        defer { session.finishTasksAndInvalidate() }

        var req = URLRequest(url: url)
        req.httpMethod = method
        if !secret.isEmpty {
            req.setValue("Bearer \(secret)", forHTTPHeaderField: "Authorization")
        }
        if let body = body {
            req.httpBody = body
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let sem = DispatchSemaphore(value: 0)
        var status = 0
        var respData: Data?
        var errMsg: String?

        session.dataTask(with: req) { data, resp, err in
            defer { sem.signal() }
            if let err = err {
                errMsg = err.localizedDescription
                return
            }
            status = (resp as? HTTPURLResponse)?.statusCode ?? 0
            respData = data
        }.resume()
        sem.wait()
        return (status, respData, errMsg)
    }

    nonisolated private func fetchSnapshot() -> AppSnapshot {
        let cfg = loadRuntimeConfig()
        let sysProxy = readSystemProxy(expectedPort: cfg.mixedPort)
        let usage = loadUsageCache()
        let base = controllerBaseURL(cfg.controller)

        let pRes = apiRequestSync(baseURL: base, secret: cfg.secret, method: "GET", path: "/proxies", timeout: 2.0)
        if let err = pRes.error {
            return AppSnapshot(
                mixedPort: cfg.mixedPort,
                controller: cfg.controller,
                coreOnline: false,
                mode: "rule",
                sysProxy: sysProxy,
                selectorGroups: [],
                autoGroups: [],
                globalGroup: nil,
                nodeDelays: [:],
                allGroupNames: [],
                usageItems: usage.items,
                usageUpdatedAt: usage.updatedAt,
                statusMessage: err
            )
        }
        guard pRes.status == 200, let data = pRes.data else {
            return AppSnapshot(
                mixedPort: cfg.mixedPort,
                controller: cfg.controller,
                coreOnline: false,
                mode: "rule",
                sysProxy: sysProxy,
                selectorGroups: [],
                autoGroups: [],
                globalGroup: nil,
                nodeDelays: [:],
                allGroupNames: [],
                usageItems: usage.items,
                usageUpdatedAt: usage.updatedAt,
                statusMessage: "Controller HTTP \(pRes.status)"
            )
        }

        var currentMode = "rule"
        let cRes = apiRequestSync(baseURL: base, secret: cfg.secret, method: "GET", path: "/configs", timeout: 1.5)
        if cRes.status == 200, let cData = cRes.data,
           let cRoot = try? JSONSerialization.jsonObject(with: cData) as? [String: Any],
           let rawMode = cRoot["mode"] as? String, !rawMode.isEmpty {
            currentMode = rawMode.lowercased()
        }

        var selectorGroups: [ProxyEntry] = []
        var autoGroups: [ProxyEntry] = []
        var globalGroup: ProxyEntry?
        var nodeDelays: [String: Int] = [:]
        var allGroupNames: Set<String> = []

        if let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
           let proxies = root["proxies"] as? [String: Any] {
            for (name, val) in proxies {
                guard let dict = val as? [String: Any] else { continue }
                if let hist = dict["history"] as? [[String: Any]],
                   let last = hist.last,
                   let delay = last["delay"] as? Int,
                   delay > 0 {
                    nodeDelays[name] = delay
                }
            }

            let autoTypes: Set<String> = ["Fallback", "URLTest", "LoadBalance"]
            for (name, val) in proxies {
                guard let dict = val as? [String: Any],
                      let type = dict["type"] as? String else { continue }
                let now = dict["now"] as? String
                let all = (dict["all"] as? [String]) ?? []
                guard !all.isEmpty else { continue }

                if type == "Selector" {
                    allGroupNames.insert(name)
                    let delay = now.flatMap { nodeDelays[$0] }
                    let entry = ProxyEntry(name: name, type: type, now: now, all: all, lastDelay: delay)
                    if name == "GLOBAL" {
                        globalGroup = entry
                    } else {
                        selectorGroups.append(entry)
                    }
                } else if autoTypes.contains(type) {
                    allGroupNames.insert(name)
                    let delay = now.flatMap { nodeDelays[$0] }
                    autoGroups.append(ProxyEntry(name: name, type: type, now: now, all: all, lastDelay: delay))
                }
            }

            let priorityOrder = ["PROXY": 0, "FINAL": 1]
            selectorGroups.sort { lhs, rhs in
                let lp = priorityOrder[lhs.name] ?? 99
                let rp = priorityOrder[rhs.name] ?? 99
                if lp != rp { return lp < rp }
                return lhs.name.localizedStandardCompare(rhs.name) == .orderedAscending
            }

            let autoPriority = ["故障转移": 0, "自动测速": 1]
            autoGroups.sort { lhs, rhs in
                let lp = autoPriority[lhs.name] ?? 99
                let rp = autoPriority[rhs.name] ?? 99
                if lp != rp { return lp < rp }
                return lhs.name.localizedStandardCompare(rhs.name) == .orderedAscending
            }
        }

        return AppSnapshot(
            mixedPort: cfg.mixedPort,
            controller: cfg.controller,
            coreOnline: true,
            mode: currentMode,
            sysProxy: sysProxy,
            selectorGroups: selectorGroups,
            autoGroups: autoGroups,
            globalGroup: globalGroup,
            nodeDelays: nodeDelays,
            allGroupNames: allGroupNames,
            usageItems: usage.items,
            usageUpdatedAt: usage.updatedAt,
            statusMessage: nil
        )
    }

    private func effectiveDelay(for node: String, snap: AppSnapshot) -> Int? {
        if let local = measuredDelays[node] {
            return local
        }
        return snap.nodeDelays[node]
    }

    private func refreshState() {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self = self else { return }
            let snap = self.fetchSnapshot()
            DispatchQueue.main.async {
                self.latest = snap
                for (node, ms) in snap.nodeDelays where ms > 0 {
                    if self.measuredDelays[node] == nil {
                        self.measuredDelays[node] = ms
                    }
                }
                self.updateTitle(snap)
                self.syncTrafficStream()
                if !self.isMenuOpen && self.menu.highlightedItem == nil {
                    self.rebuildMenu()
                }
            }
        }
    }

    private func updateTitle(_ snap: AppSnapshot) {
        if snap.sysProxy.conflict {
            statusItem.button?.title = "⚠ Conflict"
            return
        }
        if !snap.coreOnline {
            statusItem.button?.title = "⚠ Off"
            return
        }
        if !snap.sysProxy.matchesPort {
            statusItem.button?.title = "○ Direct"
            return
        }

        var base: String
        switch snap.mode {
        case "direct":
            base = "● [Direct]"
        case "global":
            let node = snap.globalGroup?.now ?? snap.proxyGroup?.now ?? "GLOBAL"
            base = "● [Global] \(node)"
        default:
            let node = snap.proxyGroup?.now ?? "PROXY"
            base = "● \(node)"
        }

        if showSpeedInMenuBar && hasTrafficSample {
            let speedSuffix = " ↑\(formatCompactRate(lastUpSpeed)) ↓\(formatCompactRate(lastDownSpeed))"
            base += speedSuffix
        }
        statusItem.button?.title = base
    }

    private func formatNodeTitle(_ node: String, snap: AppSnapshot) -> String {
        guard !Self.specialNames.contains(node), !snap.allGroupNames.contains(node) else {
            return node
        }
        if let d = effectiveDelay(for: node, snap: snap) {
            if d > 0 {
                return "\(node)  ·  \(d) ms"
            }
            if d < 0 {
                return "\(node)  ·  timeout"
            }
        }
        return node
    }

    private func buildGroupMenuItem(_ group: ProxyEntry, snap: AppSnapshot, selectable: Bool) -> NSMenuItem {
        let sub = NSMenu()
        let isTesting = testingGroups.contains(group.name)
        let testTitle = isTesting ? "Testing \(group.name)…" : "Test Group Latency"
        let testItem = NSMenuItem(title: testTitle, action: #selector(testGroupLatency(_:)), keyEquivalent: "")
        testItem.target = self
        testItem.representedObject = group.name
        testItem.isEnabled = !isTesting && snap.coreOnline
        sub.addItem(testItem)
        sub.addItem(.separator())

        for node in group.all {
            let title = formatNodeTitle(node, snap: snap)
            let item = NSMenuItem(
                title: title,
                action: selectable ? #selector(selectProxyNode(_:)) : nil,
                keyEquivalent: ""
            )
            if selectable {
                item.target = self
                item.representedObject = ["group": group.name, "node": node]
            } else {
                item.isEnabled = false
            }
            item.state = (group.now == node) ? .on : .off
            sub.addItem(item)
        }

        let activeStr = group.now ?? "-"
        let activeDelayStr: String
        if let now = group.now, let d = effectiveDelay(for: now, snap: snap), d > 0 {
            activeDelayStr = " · \(d) ms"
        } else {
            activeDelayStr = ""
        }
        let parent = NSMenuItem(title: "\(group.name): \(activeStr)\(activeDelayStr)", action: nil, keyEquivalent: "")
        parent.submenu = sub
        return parent
    }

    private func rebuildMenu() {
        menu.removeAllItems()
        trafficMenuItem = nil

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
            let node = (snap.mode == "global" ? snap.globalGroup?.now : snap.proxyGroup?.now) ?? "unknown"
            let delayStr = (effectiveDelay(for: node, snap: snap).flatMap { $0 > 0 ? " · \($0) ms" : nil }) ?? ""
            headerTitle = "Status: Active [\(snap.mode.capitalized)] · \(node)\(delayStr)"
        } else {
            headerTitle = "Status: Direct (core ready on :\(snap.mixedPort))"
        }
        let header = NSMenuItem(title: headerTitle, action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)

        if snap.coreOnline {
            let rateText = hasTrafficSample
                ? "Traffic: ↑ \(formatRate(lastUpSpeed))  ↓ \(formatRate(lastDownSpeed))"
                : "Traffic: ↑ 0 B/s  ↓ 0 B/s"
            let tItem = NSMenuItem(title: rateText, action: nil, keyEquivalent: "")
            tItem.isEnabled = false
            menu.addItem(tItem)
            trafficMenuItem = tItem
        }

        menu.addItem(.separator())

        if snap.sysProxy.matchesPort {
            menu.addItem(makeItem("Disable System Proxy", action: #selector(disableProxy)))
        } else {
            let enableItem = makeItem("Enable System Proxy (:\(snap.mixedPort))", action: #selector(enableProxy))
            enableItem.isEnabled = snap.coreOnline && !snap.sysProxy.conflict && !busy
            menu.addItem(enableItem)
        }

        // Mode switcher (Rule / Global / Direct)
        if snap.coreOnline {
            let modeSub = NSMenu()
            for (label, value) in [("Rule", "rule"), ("Global", "global"), ("Direct", "direct")] {
                let mItem = NSMenuItem(title: label, action: #selector(selectMode(_:)), keyEquivalent: "")
                mItem.target = self
                mItem.representedObject = value
                mItem.state = (snap.mode == value) ? .on : .off
                modeSub.addItem(mItem)
            }
            let modeParent = NSMenuItem(title: "Mode: \(snap.mode.capitalized)", action: nil, keyEquivalent: "")
            modeParent.submenu = modeSub
            menu.addItem(modeParent)
        }

        // Proxy groups
        if snap.coreOnline && (!snap.selectorGroups.isEmpty || !snap.autoGroups.isEmpty || snap.globalGroup != nil) {
            menu.addItem(.separator())

            if snap.mode == "global", let gg = snap.globalGroup {
                menu.addItem(buildGroupMenuItem(gg, snap: snap, selectable: true))
            }

            let primaryNames: Set<String> = ["PROXY", "FINAL"]
            let primarySelectors = snap.selectorGroups.filter { primaryNames.contains($0.name) }
            let extraSelectors = snap.selectorGroups.filter { !primaryNames.contains($0.name) }

            for g in primarySelectors {
                menu.addItem(buildGroupMenuItem(g, snap: snap, selectable: true))
            }

            if extraSelectors.count <= 4 {
                for g in extraSelectors {
                    menu.addItem(buildGroupMenuItem(g, snap: snap, selectable: true))
                }
            } else {
                for g in extraSelectors.prefix(3) {
                    menu.addItem(buildGroupMenuItem(g, snap: snap, selectable: true))
                }
                let moreSub = NSMenu()
                for g in extraSelectors.dropFirst(3) {
                    moreSub.addItem(buildGroupMenuItem(g, snap: snap, selectable: true))
                }
                let moreParent = NSMenuItem(title: "More Groups (\(extraSelectors.count - 3))", action: nil, keyEquivalent: "")
                moreParent.submenu = moreSub
                menu.addItem(moreParent)
            }

            if !snap.autoGroups.isEmpty {
                let autoSub = NSMenu()
                for g in snap.autoGroups {
                    autoSub.addItem(buildGroupMenuItem(g, snap: snap, selectable: false))
                }
                let autoParent = NSMenuItem(title: "Auto Groups (\(snap.autoGroups.count))", action: nil, keyEquivalent: "")
                autoParent.submenu = autoSub
                menu.addItem(autoParent)
            }
        }

        // Subscription usage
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
        let speedToggle = makeItem("Show Speed in Menu Bar", action: #selector(toggleShowSpeed))
        speedToggle.state = showSpeedInMenuBar ? .on : .off
        menu.addItem(speedToggle)
        menu.addItem(makeItem("Refresh Usage", action: #selector(refreshUsage)))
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
            proc.executableURL = URL(fileURLWithPath: self.cliPath)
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
                    self.showAlert(title: "Byway", message: combined.isEmpty ? "Command failed (\(code))" : combined)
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

    @objc private func toggleShowSpeed() {
        showSpeedInMenuBar.toggle()
        syncTrafficStream()
        if let snap = latest {
            updateTitle(snap)
        }
        rebuildMenu()
    }

    @objc private func selectMode(_ sender: NSMenuItem) {
        guard let targetMode = sender.representedObject as? String else { return }
        let cfg = loadRuntimeConfig()
        let base = controllerBaseURL(cfg.controller)
        let payload = try? JSONSerialization.data(withJSONObject: ["mode": targetMode])
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let res = self.apiRequestSync(baseURL: base, secret: cfg.secret, method: "PATCH", path: "/configs", body: payload, timeout: 4.0)
            DispatchQueue.main.async {
                if res.status != 200 && res.status != 204 {
                    self.showAlert(title: "Switch Mode Failed", message: res.error ?? "Controller HTTP \(res.status)")
                }
                self.refreshState()
            }
        }
    }

    @objc private func selectProxyNode(_ sender: NSMenuItem) {
        guard let info = sender.representedObject as? [String: String],
              let group = info["group"],
              let node = info["node"] else { return }
        let cfg = loadRuntimeConfig()
        let base = controllerBaseURL(cfg.controller)
        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/")
        let encodedGroup = group.addingPercentEncoding(withAllowedCharacters: allowed) ?? group
        let payload = try? JSONSerialization.data(withJSONObject: ["name": node])
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let res = self.apiRequestSync(baseURL: base, secret: cfg.secret, method: "PUT", path: "/proxies/\(encodedGroup)", body: payload, timeout: 4.0)
            DispatchQueue.main.async {
                if res.status != 200 && res.status != 204 {
                    self.showAlert(title: "Switch Node Failed", message: res.error ?? "Controller HTTP \(res.status)")
                }
                self.refreshState()
            }
        }
    }

    @objc private func testGroupLatency(_ sender: NSMenuItem) {
        guard let group = sender.representedObject as? String else { return }
        guard !testingGroups.contains(group) else { return }
        testingGroups.insert(group)
        let cfg = loadRuntimeConfig()
        let base = controllerBaseURL(cfg.controller)
        let groupMembers: [String] = {
            if let g = latest?.selectorGroups.first(where: { $0.name == group }) { return g.all }
            if let g = latest?.autoGroups.first(where: { $0.name == group }) { return g.all }
            if latest?.globalGroup?.name == group { return latest?.globalGroup?.all ?? [] }
            return []
        }()
        let allGroupNames = latest?.allGroupNames ?? []

        var allowed = CharacterSet.urlPathAllowed
        allowed.remove(charactersIn: "/")
        let encodedGroup = group.addingPercentEncoding(withAllowedCharacters: allowed) ?? group
        let encodedURL = Self.defaultTestURL.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? Self.defaultTestURL
        let path = "/group/\(encodedGroup)/delay?url=\(encodedURL)&timeout=5000"

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let res = self.apiRequestSync(baseURL: base, secret: cfg.secret, method: "GET", path: path, timeout: 10.0)
            var parsed: [String: Int] = [:]
            if res.status == 200, let data = res.data,
               let dict = try? JSONSerialization.jsonObject(with: data) as? [String: Int] {
                parsed = dict
            }
            DispatchQueue.main.async {
                self.testingGroups.remove(group)
                if res.status == 200 {
                    for (node, ms) in parsed {
                        self.measuredDelays[node] = ms > 0 ? ms : -1
                    }
                    for member in groupMembers where !Self.specialNames.contains(member) && !allGroupNames.contains(member) {
                        if parsed[member] == nil {
                            self.measuredDelays[member] = -1
                        }
                    }
                }
                self.refreshState()
            }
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
            showAlert(title: "Byway", message: "No secret found in \(configDir.path)/secret. Run `byway build` first.")
            return
        }
        copyToPasteboard(cfg.secret)
        showAlert(title: "Byway", message: "Controller secret copied to clipboard. Press Cmd+V in MetaCubeXD Endpoint Setup.")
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
        trafficClient.stop()
        NSApp.terminate(nil)
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = MihomoMenuBarApp()
    app.delegate = delegate
    app.run()
}
