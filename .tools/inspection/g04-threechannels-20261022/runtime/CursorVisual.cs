using System;
using UnityEngine;
using UnityEngine.UI;
namespace Pdfm.Pointer.Ead06388 {
 // A dot where the PC mouse ray meets a Home panel. Without it the headset shows no cursor at all (only the hover
 // highlight), so clicks would be blind. A Canvas of our own was never drawn by the Home (not even 10x larger), so
 // the dot lives inside the canvas of the panel that was hit, as its last child (drawn on top, same pipeline as the
 // icons). raycastTarget=false: it never receives or blocks UI rays. Any Unity error disables the cursor for the rest
 // of the session and leaves the mouse working.
 public sealed class CursorVisual {
  private GameObject root; private RectTransform rootRect; private Transform canvasTransform; private bool failed; private int traces;
  public void Show(GameObject hit,Vector3 point){
   if(failed||hit==null)return;
   try{
    Transform canvas=CanvasOf(hit.transform);if(canvas==null){Hide();return;}
    if(root==null)Create(hit.layer);
    if(canvas!=canvasTransform){
     canvasTransform=canvas;rootRect.SetParent(canvas,false);root.layer=hit.layer;
     // Size from the canvas itself: about 2.5% of its height (1.2% gave ~3 px in the 1280 px capture) (same apparent size on large and small panels).
     RectTransform canvasRect=canvas as RectTransform;float size=canvasRect==null?12f:Math.Max(4f,canvasRect.rect.height*0.025f);
     rootRect.sizeDelta=new Vector2(size,size);
    }
    rootRect.SetAsLastSibling();rootRect.position=point;
    if(!root.activeSelf)root.SetActive(true);
    if(traces<3){traces++;OwnLog.Write("PFDM_HOME_V14 CURSOR_TRACE");OwnLog.Write(canvas.name);OwnLog.Write(rootRect.sizeDelta.x);OwnLog.Write(root.activeInHierarchy);}
   }catch(Exception error){Fail(error);}
  }
  public void Hide(){if(failed||root==null)return;try{if(root.activeSelf)root.SetActive(false);}catch(Exception error){Fail(error);}}
  public void Release(){if(root==null)return;try{UnityEngine.Object.Destroy(root);}catch(Exception){}root=null;rootRect=null;canvasTransform=null;}
  private static Transform CanvasOf(Transform t){
   for(int n=0;n<24&&t!=null;n++){if(t.gameObject.GetComponent(typeof(Canvas))!=null)return t;t=t.parent;}
   return null;
  }
  private void Create(int layer){
   // White dot with a dark ring: the ring is the parent image, the dot a smaller child centred on it.
   root=new GameObject("PFDM_PC_CURSOR");root.layer=layer;
   Image ring=root.AddComponent(typeof(Image)) as Image;ring.raycastTarget=false;ring.color=new Color(0f,0f,0f,0.85f);
   rootRect=root.transform as RectTransform;
   GameObject dot=new GameObject("PFDM_PC_CURSOR_DOT");dot.layer=layer;
   Image fill=dot.AddComponent(typeof(Image)) as Image;fill.raycastTarget=false;fill.color=new Color(1f,1f,1f,1f);
   RectTransform dotRect=dot.transform as RectTransform;dotRect.SetParent(rootRect,false);
   dotRect.anchorMin=new Vector2(0.2f,0.2f);dotRect.anchorMax=new Vector2(0.8f,0.8f);dotRect.sizeDelta=new Vector2(0f,0f);
   OwnLog.Write("PFDM_HOME_V14 CURSOR_CREATED");
  }
  private void Fail(Exception error){failed=true;OwnLog.Write("PFDM_HOME_V14 CURSOR_DISABLED");OwnLog.Write(error.GetType().FullName);Release();}
 }
}
