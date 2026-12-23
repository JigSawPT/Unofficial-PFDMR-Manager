using System;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.XR.Interaction.Toolkit.UI;
namespace Pdfm.Pointer.Ead06388 {
 public sealed class MailboxHoverInteractor:MonoBehaviour,IUIInteractor {
  private XRUIInputModule module; private Camera camera; private MailboxV11 mailbox;
  private Matrix4x4 baselineView,baselineProjection,pressView; private Vector3 baselinePosition,pressPosition; private bool pressPoseValid;
  private readonly List<Vector3> points=new List<Vector3>(2),empty=new List<Vector3>(0);
  private readonly PressReadback readback=new PressReadback();
  private RendererInputReadback rendererReadback;private bool rendererTransaction,rendererRestoreProven=true;
  private RendererWheelDispatch rendererWheel;
  private ScrollReadback scrollReadback;private bool wheelSubmitted;private long wheelWire,wheelEdge;private int wheelTargetId,wheelRaw;private float wheelMultiplier;
  private bool armed,registered,stopping,pressed,downSubmitted,downAcknowledged,upSubmitted;
  private bool paused,pauseNeutralConfirmed;private int pauseFrame=-1;
  private bool transactionActive,cleanupProven;
  private bool expiryLogged,eligibilityLogged,budgetLogged;
  private bool handlerScanComplete; private GameObject stableHit;
  private GameObject stableHandler,pressHandler; private BaseRaycaster stableRaycaster,pressRaycaster;
  private int pressTargetId;
  private int stableFrames,lastStableFrame=-1,pointerId=-1,neutralFrame=-1,unregisterFrame=-1,transactionCount;
  private long renderedSequence,stableSequence,downWire,downEdge,upWire,upEdge,completedWire,completedEdge;
  private float stopAt,hardStopAt,pressedAt,pressU,pressV;
  public bool Arm(XRUIInputModule current,Camera eye,MailboxV11 box){
   if(armed||registered||gameObject.name!="PdfmHomePointerV14"||current==null||eye==null||box==null||!box.Valid)return false;
   module=current;camera=eye;mailbox=box;baselineView=eye.GetStereoViewMatrix(Camera.StereoscopicEye.Left);baselineProjection=eye.GetStereoProjectionMatrix(Camera.StereoscopicEye.Left);baselinePosition=eye.transform.position;
   if(!Eligible())return false;
   points.Add(new Vector3(0,0,0));points.Add(new Vector3(0,0,0));stopAt=float.PositiveInfinity;hardStopAt=stopAt+3f;
   if(!readback.Subscribe(module,this))return false;
   armed=true;registered=true;module.RegisterInteractor(this);OwnLog.Write("PFDM_HOME_V14 REGISTERED");return true;
  }
  private bool Eligible(){
   EventSystem es=EventSystem.current;
   if(module==null){LogEligibilityFailure("module.null",es);return false;}
   if(camera==null){LogEligibilityFailure("camera.null",es);return false;}
   if(es==null){LogEligibilityFailure("eventsystem.null",es);return false;}
   if(es.currentInputModule!=module){LogEligibilityFailure("eventsystem.currentInputModule",es);return false;}
   if(!module.isActiveAndEnabled){LogEligibilityFailure("module.isActiveAndEnabled",es);return false;}
   if(!module.enableXRInput){LogEligibilityFailure("module.enableXRInput",es);return false;}
   if(module.uiCamera!=camera){LogEligibilityFailure("module.uiCamera",es);return false;}
   if(!camera.isActiveAndEnabled){LogEligibilityFailure("camera.isActiveAndEnabled",es);return false;}
   if(!camera.stereoEnabled){LogEligibilityFailure("camera.stereoEnabled",es);return false;}
   if(camera.pixelWidth!=7104){LogEligibilityFailure("camera.pixelWidth",es);return false;}
   if(camera.pixelHeight!=3840){LogEligibilityFailure("camera.pixelHeight",es);return false;}
   return PoseEligible();
  }
  private bool LogEligibilityFailure(string reason,EventSystem es){
   if(!armed||stopping||eligibilityLogged)return false;eligibilityLogged=true;
   OwnLog.Write("PFDM_HOME_V14 ELIGIBILITY_LOST "+reason);OwnLog.Write(Time.frameCount);OwnLog.Write(Time.realtimeSinceStartup);OwnLog.Write(stopAt-Time.realtimeSinceStartup);
   OwnLog.Write("ELIGIBILITY_CONTEXT_MODULE_CAMERA_ES_ACTIVE_MODULE_UI_CAMERA_IDS");
   OwnLog.Write(module==null?0:module.GetInstanceID());OwnLog.Write(camera==null?0:camera.GetInstanceID());OwnLog.Write(es==null?0:es.GetInstanceID());
   OwnLog.Write(es==null||es.currentInputModule==null?0:es.currentInputModule.GetInstanceID());OwnLog.Write(module==null||module.uiCamera==null?0:module.uiCamera.GetInstanceID());
   OwnLog.Write("ELIGIBILITY_CONTEXT_MODULE_ACTIVE_XR_CAMERA_ACTIVE_STEREO_WIDTH_HEIGHT");
   OwnLog.Write(module!=null&&module.isActiveAndEnabled);OwnLog.Write(module!=null&&module.enableXRInput);OwnLog.Write(camera!=null&&camera.isActiveAndEnabled);OwnLog.Write(camera!=null&&camera.stereoEnabled);OwnLog.Write(camera==null?0:camera.pixelWidth);OwnLog.Write(camera==null?0:camera.pixelHeight);
   return true;
  }
  private bool PoseEligible(){
   Matrix4x4 v=camera.GetStereoViewMatrix(Camera.StereoscopicEye.Left),p=camera.GetStereoProjectionMatrix(Camera.StereoscopicEye.Left);
   bool pressGuard=((pressed||downSubmitted)&&!upSubmitted)||(rendererWheel!=null&&!rendererWheel.Queued);
   Matrix4x4 anchorView=pressGuard?pressView:baselineView;Vector3 anchorPosition=pressGuard?pressPosition:baselinePosition;
   float trace=v.m00*anchorView.m00+v.m01*anchorView.m01+v.m02*anchorView.m02+v.m10*anchorView.m10+v.m11*anchorView.m11+v.m12*anchorView.m12+v.m20*anchorView.m20+v.m21*anchorView.m21+v.m22*anchorView.m22;
   Vector3 q=camera.transform.position;float dx=q.x-anchorPosition.x,dy=q.y-anchorPosition.y,dz=q.z-anchorPosition.z;
   bool accepted=(!pressGuard||(pressPoseValid&&trace>=2.99878165f&&dx*dx+dy*dy+dz*dz<=.0004f))&&p.m00==baselineProjection.m00&&p.m11==baselineProjection.m11&&p.m02==baselineProjection.m02&&p.m12==baselineProjection.m12&&p.m22==baselineProjection.m22&&p.m23==baselineProjection.m23&&p.m32==baselineProjection.m32;
   if(!accepted){
    string reason=pressGuard&&!pressPoseValid?"press.anchor_missing":pressGuard&&!(trace>=2.99878165f)?"press.pose.trace":pressGuard&&!(dx*dx+dy*dy+dz*dz<=.0004f)?"press.pose.positionSquared":p.m00!=baselineProjection.m00?"projection.m00":p.m11!=baselineProjection.m11?"projection.m11":p.m02!=baselineProjection.m02?"projection.m02":p.m12!=baselineProjection.m12?"projection.m12":p.m22!=baselineProjection.m22?"projection.m22":p.m23!=baselineProjection.m23?"projection.m23":"projection.m32";
    if(LogEligibilityFailure(reason,EventSystem.current)){
     OwnLog.Write("POSE_PRESS_GUARD_ANCHOR_VALID");OwnLog.Write(pressGuard);OwnLog.Write(pressPoseValid);OwnLog.Write("POSE_TRACE_BASELINE_IDENTITY_THRESHOLD_AND_DISTANCE_SQUARED_THRESHOLD");OwnLog.Write(trace);OwnLog.Write(3f);OwnLog.Write(2.99878165f);OwnLog.Write(dx*dx+dy*dy+dz*dz);OwnLog.Write(.0004f);
     OwnLog.Write("POSE_POSITION_CURRENT_BASELINE_XYZ");OwnLog.Write(q.x);OwnLog.Write(q.y);OwnLog.Write(q.z);OwnLog.Write(anchorPosition.x);OwnLog.Write(anchorPosition.y);OwnLog.Write(anchorPosition.z);
     OwnLog.Write("POSE_VIEW_CURRENT_3X3");OwnLog.Write(v.m00);OwnLog.Write(v.m01);OwnLog.Write(v.m02);OwnLog.Write(v.m10);OwnLog.Write(v.m11);OwnLog.Write(v.m12);OwnLog.Write(v.m20);OwnLog.Write(v.m21);OwnLog.Write(v.m22);
     OwnLog.Write("POSE_VIEW_BASELINE_3X3");OwnLog.Write(anchorView.m00);OwnLog.Write(anchorView.m01);OwnLog.Write(anchorView.m02);OwnLog.Write(anchorView.m10);OwnLog.Write(anchorView.m11);OwnLog.Write(anchorView.m12);OwnLog.Write(anchorView.m20);OwnLog.Write(anchorView.m21);OwnLog.Write(anchorView.m22);
     OwnLog.Write("POSE_PROJECTION_CURRENT_m00_m11_m02_m12_m22_m23_m32");OwnLog.Write(p.m00);OwnLog.Write(p.m11);OwnLog.Write(p.m02);OwnLog.Write(p.m12);OwnLog.Write(p.m22);OwnLog.Write(p.m23);OwnLog.Write(p.m32);
     OwnLog.Write("POSE_PROJECTION_BASELINE_m00_m11_m02_m12_m22_m23_m32");OwnLog.Write(baselineProjection.m00);OwnLog.Write(baselineProjection.m11);OwnLog.Write(baselineProjection.m02);OwnLog.Write(baselineProjection.m12);OwnLog.Write(baselineProjection.m22);OwnLog.Write(baselineProjection.m23);OwnLog.Write(baselineProjection.m32);
     OwnLog.Write("PFDM_HOME_V14 ELIGIBILITY_SNAPSHOT_END");
    }
   }
   return accepted;
  }
  private const float ListWheelGain=8f;
  private BaseRaycaster loggedIneligible;
  private void LogIneligibleRaycaster(BaseRaycaster r){
   if(r==loggedIneligible)return;loggedIneligible=r;
   OwnLog.Write("PFDM_HOME_V14 INELIGIBLE_RAYCASTER");OwnLog.Write(r==null?"null":r.GetType().FullName);
   OwnLog.Write(r!=null&&r.eventCamera==camera?"same-camera":"other-camera");OwnLog.Write(r==null?"":r.gameObject.name);
  }
  private bool RaycasterEligible(BaseRaycaster r){return r!=null&&r is TrackedDeviceGraphicRaycaster&&r.isActiveAndEnabled&&r.gameObject.activeInHierarchy&&r.eventCamera==camera;}
  private GameObject ClickHandler(TrackedDeviceModel model){
   handlerScanComplete=false;GameObject hit=model.currentRaycast.gameObject;BaseRaycaster raycaster=model.currentRaycast.module;
   if(hit==null){handlerScanComplete=true;return null;}
   if(!hit.activeInHierarchy||!RaycasterEligible(raycaster))return null;
   GameObject fallback=null;Transform t=hit.transform;int total=0;
   for(int depth=0;depth<24&&t!=null;depth++){
    GameObject go=t.gameObject;
    if(go.activeInHierarchy){
     Component[] components=go.GetComponents(typeof(Component));
     if(components.Length>64-total)return null;total+=components.Length;
     bool down=false,click=false;
     for(int i=0;i<components.Length;i++){
      Component c=components[i];if(c==null)continue;Behaviour b=c as Behaviour;
      if(b!=null&&!b.isActiveAndEnabled)continue;
      if(c is IPointerDownHandler)down=true;if(c is IPointerClickHandler)click=true;
     }
     if(down){handlerScanComplete=true;return go;}
     if(fallback==null&&click)fallback=go;
    }
    t=t.parent;
   }
   if(t!=null)return null;handlerScanComplete=true;return fallback;
  }
  private bool RejectUnappliedPair(TrackedDeviceModel model,string reason){
   if(rendererReadback!=null||rendererTransaction||wheelSubmitted||pressed||downSubmitted||transactionActive||upSubmitted||!handlerScanComplete||!Eligible()||!mailbox.Valid||!mailbox.CurrentEdgeFresh)return false;
   long rejectedDown=mailbox.Sequence,rejectedEdge=mailbox.EdgeSequence,rejectedUp,rejectedUpEdge;
   if(!mailbox.RejectOriginalPairUnapplied(out rejectedUp,out rejectedUpEdge))return false;
   completedWire=rejectedUp;completedEdge=rejectedUpEdge;stableFrames=0;stableHandler=null;stableHit=null;lastStableFrame=-1;
   OwnLog.Write("PFDM_HOME_V14 PAIR_REJECTED");OwnLog.Write(mailbox.Session);OwnLog.Write(rejectedDown);OwnLog.Write(rejectedEdge);OwnLog.Write(rejectedUp);OwnLog.Write(rejectedUpEdge);OwnLog.Write(reason);OwnLog.Write(Time.frameCount);OwnLog.Write(pointerId);OwnLog.Write(model.currentRaycast.gameObject==null?0:model.currentRaycast.gameObject.GetInstanceID());
   return true;
  }
  private bool ExpireUnsubmitted(ref TrackedDeviceModel model){
   if(!IdleForPause()||!mailbox.Valid||mailbox.CurrentEdgeFresh||!Eligible())return false;
   string kind=mailbox.Event=="down"?"pair":mailbox.Event=="wheel"?"wheel":(mailbox.Event=="back"||mailbox.Event=="home")?"nav":null;
   if(kind==null)return false;
   long firstWire=mailbox.Sequence,firstEdge=mailbox.EdgeSequence,lastWire,lastEdge;
   if(!mailbox.ExpireOriginalUnsubmitted(out lastWire,out lastEdge))return false;
   completedWire=lastWire;completedEdge=lastEdge;SetPauseModel(ref model);
   OwnLog.Write("PFDM_HOME_V14 EXPIRED_UNSUBMITTED");OwnLog.Write(mailbox.Session);
   OwnLog.Write(firstWire);OwnLog.Write(firstEdge);OwnLog.Write(lastWire);OwnLog.Write(lastEdge);
   OwnLog.Write(kind);OwnLog.Write(Time.frameCount);OwnLog.Write(pointerId);
   OwnLog.Write(model.currentRaycast.gameObject==null?0:model.currentRaycast.gameObject.GetInstanceID());
   return true;
  }
  private GameObject ScrollHandler(TrackedDeviceModel model){
   GameObject hit=model.currentRaycast.gameObject;BaseRaycaster raycaster=model.currentRaycast.module;
   if(hit==null||!hit.activeInHierarchy||!RaycasterEligible(raycaster))return null;
   GameObject handler=ExecuteEvents.GetEventHandler<IScrollHandler>(hit);
   return handler!=null&&handler.activeInHierarchy&&DescendsFrom(hit,handler)?handler:null;
  }
  private bool IdleForPause(){return !pressed&&!downSubmitted&&!upSubmitted&&!transactionActive&&!rendererTransaction&&rendererReadback==null&&!wheelSubmitted&&rendererWheel==null&&scrollReadback==null;}
  private void SetPauseModel(ref TrackedDeviceModel model){model.select=false;model.scrollDelta=new Vector2(0,0);model.raycastPoints=empty;renderedSequence=mailbox.Sequence;stableFrames=0;stableHandler=null;stableHit=null;stableRaycaster=null;lastStableFrame=-1;}
  public void UpdateUIModel(ref TrackedDeviceModel model){
   pointerId=model.pointerId;model.scrollDelta=new Vector2(0,0);model.select=pressed;
   if(armed&&!stopping&&!budgetLogged&&Time.realtimeSinceStartup>=stopAt){budgetLogged=true;OwnLog.Write("PFDM_HOME_V14 BUDGET_EXPIRED");}
   if(!armed||stopping||!Eligible()||!mailbox.Valid||Time.realtimeSinceStartup>=stopAt){CancelModel(ref model);return;}
   if(mailbox.Event=="stop"){CancelModel(ref model);return;}
   if(IdleForPause()&&Time.realtimeSinceStartup-mailbox.LastFresh>2f){
    if(!paused){paused=true;pauseNeutralConfirmed=false;pauseFrame=Time.frameCount;}
    SetPauseModel(ref model);return;
   }
   if(mailbox.Event=="pause"||(IdleForPause()&&(mailbox.Event=="move"||mailbox.Event=="heartbeat")&&!mailbox.ResumeSampleFresh)){
    if(!IdleForPause()){CancelGesture(ref model,"PAUSE_DURING_GESTURE");return;}
    if(!paused){paused=true;pauseNeutralConfirmed=false;pauseFrame=Time.frameCount;}
    SetPauseModel(ref model);return;
   }
   if(paused){
    if(mailbox.Event!="move"&&mailbox.Event!="heartbeat"){
     // An unsubmitted edge received while paused cannot resume the pointer.
     // Consume its exact originals on expiry; never retire the session for it.
     if(IdleForPause()){
      if(!mailbox.CurrentEdgeFresh)ExpireUnsubmitted(ref model);
      SetPauseModel(ref model);return;
     }
     CancelGesture(ref model,"EDGE_WHILE_PAUSED");return;
    }
    if(!pauseNeutralConfirmed){SetPauseModel(ref model);return;}
    if(!mailbox.ResumeSampleFresh){SetPauseModel(ref model);return;}
    paused=false;pauseFrame=-1;pauseNeutralConfirmed=false;OwnLog.Write("PFDM_HOME_V14 RESUMED");OwnLog.Write(mailbox.Session);OwnLog.Write(pointerId);
   }
   if(!downSubmitted&&!pressed&&!upSubmitted&&!wheelSubmitted&&!mailbox.CurrentEdgeFresh){
    if(!ExpireUnsubmitted(ref model))CancelGesture(ref model,"EDGE_STALE");return;
   }
   // A click-only transaction never moves the ray while held. Any real movement cancels.
   if(rendererTransaction&&(rendererReadback==null||!rendererReadback.OwnCurrent||!rendererReadback.UpdateHit(model))){CancelGesture(ref model,"RENDERER_HIT_CHANGED");return;}
   if(transactionActive&&pressed&&(mailbox.U!=pressU||mailbox.V!=pressV||Time.realtimeSinceStartup-pressedAt>.5f)){CancelGesture(ref model,"PRESS_MOVED_OR_LONG");return;}
   Vector3 viewport=new Vector3(.5f+.75f*(mailbox.U-.5f),.5f+.75f*((1f-mailbox.V)-.5f),1f);
   Ray ray=camera.ViewportPointToRay(viewport,Camera.MonoOrStereoscopicEye.Left);points[0]=ray.origin;points[1]=ray.origin+ray.direction*10f;
   model.position=ray.origin;model.orientation=Quaternion.LookRotation(ray.direction);model.maxRaycastDistance=10f;model.raycastPoints=points;renderedSequence=mailbox.Sequence;
   if(mailbox.Sequence<=completedWire){if(mailbox.Held){CancelGesture(ref model,"HELD_AFTER_COMPLETE");}return;}
   if(mailbox.Event=="back"||mailbox.Event=="home"){
    if(mailbox.Sequence<=completedWire)return;
    if(pressed||transactionActive||downSubmitted||upSubmitted||mailbox.Held)return;
    if(!mailbox.CurrentEdgeFresh){ExpireUnsubmitted(ref model);return;}
    try{RendererWheelDispatch.SendNavigationTarget(model,mailbox.Session,mailbox.Sequence,mailbox.EdgeSequence,mailbox.Event);}
    catch(Exception error){OwnLog.Write("PFDM_HOME_V14 NAV_DISCARDED");OwnLog.Write(error.ToString());}
    completedWire=mailbox.Sequence;completedEdge=mailbox.EdgeSequence;mailbox.CompleteWheel(mailbox.Sequence);stableFrames=0;stableHandler=null;return;
   }
   if(mailbox.Event=="wheel"){
    if(pressed||transactionActive||downSubmitted||upSubmitted||mailbox.Held){CancelGesture(ref model,"WHEEL_DURING_PRESS");return;}
    if(wheelSubmitted){if(mailbox.Sequence!=wheelWire||mailbox.EdgeSequence!=wheelEdge)CancelGesture(ref model,"WHEEL_MISMATCH");return;}
    if(mailbox.EdgeSequence<=completedEdge||mailbox.ScrollDelta120==0){CancelGesture(ref model,"WHEEL_OLD_OR_ZERO");return;}
    if(stableSequence!=mailbox.Sequence||stableFrames<2||!RaycasterEligible(stableRaycaster))return;
    GameObject handler=ScrollHandler(model);if(handler!=stableHandler||model.currentRaycast.gameObject!=stableHit||model.currentRaycast.module!=stableRaycaster)return;
    if(handler==null){
     try{
      if(!mailbox.CurrentEdgeFresh){if(!ExpireUnsubmitted(ref model))CancelGesture(ref model,"WHEEL_STALE");return;}
      if(RendererWheelDispatch.SendTarget(model,this,camera,mailbox.Session,mailbox.Sequence,mailbox.EdgeSequence,mailbox.ScrollDelta120)){
       completedWire=mailbox.Sequence;completedEdge=mailbox.EdgeSequence;mailbox.CompleteWheel(mailbox.Sequence);stableFrames=0;stableHandler=null;
      }else{ExpireUnsubmitted(ref model);}return;
     }catch(Exception error){OwnLog.Write("PFDM_HOME_V14 RENDERER_WHEEL_ERROR");OwnLog.Write(error.ToString());completedWire=mailbox.Sequence;completedEdge=mailbox.EdgeSequence;mailbox.CompleteWheel(mailbox.Sequence);stableFrames=0;stableHandler=null;}return;
    }
    // Resolve the pre-existing component BEFORE adding our observer. A disabled
    // or missing OEM component never becomes scrollable merely because of us.
    Behaviour original=handler.GetComponent(typeof(IScrollHandler)) as Behaviour;
    if(original==null||original is ScrollReadback||!original.isActiveAndEnabled){CancelGesture(ref model,"SCROLL_HANDLER_INACTIVE");return;}
    // The Home app grid pages horizontally; a vertical delta reaches it but never changes page.
    // Wheel down (negative) must go to the next page, which on this grid is a positive x.
    bool horizontal=original.GetType().Name=="PageScrollView";
    // Vertical Home lists (e.g. Settings) moved only a few pixels per wheel step: one step is ListWheelGain
    // times larger there (a power of two keeps the delivered delta exactly equal to the logged one).
    float gain=horizontal?1f:ListWheelGain;
    float unit=(float)mailbox.ScrollDelta120/120f;wheelMultiplier=module.trackedScrollDeltaMultiplier*gain;
    float effective=unit*wheelMultiplier;
    if(effective==0f||!(effective>-1000000f&&effective<1000000f)){CancelGesture(ref model,"WHEEL_DELTA_INVALID");return;}
    scrollReadback=handler.AddComponent(typeof(ScrollReadback)) as ScrollReadback;
    if(scrollReadback==null||!scrollReadback.Begin(original,this,pointerId,horizontal?-effective:effective,horizontal)||ScrollHandler(model)!=handler||!scrollReadback.OriginalValid){CancelGesture(ref model,"SCROLL_READBACK_BEGIN");return;}
    if(!mailbox.CurrentEdgeFresh){CloseScrollReadback();if(!ExpireUnsubmitted(ref model))CancelGesture(ref model,"WHEEL_STALE");return;}
    // Latch BEFORE the one-frame pulse. A missing ACK is never retried as input.
    wheelWire=mailbox.Sequence;wheelEdge=mailbox.EdgeSequence;wheelRaw=mailbox.ScrollDelta120;wheelTargetId=handler.GetInstanceID();wheelSubmitted=true;
    model.select=false;model.scrollDelta=horizontal?new Vector2(-unit,0f):new Vector2(0f,unit*gain);
    OwnLog.Write("PFDM_HOME_V14 SCROLL_SUBMITTED");OwnLog.Write(wheelWire);OwnLog.Write(wheelEdge);OwnLog.Write(wheelRaw);
   }else if(mailbox.Event=="down"){
    if(downSubmitted){if(mailbox.Sequence!=downWire||mailbox.EdgeSequence!=downEdge)CancelGesture(ref model,"DOWN_MISMATCH");return;}
    if(transactionActive||mailbox.EdgeSequence<=completedEdge||transactionCount>=100000){CancelGesture(ref model,"DOWN_OLD_OR_LIMIT");return;}
    if(stableSequence!=mailbox.Sequence||stableFrames<2)return;
    GameObject handler=ClickHandler(model);if(!handlerScanComplete||handler!=stableHandler||model.currentRaycast.gameObject!=stableHit||model.currentRaycast.module!=stableRaycaster)return;
    if(handler==null){
     try{rendererReadback=RendererInputReadback.TryBind(model,this,camera);}catch(Exception error){rendererRestoreProven=false;OwnLog.Write("PFDM_HOME_V14 RENDERER_BIND_ERROR");OwnLog.Write(error.GetType().FullName);CancelGesture(ref model,"RENDERER_BIND_ERROR");return;}
     if(!mailbox.CurrentEdgeFresh){
      bool restored=rendererReadback==null||CloseRendererReadback();
      if(!restored||!ExpireUnsubmitted(ref model))CancelGesture(ref model,"DOWN_STALE");return;
     }
     if(rendererReadback==null){if(!RejectUnappliedPair(model,model.currentRaycast.gameObject==null?"EMPTY":"NO_NORMAL_PRESS_HANDLER"))CancelGesture(ref model,"DOWN_NOT_REJECTED");return;}
     rendererTransaction=true;
    }
    if(!RaycasterEligible(stableRaycaster))return;
    pressView=camera.GetStereoViewMatrix(Camera.StereoscopicEye.Left);pressPosition=camera.transform.position;pressRaycaster=model.currentRaycast.module;pressPoseValid=true;
    if(rendererTransaction?!rendererReadback.ExpectDown():!readback.ExpectDown(pointerId,handler)){CancelGesture(ref model,"DOWN_NOT_EXPECTED");return;}
    pressHandler=handler;pressTargetId=rendererTransaction?rendererReadback.TargetId:handler.GetInstanceID();pressU=mailbox.U;pressV=mailbox.V;pressedAt=Time.realtimeSinceStartup;
    transactionActive=true;downSubmitted=true;downWire=mailbox.Sequence;downEdge=mailbox.EdgeSequence;pressed=true;model.select=true;
    OwnLog.Write(rendererTransaction?"PFDM_HOME_V14 OEM_INPUT_DOWN_SUBMITTED":"PFDM_HOME_V14 DOWN_SUBMITTED");OwnLog.Write(downWire);OwnLog.Write(pressTargetId);
   }else if(mailbox.Event=="up"){
    if(!downAcknowledged||!transactionActive||mailbox.EdgeSequence<=downEdge||(upSubmitted&&mailbox.Sequence!=upWire)){CancelGesture(ref model,"UP_MISMATCH");return;}
    if(!upSubmitted){
     if(!pressed||mailbox.U!=pressU||mailbox.V!=pressV||(rendererTransaction?(rendererReadback==null||!rendererReadback.Matches(model)):ClickHandler(model)!=pressHandler)||model.currentRaycast.module!=pressRaycaster||!RaycasterEligible(pressRaycaster)||(rendererTransaction?!rendererReadback.ExpectUp():!readback.ExpectUp())){CancelGesture(ref model,"UP_TARGET_CHANGED");return;}
     upSubmitted=true;upWire=mailbox.Sequence;upEdge=mailbox.EdgeSequence;pressed=false;model.select=false;OwnLog.Write("PFDM_HOME_V14 NORMAL_RELEASE_SUBMITTED");OwnLog.Write(upWire);
    }
   }else if(mailbox.Held!=pressed){CancelGesture(ref model,"HELD_MISMATCH");return;}
  }
  public bool TryGetUIModel(out TrackedDeviceModel model){if(module!=null&&registered)return module.GetTrackedDeviceModel(this,out model);model=default(TrackedDeviceModel);return false;}
  private void LateUpdate(){
   if(!armed)return;mailbox.Poll();
   if(wheelSubmitted&&!stopping){
    if(rendererWheel!=null){
     TrackedDeviceModel current;
     try{
      if(module==null||!module.GetTrackedDeviceModel(this,out current)){RequestStop();}
      else if(rendererWheel.Step(current,Eligible())){
       if(!rendererWheel.Queued||rendererWheel.ActionCount!=3||!rendererWheel.Restored||!mailbox.CompleteWheel(wheelWire)){RequestStop();}
       else{completedWire=wheelWire;completedEdge=wheelEdge;LogRendererWheelQueued();CloseRendererWheel();wheelSubmitted=false;stableFrames=0;stableHandler=null;}
      }else if(rendererWheel.Finished){RequestStop();}
     }catch(Exception error){OwnLog.Write("PFDM_HOME_V14 RENDERER_WHEEL_ERROR");OwnLog.Write(error.GetType().FullName);RequestStop();}
    }
    else if(scrollReadback==null||!scrollReadback.OriginalValid){RequestStop();}
    else if(scrollReadback.Accepted()){
     TrackedDeviceModel wheelModel;
     if(module!=null&&module.GetTrackedDeviceModel(this,out wheelModel)&&wheelModel.pointerId==pointerId&&!wheelModel.select&&wheelModel.scrollDelta.x==0f&&wheelModel.scrollDelta.y==0f){
      Vector2 actual=scrollReadback.Delivered;
      if(!mailbox.CompleteWheel(wheelWire)){RequestStop();}
      else{completedWire=wheelWire;completedEdge=wheelEdge;LogScrollApplied(actual);CloseScrollReadback();wheelSubmitted=false;stableFrames=0;stableHandler=null;}
     }
    }
   }
   if(!stopping&&downSubmitted&&!downAcknowledged&&(rendererTransaction?rendererReadback!=null&&rendererReadback.DownRead():readback.DownAccepted())){downAcknowledged=true;LogApplied(rendererTransaction?"OEM_PROVIDER_READ_DOWN":"DOWN_APPLIED",downWire,downEdge);if(!mailbox.AdvanceOriginalUp(downWire))RequestStop();}
   if(upSubmitted&&(rendererTransaction?rendererReadback!=null&&rendererReadback.UpRead():readback.UpAccepted())){
    LogApplied(rendererTransaction?"OEM_PROVIDER_READ_UP":"UP_APPLIED",upWire,upEdge);completedWire=upWire;completedEdge=upEdge;transactionCount++;
    if(!mailbox.CompleteOriginalPair(upWire)||(rendererTransaction?!CloseRendererReadback():!readback.ResetCompleted())){RequestStop();}else{rendererTransaction=false;transactionActive=false;downSubmitted=downAcknowledged=upSubmitted=false;pressHandler=null;pressRaycaster=null;pressPoseValid=false;stableFrames=0;stableHandler=null;OwnLog.Write("PFDM_HOME_V14 TRANSACTION_COMPLETE");OwnLog.Write(transactionCount);}
   }
   if(!Eligible()||!mailbox.Valid||Time.realtimeSinceStartup>=stopAt)RequestStop();
   TrackedDeviceModel model;
   if(registered&&module!=null&&module.GetTrackedDeviceModel(this,out model)){
    GameObject hit=model.currentRaycast.gameObject;GameObject handler=!stopping&&!paused&&Eligible()?(mailbox.Event=="wheel"?ScrollHandler(model):ClickHandler(model)):null;
    // A panel with another raycaster (e.g. an opened app folder) used to stop the whole session. Now it is only
    // logged once per raycaster and ignored: ClickHandler/ScrollHandler already deliver nothing to it.
    if(!stopping&&hit!=null&&!RaycasterEligible(model.currentRaycast.module))LogIneligibleRaycaster(model.currentRaycast.module);
    // Visible cursor where the ray meets a panel; kept in place while paused (the mouse is only resting).
    if(stopping)cursor.Release();
    else if(hit!=null&&RaycasterEligible(model.currentRaycast.module))cursor.Show(hit,model.currentRaycast.worldPosition);
    else if(!paused)cursor.Hide();
    if(!stopping&&!paused&&(mailbox.Event=="wheel"?(handler!=null||(hit!=null&&RaycasterEligible(model.currentRaycast.module))):handlerScanComplete)&&renderedSequence==mailbox.Sequence){
     if(stableHandler!=handler||stableHit!=hit||stableRaycaster!=model.currentRaycast.module||stableSequence!=renderedSequence){stableFrames=0;lastStableFrame=-1;}
     stableHandler=handler;stableHit=hit;stableRaycaster=model.currentRaycast.module;stableSequence=renderedSequence;
     if(Time.frameCount!=lastStableFrame){stableFrames++;lastStableFrame=Time.frameCount;}
    }else{stableFrames=0;stableHandler=null;lastStableFrame=-1;}
    if(paused&&!stopping&&!pauseNeutralConfirmed&&Time.frameCount>pauseFrame&&hit==null&&!model.select&&model.scrollDelta.x==0f&&model.scrollDelta.y==0f){
     EventSystem current=EventSystem.current;
     if(current!=null&&current.currentInputModule==module&&!current.IsPointerOverGameObject(pointerId)){pauseNeutralConfirmed=true;OwnLog.Write("PFDM_HOME_V14 PAUSED");OwnLog.Write(mailbox.Session);OwnLog.Write(pointerId);}
    }
    if(stopping&&neutralFrame>=0&&Time.frameCount>neutralFrame&&hit==null&&(!transactionActive||readback.ReleaseCleared())){
     OwnLog.Write("PFDM_HOME_V14 NEUTRAL_RAYCAST_NULL");readback.Unsubscribe();module.UnregisterInteractor(this);registered=false;unregisterFrame=Time.frameCount;
    }
   }
   if(unregisterFrame>=0&&Time.frameCount>=unregisterFrame+2){
    EventSystem es=EventSystem.current;
    if(module!=null&&module.isActiveAndEnabled&&es!=null&&es.currentInputModule==module&&pointerId>=0){bool exists=module.GetTrackedDeviceModel(this,out model),over=es.IsPointerOverGameObject(pointerId);OwnLog.Write("PFDM_HOME_V14 CLEANUP_MODEL_PRESENT");OwnLog.Write(exists);OwnLog.Write("PFDM_HOME_V14 CLEANUP_POINTER_OVER");OwnLog.Write(over);cleanupProven=!exists&&!over&&rendererRestoreProven;}
    armed=false;UnityEngine.Object.Destroy(gameObject);return;
   }
   if(Time.realtimeSinceStartup>=hardStopAt){OwnLog.Write("PFDM_HOME_V14 CLEANUP_UNPROVEN_HARD_EXPIRY");EmergencyUnregister();armed=false;UnityEngine.Object.Destroy(gameObject);}
  }
  private void LogApplied(string action,long wire,long edge){OwnLog.Write("PFDM_HOME_V14 "+action);OwnLog.Write(mailbox.Session);OwnLog.Write(wire);OwnLog.Write(edge);OwnLog.Write(pointerId);OwnLog.Write(pressTargetId);OwnLog.Write(Time.frameCount);}
  private void LogScrollApplied(Vector2 actual){OwnLog.Write("PFDM_HOME_V14 SCROLL_APPLIED");OwnLog.Write(mailbox.Session);OwnLog.Write(wheelWire);OwnLog.Write(wheelEdge);OwnLog.Write(pointerId);OwnLog.Write(wheelTargetId);OwnLog.Write(Time.frameCount);OwnLog.Write(wheelRaw);OwnLog.Write(actual.x);OwnLog.Write(actual.y);OwnLog.Write(wheelMultiplier);}
  private void LogRendererWheelQueued(){OwnLog.Write("PFDM_HOME_V14 OEM_WHEEL_PROVIDER_READ");OwnLog.Write(mailbox.Session);OwnLog.Write(wheelWire);OwnLog.Write(wheelEdge);OwnLog.Write(pointerId);OwnLog.Write(wheelTargetId);OwnLog.Write(Time.frameCount);OwnLog.Write(wheelRaw);OwnLog.Write(rendererWheel.ActionCount);OwnLog.Write(rendererWheel.StartY);OwnLog.Write(rendererWheel.EndY);}
  private void CloseRendererWheel(){
   if(rendererWheel==null)return;bool restored=false;try{restored=rendererWheel.Cancel();}catch(Exception error){OwnLog.Write("PFDM_HOME_V14 RENDERER_WHEEL_RESTORE_ERROR");OwnLog.Write(error.GetType().FullName);}rendererWheel=null;rendererRestoreProven=rendererRestoreProven&&restored;pressPoseValid=false;pressRaycaster=null;OwnLog.Write("PFDM_HOME_V14 RENDERER_WHEEL_RESTORED");OwnLog.Write(restored);
  }
  private bool CloseRendererReadback(){
   if(rendererReadback==null)return rendererRestoreProven;
   bool restored=false;try{restored=rendererReadback.Close();}catch(Exception error){OwnLog.Write("PFDM_HOME_V14 RENDERER_RESTORE_ERROR");OwnLog.Write(error.GetType().FullName);}rendererReadback=null;rendererRestoreProven=rendererRestoreProven&&restored;OwnLog.Write("PFDM_HOME_V14 RENDERER_PROVIDER_RESTORED");OwnLog.Write(restored);return restored;
  }
  private void CloseScrollReadback(){if(scrollReadback!=null){scrollReadback.Cancel();UnityEngine.Object.Destroy(scrollReadback);scrollReadback=null;}}
  private void CancelModel(ref TrackedDeviceModel model){if(!expiryLogged&&!downSubmitted&&!pressed&&!upSubmitted&&!wheelSubmitted&&mailbox!=null&&!mailbox.CurrentEdgeFresh){expiryLogged=true;OwnLog.Write("PFDM_HOME_V14 EDGE_EXPIRED_BEFORE_OR_DURING_DISPATCH");OwnLog.Write(downSubmitted);OwnLog.Write(stableFrames);}if(pressed)OwnLog.Write("PFDM_HOME_V14 CANCEL_RELEASE_SUBMITTED");pressed=false;model.select=false;model.raycastPoints=empty;if(neutralFrame<0)neutralFrame=Time.frameCount;RequestStop();}
  // A cancelled gesture used to stop the whole mouse session (e.g. the Control Center opening over the pressed
  // icon). Now only the gesture ends: the press is released over no target (no click), the retained originals are
  // consumed and the session goes on. The host discards the gesture when its receipt is missing (0.65 s).
  // Session-level failures, a mailbox that refuses the abandon and an unproven OEM restore still stop the session.
  private void CancelGesture(ref TrackedDeviceModel model,string reason){
   if(!armed||stopping||!Eligible()||mailbox==null||!mailbox.Valid||mailbox.Terminal||Time.realtimeSinceStartup>=stopAt||mailbox.Event=="stop"){CancelModel(ref model);return;}
   bool wasPressed=pressed;
   pressed=false;model.select=false;model.scrollDelta=new Vector2(0,0);model.raycastPoints=empty;
   CloseScrollReadback();bool restored=CloseRendererReadback();CloseRendererWheel();
   long lastWire,lastEdge;
   if(!restored||!rendererRestoreProven||!mailbox.AbandonActive(out lastWire,out lastEdge)){CancelModel(ref model);return;}
   readback.Abandon();
   if(lastWire>completedWire)completedWire=lastWire;if(lastEdge>completedEdge)completedEdge=lastEdge;
   rendererTransaction=false;transactionActive=false;downSubmitted=downAcknowledged=upSubmitted=wheelSubmitted=false;
   pressHandler=null;pressRaycaster=null;pressPoseValid=false;SetPauseModel(ref model);
   OwnLog.Write("PFDM_HOME_V14 GESTURE_CANCELLED");OwnLog.Write(mailbox.Session);OwnLog.Write(lastWire);OwnLog.Write(lastEdge);OwnLog.Write(reason);OwnLog.Write(wasPressed);OwnLog.Write(Time.frameCount);
  }
  private void RequestStop(){if(!stopping){float deadline=Time.realtimeSinceStartup+3f;if(deadline<hardStopAt)hardStopAt=deadline;OwnLog.Write("PFDM_HOME_V14 STOP_REQUESTED");}stopping=true;CloseScrollReadback();CloseRendererReadback();CloseRendererWheel();}
  public void StopOwned(){RequestStop();}
  private readonly CursorVisual cursor=new CursorVisual();
  private void EmergencyUnregister(){cursor.Release();CloseScrollReadback();CloseRendererReadback();CloseRendererWheel();readback.Unsubscribe();if(registered&&module!=null){module.UnregisterInteractor(this);registered=false;}}
  // With the Home "Connect the Controller" alert open the widget went silent for minutes; log whether Unity disabled us.
  private void OnDisable(){OwnLog.Write("PFDM_HOME_V14 DISABLED");OwnLog.Write(Time.frameCount);EmergencyUnregister();}
  private void OnDestroy(){EmergencyUnregister();OwnLog.Write("PFDM_HOME_V14 DESTROYED");OwnLog.Write(cleanupProven);PassiveBootstrapV2.SessionEnded(this,mailbox==null?null:mailbox.Session,cleanupProven);}
  public static bool DescendsFrom(GameObject child,GameObject root){if(child==null||root==null)return false;Transform t=child.transform;for(int n=0;n<24&&t!=null;n++){if(t.gameObject==root)return true;t=t.parent;}return false;}
 }
}
