using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.XR.Interaction.Toolkit.UI;
namespace Pdfm.Pointer.Ead06388 {
 public sealed class PressReadback {
  private XRUIInputModule module; private IUIInteractor owner; private GameObject target;
  private PointerEventData downData,upData;
  private int pointerId,downFrame,upFrame,downCount,upCount;
  private bool subscribed,expectDown,expectUp,downAccepted,upAccepted;
  public bool Subscribe(XRUIInputModule current,IUIInteractor own) {
   if(subscribed||current==null||own==null)return false;
   module=current;owner=own;module.pointerDown+=OnDown;module.pointerUp+=OnUp;subscribed=true;return true;
  }
  public bool ExpectDown(int id,GameObject handler) {
   if(!subscribed||target!=null||expectDown||downAccepted||id<0||handler==null)return false;
   target=handler;pointerId=id;expectDown=true;return true;
  }
  public bool ExpectUp(){if(!subscribed||!downAccepted||expectUp||upAccepted)return false;expectUp=true;return true;}
  private bool Own(PointerEventData data){TrackedDeviceEventData tracked=data as TrackedDeviceEventData;return tracked!=null&&tracked.pointerId==pointerId&&tracked.interactor==owner;}
  private void OnDown(GameObject hit,PointerEventData data){if(!expectDown||!Own(data)||!MailboxHoverInteractor.DescendsFrom(hit,target))return;downData=data;downFrame=Time.frameCount;downCount++;}
  private void OnUp(GameObject pressed,PointerEventData data){if(!Own(data)||pressed!=target)return;upData=data;upFrame=Time.frameCount;upCount++;}
  public bool DownAccepted(){
   if(!expectDown||downCount!=1||Time.frameCount<=downFrame||!Own(downData)||module==null||target==null)return false;
   TrackedDeviceModel model;
   if(downData.pointerPress!=target||!downData.eligibleForClick||!MailboxHoverInteractor.DescendsFrom(downData.rawPointerPress,target)||!MailboxHoverInteractor.DescendsFrom(downData.pointerCurrentRaycast.gameObject,target)||!module.GetTrackedDeviceModel(owner,out model)||model.pointerId!=pointerId||!model.select||!MailboxHoverInteractor.DescendsFrom(model.currentRaycast.gameObject,target))return false;
   downAccepted=true;expectDown=false;return true;
  }
  public bool ReleaseCleared(){
   PointerEventData data=upData==null?downData:upData;
   if(module==null||!Own(data)||Time.frameCount<=(upData==null?downFrame:upFrame))return false;
   TrackedDeviceModel model;return data.pointerPress==null&&data.rawPointerPress==null&&!data.eligibleForClick&&module.GetTrackedDeviceModel(owner,out model)&&model.pointerId==pointerId&&!model.select;
  }
  public bool UpAccepted(){if(!expectUp||upCount!=1||!ReleaseCleared())return false;upAccepted=true;expectUp=false;return true;}
  public bool ResetCompleted(){
   if(!upAccepted)return false;
   target=null;downData=null;upData=null;downCount=upCount=0;expectDown=expectUp=downAccepted=upAccepted=false;return true;
  }
  public void Abandon(){target=null;downData=null;upData=null;downCount=upCount=0;expectDown=expectUp=downAccepted=upAccepted=false;}
  public void Unsubscribe(){if(subscribed&&module!=null){module.pointerDown-=OnDown;module.pointerUp-=OnUp;}subscribed=false;expectDown=expectUp=false;downData=upData=null;owner=null;target=null;module=null;}
 }
}
