// V12 click widget. Invoke by an AOT UnityEvent with an
// explicit GameObject argument pointing to this widget's own prefab root.
using System;
using UnityEngine;

namespace Pdfm.Pointer.Ead06388
{
    public sealed class PassiveBootstrapV2 : MonoBehaviour
    {
        private const string Marker = "PFDM_POINTER_EAD06388_V2 ";
        private const string RootName = "PdfmPointerBootstrap_ead063888d4d4573a211f11de849b289";
        private static PassiveBootstrapV2 activeSupervisor;
        private static GameObject ownedTriggerRoot;
        private Behaviour ownedTriggerBehaviour;
        private bool ownedTriggerWasEnabled;

        public static void Boot(GameObject ownedRoot)
        {
            OwnLog.Write(Marker + "BOOT_ENTER");
            if (activeSupervisor != null) { OwnLog.Write(Marker + "BOOT_DUPLICATE_IGNORED"); return; }
            if (ownedRoot == null ||
                (ownedRoot.name != RootName && ownedRoot.name != RootName + "(Clone)"))
            { OwnLog.Write(Marker + "BOOT_REJECT_ROOT"); return; }
            try
            {
                Type candidate = Type.GetType("Pdfm.Pointer.Ead06388.PassiveBootstrapV2, Pdfm.Pointer.Ead06388", false);
                OwnLog.Write(candidate != null ? Marker + "TYPE_FOUND True" : Marker + "TYPE_FOUND False");
                bool compatible = candidate != null && typeof(MonoBehaviour).IsAssignableFrom(candidate);
                OwnLog.Write(compatible ? Marker + "MONOBEHAVIOUR_ASSIGNABLE True" : Marker + "MONOBEHAVIOUR_ASSIGNABLE False");
                if (!compatible) return;
                ownedTriggerRoot = ownedRoot;
                GameObject carrier = new GameObject("PdfmMailboxClickCarrier_v12_73af1280");

                Component created = carrier.AddComponent(candidate);
                OwnLog.Write(created != null ? Marker + "ADDCOMPONENT_RETURNED True" : Marker + "ADDCOMPONENT_RETURNED False");
            }
            catch (Exception error) { OwnLog.Write(Marker + "BOOT_ERROR"); OwnLog.Write(error); }
        }

        private void Awake() { activeSupervisor=this; OwnLog.Write(Marker + "AWAKE"); }

        private void Start()
        {
            OwnLog.Write(Marker + "START");
            started = Time.realtimeSinceStartup;
            // Deinitialise only the trigger on this exact GameObject, after its
            // OnEnable has returned. No search of the scene or other players.
            try
            {
                Type triggerType = Type.GetType("UnityEngine.InputSystem.PlayerInput, Unity.InputSystem", false);
                Behaviour trigger = triggerType == null ? null : ownedTriggerRoot.GetComponent(triggerType) as Behaviour;
                if (trigger != null)
                {
                    ownedTriggerBehaviour=trigger;ownedTriggerWasEnabled=trigger.enabled;
                    trigger.enabled = false;
                    OwnLog.Write(Marker + "OWN_PLAYERINPUT_DISABLED");
                }
                else OwnLog.Write(Marker + "OWN_PLAYERINPUT_NOT_FOUND");
            }
            catch (Exception error) { OwnLog.Write(Marker + "TRIGGER_CLEANUP_ERROR"); OwnLog.Write(error); }
        }


        private float started;
        private HomeTcpInputReader reader;
        private MailboxV11 mailbox;
        private MailboxHoverInteractor activeSession;
        private string nonce,previousNonce;
        private int sessions;
        private bool ending,terminal;
        public bool InputBusy {get{return mailbox!=null&&mailbox.InputPending;}}
        public void BeginSession(string value){
            if(terminal||ending||nonce!=null||value==previousNonce)throw new InvalidOperationException("BEGIN state");
            nonce=value;sessions++;mailbox=new MailboxV11(previousNonce,false);mailbox.BindNonce(value);
            reader.Send("PFDM_BEGUN1|"+HomeTcpInputReader.RuntimeNonce+"|"+nonce);
        }
        public void CloseCarrier(){
            if(nonce!=null||activeSession!=null)throw new InvalidOperationException("Carrier still active");
            RestoreTrigger();
            reader.Send("PFDM_CLOSED1|"+HomeTcpInputReader.RuntimeNonce);terminal=true;
        }
        public void EndSession(string value){
            if(value!=nonce)throw new InvalidOperationException("END nonce");
            ending=true;if(activeSession!=null)activeSession.StopOwned();else Retired(true);
        }
        public void Receive(string text,float now){
            if(nonce==null||ending||terminal)throw new InvalidOperationException("Input outside session");
            mailbox.Receive(text,now);
        }
        private void Retired(bool clean){
            string ended=nonce;previousNonce=nonce;nonce=null;mailbox=null;activeSession=null;ending=false;
            if(!clean)terminal=true;
            if(reader!=null&&!reader.Finished)reader.Send("PFDM_RETIRED1|"+HomeTcpInputReader.RuntimeNonce+"|"+ended+"|"+(clean?"1":"0"));
        }
        public static void SessionEnded(MailboxHoverInteractor child,string session,bool clean){
            PassiveBootstrapV2 s=activeSupervisor;
            if(s==null||!System.Object.ReferenceEquals(child,s.activeSession)||session!=s.nonce)return;
            s.Retired(clean);
        }
        private void Update(){
            float now=Time.realtimeSinceStartup;
            if(reader==null){reader=new HomeTcpInputReader(this);reader.Begin(now);OwnLog.Write("PFDM_HOME_V14 READY");}
            reader.Poll(now);
            if(reader.Finished||terminal){
                terminal=true;if(activeSession!=null)activeSession.StopOwned();
                if(activeSession==null)UnityEngine.Object.Destroy(gameObject);return;
            }
            if(mailbox==null||ending)return;
            mailbox.Poll();
            if(mailbox.Terminal){ending=true;if(activeSession!=null)activeSession.StopOwned();else Retired(false);return;}
            if(activeSession!=null||!mailbox.Valid||!mailbox.ResumeSampleFresh||(mailbox.Event!="move"&&mailbox.Event!="heartbeat"))return;
            try{
                UnityEngine.EventSystems.EventSystem es=UnityEngine.EventSystems.EventSystem.current;
                UnityEngine.XR.Interaction.Toolkit.UI.XRUIInputModule module=es==null?null:es.currentInputModule as UnityEngine.XR.Interaction.Toolkit.UI.XRUIInputModule;
                Camera camera=module==null?null:module.uiCamera;
                GameObject sessionRoot=new GameObject("PdfmHomePointerV14");
                activeSession=sessionRoot.AddComponent(typeof(MailboxHoverInteractor)) as MailboxHoverInteractor;
                bool success=activeSession!=null&&activeSession.Arm(module,camera,mailbox);
                OwnLog.Write("PFDM_HOME_V14 ARM_RESULT");OwnLog.Write(success);
                if(success)reader.Send("PFDM_ACTIVE1|"+HomeTcpInputReader.RuntimeNonce+"|"+nonce);
                else {terminal=true;UnityEngine.Object.Destroy(sessionRoot);}
            }catch(Exception e){terminal=true;OwnLog.Write("PFDM_HOME_V14 ARM_EXCEPTION");OwnLog.Write(e);}
        }
        // The Home reuses this widget's prefab instance on the next open (its close request finds no
        // container), and the trigger only boots on enable. Deactivate our own root before restoring the
        // trigger: no boot fires now, and the next activation of the instance boots a new carrier.
        private void RestoreTrigger(){
            if(ownedTriggerBehaviour==null)return;
            if(ownedTriggerRoot!=null&&ownedTriggerRoot.activeSelf){ownedTriggerRoot.SetActive(false);OwnLog.Write(Marker+"OWN_ROOT_DEACTIVATED");}
            ownedTriggerBehaviour.enabled=ownedTriggerWasEnabled;ownedTriggerBehaviour=null;
        }
        private void OnDestroy(){if(activeSession!=null)activeSession.StopOwned();if(reader!=null)reader.Dispose();RestoreTrigger();if(activeSupervisor==this){activeSupervisor=null;ownedTriggerRoot=null;}OwnLog.Write("PFDM_HOME_V14 CARRIER_DESTROYED");}
    }
}
