let receivedAt=0;
let csrf='', state=null, currentGame=null;
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(message,error=false){const el=$('toast');el.textContent=message;el.className='show'+(error?' error':'');setTimeout(()=>{el.className=''},4500)}
async function request(path, body, auth=true){const res=await fetch(path,{method:body===undefined?'GET':'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',...(auth&&body!==undefined?{'X-CSRF-Token':csrf}:{})},...(body===undefined?{}:{body:JSON.stringify(body)})});let data;try{data=await res.json()}catch{throw Error('Sunucudan geçersiz yanıt')};if(!res.ok){const error=new Error(typeof data.detail==='string'?data.detail:'İşlem başarısız (HTTP '+res.status+')');error.status=res.status;throw error}return data}
async function action(fn){try{await fn()}catch(err){toast(err.message,true)}}
async function load(){try{const next=await request('/api/state');state=next;receivedAt=Date.now();csrf=next.csrf;$('login').classList.add('hidden');$('dashboard').classList.remove('hidden');$('logout').classList.remove('hidden');render();renderTimer();syncGame();return true}catch(err){if(err.status===401){$('dashboard').classList.add('hidden');$('logout').classList.add('hidden');$('login').classList.remove('hidden');return false}toast('Oturum kontrolü başarısız: '+err.message,true);return false}}
function render(){const ac=state.accounts;$('accountCount').textContent=ac.length;$('activeCount').textContent=ac.filter(a=>a.running).length;$('apiBadge').textContent=state.api_enabled?'API ETKİN':'API KAPALI';$('apiBadge').classList.toggle('off',!state.api_enabled);const selected=$('selected').value;$('selected').innerHTML='<option value="">Hesap seçin</option>'+ac.map(a=>`<option value="${esc(a.key)}">${esc(a.phone)}</option>`).join('');if(ac.some(a=>a.key===selected))$('selected').value=selected;const chosen=ac.find(a=>a.key===$('selected').value);$('targetAward').value=normalizeTarget(chosen?.target||'');$('intervalSeconds').value=String(chosen?.interval_seconds||30);$('maxChecks').value=chosen?.max_checks||10;$('accounts').innerHTML=ac.length?ac.map(a=>`<div class="account"><div><b>${esc(a.phone)}</b><span>${a.running?'● Aktif takip':'○ Takip pasif'}</span></div><button type="button" data-del="${esc(a.key)}" title="Hesabı sil">Sil</button></div>`).join(''):'<div class="empty">Henüz hesap eklenmedi.</div>';$('logs').innerHTML=state.logs.length?state.logs.map(l=>`<div class="log"><time>${esc(l.time)}</time>${esc(l.message)}</div>`).join(''):'Henüz kayıt yok.'}
function normalizeTarget(t){const v=String(t||'').replace(/[^0-9]/g,'');return ['50','100','250','500','750','1000'].includes(v)?v:''}
function phone(){const val=$('selected').value;if(!val)throw Error('Önce bir hesap seç.');return val}
$('loginForm').addEventListener('submit',e=>{e.preventDefault();action(async()=>{await request('/api/login',{password:$('password').value,remember:$('remember').checked},false);$('password').value='';if(await load())toast('Giriş başarılı');else toast('Giriş yapıldı ancak oturum kontrol edilemedi.',true)})});
$('logout').addEventListener('click',()=>action(async()=>{await request('/api/logout',{});csrf='';await load()}));
$('otpForm').addEventListener('submit',async e=>{e.preventDefault();const button=$('otpSubmit');if(button.disabled)return;const message=$('otpStatus');const original=button.textContent;button.disabled=true;button.textContent='Kod gönderiliyor…';message.hidden=false;message.textContent='Shell API bağlantısı ve SMS isteği kontrol ediliyor…';$('verifyForm').classList.add('hidden');try{const out=await request('/api/otp',{phone:$('phone').value,device_id:$('device').value});message.textContent=out.message||'SMS isteği kabul edildi. Gelen kodu girin.';$('verifyForm').classList.remove('hidden');$('otp').focus();toast('SMS isteği kabul edildi. Gelen kodu gir.')}catch(err){message.textContent='Kod gönderilemedi: '+err.message;toast('Kod gönderilemedi: '+err.message,true)}finally{button.disabled=false;button.textContent=original}});
$('verifyForm').addEventListener('submit',e=>{e.preventDefault();action(async()=>{await request('/api/verify',{phone:$('phone').value,otp:$('otp').value});$('verifyForm').classList.add('hidden');$('otp').value='';await load();toast('Hesap eklendi')})});
$('refresh').addEventListener('click',()=>action(async()=>{savedTarget();const key=phone();const game=await request('/api/game',{phone:key});if(key!==$('selected').value)return;currentGame={...game,key};renderGame()}));
$('start').addEventListener('click',()=>action(async()=>{savedTarget();const account=state.accounts.find(a=>a.key===phone());
if(Number($('intervalSeconds').value)!==account.interval_seconds||Number($('maxChecks').value)!==account.max_checks)throw Error('Başlamadan önce ayarları kaydet.');
await request('/api/start',{phone:phone()});await load();toast('Takip başlatıldı') }));
$('stop').addEventListener('click',()=>action(async()=>{await request('/api/stop',{phone:phone()});await load();toast('Takip durduruldu') }));

$('accounts').addEventListener('click',e=>{const key=e.target.dataset.del;if(!key)return;if(!confirm('Bu hesabı kalıcı olarak silmek istiyor musun?'))return;action(async()=>{await request('/api/delete',{phone:key});await load();toast('Hesap silindi')})});
$('saveTarget').addEventListener('click',()=>action(async()=>{const button=$('saveTarget');if(button.disabled)return;const account=$('selected').value;if(!account)throw Error('Ayar kaydetmek için önce SMS ile doğrulanmış bir hesap seç.');const target=$('targetAward').value;if(!target)throw Error('Listeden hedef ödülü seç.');const interval_seconds=Number($('intervalSeconds').value),max_checks=Number($('maxChecks').value);if(!Number.isInteger(interval_seconds)||interval_seconds<10||interval_seconds>3600)throw Error('Aralık 10–3600 saniye olmalı.');if(!Number.isInteger(max_checks)||max_checks<1||max_checks>10000)throw Error('Sorgu sınırı 1–10.000 olmalı.');button.disabled=true;button.textContent='Kaydediliyor…';try{await request('/api/settings',{phone:account,target,interval_seconds,max_checks});await load();toast('Ayarlar kaydedildi')}finally{button.disabled=false;button.textContent='Ayarları kaydet'}}));
$('selected').addEventListener('change',()=>{const account=state.accounts.find(a=>a.key===$('selected').value);$('targetAward').value=normalizeTarget(account?.target||'');$('intervalSeconds').value=String(account?.interval_seconds||30);$('maxChecks').value=account?.max_checks||10;currentGame=null;$('game').innerHTML='<div class="empty">Güncel oyun durumunu görmek için “Durumu sorgula” seç.</div>'});
function savedTarget(){
  const key=phone();
  const target=state.accounts.find(a=>a.key===key)?.target;
  if(!target||target!==$('targetAward').value)throw Error('Önce hedef ödülü kaydet.');
  return target;
}
$('targetAward').addEventListener('change',()=>{
  currentGame=null;
  $('game').textContent='Hedefi kaydedip durumu tekrar sorgula.';
});
function syncGame(){
  const key=$('selected').value;
  const account=state?.accounts.find(a=>a.key===key);
  if(!account){
    currentGame=null;
    $('game').textContent='Hesap seçin.';
    return;
  }
  const g=account.game;
  if(!g||g.target!==$('targetAward').value)return;
  const open=g.stop_reason&&(!currentGame?.stop_reason||currentGame.key!==key);
  currentGame={...g,key};
  renderGame();
  if(open)$('game').closest('details').open=true;
}
$('selected').addEventListener('change',syncGame);
function renderGame(){
  const g=currentGame;
  if(!g||g.key!==$('selected').value||g.target!==$('targetAward').value){
    $('game').textContent='Hedefi kaydedip durumu tekrar sorgula.';
    return;
  }
  const visible=[...g.awards].sort((a,b)=>Number(b.matches)-Number(a.matches)||Number(b.won)-Number(a.won));
  const rows=visible.map(a=>{
    const status=!a.won?'Kazanılmadı':!a.matches?'Hedef dışı · Talep edilmedi':!a.valid_id?'Kimlik doğrulanamadı':'';
    const control=status?`<span>${status}</span>`:`<button class="ghost" data-claim="${esc(a.id)}">Talep et</button>`;
    return `<div class="award"><b>${esc(a.name)}</b>${control}</div>`;
  }).join('');
  const play=g.play_status===true?'Oynanabilir':g.play_status===false?'Oynanamaz':'Bilinmiyor';
  const time=g.observed_at?new Date(g.observed_at*1000).toLocaleTimeString('tr-TR'):'';
  const remaining=g.remaining??'–';
  const count=g.previous_remaining!=null&&String(g.previous_remaining)!==String(remaining)
    ?g.previous_remaining+' → '+remaining:remaining;
  $('game').innerHTML=`<h3>${esc(g.name)} · ${esc(time)}</h3>
    <b>${esc(g.target)} TL · ${esc(g.target_status)}</b>
    <div class="details"><div><span>OYNANAN</span><b>${esc(g.total??'–')}</b></div>
    <div><span>LİMİT</span><b>${esc(g.limit??'–')}</b></div>
    <div><span>KALAN</span><b>${esc(count)}</b></div></div>
    <p>Oyun durumu · ${play}</p>
    ${g.message?'<p>'+esc(g.message)+'</p>':''}
    ${g.rights_notice?'<b>'+esc(g.rights_notice)+'</b>':''}
    <h3>Ödüller</h3>${rows||'<div class="empty">Ödül listesi boş.</div>'}`;
}
$('game').addEventListener('click',e=>{const id=e.target.dataset.claim;if(!id)return;action(async()=>{const target=savedTarget();if(currentGame?.key!==phone()||currentGame.target!==target)throw Error('Durumu tekrar sorgula.');if(!confirm(target+' TL ödülü talep edilsin mi?'))return;const out=await request('/api/claim',{phone:phone(),target,award_id:id});toast(out.message);currentGame=null;await load();$('game').textContent=out.message})});
$('speeds').addEventListener('click',e=>{
  if(e.target.dataset.speed)$('intervalSeconds').value=e.target.dataset.speed;
});
function renderTimer(){
  const account=state?.accounts.find(a=>a.key===$('selected').value);
  const timer=$('tracking');
  timer.hidden=!account?.running;
  if(timer.hidden)return;
  const info=account.progress;
  const elapsed=Math.floor((Date.now()-receivedAt)/1000);
  const seconds=(info?.next_at||0)-state.server_time-elapsed;
  const label=elapsed>12?'Veri bekleniyor':seconds>0?
    (info.limited?'429 · Bekleme':'Sonraki kontrol')+' '+seconds+' sn':
    info?.next_at?'Güncelleniyor…':'Sorgulanıyor…';
  timer.textContent=(info?.checked||0)+'/'+account.max_checks+' kontrol · '+label;
}
$('selected').addEventListener('change',renderTimer);
setInterval(renderTimer,1000);
load();
let refreshing=false;
setInterval(async()=>{if(document.hidden||$('dashboard').classList.contains('hidden')||refreshing)return;refreshing=true;try{
  const next=await request('/api/state');
  state=next;receivedAt=Date.now();csrf=next.csrf;
  renderTimer();syncGame();
  // Live logs and counters refresh without overwriting in-progress settings edits.
  $('accountCount').textContent=next.accounts.length;
  $('activeCount').textContent=next.accounts.filter(a=>a.running).length;
  $('logs').innerHTML=next.logs.length?next.logs.map(l=>`<div class="log"><time>${esc(l.time)}</time>${esc(l.message)}</div>`).join(''):'Henüz kayıt yok.';
}catch(err){console.warn('Canlı durum güncellenemedi',err.message)}finally{refreshing=false}},5000);
