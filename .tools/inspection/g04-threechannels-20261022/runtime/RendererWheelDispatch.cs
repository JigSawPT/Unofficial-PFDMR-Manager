using System;using System.Reflection;using UnityEngine;using UnityEngine.EventSystems;using UnityEngine.XR.Interaction.Toolkit.UI;using YVR.AppRenderer;
namespace Pdfm.Pointer.Ead06388 {
// Original wheel edge via native thumb simulator; native getter/state receipt is not Android APPLIED.
public sealed class RendererWheelDispatch {
 public static bool SendTarget(TrackedDeviceModel model,IUIInteractor own,Camera camera,string session,long wire,long edge,int raw){
  GameObject hit=model.currentRaycast.gameObject;if(hit==null||raw==0)return false;
  UnityEngine.Object[] list=UnityEngine.Object.FindObjectsOfType(typeof(AppRenderer),false);
  AppRenderer found=null;int count=0;
  foreach(UnityEngine.Object item in list){AppRenderer r=item as AppRenderer;if(r==null||!r.isActiveAndEnabled||r.inputDataProvider==null)continue;
   FieldInfo field=r.inputDataProvider.GetType().GetField("targetGO",BindingFlags.NonPublic|BindingFlags.Instance);
   if(field!=null&&System.Object.ReferenceEquals(field.GetValue(r.inputDataProvider),hit)){found=r;count++;}}
  if(count!=1||found.appPanel==null||!found.appPanel.isValid||found.rendererSDK==null)return false;
  Vector3 pos=model.currentRaycast.worldPosition;found.appPanel.ConvertWorldPos2AppPos(ref pos);
  int width=found.rendererSDK.appWidth,height=found.rendererSDK.appHeight,display=(int)found.GetType().GetProperty("displayIndex",BindingFlags.Public|BindingFlags.Instance).GetValue(found,null);
  int x=(int)pos.x,y=(int)pos.y,end=y+(raw>0?250:-250);if(end<4)end=4;if(end>=height-4)end=height-5;
  if(display<0||x<0||y<0||x>=width||y>=height||y==end)return false;
  string msg=String.Concat("PFDM_TARGET1|",session);
  msg=String.Concat(msg,"|");msg=String.Concat(msg,wire.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,edge.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,model.pointerId.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,hit.GetInstanceID().ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,Time.frameCount.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,raw.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,display.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,x.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,y.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,end.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,width.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,height.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,found.targetPackage);
  HomeTcpInputReader.Current.Send(msg);return true;
 }
 public static void SendNavigationTarget(TrackedDeviceModel model,string session,long wire,long edge,string action){
  GameObject hit=model.currentRaycast.gameObject;int display=2,width=7104,height=3840,x=0,y=0,end=1,raw=action=="back"?4:3;
  string package="com.yvr.spatialhome";int target=hit==null?0:hit.GetInstanceID();
  if(action=="back"&&hit!=null){
   UnityEngine.Object[] list=UnityEngine.Object.FindObjectsOfType(typeof(AppRenderer),false);AppRenderer found=null;int matches=0;
   foreach(UnityEngine.Object item in list){AppRenderer r=item as AppRenderer;if(r==null||!r.isActiveAndEnabled||r.inputDataProvider==null)continue;
    FieldInfo field=r.inputDataProvider.GetType().GetField("targetGO",BindingFlags.NonPublic|BindingFlags.Instance);
    if(field!=null&&System.Object.ReferenceEquals(field.GetValue(r.inputDataProvider),hit)){found=r;matches++;}}
   if(matches>1)return;
   if(found!=null){display=(int)found.GetType().GetProperty("displayIndex",BindingFlags.Public|BindingFlags.Instance).GetValue(found,null);width=found.rendererSDK.appWidth;height=found.rendererSDK.appHeight;package=found.targetPackage;}
  }
  string msg=String.Concat("PFDM_NAVTARGET1|",session);
  msg=String.Concat(msg,"|");msg=String.Concat(msg,wire.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,edge.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,model.pointerId.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,target.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,Time.frameCount.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,raw.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,display.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,x.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,y.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,end.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,width.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,height.ToString());
  msg=String.Concat(msg,"|");msg=String.Concat(msg,package);
  HomeTcpInputReader.Current.Send(msg);
 }
 private AppRenderer renderer;private AppRendererSDKAdapter sdk;private AppPanelBase panel;private AppRendererInputDataProvider original;private PrimaryProvider owned;private Vector3 localStart,localEnd,localCurrent;private float movedAt;
 private string package;private GameObject hit;private BaseRaycaster raycaster;private Camera camera;private int pointer,width,height,lastFrame,state,mask;private bool left,closed;
 public bool Finished{get{return closed;}}
 private float x,y,endY,expires,holdDeadline;public int ActionCount{get;private set;}public bool Queued{get;private set;}public bool Restored{get;private set;}
 public int TargetId{get{return hit==null?0:hit.GetInstanceID();}}public float StartY{get{return y;}}public float EndY{get{return endY;}}
 public static RendererWheelDispatch TryBind(TrackedDeviceModel model,IUIInteractor own,Camera camera,int raw,float originalDeadline){
  GameObject hit=model.currentRaycast.gameObject;BaseRaycaster ray=model.currentRaycast.module;
  if(own==null||camera==null||hit==null||!hit.activeInHierarchy||!(ray is TrackedDeviceGraphicRaycaster)||!ray.isActiveAndEnabled||ray.eventCamera!=camera||model.select||raw==0||raw < -600||raw>600||!(originalDeadline>Time.realtimeSinceStartup&&originalDeadline-Time.realtimeSinceStartup<=MailboxV11.MaxAgeMs/1000f))return null;
  UnityEngine.Object[] list=UnityEngine.Object.FindObjectsOfType(typeof(AppRenderer),false);if(list.Length>32)return null;
  AppRenderer found=null;AppRendererInputDataProvider prior=null;int matches=0;
  for(int i=0;i<list.Length;i++){
   AppRenderer r=list[i]as AppRenderer;if(r==null||!r.isActiveAndEnabled||(r.targetPackage==null||r.targetPackage.Length==0))continue;
   AppRendererInputDataProvider old=r.inputDataProvider;if(old==null||old.GetType().FullName!="YVR.SpatialHome.AndroidApp.AppRendererInteractionInputDataProvider")continue;
   FieldInfo target=old.GetType().GetField("targetGO",BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.DeclaredOnly);
   if(target==null||!System.Object.ReferenceEquals(target.GetValue(old),hit))continue;found=r;prior=old;matches++;
  }
  if(matches!=1||found.rendererSDK==null||found.appPanel==null||!found.appPanel.isValid)return null;
  AppRendererSDKAdapter sdk=found.rendererSDK;int w=sdk.appWidth,h=sdk.appHeight;if(w<64||h<64||w>16384||h>16384)return null;
  Vector3 world=model.currentRaycast.worldPosition;found.appPanel.ConvertWorldPos2AppPos(ref world);
  float delta=(float)raw*.4f;float magnitude=delta<0?-delta:delta;if(magnitude<150f)magnitude=150f;if(magnitude>300f)magnitude=300f;delta=raw<0?-magnitude:magnitude;
  float end=world.y+delta;
  if(!(world.x>=4f&&world.x<w-4f&&world.y>=4f&&world.y<h-4f&&end>=4f&&end<h-4f))return null;
  Vector3 origin=new Vector3(0,0,0),axisX=new Vector3(1,0,0),axisY=new Vector3(0,1,0);
  found.appPanel.ConvertLocalPos2AppPos(ref origin);found.appPanel.ConvertLocalPos2AppPos(ref axisX);found.appPanel.ConvertLocalPos2AppPos(ref axisY);
  float a=axisX.x-origin.x,b=axisY.x-origin.x,c=axisX.y-origin.y,d=axisY.y-origin.y,det=a*d-b*c;
  if(!(det>0.000001f||det< -0.000001f))return null;
  float dx=world.x-origin.x,dy=world.y-origin.y;
  Vector3 start=new Vector3((d*dx-b*dy)/det,(-c*dx+a*dy)/det,0);
  Vector3 finish=new Vector3((d*dx-b*(dy+delta))/det,(-c*dx+a*(dy+delta))/det,0);
  Vector3 check=start,checkEnd=finish;found.appPanel.ConvertLocalPos2AppPos(ref check);found.appPanel.ConvertLocalPos2AppPos(ref checkEnd);
  if(!Near(check.x,world.x)||!Near(check.y,world.y)||!Near(checkEnd.x,world.x)||!Near(checkEnd.y,end))return null;
  RendererWheelDispatch r0=new RendererWheelDispatch();r0.renderer=found;r0.package=found.targetPackage;r0.sdk=sdk;r0.panel=found.appPanel;r0.original=prior;r0.owned=new PrimaryProvider(r0);r0.hit=hit;r0.raycaster=ray;r0.camera=camera;r0.pointer=model.pointerId;r0.width=w;r0.height=h;
  r0.localStart=start;r0.localEnd=finish;r0.localCurrent=start;r0.x=world.x;r0.y=world.y;r0.endY=end;r0.expires=originalDeadline;
  r0.owned.overrideControllerType=prior.overrideControllerType;r0.owned.simulateTouchMovingSpeed=prior.simulateTouchMovingSpeed;
  return r0;
 }
 private static bool Near(float a,float b){float d=a-b;return d>=-.25f&&d<=.25f;}
 private bool TargetCurrent(){return renderer!=null&&renderer.isActiveAndEnabled&&renderer.targetPackage==package&&hit!=null&&hit.activeInHierarchy&&camera!=null&&camera.isActiveAndEnabled&&raycaster!=null&&raycaster.isActiveAndEnabled&&raycaster.eventCamera==camera&&System.Object.ReferenceEquals(renderer.rendererSDK,sdk)&&System.Object.ReferenceEquals(renderer.appPanel,panel)&&panel.isValid&&sdk.appWidth==width&&sdk.appHeight==height;}
 // Queued is retained for caller ABI only; true means OEM provider/state cycle read,
 // NOT SDK dispatch confirmation. Caller must emit OEM_WHEEL_PROVIDER_READ.
 public bool Begin(TrackedDeviceModel model,bool eligible){
  if(closed||state!=0||!eligible||!TargetCurrent()||model.select||model.pointerId!=pointer||model.currentRaycast.gameObject!=hit||model.currentRaycast.module!=raycaster||!System.Object.ReferenceEquals(renderer.inputDataProvider,original)||Time.realtimeSinceStartup>=expires)return false;
  try{renderer.SetInputDataProvider(owned);if(!System.Object.ReferenceEquals(renderer.inputDataProvider,owned)){Cancel();return false;}
   state=1;holdDeadline=Time.realtimeSinceStartup+.5f;lastFrame=Time.frameCount;return true;
  }catch{Cancel();throw;}
 }
 public bool Step(TrackedDeviceModel model,bool eligible){
  if(closed)return Queued;if(state<1)return false;
  if(!eligible||!TargetCurrent()||!System.Object.ReferenceEquals(renderer.inputDataProvider,owned)||model.select||model.pointerId!=pointer||model.currentRaycast.gameObject!=hit||model.currentRaycast.module!=raycaster||Time.realtimeSinceStartup>=holdDeadline){Cancel();return false;}
  if(Time.frameCount<=lastFrame)return false;lastFrame=Time.frameCount;
  if(state==1&&owned.DownFrame>=0&&Time.frameCount>owned.DownFrame){state=2;movedAt=Time.realtimeSinceStartup;ActionCount=1;}
  if(state==2){float t=(Time.realtimeSinceStartup-movedAt)/.15f;if(t>1f)t=1f;if(t<0f){Cancel();return false;}
   localCurrent=new Vector3(localStart.x+(localEnd.x-localStart.x)*t,localStart.y+(localEnd.y-localStart.y)*t,0);
   if(t>=1f&&owned.EndpointFrame>=0&&Time.frameCount>owned.EndpointFrame){ActionCount=2;state=3;}
  }
  if(state==3&&owned.UpFrame>=0&&Time.frameCount>owned.UpFrame){ActionCount=3;Restored=Restore();closed=true;Queued=Restored;return Queued;}
  return false;
 }
 private bool Own(){return !closed&&renderer!=null&&System.Object.ReferenceEquals(renderer.inputDataProvider,owned);}
 private bool Restore(){if(renderer!=null&&System.Object.ReferenceEquals(renderer.inputDataProvider,owned)){renderer.SetInputDataProvider(original);return System.Object.ReferenceEquals(renderer.inputDataProvider,original);}return false;}
 public bool Cancel(){if(closed)return Restored;
  // No manual SDK dispatch. If a native DOWN was read without UP, restoring
  // ownership is not evidence that Android released it: fail cleanup explicitly.
  bool released=owned.DownFrame<0||owned.UpFrame>=0;
  try{Restored=Restore()&&released;}finally{closed=true;}return Restored;
 }
 private sealed class PrimaryProvider:AppRendererInputDataProvider {
  readonly RendererWheelDispatch lease;public int DownFrame=-1,UpFrame=-1,EndpointFrame=-1;
  public PrimaryProvider(RendererWheelDispatch value){lease=value;}
  public override bool GetButton(){return lease.Own()&&(lease.state==1||lease.state==2);}
  public override bool GetButtonDown(){if(!lease.Own()||lease.state!=1)return false;if(DownFrame<0)DownFrame=Time.frameCount;return DownFrame==Time.frameCount;}
  public override bool GetButtonUp(){if(!lease.Own()||lease.state!=3)return false;if(UpFrame<0)UpFrame=Time.frameCount;return UpFrame==Time.frameCount;}
  public override bool GetBackButton(){return false;}public override bool IsThumbStickShaking(){return false;}
  public override bool IsHittingRendererWindow(){return lease.Own();}public override bool IsUsingLocalPosition(){return true;}
  public override Vector3 GetHittingWorldPosition(){return default(Vector3);}
  public override Vector3 GetHittingLocalPosition(){if(lease.Own()&&lease.state==2&&Near(lease.localCurrent.x,lease.localEnd.x)&&Near(lease.localCurrent.y,lease.localEnd.y)&&Time.realtimeSinceStartup-lease.movedAt>=.15f&&EndpointFrame<0)EndpointFrame=Time.frameCount;return lease.localCurrent;}
  public override Vector3 GetSimulateTouchPosition(Vector3 p){return p;}public override void ReportKeyAction(Action<int,int> callback){}
 }
}
}
