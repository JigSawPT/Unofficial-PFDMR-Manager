using System; using System.Reflection; [assembly: AssemblyVersion("0.0.0.0")]
namespace UnityEngine.XR.Interaction.Toolkit.UI { public interface IUIInteractor {void UpdateUIModel(ref TrackedDeviceModel model);bool TryGetUIModel(out TrackedDeviceModel model);}
public class TrackedDeviceGraphicRaycaster : UnityEngine.EventSystems.BaseRaycaster {public override UnityEngine.Camera eventCamera {get{throw new NotSupportedException();}}} public struct TrackedDeviceModel {
public int pointerId {get{throw new NotSupportedException();}}
public bool select {get{throw new NotSupportedException();} set{throw new NotSupportedException();}}
public UnityEngine.Vector2 scrollDelta {get{throw new NotSupportedException();}set{throw new NotSupportedException();}}
public UnityEngine.Vector3 position {set{throw new NotSupportedException();}}
public UnityEngine.Quaternion orientation {set{throw new NotSupportedException();}}
public float maxRaycastDistance {set{throw new NotSupportedException();}}
public System.Collections.Generic.List<UnityEngine.Vector3> raycastPoints {set{throw new NotSupportedException();}}
public UnityEngine.EventSystems.RaycastResult currentRaycast {get{throw new NotSupportedException();}}
}
public class TrackedDeviceEventData : UnityEngine.EventSystems.PointerEventData {public IUIInteractor interactor {get{throw new NotSupportedException();}}} public class UIInputModule : UnityEngine.EventSystems.BaseInputModule { public event Action<UnityEngine.GameObject,UnityEngine.EventSystems.PointerEventData> pointerDown {add{throw new NotSupportedException();}remove{throw new NotSupportedException();}} public event Action<UnityEngine.GameObject,UnityEngine.EventSystems.PointerEventData> pointerUp {add{throw new NotSupportedException();}remove{throw new NotSupportedException();}} public float trackedScrollDeltaMultiplier {get{throw new NotSupportedException();}} public UnityEngine.Camera uiCamera {get {throw new NotSupportedException();}} } public class XRUIInputModule : UIInputModule {
public void RegisterInteractor(IUIInteractor i){throw new NotSupportedException();}
public void UnregisterInteractor(IUIInteractor i){throw new NotSupportedException();}
public bool GetTrackedDeviceModel(IUIInteractor i,out TrackedDeviceModel model){throw new NotSupportedException();} public bool enableXRInput {get {throw new NotSupportedException();}} }}
