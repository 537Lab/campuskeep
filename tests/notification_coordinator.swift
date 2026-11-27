// Executed against the product coordinator; only NotificationCenterAdapter is replaced.
import Foundation

final class MockCenter: NotificationCenterAdapter {
    var authorization = "authorized"
    var requests: [String: NativeNotificationPlan] = [:]
    var delivered = Set<String>()
    var additions = 0, removals = 0, requestsForPermission = 0
    var failNext = false
    var deferred: (([NativeNotificationPlan], Set<String>) -> Void)?
    var deferSnapshot = false
    func status(_ completion: @escaping (String) -> Void) { completion(authorization) }
    var deferredAuthorization: ((Bool)->Void)?
    var deferAuthorization=false
    func authorize(_ completion: @escaping (Bool) -> Void) { requestsForPermission += 1;if deferAuthorization {deferredAuthorization=completion}else{completion(authorization == "authorized")} }
    func snapshot(_ completion: @escaping ([NativeNotificationPlan], Set<String>) -> Void) {
        if deferSnapshot { deferred = completion } else { completion(Array(requests.values), delivered) }
    }
    func add(_ plan: NativeNotificationPlan, completion: @escaping (Bool) -> Void) {
        additions += 1
        if failNext { failNext = false; completion(false) } else { requests[plan.id] = plan; completion(true) }
    }
    func remove(_ ids: [String]) { for id in ids { requests.removeValue(forKey:id); removals += 1 } }
    func removeDelivered(_ ids: [String]) { delivered.subtract(ids) }
}
var checks = 0
func check(_ condition: @autoclosure () -> Bool, _ label: String) {
    precondition(condition(), label); checks += 1; print("PASS " + label)
}
let center = MockCenter()
let suite = "CampusKeep.synthetic." + UUID().uuidString
let defaults = UserDefaults(suiteName:suite)!
defer { defaults.removePersistentDomain(forName:suite) }
var clock: TimeInterval = 1000
var state = ""
let c = NativeNotificationCoordinator(center:center, defaults:defaults, capable:true, clock:{clock}, state:{state=$0})
let p = NativeNotificationPlan(id:"rc5_synthetic_1200", at:1200, title:"Synthetic goal", body:"Synthetic only", route:"tasks?key=manual%2Fsynthetic")
c.reconcile([p]); check(center.additions == 0, "default off"); check(center.requestsForPermission == 0, "status/plans never prompt")
c.enable(); c.reconcile([p]); check(center.requests[p.id] == p, "opt-in schedules real coordinator plan")
c.reconcile([p]); check(center.additions == 1, "same event is not re-added")
let reopened = NativeNotificationCoordinator(center:center, defaults:defaults, capable:true, clock:{clock}, state:{state=$0})
reopened.reconcile([p]); check(center.additions == 1, "process/window reconstruction uses actual pending inventory")
let changed = NativeNotificationPlan(id:"rc5_synthetic_1400", at:1400, title:p.title, body:p.body, route:p.route)
reopened.reconcile([changed]); check(center.requests[p.id] == nil && center.requests[changed.id] == changed, "date edit cancels old and schedules replacement")
reopened.reconcile([p]);clock=1201;reopened.reconcile([p]);check(center.requests[p.id] != nil, "elapsed but still active pending request survives OS delivery delay")
clock=1000
reopened.reconcile([]); check(center.requests.isEmpty, "complete/archive cancels managed reminder")
center.failNext = true; reopened.reconcile([p]); check(state == "error" && center.requests.isEmpty, "registration error is visible")
reopened.reconcile([p]); check(center.requests[p.id] != nil, "same plan retries after failed registration")
center.requests.removeAll(); center.delivered.insert(p.id)
reopened.reconcile([p]); check(center.requests.isEmpty, "delivered ID does not reschedule after recovery/clock rewind")
check(NativeNotificationCoordinator.destination(["route":p.route]) == p.route, "notification click keeps exact task route")
check(NativeNotificationCoordinator.destination(["route":"https://external.invalid"]) == "tasks", "untrusted notification route rejected")
center.delivered.removeAll();center.deferSnapshot = true
reopened.reconcile([p]); reopened.disable();center.deferred?([],[])
check(center.requests.isEmpty, "late pending callback cannot undo disable")
center.deferSnapshot = false
center.requests["foreign"] = NativeNotificationPlan(id:"foreign", at:1400, title:"unowned", body:"", route:"tasks")
reopened.disable();check(center.requests["foreign"] != nil, "disable removes only CampusKeep managed requests")
let stable = NativeNotificationCoordinator(center:center, defaults:defaults, capable:false, clock:{clock}, state:{state=$0})
let permissionCount = center.requestsForPermission
stable.enable();stable.reconcile([changed]);check(center.requestsForPermission == permissionCount && center.requests[changed.id] == nil, "non-owner stable cannot authorize or schedule duplicate task")
center.authorization = "denied"; c.reconcile([changed]);check(state == "denied", "denied status explicit")
center.authorization = "not_requested"; c.reconcile([changed]);check(state == "not_requested", "not requested status explicit without authorization")
let testAdds=center.additions
c.test();check(center.additions == testAdds && center.requestsForPermission == permissionCount, "test never requests missing permission")
center.authorization="authorized";c.enable();c.test();c.test()
check(center.additions == testAdds+1, "explicit test is bounded to one per coordinator session")
c.disable();center.deferAuthorization=true;c.enable();c.reconcile([changed]);center.deferredAuthorization?(true)
c.reconcile([changed]);check(center.requests[changed.id] != nil, "background plan poll does not invalidate user authorization callback")
defaults.set(false,forKey:"rc5NotificationsEnabled")
let afterInterruptedDisable=NativeNotificationCoordinator(center:center,defaults:defaults,capable:true,clock:{clock},state:{state=$0})
afterInterruptedDisable.reconcile([])
check(center.requests[changed.id] == nil,"restart finishes cancellation after interrupted disable")
print("NOTIFICATION_COORDINATOR_CHECKS=\(checks); OS_DELIVERY=NOT_TESTED")
