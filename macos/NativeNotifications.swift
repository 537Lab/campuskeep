import Foundation
import UserNotifications

// Product scheduling is independent of UNUserNotificationCenter so the exact
// reconciliation path can run against a deterministic, permission-free adapter.
struct NativeNotificationPlan: Equatable {
    let id: String
    let at: TimeInterval
    let title: String
    let body: String
    let route: String
    static func decode(_ row: [String:Any]) -> NativeNotificationPlan? {
        guard let id=row["id"] as? String, id.hasPrefix("rc5_"), id.count<=500,
              !id.contains(where:{$0.isNewline}), let at=row["at"] as? Double, at.isFinite,
              let title=row["title"] as? String, title.count<=500,
              let body=row["body"] as? String, body.count<=1000,
              let route=row["route"] as? String,
              NativeNotificationCoordinator.destination(["route":route])==route else {return nil}
        return Self(id:id,at:at,title:title,body:body,route:route)
    }
}
protocol NotificationCenterAdapter: AnyObject {
    func status(_ completion: @escaping (String)->Void)
    func authorize(_ completion: @escaping (Bool)->Void)
    func snapshot(_ completion: @escaping ([NativeNotificationPlan],Set<String>)->Void)
    func add(_ plan: NativeNotificationPlan, completion: @escaping (Bool)->Void)
    func remove(_ ids:[String])
    func removeDelivered(_ ids:[String])
}
final class SystemNotificationCenterAdapter: NotificationCenterAdapter {
    let center: UNUserNotificationCenter
    init(_ center:UNUserNotificationCenter = .current()) {self.center=center}
    private func main(_ work:@escaping()->Void) {DispatchQueue.main.async(execute:work)}
    func status(_ completion:@escaping(String)->Void) {
        center.getNotificationSettings { settings in
            let state:String
            switch settings.authorizationStatus {
            case .authorized: state="authorized"
            case .provisional: state="provisional"
            case .denied: state="denied"
            case .notDetermined: state="not_requested"
            default: state="unknown"
            }
            self.main {completion(state)}
        }
    }
    func authorize(_ completion:@escaping(Bool)->Void) {
        center.requestAuthorization(options:[.alert,.sound,.badge]) { good,error in self.main {completion(good && error == nil)} }
    }
    func snapshot(_ completion:@escaping([NativeNotificationPlan],Set<String>)->Void) {
        center.getPendingNotificationRequests { pending in
            self.center.getDeliveredNotifications { delivered in
                let plans=pending.compactMap { request -> NativeNotificationPlan? in
                    guard let at=request.content.userInfo["at"] as? Double else {return nil}
                    return NativeNotificationPlan(id:request.identifier,at:at,title:request.content.title,body:request.content.body,
                        route:request.content.userInfo["route"] as? String ?? "tasks")
                }
                // Legacy managed requests lack our at metadata. Include them for
                // cancellation; never touch another producer's identifiers.
                let legacy=pending.filter {$0.identifier.hasPrefix("rc5_") && $0.content.userInfo["at"] == nil}.map {
                    NativeNotificationPlan(id:$0.identifier,at:0,title:$0.content.title,body:$0.content.body,route:"tasks")
                }
                self.main {completion(plans+legacy,Set(delivered.map {$0.request.identifier}))}
            }
        }
    }
    func add(_ plan:NativeNotificationPlan,completion:@escaping(Bool)->Void) {
        let content=UNMutableNotificationContent()
        content.title=plan.title;content.body=plan.body;content.sound = .default
        content.threadIdentifier="campuskeep-learning-goals"
        content.userInfo=["route":plan.route,"at":plan.at]
        let trigger=UNTimeIntervalNotificationTrigger(timeInterval:max(1,plan.at-Date().timeIntervalSince1970),repeats:false)
        center.add(UNNotificationRequest(identifier:plan.id,content:content,trigger:trigger)) {error in self.main {completion(error == nil)}}
    }
    func remove(_ ids:[String]) {center.removePendingNotificationRequests(withIdentifiers:ids)}
    func removeDelivered(_ ids:[String]) {center.removeDeliveredNotifications(withIdentifiers:ids)}
}
final class NativeNotificationCoordinator {
    private let center: NotificationCenterAdapter
    private let defaults: UserDefaults
    private let capable: Bool
    private let clock: ()->TimeInterval
    private let state: (String)->Void
    private var generation=0
    private var desired=Set<String>()
    private let enabledKey="rc5NotificationsEnabled"
    private let deliveredKey="rc57DeliveredNotificationIDs"
    init(center:NotificationCenterAdapter,defaults:UserDefaults,capable:Bool,
         clock:@escaping()->TimeInterval={Date().timeIntervalSince1970},state:@escaping(String)->Void) {
        self.center=center;self.defaults=defaults;self.capable=capable;self.clock=clock;self.state=state
    }
    static func destination(_ info:[AnyHashable:Any])->String {
        guard let route=info["route"] as? String,route.count<=1000,
              !route.contains(where:{$0.isNewline}),
              let parts=URLComponents(string:"campuskeep://"+route),parts.host=="tasks",parts.path.isEmpty,
              parts.fragment==nil,parts.user==nil,parts.password==nil,parts.port==nil,
              parts.queryItems?.allSatisfy({$0.name=="key" && !($0.value ?? "").isEmpty}) ?? true else {return "tasks"}
        return route
    }
    private func canDeliver(_ permission: String) -> Bool {
        return permission == "authorized" || permission == "provisional"
    }
    func status(_ completion:@escaping(String,Bool)->Void) {
        let revision=preferenceGeneration
        center.status { permission in
            guard revision==self.preferenceGeneration else {return}
            let enabled=self.capable && self.defaults.bool(forKey:self.enabledKey)
            self.state(!self.capable ? "channel_disabled" : !self.canDeliver(permission) ? permission : enabled ? (permission == "provisional" ? "provisional" : "enabled") : "disabled")
            completion(permission,enabled)
        }
    }
    private let testID="campuskeep-explicit-test"
    private var testRequested=false
    func test() {
        guard capable else {state("channel_disabled");return}
        let revision=preferenceGeneration
        center.status { permission in
            guard revision==self.preferenceGeneration else {return}
            guard self.canDeliver(permission) else {self.state(permission);return}
            guard self.defaults.bool(forKey:self.enabledKey) else {self.state("disabled");return}
            guard !self.testRequested else {self.state("test_already_sent");return}
            self.testRequested=true
            self.center.add(NativeNotificationPlan(id:self.testID,at:self.clock()+3,
                title:"CampusKeep 应用通知已就绪",body:"到期个人提醒将通过 CampusKeep 原生通知准时提示你。",route:"tasks")) { good in
                guard revision==self.preferenceGeneration else {
                    self.center.remove([self.testID])
                    self.center.removeDelivered([self.testID])
                    self.testRequested=false
                    return
                }
                if !good {self.testRequested=false}
                self.state(good ? "test_accepted":"error")
            }
        }
    }
    private var preferenceGeneration=0
    func enable(_ completion:@escaping()->Void = {}) {
        guard capable else {state("channel_disabled");return}
        preferenceGeneration += 1;let revision=preferenceGeneration
        center.authorize { good in
            guard revision==self.preferenceGeneration else {return}
            self.defaults.set(good,forKey:self.enabledKey);self.state(good ? "enabled":"denied");if good {completion()}
        }
    }
    func disable() {
        preferenceGeneration += 1;generation += 1;desired=[];defaults.set(false,forKey:enabledKey)
        self.testRequested=false
        // The explicit three-second test must not wait for an async inventory/poll.
        center.remove([testID]);center.removeDelivered([testID])
        let revision=preferenceGeneration
        center.snapshot {pending,delivered in
            guard revision==self.preferenceGeneration else {return}
            self.center.remove(pending.map{$0.id}.filter{$0.hasPrefix("rc5_")})
            self.center.removeDelivered(delivered.filter{$0.hasPrefix("rc5_")})
        }
        state("disabled")
    }
    func reconcile(_ plans:[NativeNotificationPlan]) {
        generation += 1;let revision=generation
        guard capable else {state("channel_disabled");return}
        if !defaults.bool(forKey:enabledKey) {
            status {_,_ in}
            center.snapshot {pending,delivered in
                guard revision==self.generation,!self.defaults.bool(forKey:self.enabledKey) else {return}
                self.center.remove(pending.map{$0.id}.filter{$0.hasPrefix("rc5_") || $0=="campuskeep-explicit-test"})
                self.center.removeDelivered(delivered.filter{$0.hasPrefix("rc5_") || $0=="campuskeep-explicit-test"})
            }
            return
        }
        center.status { permission in
            guard revision==self.generation else {return}
            guard self.canDeliver(permission) else {self.state(permission);return}
            guard self.defaults.bool(forKey:self.enabledKey) else {self.state("disabled");return}
            self.state("enabled")
            self.center.snapshot {pending,delivered in
                guard revision==self.generation,self.defaults.bool(forKey:self.enabledKey) else {return}
                let now=self.clock()
                let seen=Set(self.defaults.stringArray(forKey:self.deliveredKey) ?? []).union(delivered.filter{$0.hasPrefix("rc5_")})
                self.defaults.set(Array(seen.sorted().suffix(1000)),forKey:self.deliveredKey)
                let existing=Dictionary(pending.map{($0.id,$0)},uniquingKeysWith:{first,_ in first})
                // 到期但仍在系统队列中的有效提醒，等待系统投递，不能撤销或重发。
                let active=plans.filter{$0.id.hasPrefix("rc5_") && $0.at>0 && $0.at<now+366*86400}
                let eligible=active.filter{!seen.contains($0.id) && ($0.at>now || existing[$0.id]==$0)}
                let unique=Dictionary(eligible.map{($0.id,$0)},uniquingKeysWith:{first,_ in first})
                let wanted=unique.values.sorted{($0.at,$0.id)<($1.at,$1.id)}.prefix(60)
                self.desired=Set(wanted.map(\.id))
                let cancelled=pending.map{$0.id}.filter{$0.hasPrefix("rc5_") && !self.desired.contains($0)}
                self.center.remove(cancelled)
                let activeIDs=Set(active.map(\.id))
                self.center.removeDelivered(delivered.filter{$0.hasPrefix("rc5_") && !activeIDs.contains($0)})
                for plan in wanted where existing[plan.id] != plan {
                    let id=plan.id
                    self.center.add(plan) { good in
                        if !self.defaults.bool(forKey:self.enabledKey) || !self.desired.contains(id) {self.center.remove([id]);return}
                        if revision==self.generation && !good {self.state("error")}
                    }
                }
            }
        }
    }
}
