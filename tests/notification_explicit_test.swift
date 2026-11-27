// Exact product coordinator; deterministic asynchronous Mock, zero OS requests.
import Foundation
final class ExplicitTestCenter:NotificationCenterAdapter {
 var pending:[String:NativeNotificationPlan]=[:],delivered=Set<String>()
 var holdStatus=false,holdSnapshot=false,holdAdd=false
 var statuses:[(String)->Void]=[],snapshots:[([NativeNotificationPlan],Set<String>)->Void]=[]
 var adds:[(NativeNotificationPlan,(Bool)->Void)]=[]
 var permissionRequests=0,addCount=0
 func status(_ c:@escaping(String)->Void){if holdStatus{statuses.append(c)}else{c("authorized")}}
 func authorize(_ c:@escaping(Bool)->Void){permissionRequests+=1;c(true)}
 func snapshot(_ c:@escaping([NativeNotificationPlan],Set<String>)->Void){if holdSnapshot{snapshots.append(c)}else{c(Array(pending.values),delivered)}}
 func add(_ p:NativeNotificationPlan,completion:@escaping(Bool)->Void){addCount+=1;if holdAdd{adds.append((p,completion))}else{pending[p.id]=p;completion(true)}}
 func remove(_ ids:[String]){for id in ids{pending.removeValue(forKey:id)}}
 func removeDelivered(_ ids:[String]){delivered.subtract(ids)}
 func finishAdd(){let (p,c)=adds.removeFirst();pending[p.id]=p;c(true)}
}
var checks:[String]=[],failed:[String]=[]
func check(_ v:@autoclosure()->Bool,_ label:String){if v(){checks.append(label);print("PASS "+label)}else{failed.append(label);print("FAIL "+label)}}
let testID="campuskeep-explicit-test",foreign="another-producer-test"
let suite="CampusKeep.ExplicitTest."+UUID().uuidString
let defaults=UserDefaults(suiteName:suite)!
defer{defaults.removePersistentDomain(forName:suite)}
func make()->(ExplicitTestCenter,NativeNotificationCoordinator){
 let center=ExplicitTestCenter();defaults.set(true,forKey:"rc5NotificationsEnabled")
 let coordinator=NativeNotificationCoordinator(center:center,defaults:defaults,capable:true,clock:{1000},state:{states.append($0)})
 return (center,coordinator)
}
var states:[String]=[]
let (immediate,c)=make()
immediate.pending[foreign]=NativeNotificationPlan(id:foreign,at:1400,title:"foreign",body:"",route:"tasks")
immediate.delivered=[foreign,testID];c.test()
check(immediate.pending[testID]?.at==1003,"explicit test requests exactly a three-second synthetic trigger")
immediate.holdSnapshot=true;c.disable()
check(immediate.pending[testID]==nil && !immediate.delivered.contains(testID),"disable cancels pending and delivered test immediately without snapshot or poll")
check(immediate.pending[foreign] != nil && immediate.delivered.contains(foreign),"immediate cancellation preserves foreign producer")
c.enable();immediate.snapshots.removeFirst()([],[])
check(immediate.pending[foreign] != nil,"old disable snapshot after enable cannot touch foreign producer")
let (late,c2)=make();late.holdAdd=true;c2.test();c2.disable();late.finishAdd()
check(late.pending[testID]==nil && !late.delivered.contains(testID),"late test add completion after disable removes stale request")
check(states.last=="disabled","late success cannot overwrite disabled UI with test accepted")
let (reenabled,c3)=make();reenabled.holdAdd=true;c3.test();c3.disable();c3.enable();reenabled.finishAdd()
check(reenabled.pending[testID]==nil,"disable then re-enable cannot revive previous-generation test add")
check(states.last=="enabled","stale test completion cannot overwrite re-enabled UI")
let (permission,c4)=make();permission.holdStatus=true;c4.test();c4.disable();c4.enable();permission.statuses.removeFirst()("authorized")
check(permission.addCount==0,"old permission callback cannot dispatch a test after disable/re-enable")
let (poll,c5)=make();poll.holdAdd=true;c5.test();c5.reconcile([]);poll.finishAdd()
check(poll.pending[testID] != nil,"ordinary plan poll does not invalidate current explicit test")
c5.test();check(poll.addCount==1,"one explicit test per coordinator remains bounded")
let report:[String:Any]=["status":failed.isEmpty ? "PASS":"FAIL","checks":checks,"failed":failed,"OS_AUTHORIZATION_REQUESTS":0,"OS_DELIVERY":"NOT_TESTED","adapter":"Mock only"]
print(String(data:try! JSONSerialization.data(withJSONObject:report,options:[.sortedKeys]),encoding:.utf8)!)
defaults.removePersistentDomain(forName:suite)
if !failed.isEmpty{exit(1)}
