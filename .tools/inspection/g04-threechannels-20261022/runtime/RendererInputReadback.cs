using System;using System.Reflection;using UnityEngine;using UnityEngine.EventSystems;using UnityEngine.XR.Interaction.Toolkit.UI;using YVR.AppRenderer;
namespace Pdfm.Pointer.Ead06388 {
// Direct provider follows the actual original DOWN/UP pair. Readback means native getter read, NEVER InjectMotionEvent applied.
public sealed class RendererInputReadback {
 private AppRenderer renderer;private AppRendererSDKAdapter sdk;private AppPanelBase panel;private AppRendererInputDataProvider original;private ObservedRendererProvider proxy;
 private string package;private Vector3 world;private bool held;private GameObject hit;private int pointer,downAfter,upAfter;private bool closed,downExpected,upExpected;
 public static RendererInputReadback TryBind(TrackedDeviceModel model,IUIInteractor own,Camera camera){
  GameObject hit=model.currentRaycast.gameObject;BaseRaycaster ray=model.currentRaycast.module;
  if(own==null||camera==null||hit==null||!hit.activeInHierarchy||!(ray is TrackedDeviceGraphicRaycaster)||!ray.isActiveAndEnabled||ray.eventCamera!=camera)return null;
  UnityEngine.Object[] list=UnityEngine.Object.FindObjectsOfType(typeof(AppRenderer),false);if(list.Length>32)return null;
  AppRenderer selected=null;AppRendererInputDataProvider prior=null;int matches=0;
  for(int i=0;i<list.Length;i++){
   AppRenderer r=list[i]as AppRenderer;if(r==null||!r.isActiveAndEnabled||(r.targetPackage==null||r.targetPackage.Length==0))continue;
   AppRendererInputDataProvider p=r.inputDataProvider;if(p==null||p.GetType().FullName!="YVR.SpatialHome.AndroidApp.AppRendererInteractionInputDataProvider")continue;
   Type t=p.GetType();FieldInfo target=t.GetField("targetGO",BindingFlags.Instance|BindingFlags.NonPublic|BindingFlags.DeclaredOnly);
   if(target==null||!System.Object.ReferenceEquals(target.GetValue(p),hit))continue;
   selected=r;prior=p;matches++;
  }
  if(matches!=1||selected.rendererSDK==null||selected.appPanel==null||!selected.appPanel.isValid)return null;
  RendererInputReadback result=new RendererInputReadback();result.renderer=selected;result.package=selected.targetPackage;result.sdk=selected.rendererSDK;result.panel=selected.appPanel;result.original=prior;result.world=model.currentRaycast.worldPosition;result.hit=hit;result.pointer=model.pointerId;
  result.proxy=new ObservedRendererProvider(prior,result);try{selected.SetInputDataProvider(result.proxy);}catch{result.Close();throw;}
  if(!System.Object.ReferenceEquals(selected.inputDataProvider,result.proxy)){result.Close();return null;}return result;
 }
 public bool OwnCurrent {get{return !closed&&renderer!=null&&renderer.isActiveAndEnabled&&renderer.targetPackage==package&&hit!=null&&hit.activeInHierarchy&&System.Object.ReferenceEquals(renderer.inputDataProvider,proxy);}}
 public bool NativeOwnerMatches(){return OwnCurrent;} // Compatibility only: no claim that OEM NativeInputData selected us.
 public bool UpdateHit(TrackedDeviceModel model){if(!Matches(model))return false;world=model.currentRaycast.worldPosition;return true;}
 public bool Matches(TrackedDeviceModel model){return OwnCurrent&&model.pointerId==pointer&&model.currentRaycast.gameObject==hit;}
 public int TargetId{get{return hit==null?0:hit.GetInstanceID();}}
 public bool ExpectDown(){if(!OwnCurrent||downExpected||upExpected)return false;downAfter=Time.frameCount;downExpected=true;held=true;return true;}
 public bool DownRead(){return downExpected&&OwnCurrent&&proxy.DownTrueFrame>=downAfter&&proxy.DownTrueFrame>=0&&Time.frameCount>proxy.DownTrueFrame;}
 public bool ExpectUp(){if(upExpected||!DownRead())return false;upAfter=Time.frameCount;upExpected=true;held=false;return true;}
 public bool UpRead(){return upExpected&&OwnCurrent&&proxy.UpTrueFrame>=upAfter&&proxy.UpTrueFrame>=0&&Time.frameCount>proxy.UpTrueFrame;}
 public bool Close(){
  if(closed)return false;closed=true;bool released=proxy.DownTrueFrame<0||proxy.UpTrueFrame>=0,restored=false;
  if(renderer==null||!System.Object.ReferenceEquals(renderer.inputDataProvider,proxy))return false;
  try{if(!released&&System.Object.ReferenceEquals(renderer.rendererSDK,sdk)&&System.Object.ReferenceEquals(renderer.appPanel,panel)&&panel.isValid){Vector3 point=world;panel.ConvertWorldPos2AppPos(ref point);bool left=(int)original.overrideControllerType==1;sdk.InjectMotionEvent(point.x,point.y,0f,0f,left?64:128,3,left);released=true;}}
  finally{renderer.SetInputDataProvider(original);restored=System.Object.ReferenceEquals(renderer.inputDataProvider,original);}
  return released&&restored;
 }
 // No manual invocation of GetButtonDown/Up is made by this observer.
 // Actual original edges drive this provider. These getters are never invoked manually for ACK.
 private sealed class ObservedRendererProvider:AppRendererInputDataProvider {
  private readonly RendererInputReadback lease;public int DownTrueFrame=-1,UpTrueFrame=-1;
  public ObservedRendererProvider(AppRendererInputDataProvider old,RendererInputReadback owner){lease=owner;simulateTouchMovingSpeed=old.simulateTouchMovingSpeed;overrideControllerType=old.overrideControllerType;}
  public override bool GetButton(){return lease.OwnCurrent&&lease.held;}
  public override bool GetButtonDown(){if(!lease.OwnCurrent||!lease.downExpected||lease.upExpected)return false;int f=Time.frameCount;if(DownTrueFrame<0)DownTrueFrame=f;return f==DownTrueFrame;}
  public override bool GetButtonUp(){if(!lease.OwnCurrent||!lease.upExpected)return false;int f=Time.frameCount;if(UpTrueFrame<0)UpTrueFrame=f;return f==UpTrueFrame;}
  public override bool GetBackButton(){return false;}public override bool IsThumbStickShaking(){return false;}
  public override bool IsHittingRendererWindow(){return lease.OwnCurrent;}public override bool IsUsingLocalPosition(){return false;}
  public override Vector3 GetHittingWorldPosition(){return lease.world;}public override Vector3 GetHittingLocalPosition(){return default(Vector3);}
  public override Vector3 GetSimulateTouchPosition(Vector3 p){return p;}public override void ReportKeyAction(Action<int,int> action){}
 }
}
}
