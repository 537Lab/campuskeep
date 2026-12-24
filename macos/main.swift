import Foundation
import EventKit
import CryptoKit

// Only the dedicated CampusKeep reminder list and reminders with our key marker are managed.
// 仅当 argv[1] 精确匹配本应用支持的 CLI 子命令时进入 CLI 分支；
// 其余所有 Finder/LaunchServices/Cocoa 注入参数（如 -psn_、-AppleLanguages '(zh-Hans)'、-NSDocumentRevisionsDebugMode YES）均安全忽略并进入 GUI。
let knownModes: Set<String> = DesktopProfile.offlineRC
    ? ["app", "verify-local-service", "notification_status"]
    : ["app", "serve", "notify", "notification_status", "verify-local-service", "authorize", "status", "install", "read", "sync", "apply"]
let firstArg = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : nil
let mode: String
if let arg = firstArg, !arg.hasPrefix("-") {
    guard knownModes.contains(arg) else { exit(5) }
    mode = arg
} else {
    mode = "app"
}
let listTitle = "CampusKeep 学习事项"
if mode == "serve" {
    // Legacy launchd/environment route cannot provide a signed release identity.
    fputs("CampusKeep managed local service requires the application manifest.\n",stderr)
    exit(5)
}
func emit(_ value: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]),
       let string = String(data: data, encoding: .utf8) { print(string) }
}
func authorized() -> Bool {
    let status = EKEventStore.authorizationStatus(for: .reminder)
    if #available(macOS 14.0, *) {
        return status == .fullAccess
    }
    return status == .authorized
}
func waitFor<T>(_ operation: (@escaping (T) -> Void) -> Void) -> T? {
    let lock=NSLock()
    var answer:T?;var finished=false
    operation { value in lock.lock();answer=value;finished=true;lock.unlock() }
    let deadline=Date().addingTimeInterval(110)
    while Date()<deadline {
        lock.lock();let done=finished;let result=answer;lock.unlock()
        if done {return result}
        RunLoop.current.run(until:Date().addingTimeInterval(0.02))
    }
    return nil
}
if mode == "app" { runDesktop() }
if mode == "notify" { sendDesktopNotification() }
if mode == "notification_status" { notificationStatus() }
if mode == "verify-local-service" {
    let service=LocalService()
    var done=false;var accepted=false
    service.connect(allowStart:false, readOnly:true) { good,_ in accepted=good;done=true }
    let deadline=Date().addingTimeInterval(8)
    while !done && Date()<deadline {RunLoop.current.run(until:Date().addingTimeInterval(0.02))}
    emit(["status":accepted ? "verified":"unavailable","diagnostic":done ? service.diagnostic:"verification_timeout","port":DesktopProfile.port,"no_background":true])
    service.shutdown();exit(accepted ? 0:5)
}
// Desktop launch and local-service verification never initialize EventKit.
let store = EKEventStore()
if mode == "authorize" {
    if authorized() { emit(["status": "authorized"]); exit(0) }
    let granted: Bool? = waitFor { callback in
        if #available(macOS 14.0, *) {
            store.requestFullAccessToReminders { ok, _ in callback(ok) }
        } else {
            store.requestAccess(to: .reminder) { ok, _ in callback(ok) }
        }
    }
    emit(["status": granted == true ? "authorized" : "permission_not_granted"])
    exit(granted == true ? 0 : 2)
}
if !authorized() {
    emit(["status": "needs_authorization", "authorization_status": EKEventStore.authorizationStatus(for: .reminder).rawValue])
    exit(mode == "status" ? 0 : 2)
}
if mode == "status" { emit(["status": "authorized"]); exit(0) }
let raw = FileHandle.standardInput.readDataToEndOfFile()
let input = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any] ?? [:]
let requestedID = input["calendar_id"] as? String
var calendar = requestedID.flatMap { store.calendar(withIdentifier: $0) }
if calendar == nil && requestedID == nil {
    calendar = store.calendars(for: .reminder).first { $0.title == listTitle && $0.allowsContentModifications }
}
if mode == "install" { emit(["status": "installation_requires_separate_acceptance"]); exit(5) }
guard let target = calendar, target.title == listTitle, target.allowsContentModifications else {
    emit(["status": "managed_list_missing"]); exit(3)
}
let sourceName = target.source.title.lowercased()
let account = sourceName.contains("icloud") ? "iCloud" : (target.source.sourceType == .local ? "本机" : "已配置账户")
func fetchManaged() -> [EKReminder]? {
    let predicate = store.predicateForReminders(in: [target])
    let result: [EKReminder]?? = waitFor { callback in store.fetchReminders(matching: predicate) { callback($0) } }
    return result ?? nil
}
guard var reminders = fetchManaged() else { emit(["status": "read_timeout"]); exit(4) }
func keyOf(_ reminder: EKReminder) -> String? {
    guard let note = reminder.notes, note.hasPrefix("CampusKeepKey:"),
          let first = note.components(separatedBy: "\n").first else { return nil }
    return String(first.dropFirst("CampusKeepKey:".count))
}
var byKey: [String: EKReminder] = [:]
for reminder in reminders { if let key = keyOf(reminder) { byKey[key] = reminder } }
if mode == "apply" {
    // Only the Python reviewed-plan boundary supplies this explicit envelope.
    guard input["write_authorized"] as? Bool == true,
          input["plan_version"] as? Int == 1,
          let digest = input["plan_digest"] as? String,
          digest.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil else {
        emit(["status": "reviewed_plan_required"]); exit(5)
    }
    guard let receipt = input["plan_json"] as? String,
          let bytes = receipt.data(using: .utf8), bytes.count <= 4 * 1024 * 1024,
          SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() == digest,
          let contract = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any],
          contract["version"] as? Int == 1, contract["status"] as? String == "ready",
          contract["calendar_id"] as? String == target.calendarIdentifier,
          let tasks = contract["payloads"] as? [[String: Any]],
          let decisions = contract["items"] as? [[String: Any]],
          let selected = contract["selected_keys"] as? [String] else {
        emit(["status": "reviewed_plan_required"]); exit(5)
    }
    // Consume only the digest-bound payload; raw input.tasks cannot substitute it.
    for task in tasks {
        guard let key = task["key"] as? String,
              let decision = decisions.first(where: { $0["key"] as? String == key }) else {
            emit(["status": "invalid_plan_selection"]); exit(5)
        }
        if task["alarms_only"] as? Bool == true {
            guard decision["action"] as? String == "pause_alarms", task["allow_create"] as? Bool == false,
                  (task["alarm_epochs"] as? [Double])?.isEmpty == true else {
                emit(["status": "invalid_plan_selection"]); exit(5)
            }
        } else {
            let kind = decision["kind"] as? String
            guard selected.contains(key), decision["included"] as? Bool == true,
                  ["create", "update"].contains(decision["action"] as? String ?? ""),
                  (kind == "manual" && decision["source_trust"] as? String == "PERSONAL") ||
                    ((kind == "canvas" || kind == "notice_followup") && decision["source_trust"] as? String == "CURRENT"),
                  kind != "canvas" || decision["submission_trust"] as? String == "CURRENT" else {
                emit(["status": "invalid_plan_selection"]); exit(5)
            }
        }
    }
    if tasks.count > 300 { emit(["status": "too_many_tasks"]); exit(5) }
    var alarmConflictKeys: [String] = []
    var indistinguishableConflictKeys: [String] = []
    var hasPendingSaves = false
    for task in tasks {
        guard let key = task["key"] as? String, !key.contains("\n") else { continue }
        let existing = byKey[key]
        // Provenance loss may only cancel automatic alarms on an existing row.
        // Never create or overwrite personal/native fields from an old cache.
        if task["alarms_only"] as? Bool == true {
            guard let reminder = existing else { continue }
            let currentAlarms = reminder.alarms ?? []
            guard !currentAlarms.isEmpty else { continue }
            if let managedEpochs = task["managed_alarm_epochs"] as? [Double] {
                let remaining = currentAlarms.filter { alarm in
                    guard alarm.structuredLocation == nil, let date = alarm.absoluteDate else { return true }
                    return !managedEpochs.contains { abs($0 - date.timeIntervalSince1970) < 2.0 }
                }
                if remaining.count == currentAlarms.count {
                    indistinguishableConflictKeys.append(key)
                    continue
                }
                reminder.alarms = remaining
                if !remaining.isEmpty { alarmConflictKeys.append(key) }
                do { try store.save(reminder, commit: false); hasPendingSaves = true }
                catch { emit(["status": "reminder_save_failed"]); exit(5) }
            } else {
                // Without managed timestamps, existing alarms cannot be distinguished from user-added alarms.
                indistinguishableConflictKeys.append(key)
            }
            continue
        }
        guard let title = task["title"] as? String else { continue }
        // A missing previously linked reminder needs explicit user recreation.
        if existing == nil && task["allow_create"] as? Bool != true { continue }
        let reminder = existing ?? EKReminder(eventStore: store)
        reminder.calendar = target
        let preserveContent = existing != nil && task["preserve_content"] as? Bool == true
        if !preserveContent { reminder.title = title }
        reminder.isCompleted = task["completed"] as? Bool ?? false
        if !preserveContent, let note = task["notes"] as? String {
            let marker = "\n\n个人备注："
            let personal = (reminder.notes ?? "").components(separatedBy: marker).dropFirst().joined(separator: marker)
            reminder.notes = "CampusKeepKey:" + key + "\n" + note + marker + personal
        }
        if let due = task["due_epoch"] as? Double {
            var cal = Calendar(identifier: .gregorian)
            cal.timeZone = TimeZone.current
            var parts = cal.dateComponents([.year, .month, .day, .hour, .minute], from: Date(timeIntervalSince1970: due))
            parts.timeZone = cal.timeZone; parts.calendar = cal
            reminder.dueDateComponents = parts
        } else { reminder.dueDateComponents = nil }
        if task["update_alarms"] as? Bool == true {
            reminder.alarms = (task["alarm_epochs"] as? [Double] ?? [])
                .filter { $0 > Date().timeIntervalSince1970 }
                .map { EKAlarm(absoluteDate: Date(timeIntervalSince1970: $0)) }
        }
        do { try store.save(reminder, commit: false); hasPendingSaves = true }
        catch { emit(["status": "reminder_save_failed"]); exit(5) }
    }
    if !indistinguishableConflictKeys.isEmpty {
        store.reset()
        emit(["status": "pause_alarms_conflict", "reason": "indistinguishable_alarms_preserved",
              "conflict_keys": (indistinguishableConflictKeys + alarmConflictKeys).sorted()])
        exit(5)
    }
    if hasPendingSaves {
        do { try store.commit() }
        catch { emit(["status": "commit_failed"]); exit(5) }
    }
    if !alarmConflictKeys.isEmpty {
        emit(["status": "pause_alarms_conflict", "reason": "user_alarms_preserved",
              "conflict_keys": alarmConflictKeys.sorted()])
        exit(5)
    }
    guard let updated = fetchManaged() else { emit(["status": "verify_read_timeout"]); exit(4) }
    reminders = updated
}
let rows: [[String: Any]] = reminders.compactMap { reminder in
    guard let key = keyOf(reminder) else { return nil }
    var row: [String: Any] = ["key": key, "id": reminder.calendarItemIdentifier,
                            "title": reminder.title ?? "", "completed": reminder.isCompleted,
                            "alarms": (reminder.alarms ?? []).compactMap { $0.absoluteDate?.timeIntervalSince1970 }]
    if let modified = reminder.lastModifiedDate { row["modified_epoch"] = modified.timeIntervalSince1970 }
    if let parts = reminder.dueDateComponents {
        var cal = parts.calendar ?? Calendar(identifier: .gregorian)
        cal.timeZone = parts.timeZone ?? TimeZone.current
        if let due = cal.date(from: parts) { row["due_epoch"] = due.timeIntervalSince1970 }
    }
    return row
}
emit(["status": "ready", "calendar_id": target.calendarIdentifier, "calendar_title": target.title,
      "account": account, "reminders": rows])
