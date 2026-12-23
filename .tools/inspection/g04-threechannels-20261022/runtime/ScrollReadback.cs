using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.XR.Interaction.Toolkit.UI;
namespace Pdfm.Pointer.Ead06388 {
 // Attached only AFTER an active OEM IScrollHandler has resolved on this exact GO.
 // No handler is invoked or forwarded by this component. Its only entry is the
 // normal ExecuteHierarchy<IScrollHandler> dispatch from UIInputModule.
 public sealed class ScrollReadback:MonoBehaviour,IScrollHandler {
  private Behaviour original;private IUIInteractor owner;private int pointer,count,receivedFrame=-1;
  private float expected;private Vector2 delivered;private bool waiting,horizontal;
  public bool OriginalValid {get{return original!=null&&original!=this&&original.gameObject==gameObject&&original.isActiveAndEnabled&&gameObject.activeInHierarchy;}}
  public Vector2 Delivered {get{return delivered;}}
  // horizontalAxis: the Home app grid (PageScrollView) pages horizontally, so its wheel delta is sent on x.
  public bool Begin(Behaviour existing,IUIInteractor own,int id,float effectiveY,bool horizontalAxis=false){
   if(waiting||existing==null||existing==this||!(existing is IScrollHandler)||existing.gameObject!=gameObject||own==null||id<0||effectiveY==0f||!(effectiveY>-1000000f&&effectiveY<1000000f))return false;
   original=existing;owner=own;pointer=id;expected=effectiveY;horizontal=horizontalAxis;
   if(!OriginalValid)return false;waiting=true;return true;
  }
  public void OnScroll(PointerEventData data){
   if(!waiting||!OriginalValid)return;
   TrackedDeviceEventData tracked=data as TrackedDeviceEventData;
   if(tracked==null||tracked.pointerId!=pointer||tracked.interactor!=owner)return;
   Vector2 delta=data.scrollDelta;
   if(horizontal?(delta.y!=0f||delta.x!=expected):(delta.x!=0f||delta.y!=expected))return;
   count++;delivered=delta;receivedFrame=Time.frameCount;
  }
  public bool Accepted(){return waiting&&OriginalValid&&count==1&&receivedFrame>=0&&Time.frameCount>receivedFrame;}
  public void Cancel(){waiting=false;owner=null;original=null;enabled=false;}
  private void OnDisable(){waiting=false;owner=null;original=null;}
  private void OnDestroy(){waiting=false;owner=null;original=null;}
 }
}
