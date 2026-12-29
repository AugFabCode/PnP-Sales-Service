"use strict";
const $=id=>document.getElementById(id);
let csrf="", dashboard=null, register=false, call=null, recorder=null, stream=null, busy=false, editing=null, docName="", audioPlayer=null;
let dialogDirty=false;
let noteStage=null;
const titles={overview:"Übersicht",phone:"Telefonie",knowledge:"Wissensbasis",orders:"Bestellungen",settings:"Einstellungen"};
async function api(path,method="GET",body=null,raw=false){
  const headers={};if(method!=="GET")headers["X-CSRF-Token"]=csrf;
  const options={method,headers,credentials:"same-origin"};
  if(body instanceof FormData)options.body=body;
  else if(body!==null){headers["Content-Type"]="application/json";options.body=JSON.stringify(body);}
  const r=await fetch(path,options);
  if(!r.ok){let detail;try{detail=(await r.json()).detail;}catch{}throw new Error(typeof detail==="string"?detail:"Anfrage fehlgeschlagen ("+r.status+")");}
  return raw?r.blob():r.json();
}
function notice(text,fail=false){$("notice").textContent=text;$("notice").hidden=false;$("notice").classList.toggle("fail",fail);}
function action(fn){return async e=>{if(e)e.preventDefault();try{await fn(e);}catch(err){notice(err.message,true);}};}
function el(tag,text,cls){const node=document.createElement(tag);if(text!==undefined)node.textContent=text;if(cls)node.className=cls;return node;}
function btn(text,fn){const b=el("button",text,"secondary");b.type="button";b.onclick=action(fn);return b;}
function switchView(view){document.querySelectorAll(".view").forEach(s=>s.hidden=s.id!==view);document.querySelectorAll("nav button").forEach(b=>b.classList.toggle("active",b.dataset.view===view));$("pageTitle").textContent=titles[view];}
document.querySelectorAll("[data-view],[data-go]").forEach(b=>b.onclick=()=>switchView(b.dataset.view||b.dataset.go));
function authMode(value){register=value;$("loginTab").classList.toggle("selected",!value);$("registerTab").classList.toggle("selected",value);$("nameField").hidden=!value;$("codeField").hidden=!value;$("authTitle").textContent=value?"Betrieb registrieren":"Willkommen zurück";$("authSubmit").textContent=value?"Konto erstellen":"Anmelden";$("authError").textContent="";}
$("loginTab").onclick=()=>authMode(false);$("registerTab").onclick=()=>authMode(true);
$("authForm").onsubmit=async e=>{e.preventDefault();$("authSubmit").disabled=true;$("authError").textContent="";try{const data=Object.fromEntries(new FormData(e.target));const result=await api(register?"/api/register":"/api/login","POST",data);csrf=result.csrf;await refresh();e.target.reset();}catch(err){$("authError").textContent=err.message;}finally{$("authSubmit").disabled=false;}};
$("logout").onclick=action(async()=>{if(call)await api("/api/test-calls/"+call+"/end","POST");stopMedia();await api("/api/logout","POST");location.reload();});
async function refresh(){dashboard=await api("/api/dashboard");csrf=dashboard.csrf;$("auth").hidden=true;$("workspace").hidden=false;render();}
function render(){
  const d=dashboard,t=d.tenant,n=d.number; $("tenantSide").textContent=t.name;$("welcome").textContent="Willkommen, "+t.name;
  $("mode").textContent=d.phone_provider==="demo"?"Lokaler Demo-Modus":"Cloud-Telefonie";$("metricNumber").textContent=n?n.number:"Nicht aktiv";$("metricNumberHint").textContent=n?.provider==="demo"?"Simulierte Nummer":"Rufnummer-Zuweisung";
  $("metricFaq").textContent=d.products.length;$("metricAppointments").textContent=d.order_count;
  $("numberCheck").textContent=n?"✓":"1";$("faqCheck").textContent=d.products.length?"✓":"2";$("phoneNumber").textContent=n?n.number:"Noch nicht aktiviert";$("activate").disabled=!!n;
  $("numberInfo").textContent=n?.provider==="demo"?"Dies ist eine nicht anwählbare Demo-ID. Es entstehen keine Telefoniekosten.":n?"Die Nummer stammt aus dem vorkonfigurierten Pool. Prüfen Sie die Erreichbarkeit mit einem Anruf.":"Aktivieren Sie Ihre persönliche KI-Nummer.";
  $("dial").hidden=n?.provider!=="twilio";if(n?.provider==="twilio")$("dial").href="tel:"+n.number;
  $("voiceState").textContent=d.oga_voice?"OGA STT / TTS konfiguriert":"Textmodus · OGA optional";controls();guide();
  const calls=$("callList");calls.replaceChildren();if(!d.calls.length)calls.append(el("p","Noch keine Gespräche.","muted"));
  for(const a of d.calls.slice(0,5)){const r=el("div",undefined,"list-row");r.append(el("div",a.provider==="twilio"?"Telefonanruf":"Browser-Test"),el("p",new Date(a.started*1000).toLocaleString("de-AT")));calls.append(r);}
  const faqs=$("faqList");faqs.replaceChildren();if(!d.faqs.length)faqs.append(el("p","Noch keine Wissenseinträge.","muted"));
  for(const f of d.faqs){const row=el("div",undefined,"list-row"),info=el("div"),actions=el("div",undefined,"row-actions");info.append(el("strong",f.question),el("p",f.answer));actions.append(btn("Bearbeiten",()=>{editing=f.id;$("faqForm").elements.question.value=f.question;$("faqForm").elements.answer.value=f.answer;$("faqReset").hidden=false;$("faqSave").textContent="Änderungen speichern";$("faqForm").scrollIntoView({behavior:"smooth"});}),btn("Löschen",async()=>{if(confirm("Wissenseintrag löschen?")){await api("/api/faqs/"+f.id,"DELETE");await refresh();}}));row.append(info,actions);faqs.append(row);}
  const settings=$("settingsForm").elements;settings.name.value=t.name;
  settings.minimum_order_eur.value=centInput(t.minimum_order_cents??0);
  settings.shipping_fee_eur.value=centInput(t.shipping_fee_cents??0);
  settings.free_shipping_from_eur.value=t.free_shipping_from_cents==null?"":centInput(t.free_shipping_from_cents);
  settings.delivery_info.value=t.delivery_info||"";
  if(!dialogDirty)for(const key of ["greeting","note_prompt","farewell"])$("dialogForm").elements[key].value=t[key];
  renderOrders();renderCatalog();
}
function centInput(cents){return (cents/100).toFixed(2).replace(".",",");}
function parseEuro(value,optional=false){const raw=value.trim();if(!raw&&optional)return null;if(!/^\d{1,7}([.,]\d{1,2})?$/.test(raw))throw new Error("Bitte Eurobeträge mit maximal zwei Nachkommastellen eingeben.");const [whole,fraction=""]=raw.replace(",",".").split(".");return Number(whole)*100+Number(fraction.padEnd(2,"0"));}
function eur(cents){return new Intl.NumberFormat("de-AT",{style:"currency",currency:"EUR"}).format(cents/100);}
function renderCatalog(){
 const root=$("catalogList");root.replaceChildren();
 for(const p of dashboard.products){const tr=el("tr");for(const v of [p.name,p.sku,eur(p.price_cents),p.net_price_cents==null?"—":eur(p.net_price_cents),p.description,p.additional_info,p.url||"—"])tr.append(el("td",v));root.append(tr);}
 if(!dashboard.products.length){const tr=el("tr"),td=el("td","Noch kein Sortiment importiert.");td.colSpan=7;tr.append(td);root.append(tr);}
}
function renderOrders(){
 const root=$("orderList");root.replaceChildren();
 if(!dashboard.orders.length)root.append(el("p","Noch keine Bestellungen.","muted"));
 const statuses={received:"Aufgenommen",processing:"In Bearbeitung",shipped:"Versandt",cancelled:"Storniert"};
 for(const o of dashboard.orders){
  const card=el("article",undefined,"order-card"),head=el("div",undefined,"section-head"),info=el("div");
  info.append(el("h3",o.customer_name),el("p","Nr. "+o.id.slice(0,8)+" · "+new Date(o.created*1000).toLocaleString("de-AT"),"muted"));head.append(info,el("strong",eur(o.total_cents)));card.append(head,el("p",o.address),el("p","Notiz: "+(o.notes||"—")));
  const breakdown=el("div",undefined,"order-billing");breakdown.append(el("p","Warenwert: "+eur(o.subtotal_cents??o.total_cents)),el("p","Versandkosten: "+eur(o.shipping_cents??0)),el("strong","Gesamtbetrag: "+eur(o.total_cents)));
  if(o.minimum_order_cents)breakdown.append(el("p","Mindestbestellwert: "+eur(o.minimum_order_cents),"muted"));
  if(o.free_shipping_from_cents!=null)breakdown.append(el("p","Versandkostenfrei ab "+eur(o.free_shipping_from_cents),"muted"));
  card.append(breakdown);
  const list=el("ul");for(const i of o.items)list.append(el("li",i.quantity+" × "+i.name+" · "+i.sku+" · "+eur(i.price_cents)));card.append(list);
  const label=el("label","Status"),select=el("select");for(const [v,t] of Object.entries(statuses)){const opt=el("option",t);opt.value=v;opt.selected=v===o.status;select.append(opt);}
  select.onchange=action(async()=>{await api("/api/orders/"+o.id+"/status","PUT",{status:select.value});await refresh();notice("Status aktualisiert.");});label.append(select);card.append(label);root.append(card);
 }
}
function download(blob,name){const url=URL.createObjectURL(blob),a=el("a");a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}
$("catalogForm").onsubmit=action(async e=>{if(!confirm("Das bestehende Sortiment vollständig durch diese CSV ersetzen?"))return;const data=new FormData();data.append("file",$("catalogFile").files[0]);const result=await api("/api/catalog/import","POST",data);e.target.reset();await refresh();notice(result.imported+" Produkte importiert.");});
$("sampleCatalog").onclick=()=>download(new Blob(["\ufeffProduktname;Artikelnummer;Preis;Beschreibung;Zusaetzliche_Informationen\nBeispielprodukt;0012;19,90;Produktbeschreibung;Zusätzliche Hinweise\n"],{type:"text/csv"}),"sortiment-vorlage.csv");
$("refreshOrders").onclick=action(refresh);
$("printOrders").onclick=()=>window.print();
$("exportOrders").onclick=action(async()=>download(await api("/api/orders/export","GET",null,true),"bestellungen.csv"));
function guide(){
  const carrier=$("carrier").value,n=dashboard?.number,ol=$("forwardGuide"),kind=$("forwardType").value;
  ol.replaceChildren();$("forwardCode").hidden=true;
  const docs={"Magenta":"https://www.magenta.at/faq/entry/~self-service~mein-magenta-mobil~hilfreiche-tools%26services/~GSM_Codes~master","Drei":"https://www.drei.at/de/planet-drei/blog/artikel/rufumleitung-iphone.html","Telekom":"https://www.telekom.de/hilfe/mobilfunk/telefonie-nachrichten/steuercodes","A1 Festnetz":"https://www.a1.net/faq/business-faq/produkte-und-technik/rufumleitungen/rufumleitung-festnetz-aktivieren-deaktivieren"};
  let steps=["Wählen Sie Ihren Anbieter.","Aktivieren Sie zuerst eine echte KI-Rufnummer im Cloud-Modus.","Im lokalen Modus können Sie einen Browser-Testanruf starten."];
  if(n?.provider==="twilio"){
    let code=null;
    if(["Magenta","Drei","Telekom"].includes(carrier))code="**"+kind+"*"+n.number+(carrier==="Drei"&&kind==="61"?"**20":"")+"#";
    if(carrier==="A1 Festnetz"&&["21","67","61"].includes(kind))code="*"+kind+"*"+n.number+"#";
    if(code){
      $("forwardCode").hidden=false;$("codeValue").value=code;$("carrierSource").href=docs[carrier];
      steps=["Prüfen Sie zuerst in der verlinkten Anbieter-Anleitung, ob Ihr Tarif und Gerät diesen Code unterstützen.","Geben Sie den Steuercode manuell in der Telefon-App bzw. am Festnetztelefon ein und bestätigen Sie die Änderung dort.","Rufen Sie Ihren alten Anschluss von einem zweiten Telefon an und prüfen Sie die neue Weiterleitung."];
    }else{
      steps=["Öffnen Sie die Rufumleitungs-Einstellungen Ihres "+carrier+"-Anschlusses.","Wählen Sie die benötigte Weiterleitungsart und tragen Sie "+n.number+" als Ziel ein.","Speichern Sie die Einstellung beim Anbieter. Testen Sie den alten Anschluss von einem zweiten Telefon."];
    }
  }steps.forEach(s=>ol.append(el("li",s)));
}
$("carrier").onchange=guide;$("forwardType").onchange=guide;
$("copyCode").onclick=action(async()=>{if(navigator.clipboard){await navigator.clipboard.writeText($("codeValue").value);notice("Steuercode kopiert.");}else{$("codeValue").select();notice("Markierten Code kopieren.");}});
$("activate").onclick=action(async()=>{await api("/api/number/activate","POST");await refresh();notice("Rufnummer zugewiesen.");});

function resetFaq(){editing=null;$("faqForm").reset();$("faqReset").hidden=true;$("faqSave").textContent="Speichern";}
$("faqReset").onclick=resetFaq;$("faqForm").onsubmit=action(async e=>{const data=Object.fromEntries(new FormData(e.target));await api(editing?"/api/faqs/"+editing:"/api/faqs",editing?"PUT":"POST",data);resetFaq();await refresh();notice("Wissenseintrag gespeichert.");});
$("docForm").onsubmit=action(async()=>{const file=$("doc").files[0];if(!file)return;const data=new FormData();data.append("file",file);const result=await api("/api/documents/preview","POST",data);docName=file.name.slice(0,150);$("docText").value=result.text;$("docReview").hidden=false;});
$("docCommit").onclick=action(async()=>{const result=await api("/api/documents/commit","POST",{name:docName,text:$("docText").value});$("docReview").hidden=true;$("docForm").reset();await refresh();notice(result.imported+" Wissensabschnitte importiert.");});
$("dialogForm").oninput=()=>{dialogDirty=true;};
$("dialogForm").onsubmit=action(async e=>{const data=Object.fromEntries(new FormData(e.target));await api("/api/knowledge/dialog","POST",data);dialogDirty=false;await refresh();notice("Gesprächsbausteine gespeichert.");});
$("settingsForm").onsubmit=action(async e=>{const f=e.target.elements;await api("/api/settings","POST",{name:f.name.value,minimum_order_cents:parseEuro(f.minimum_order_eur.value),shipping_fee_cents:parseEuro(f.shipping_fee_eur.value),free_shipping_from_cents:parseEuro(f.free_shipping_from_eur.value,true),delivery_info:f.delivery_info.value});await refresh();notice("Einstellungen gespeichert.");});
function append(text,who){const container=$("messages");container.append(el("div",text,"message "+who));container.scrollTop=container.scrollHeight;}
function controls(){const active=!!call;const voice=!!dashboard?.oga_voice;$("startCall").disabled=active||busy;$("endCall").disabled=!active||busy;$("message").disabled=!active||busy||!!recorder;$("send").disabled=!active||busy||!!recorder;$("record").disabled=!active||busy||!voice;$("readReply").disabled=!active||busy||!voice||!!recorder;const addressConfirm=active&&noteStage==="address_confirmation";const choice=active&&(noteStage==="choice"||addressConfirm);$("noteYes").textContent=addressConfirm?"Ja, Adresse stimmt":"Ja, Notiz aufnehmen";$("noteNo").textContent=addressConfirm?"Nein, korrigieren":"Nein, ohne Notiz";$("noteStage").hidden=!active||!noteStage;$("noteActions").hidden=!choice;$("noteYes").disabled=!choice||busy||!!recorder;$("noteNo").disabled=!choice||busy||!!recorder;const correction=active&&noteStage==="confirmation";$("correctionActions").hidden=!correction;$("nameEdit").disabled=!correction||busy||!!recorder;$("noteEdit").disabled=!correction||busy||!!recorder;$("addressEdit").disabled=!correction||busy||!!recorder;$("confirmOrder").disabled=!correction||busy||!!recorder;$("noteStageLabel").textContent=noteStage==="name_correction"?"Richtigen Namen sprechen oder eingeben.":noteStage==="address_correction"?"Zu korrigierendes Adressfeld sprechen oder eingeben.":addressConfirm?"Lieferadresse prüfen und bestätigen.":noteStage==="address_capture"?"Fehlende Adressdaten sprechen oder eingeben.":choice?"Zuerst Ja oder Nein wählen.":noteStage==="text"?"Notiz jetzt sprechen oder eingeben.":noteStage==="confirmation"?"Bestelldaten einschließlich Notiz prüfen und bestätigen.":"";}
function stopMedia(){if(recorder&&recorder.state!=="inactive"){recorder.onstop=null;recorder.stop();}recorder=null;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;$("record").textContent="🎙 Aufnahme starten";if(audioPlayer){audioPlayer.pause();audioPlayer=null;}}
async function readReply(){if(!call||!dashboard.oga_voice)return;const blob=await api("/api/test-calls/"+call+"/speak","POST",null,true);if(audioPlayer)audioPlayer.pause();const url=URL.createObjectURL(blob);audioPlayer=new Audio(url);audioPlayer.onended=audioPlayer.onerror=()=>URL.revokeObjectURL(url);try{await audioPlayer.play();}catch(e){URL.revokeObjectURL(url);throw e;}}
async function receive(result){
 if(result.transcript)append(result.transcript,"user");append(result.reply,"assistant");noteStage=result.note_stage||null;
 try{await refresh();if(dashboard.oga_voice&&($("autoSpeak").checked||(noteStage==="confirmation"&&result.pending)))try{await readReply();}catch(e){notice(e.message,true);}}
 finally{if(result.closed){call=null;controls();}}
}
$("startCall").onclick=action(async()=>{busy=true;controls();try{const r=await api("/api/test-calls","POST");call=r.id;$("messages").replaceChildren();await receive(r);}finally{busy=false;controls();}});
$("endCall").onclick=action(async()=>{busy=true;controls();try{stopMedia();await receive(await api("/api/test-calls/"+call+"/end","POST"));notice("Gespräch beendet.");}finally{busy=false;controls();}});
async function sendMessage(message){if(!message||!call||busy||recorder)return;busy=true;controls();try{append(message,"user");$("message").value="";await receive(await api("/api/test-calls/"+call+"/message","POST",{message}));}finally{busy=false;controls();}}
$("messageForm").onsubmit=action(()=>sendMessage($("message").value.trim()));
$("noteYes").onclick=action(()=>sendMessage("Ja"));
$("noteNo").onclick=action(()=>sendMessage("Nein"));
$("nameEdit").onclick=action(()=>sendMessage("Name ändern"));
$("noteEdit").onclick=action(()=>sendMessage("Notiz ändern"));
$("addressEdit").onclick=action(()=>sendMessage("Adresse ändern"));
$("confirmOrder").onclick=action(()=>sendMessage("Bestellung bestätigen"));
$("readReply").onclick=action(readReply);
$("record").onclick=action(async()=>{if(recorder){recorder.stop();return;}if(!navigator.mediaDevices||!window.MediaRecorder)throw new Error("Mikrofonaufnahme benötigt localhost oder HTTPS und einen kompatiblen Browser.");if(audioPlayer)audioPlayer.pause();stream=await navigator.mediaDevices.getUserMedia({audio:true});const activeCall=call;const chunks=[];try{recorder=new MediaRecorder(stream);}catch(err){stream.getTracks().forEach(t=>t.stop());stream=null;throw err;}recorder.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};recorder.onstop=async()=>{const mime=recorder.mimeType||"audio/webm";const blob=new Blob(chunks,{type:mime});stopMedia();if(call!==activeCall)return;busy=true;controls();try{const data=new FormData();data.append("file",blob,"recording");await receive(await api("/api/test-calls/"+call+"/audio","POST",data));}catch(e){notice(e.message,true);}finally{busy=false;controls();}};recorder.start();$("record").textContent="■ Aufnahme senden";controls();setTimeout(()=>{if(recorder?.state==="recording"&&call===activeCall)recorder.stop();},30000);});
refresh().catch(()=>{});
