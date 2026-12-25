"use strict";
const $=id=>document.getElementById(id), sliders={};
let initialized=false,pending={},timer,sending=false,dirty=new Set(),motionBusy=false;
function slider(parent,key,label,min,max,step,value,image=true){
 const row=document.createElement("div");row.className="slider";
 const text=document.createElement("label");text.htmlFor=key;text.textContent=label;
 const output=document.createElement("output");output.htmlFor=key;
 const input=document.createElement("input");input.type="range";input.id=key;Object.assign(input,{min,max,step,value});output.textContent=value;
 input.addEventListener("input",()=>{output.textContent=input.value;if(image)queue(key,Number(input.value));});
 row.append(text,output,input);$(parent).append(row);sliders[key]={input,output};
}
[["brightness","Brightness",-1,1,.05,0],["contrast","Contrast",0,3,.05,1],["saturation","Saturation",0,3,.05,1],["sharpness","Sharpness",0,4,.05,1],["tint","Green tint correction",.5,2,.05,1]].forEach(args=>slider("image-sliders",...args));
slider("wb-sliders","red","Red gain",.1,4,.05,1.5);slider("wb-sliders","blue","Blue gain",.1,4,.05,1.5);
slider("exposure-sliders","exposure_ms","Exposure (ms)",.1,33,.1,10);slider("exposure-sliders","gain","Analogue gain",1,8,.1,1);
slider("motion-sliders","pan","Pan (degrees)",-45,45,1,0,false);slider("motion-sliders","tilt","Tilt (degrees)",-45,45,1,0,false);
function setSlider(key,value){sliders[key].input.value=value;sliders[key].output.textContent=sliders[key].input.value;}
function message(text){$("message").textContent=text;}
async function post(path,data){
 const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-Camera-Control":"1"},body:JSON.stringify(data)});
 const result=await response.json();if(!response.ok)throw new Error(result.error||"Request failed");return result;
}
function manual(){for(const key of ["red","blue"])sliders[key].input.disabled=$("awb").value!=="Manual";for(const key of ["exposure_ms","gain"])sliders[key].input.disabled=$("auto_exposure").checked;}
function queue(key,value){pending[key]=value;dirty.add(key);manual();clearTimeout(timer);timer=setTimeout(flush,120);}
async function flush(){
 if(sending||!Object.keys(pending).length)return;
 sending=true;const values=pending;pending={};
 try{render(await post("/api/image",values));}catch(error){message(error.message);}
 finally{for(const key of Object.keys(values))if(!(key in pending))dirty.delete(key);sending=false;if(Object.keys(pending).length)flush();}
}
function render(s){
 $("connection").textContent=s.ready?"● Live":"● Offline";$("connection").classList.toggle("live",s.ready);
 $("camera-status").textContent=s.camera;$("servo-status").textContent=s.servo;$("control-error").textContent=s.control_error;
 for(const [key,value] of Object.entries(s.settings)){
  if(dirty.has(key)||document.activeElement===sliders[key]?.input)continue;
  if(sliders[key])setSlider(key,value);else if(key==="awb")$(key).value=value;else $(key).checked=value;
 }
 for(const key of ["pan","tilt"]){sliders[key].input.min=-s.limit;sliders[key].input.max=s.limit;if(!initialized)setSlider(key,s[key]??0);}
 const m=s.metadata;$("metadata").textContent=s.ready?["640 × 480","Sensor "+(m.fps??"–")+" fps","Exposure "+(m.exposure_ms??"–")+" ms","Gain "+(m.gain??"–"),"WB R "+(m.red??"–")+" / B "+(m.blue??"–")].join(" · "):"Camera not ready";
 $("move").disabled=motionBusy;$("center").disabled=motionBusy;manual();initialized=true;
}
async function poll(){try{const response=await fetch("/api/status",{cache:"no-store"});if(!response.ok)throw new Error("Status failed");render(await response.json());}catch(error){$("connection").textContent="● Disconnected";$("connection").classList.remove("live");$("move").disabled=true;$("center").disabled=true;}finally{setTimeout(poll,1500);}}
async function action(path,data={}){try{const result=await post(path,data);if(result.saved)message("Saved "+result.saved);else{render(result);message("Ready");}}catch(error){message(error.message);}}
async function motion(path,data={}){if(motionBusy)return;motionBusy=true;$("move").disabled=true;$("center").disabled=true;$("release").disabled=true;try{await action(path,data);}finally{motionBusy=false;$("move").disabled=false;$("center").disabled=false;$("release").disabled=false;}}
$("awb").onchange=()=>queue("awb",$("awb").value);for(const key of ["rotate","auto_exposure"])$(key).onchange=()=>queue(key,$(key).checked);
$("move").onclick=()=>motion("/api/move",{pan:Number(sliders.pan.input.value),tilt:Number(sliders.tilt.input.value)});
$("center").onclick=()=>{setSlider("pan",0);setSlider("tilt",0);motion("/api/move",{pan:0,tilt:0});};
$("release").onclick=()=>motion("/api/release");
$("reset").onclick=async()=>{clearTimeout(timer);pending={};while(sending)await new Promise(resolve=>setTimeout(resolve,50));dirty.clear();await action("/api/reset");};
$("save").onclick=()=>action("/api/save");$("reconnect").onclick=()=>{$("feed").src="/stream.mjpg?t="+Date.now();};
manual();poll();
