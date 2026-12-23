// COMPILATION ONLY. Never package, install or load this stub on the headset.
using System;
using System.Reflection;
[assembly: AssemblyVersion("0.0.0.0")]
namespace UnityEngine {
    public class Object {
        public static void Destroy(Object obj) { throw new NotSupportedException(); }
        public static void Destroy(Object obj, float delay) { throw new NotSupportedException(); }
        public int GetInstanceID() { throw new NotSupportedException(); }
        public static Object[] FindObjectsOfType(Type t, bool includeInactive) { throw new NotSupportedException(); }
        public string name { get { throw new NotSupportedException(); } }
        public static bool operator ==(Object a, Object b) { throw new NotSupportedException(); }
        public static bool operator !=(Object a, Object b) { throw new NotSupportedException(); }
        public override bool Equals(object obj) { throw new NotSupportedException(); }
        public override int GetHashCode() { throw new NotSupportedException(); }
    }
    public class Component : Object {
        public Transform transform { get { throw new NotSupportedException(); } }
        public GameObject gameObject { get { throw new NotSupportedException(); } }
    }
    public class Behaviour : Component {
        public bool isActiveAndEnabled { get { throw new NotSupportedException(); } }
        public bool enabled { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
    }
    public class MonoBehaviour : Behaviour { }
    public sealed class GameObject : Object {
        public Transform transform {get{throw new NotSupportedException();}}
        public GameObject(string name) { throw new NotSupportedException(); }
        public int layer { get { throw new NotSupportedException(); } set { throw new NotSupportedException(); } }
        public bool activeInHierarchy { get { throw new NotSupportedException(); } }
        public bool activeSelf { get { throw new NotSupportedException(); } }
        public void SetActive(bool value) { throw new NotSupportedException(); }
        public Component AddComponent(Type type) { throw new NotSupportedException(); }
        public Component[] GetComponents(Type type) {throw new NotSupportedException();}
        public Component GetComponent(Type type) { throw new NotSupportedException(); }
    }
    public struct Vector3 { public float x,y,z; public Vector3(float a,float b,float c) {x=a;y=b;z=c;} public static Vector3 operator +(Vector3 a,Vector3 b) {throw new NotSupportedException();} public static Vector3 operator *(Vector3 a,float b) {throw new NotSupportedException();} }
    public struct Vector2 {public float x,y;public Vector2(float a,float b){x=a;y=b;}}
    public struct Quaternion {public float x,y,z,w;public static Quaternion LookRotation(Vector3 forward){throw new NotSupportedException();}}
    public struct Ray {public Vector3 origin {get{throw new NotSupportedException();}} public Vector3 direction{get{throw new NotSupportedException();}}}
    public class Transform : Component { public Vector3 position {get {throw new NotSupportedException();} set {throw new NotSupportedException();}} public Quaternion rotation {get {throw new NotSupportedException();} set {throw new NotSupportedException();}} public Vector3 localScale {get {throw new NotSupportedException();} set {throw new NotSupportedException();}} public Transform parent {get {throw new NotSupportedException();}} public void SetParent(Transform parent,bool worldPositionStays){throw new NotSupportedException();} public void SetAsLastSibling(){throw new NotSupportedException();} }
    public struct Color { public float r,g,b,a; public Color(float r,float g,float b,float a){this.r=r;this.g=g;this.b=b;this.a=a;} }
    public struct Rect { public float x {get{throw new NotSupportedException();}} public float y {get{throw new NotSupportedException();}} public float width {get{throw new NotSupportedException();}} public float height {get{throw new NotSupportedException();}} }
    public sealed class RectTransform : Transform {public Rect rect {get{throw new NotSupportedException();}} public Vector2 pivot {get{throw new NotSupportedException();}} public void GetWorldCorners(Vector3[] corners){throw new NotSupportedException();} public Vector2 sizeDelta {get{throw new NotSupportedException();} set{throw new NotSupportedException();}} public Vector2 anchorMin {get{throw new NotSupportedException();} set{throw new NotSupportedException();}} public Vector2 anchorMax {get{throw new NotSupportedException();} set{throw new NotSupportedException();}}}
    public struct Matrix4x4 { public float m00,m10,m20,m30,m01,m11,m21,m31,m02,m12,m22,m32,m03,m13,m23,m33; }
    public enum StereoTargetEyeMask { None=0, Left=1, Right=2, Both=3 }
    public class Camera : Behaviour {
        public enum StereoscopicEye { Left=0, Right=1 }
        public enum MonoOrStereoscopicEye { Left=0, Right=1, Mono=2 }
        public Ray ViewportPointToRay(Vector3 pos,MonoOrStereoscopicEye eye){throw new NotSupportedException();}
        public Vector3 WorldToViewportPoint(Vector3 world, MonoOrStereoscopicEye eye) {throw new NotSupportedException();}
        public bool stereoEnabled {get {throw new NotSupportedException();}}
        public StereoTargetEyeMask stereoTargetEye {get {throw new NotSupportedException();}}
        public Rect rect {get{throw new NotSupportedException();}}
        public float aspect {get{throw new NotSupportedException();}}
        public float fieldOfView {get{throw new NotSupportedException();}}
        public Rect pixelRect {get {throw new NotSupportedException();}}
        public int pixelWidth {get {throw new NotSupportedException();}}
        public int pixelHeight {get {throw new NotSupportedException();}}
        public Matrix4x4 GetStereoViewMatrix(StereoscopicEye eye) {throw new NotSupportedException();}
        public Matrix4x4 GetStereoProjectionMatrix(StereoscopicEye eye) {throw new NotSupportedException();}
        public Matrix4x4 GetStereoNonJitteredProjectionMatrix(StereoscopicEye eye) {throw new NotSupportedException();}
    }
    public static class Time { public static int frameCount {get {throw new NotSupportedException();}} public static float realtimeSinceStartup { get { throw new NotSupportedException(); } } }
    public enum LogType {Error=0,Assert=1,Warning=2,Log=3,Exception=4}
    public enum LogOption {None=0,NoStacktrace=1}
    public static class Debug {
        public static void LogFormat(LogType type,LogOption option,Object context,string format,params object[] args){throw new NotSupportedException();}
        public static void Log(object message) { throw new NotSupportedException(); }
    }
}
