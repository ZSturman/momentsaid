// Menu-bar helper for the Conversation Archive idle scheduler.
//
// It only displays and relays: the Python scheduler (`conversation-archive scheduler run`) makes every decision and writes
// scheduler-state.json; this helper reads it once a second, shows the status in the menu bar, shows the
// countdown in a non-activating floating panel, and writes the person's answers into scheduler-commands/.
// The panel never takes keyboard focus and is not shown over full-screen apps. While a run is going the menu-bar
// title shows the percentage read; when Start Now is waiting on something only you can fix (another app's model,
// apps using the memory the model needs), a second panel lists them with Eject / Quit buttons.
import AppKit

let support = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support")
// The same rule as db.data_folder(): an archive made under the app's former name stays where it is.
let data: URL = {
    let current = support.appendingPathComponent("Conversation Archive")
    let former = support.appendingPathComponent("Marco Polo Life Archive")
    let holds = { (folder: URL) in FileManager.default.fileExists(atPath: folder.appendingPathComponent("archive.sqlite").path) }
    return !holds(current) && holds(former) ? former : current
}()
let statePath = data.appendingPathComponent("scheduler-state.json")
let commandsDir = data.appendingPathComponent("scheduler-commands")
let heartbeatPath = data.appendingPathComponent("scheduler-agent.json")
let pageURL = URL(string: "http://127.0.0.1:8767/#library")!

func send(_ action: String, _ fields: [String: Any] = [:]) {
    var body = fields
    body["action"] = action
    try? FileManager.default.createDirectory(at: commandsDir, withIntermediateDirectories: true)
    let name = String(format: "%.6f-agent.json", Date().timeIntervalSince1970)
    let temporary = commandsDir.appendingPathComponent("." + name)
    if let json = try? JSONSerialization.data(withJSONObject: body) {
        try? json.write(to: temporary)
        try? FileManager.default.moveItem(at: temporary, to: commandsDir.appendingPathComponent(name))
    }
}

final class CountdownPanel: NSPanel {
    override var canBecomeKey: Bool { false }   // Never steal keyboard focus.
    override var canBecomeMain: Bool { false }
}

final class Agent: NSObject, NSApplicationDelegate {
    let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    var state: [String: Any] = [:]
    var panel: CountdownPanel?
    var shownPrompt: String?
    var countdownLabel = NSTextField(labelWithString: "")
    var customField = NSTextField(string: "45")
    var needsPanel: CountdownPanel?
    var shownNeeds: String?
    var needsHidden: String?
    var pendingStart: Date?  // Start Now was pressed; show it at once, before the scheduler's next state write.

    func applicationDidFinishLaunching(_ note: Notification) {
        item.button?.title = "◌"
        item.button?.toolTip = "Conversation Archive processing"
        Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.refresh() }
        refresh()
    }

    func refresh() {
        let beat: [String: Any] = ["at": Date().timeIntervalSince1970, "pid": ProcessInfo.processInfo.processIdentifier]
        if let json = try? JSONSerialization.data(withJSONObject: beat) { try? json.write(to: heartbeatPath, options: .atomic) }
        guard let raw = try? Data(contentsOf: statePath),
              let parsed = try? JSONSerialization.jsonObject(with: raw) as? [String: Any] else {
            item.button?.title = "◌"
            item.menu = menu(running: false)
            return
        }
        state = parsed
        let alive = Date().timeIntervalSince1970 - (state["heartbeat"] as? Double ?? 0) < 30
        let phase = state["phase"] as? String ?? "unknown"
        let symbols = ["running": "◉", "starting": "◉…", "preparing": "◉…", "needs_you": "⚠︎", "countdown": "◔",
                       "pausing": "◉", "blocked": "○", "watching": "○", "checking": "○", "postponed": "◌",
                       "suppressed": "◌", "cooldown": "◌", "paused": "◌", "disabled": "◌", "stopped": "⊘",
                       "complete": "✓"]
        if let since = pendingStart, ["starting", "preparing", "needs_you", "running"].contains(phase)
            || Date().timeIntervalSince(since) > 15 {
            pendingStart = nil
        }
        var title = alive ? (symbols[phase] ?? "○") : "◌"
        if alive, phase == "running", let percent = progress["percent"] as? Double {
            title = String(format: "◉ %.1f%%", percent)
        } else if alive, pendingStart != nil {
            title = "◉…"
        }
        item.button?.title = title
        item.button?.toolTip = "Conversation Archive: " + (state["reason"] as? String ?? phase)
        item.menu = menu(running: alive)
        if alive, phase == "needs_you", let needs = state["needs"] as? [String: Any] {
            let key = needsKey(needs)
            if key != shownNeeds && key != needsHidden { showNeedsPanel(needs, key) }
        } else if needsPanel != nil || needsHidden != nil {
            closeNeedsPanel()
            needsHidden = nil
        }
        if alive, phase == "countdown", let prompt = state["prompt"] as? [String: Any], let id = prompt["id"] as? String {
            if shownPrompt != id { showPanel(id) }
            let left = max(0, Int((prompt["deadline"] as? Double ?? 0) - Date().timeIntervalSince1970))
            countdownLabel.stringValue = String(format: "Processing will begin in %d:%02d unless you postpone it.",
                                                left / 60, left % 60)
        } else if panel != nil {
            closePanel()
        }
    }

    var progress: [String: Any] { state["progress"] as? [String: Any] ?? [:] }
    var needs: [String: Any] { state["needs"] as? [String: Any] ?? [:] }
    var models: [[String: Any]] { needs["models"] as? [[String: Any]] ?? [] }
    var apps: [[String: Any]] { needs["apps"] as? [[String: Any]] ?? [] }

    func info(_ title: String) -> NSMenuItem {
        let line = NSMenuItem(title: String(title.prefix(90)), action: nil, keyEquivalent: "")
        line.toolTip = title
        return line
    }

    func gigabytes(_ megabytes: Int) -> String { String(format: "%.1f GB", Double(megabytes) / 1024) }

    func menu(running: Bool) -> NSMenu {
        let menu = NSMenu()
        let phase = state["phase"] as? String ?? "not running"
        let names = ["running": "running", "starting": "starting", "preparing": "getting ready",
                     "needs_you": "waiting for you", "pausing": "pausing"]
        var title = running ? "Archive processing: " + (names[phase] ?? phase) : "Archive scheduler is not running"
        if running, pendingStart != nil { title = "Archive processing: starting…" }
        menu.addItem(NSMenuItem(title: title, action: nil, keyEquivalent: ""))
        if let reason = state["reason"] as? String, running, !reason.isEmpty, phase != "needs_you" {
            menu.addItem(info(reason))
        }
        let left = state["remaining"] as? Int, total = state["total"] as? Int
        if let left = left, let total = total, total > 0 {
            let done = total - left
            let bar = NSProgressIndicator(frame: NSRect(x: 18, y: 4, width: 240, height: 12))
            bar.style = .bar
            bar.isIndeterminate = false
            bar.minValue = 0
            bar.maxValue = Double(total)
            bar.doubleValue = Double(done)
            let holder = NSView(frame: NSRect(x: 0, y: 0, width: 276, height: 20))
            holder.addSubview(bar)
            let barItem = NSMenuItem()
            barItem.view = holder
            menu.addItem(barItem)
            menu.addItem(info(String(format: "%@ of %@ recordings read (%.1f%%)", done.formatted(), total.formatted(),
                                     100 * Double(done) / Double(total))))
            if phase == "running" {
                let run = progress["this_run"] as? Int ?? 0
                if let rate = progress["per_hour"] as? Double {
                    menu.addItem(info(String(format: "This run: %d read, about %.0f an hour", run, rate)))
                } else {
                    menu.addItem(info("This run: \(run) read so far (measuring speed…)"))
                }
                if let hours = progress["hours_left"] as? Double {
                    menu.addItem(info(hours < 1.5 ? String(format: "About %.0f minutes left", hours * 60)
                                                  : String(format: "About %.0f hours left at this rate", hours)))
                }
                if state["memory_tight"] as? Bool == true {
                    menu.addItem(info("Memory is tight: closing other apps will keep it running"))
                }
            }
        }
        if running, phase == "needs_you" {
            menu.addItem(.separator())
            menu.addItem(NSMenuItem(title: "To start, free up memory:", action: nil, keyEquivalent: ""))
            for model in models {
                let id = model["id"] as? String ?? "?"
                let gb = model["gb"] as? Double ?? 0
                let entry = action(gb > 0 ? String(format: "Eject %@ from LM Studio (%.1f GB)", id, gb)
                                          : "Eject \(id) from LM Studio", #selector(ejectModel(_:)))
                entry.representedObject = id
                menu.addItem(entry)
            }
            for app in apps {
                let name = app["name"] as? String ?? "?"
                let entry = action("Quit \(name) (\(gigabytes(app["mb"] as? Int ?? 0)))", #selector(quitApp(_:)))
                entry.representedObject = name
                menu.addItem(entry)
            }
            for reason in needs["reasons"] as? [String] ?? [] where models.isEmpty && apps.isEmpty {
                menu.addItem(info(reason))
            }
            menu.addItem(info("It starts by itself once there is room."))
        }
        menu.addItem(.separator())
        if running {
            if phase == "running" || phase == "starting" || phase == "pausing" {
                menu.addItem(action("Pause Now", #selector(pauseNow)))
            } else if phase == "preparing" || phase == "needs_you" {
                menu.addItem(action("Cancel Start", #selector(cancelStart)))
            } else {
                menu.addItem(action("Start Now", #selector(startNow)))
            }
            if ["paused", "stopped", "postponed", "suppressed", "cooldown"].contains(phase) {
                menu.addItem(action("Resume Automatic Runs", #selector(resume)))
            }
            let later = NSMenuItem(title: "Not Yet", action: nil, keyEquivalent: "")
            let sub = NSMenu()
            for (text, minutes) in [("15 minutes", 15), ("30 minutes", 30), ("1 hour", 60), ("2 hours", 120), ("4 hours", 240)] {
                let entry = action(text, #selector(notYetMenu(_:)))
                entry.tag = minutes
                sub.addItem(entry)
            }
            later.submenu = sub
            menu.addItem(later)
            menu.addItem(action("Don't Start This Session", #selector(skipSession)))
            let enabled = (state["config"] as? [String: Any])?["enabled"] as? Bool ?? true
            menu.addItem(action(enabled ? "Turn Off Automatic Processing" : "Turn On Automatic Processing",
                                enabled ? #selector(disable) : #selector(enable)))
        }
        menu.addItem(.separator())
        menu.addItem(action("Open Add & Process…", #selector(openPage)))
        return menu
    }

    func action(_ title: String, _ selector: Selector) -> NSMenuItem {
        let entry = NSMenuItem(title: title, action: selector, keyEquivalent: "")
        entry.target = self
        return entry
    }

    func showPanel(_ id: String) {
        closePanel()
        shownPrompt = id
        let frame = NSRect(x: 0, y: 0, width: 420, height: 132)
        let panel = CountdownPanel(contentRect: frame, styleMask: [.nonactivatingPanel, .titled, .utilityWindow, .hudWindow],
                                   backing: .buffered, defer: false)
        panel.title = "Conversation Archive Processing"
        panel.level = .floating
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.collectionBehavior = [.canJoinAllSpaces, .transient, .ignoresCycle]  // Not over full-screen apps.
        let body = NSTextField(wrappingLabelWithString:
            "Your computer has been idle, and the archive processing job is ready to resume.")
        body.frame = NSRect(x: 16, y: 76, width: 388, height: 40)
        countdownLabel.frame = NSRect(x: 16, y: 50, width: 388, height: 22)
        countdownLabel.font = .boldSystemFont(ofSize: 12)
        let start = NSButton(title: "Start Now", target: self, action: #selector(startNow))
        start.frame = NSRect(x: 14, y: 10, width: 100, height: 30)
        let later = NSPopUpButton(frame: NSRect(x: 120, y: 12, width: 130, height: 26), pullsDown: true)
        later.addItem(withTitle: "Not Yet")
        for (text, minutes) in [("15 minutes", 15), ("30 minutes", 30), ("1 hour", 60), ("2 hours", 120), ("Custom…", -1)] {
            later.addItem(withTitle: text)
            later.lastItem?.tag = minutes
            later.lastItem?.target = self
            later.lastItem?.action = #selector(notYetMenu(_:))
        }
        let skip = NSButton(title: "Don't Start This Session", target: self, action: #selector(skipSession))
        skip.frame = NSRect(x: 254, y: 10, width: 156, height: 30)
        customField.frame = NSRect(x: 16, y: -30, width: 50, height: 22)
        let minutesLabel = NSTextField(labelWithString: "minutes")
        minutesLabel.frame = NSRect(x: 70, y: -28, width: 60, height: 18)
        let custom = NSButton(title: "Wait", target: self, action: #selector(notYetCustom))
        custom.frame = NSRect(x: 130, y: -34, width: 70, height: 28)
        for view in [body, countdownLabel, start, later, skip, customField, minutesLabel, custom] {
            panel.contentView?.addSubview(view)
        }
        customField.isHidden = true; minutesLabel.isHidden = true; custom.isHidden = true
        customField.identifier = NSUserInterfaceItemIdentifier("custom")
        if let screen = NSScreen.main?.visibleFrame {
            panel.setFrameOrigin(NSPoint(x: screen.maxX - frame.width - 20, y: screen.maxY - frame.height - 40))
        }
        panel.orderFrontRegardless()  // Shown without activating this app or taking focus.
        self.panel = panel
    }

    func closePanel() {
        panel?.orderOut(nil)
        panel = nil
        shownPrompt = nil
    }

    var promptID: String? { (state["prompt"] as? [String: Any])?["id"] as? String }

    @objc func startNow() {
        send("start_now", promptID.map { ["prompt": $0] } ?? [:])
        closePanel()
        pendingStart = Date()
        item.button?.title = "◉…"
        item.menu = menu(running: true)
    }
    @objc func cancelStart() { send("cancel"); closeNeedsPanel() }
    @objc func ejectModel(_ sender: NSMenuItem) { eject(sender.representedObject as? String) }
    @objc func ejectButton(_ sender: NSButton) { eject(sender.identifier?.rawValue) }
    func eject(_ id: String?) {
        guard let id = id else { return }
        send("unload_foreign", ["instances": [id]])
    }
    @objc func quitApp(_ sender: NSMenuItem) { quit(sender.representedObject as? String) }
    @objc func quitButton(_ sender: NSButton) { quit(sender.identifier?.rawValue) }
    func quit(_ name: String?) {
        // An ordinary Quit: the app asks about unsaved work itself.
        guard let name = name else { return }
        for app in NSWorkspace.shared.runningApplications
        where app.localizedName == name || app.bundleURL?.deletingPathExtension().lastPathComponent == name {
            app.terminate()
        }
    }
    @objc func hideNeeds() { needsHidden = shownNeeds; closeNeedsPanel() }

    func needsKey(_ needs: [String: Any]) -> String {
        let ids = (needs["models"] as? [[String: Any]] ?? []).compactMap { $0["id"] as? String }
        let names = (needs["apps"] as? [[String: Any]] ?? []).compactMap { $0["name"] as? String }
        return (ids + names).joined(separator: "|") + "#" + ((needs["reasons"] as? [String])?.count.description ?? "")
    }

    func showNeedsPanel(_ needs: [String: Any], _ key: String) {
        closeNeedsPanel()
        shownNeeds = key
        let models = needs["models"] as? [[String: Any]] ?? []
        let apps = needs["apps"] as? [[String: Any]] ?? []
        var rows: [(String, String, Selector)] = []  // label, id, action
        for model in models {
            let id = model["id"] as? String ?? "?"
            let gb = model["gb"] as? Double ?? 0
            rows.append((gb > 0 ? String(format: "Eject %@ (%.1f GB)", id, gb) : "Eject \(id)", id, #selector(ejectButton(_:))))
        }
        for app in apps {
            let name = app["name"] as? String ?? "?"
            rows.append(("Quit \(name) (\(gigabytes(app["mb"] as? Int ?? 0)))", name, #selector(quitButton(_:))))
        }
        let height = CGFloat(150 + rows.count * 32)
        let frame = NSRect(x: 0, y: 0, width: 420, height: height)
        let panel = CountdownPanel(contentRect: frame, styleMask: [.nonactivatingPanel, .titled, .utilityWindow, .hudWindow],
                                   backing: .buffered, defer: false)
        panel.title = "Archive Processing Is Waiting for You"
        panel.level = .floating
        panel.isFloatingPanel = true
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.collectionBehavior = [.canJoinAllSpaces, .transient, .ignoresCycle]
        let reasons = (needs["reasons"] as? [String] ?? []).joined(separator: "\n")
        let body = NSTextField(wrappingLabelWithString: (rows.isEmpty ? reasons : reasons + "\nFree up memory to continue; "
                                                         + "processing starts by itself once there is room."))
        body.frame = NSRect(x: 16, y: height - 76, width: 388, height: 64)
        panel.contentView?.addSubview(body)
        for (index, row) in rows.enumerated() {
            let button = NSButton(title: row.0, target: self, action: row.2)
            button.identifier = NSUserInterfaceItemIdentifier(row.1)
            button.frame = NSRect(x: 14, y: height - 112 - CGFloat(index) * 32, width: 392, height: 30)
            panel.contentView?.addSubview(button)
        }
        let cancel = NSButton(title: "Cancel Start", target: self, action: #selector(cancelStart))
        cancel.frame = NSRect(x: 14, y: 8, width: 120, height: 30)
        let hide = NSButton(title: "Hide", target: self, action: #selector(hideNeeds))
        hide.frame = NSRect(x: 326, y: 8, width: 80, height: 30)
        panel.contentView?.addSubview(cancel)
        panel.contentView?.addSubview(hide)
        if let screen = NSScreen.main?.visibleFrame {
            panel.setFrameOrigin(NSPoint(x: screen.maxX - frame.width - 20, y: screen.maxY - frame.height - 40))
        }
        panel.orderFrontRegardless()
        needsPanel = panel
    }

    func closeNeedsPanel() {
        needsPanel?.orderOut(nil)
        needsPanel = nil
        shownNeeds = nil
    }
    @objc func pauseNow() { send("pause") }
    @objc func resume() { send("resume") }
    @objc func enable() { send("enable") }
    @objc func disable() { send("disable") }
    @objc func skipSession() { send("skip_session", promptID.map { ["prompt": $0] } ?? [:]); closePanel() }
    @objc func openPage() { NSWorkspace.shared.open(pageURL) }
    @objc func notYetMenu(_ sender: NSMenuItem) {
        if sender.tag < 0 {  // Custom: reveal the minutes field in the panel.
            // Grow the panel by one row and reveal the minutes field below the buttons.
            guard let panel = panel, let content = panel.contentView, customField.isHidden else { return }
            content.subviews.forEach { view in
                view.setFrameOrigin(NSPoint(x: view.frame.minX, y: view.frame.minY + 44))
                if view.frame.minY < 40 { view.isHidden = false }
            }
            var frame = panel.frame
            frame.origin.y -= 44
            frame.size.height += 44
            panel.setFrame(frame, display: true)
            return
        }
        var fields: [String: Any] = ["minutes": sender.tag]
        if let id = promptID { fields["prompt"] = id }
        send("not_yet", fields)
        closePanel()
    }
    @objc func notYetCustom() {
        let minutes = max(1, min(1440, Int(customField.stringValue) ?? 45))
        var fields: [String: Any] = ["minutes": minutes]
        if let id = promptID { fields["prompt"] = id }
        send("not_yet", fields)
        closePanel()
    }
}

let app = NSApplication.shared
let delegate = Agent()
app.delegate = delegate
app.setActivationPolicy(.accessory)  // No Dock icon, never activates itself.
app.run()
