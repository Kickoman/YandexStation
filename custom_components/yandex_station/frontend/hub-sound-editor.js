// Standalone HA custom panel. All audio previews stay in this browser.
const api = "yandex_station/hub_sounds/";
const titles = {
  beep:"Короткий сигнал", double:"Двойной сигнал", triple:"Тройной сигнал", low:"Низкий тон",
  success:"Успех", error:"Ошибка", attention:"Внимание", door_open:"Дверь открыта",
  door_close:"Дверь закрыта", doorbell:"Дверной звонок", arm:"Постановка на охрану",
  disarm:"Снятие с охраны", countdown:"Обратный отсчёт", warning:"Предупреждение",
  rapid:"Частые импульсы", alert:"Двухтональная тревога", rising:"Нарастающий тон",
  pulse:"Пульсация", steady:"Ровный тон",
};
const groups = {builtins:"Встроенные", saved:"Мои", yaml:"YAML"};
const escape = s => String(s ?? "").replaceAll("&","&amp;").replaceAll("<","&lt;")
  .replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;");
const icon = name => `<ha-icon icon="mdi:${name}"></ha-icon>`;
const hz = pitch => 440 * 2 ** ((pitch-69)/12);
const pitch = step => step.midi ?? Math.round(69+12*Math.log2(step.hz/440));
const lengthOf = step => step.pause ?? step.ms;
const clamp = (v, min, max) => Math.max(min, Math.min(v,max));
const snap = ms => Math.round(ms/5)*5;
const validKey = key => typeof key === "string" && /^[a-z][a-z0-9_]{0,47}$/.test(key);
const tools = (action, symbol, label, disabled=false) =>
  `<button type="button" class="icon" data-a="${action}" title="${label}" aria-label="${label}" ${disabled?"disabled":""}>${icon(symbol)}</button>`;

function compile(steps, repeat) {
  if (!Array.isArray(steps) || steps.length>64) throw Error("Допустимо до 64 шагов.");
  if (!Number.isInteger(repeat) || repeat<1 || repeat>20) throw Error("Выберите от 1 до 20 проигрываний.");
  const notes=[];
  let gap=0, duration=0, midi=33;
  for (let r=0;r<repeat;r++) for (const [i,step] of steps.entries()) {
    if (!step || !["hz,ms","midi,ms","pause"].includes(Object.keys(step).sort().join(",")))
      throw Error("Шаг "+(i+1)+". Нужен тон или пауза.");
    const ms=lengthOf(step);
    if (!Number.isInteger(ms) || ms<5 || ms>5000 || ms%5) throw Error("Шаг "+(i+1)+". Время от 5 до 5000 мс с шагом 5.");
    if ("pause" in step) { gap+=ms; continue; }
    if ("hz" in step && !(typeof step.hz==="number" && step.hz>=220 && step.hz<=3520))
      throw Error("Шаг "+(i+1)+". Частота от 220 до 3520 Гц.");
    if ("midi" in step && !(Number.isInteger(step.midi) && step.midi>=57 && step.midi<=105))
      throw Error("Шаг "+(i+1)+". MIDI от 57 до 105.");
    notes.push({i,key:pitch(step),start:duration+gap,ms,cycle:r});
    duration+=gap+ms;
    midi+=8+Number(gap>=640)+Number(ms>=640);
    gap=0;
  }
  if (!notes.length) throw Error("Добавьте хотя бы один тон.");
  if (duration>5000) throw Error("С повторами получается "+duration+" мс. Предел 5000 мс.");
  // Same nested length-delimited fields as sequence_command in hub_buzzer.py.
  const field = n => n+(n<128?2:3);
  const bytes=25+field(field(field(midi))+24);
  if (bytes>256) throw Error("Команда занимает "+bytes+" байт из 256. Уберите тоны или повторы.");
  return {notes,duration,bytes};
}

const styles = `
:host{display:block;height:100%;background:var(--primary-background-color,#f3f6f9);color:var(--primary-text-color,#182c40);font:14px/1.45 var(--ha-font-family-body,Roboto,system-ui,sans-serif);--ink:var(--primary-text-color,#182c40);--muted:var(--secondary-text-color,#536579);--card:var(--card-background-color,#fff);--line:var(--divider-color,#dce3ec);--accent:#096c76;--tint:color-mix(in srgb,var(--accent) 10%,var(--card));--soft:color-mix(in srgb,var(--ink) 4%,var(--card));--warn:var(--error-color,#b92d39);--on:#fff;--mdc-icon-size:20px}
:host([dark]){--accent:#65d5d4;--on:#102a31;color-scheme:dark}
*{box-sizing:border-box} .page{height:100%;overflow:auto;overscroll-behavior:contain}
.top,.bar,.group,.tabs,.fields,.library-item,.controls,.editbar,.footer,.tools{display:flex;align-items:center;gap:8px}
.top{height:60px;padding:0 20px;gap:14px;border-bottom:1px solid var(--line);background:var(--card)}
.top strong{font-size:19px;font-weight:550;letter-spacing:-.3px}.spacer{flex:1}
main{width:min(1240px,100%);margin:0 auto;padding:24px 24px 48px;display:grid;grid-template-columns:310px minmax(0,1fr);align-items:start;gap:20px}
aside,article,dialog{background:var(--card);border:1px solid var(--line);border-radius:18px;min-width:0;color:inherit}
article{padding:22px;display:grid;gap:18px}aside{padding:16px 10px 10px}
h2,h3,p{margin:0}h2{font-size:18px;letter-spacing:-.25px;font-weight:600}h3{font-size:16px;font-weight:550}
button,select,input,textarea{font:inherit;color:inherit;background:var(--card);min-width:0;border:1px solid var(--line);border-radius:10px;padding:9px 12px;min-height:40px}
button{border:0;background:var(--soft);font-weight:550;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:7px;line-height:1.25}
button:hover:enabled{box-shadow:inset 0 0 0 1px var(--accent)}button:disabled{opacity:.42;cursor:default}
.primary{background:var(--accent);color:var(--on)}.minor{background:var(--tint);color:var(--accent)}.danger{color:var(--warn)}
.icon{color:var(--muted);background:transparent;padding:0;width:36px;min-height:36px;flex-shrink:0;border-radius:50%}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.bar{margin:0 6px 12px}.bar .primary{padding:8px 11px;min-height:36px}
small,.hint,label,.health{color:var(--muted);font-size:13px;font-weight:400}.health{display:flex;align-items:center;gap:7px}
.health:before{content:"";width:8px;height:8px;border-radius:50%;background:#df963b}
.health.ok:before{background:#25aa83}
#hub{max-width:38vw}.tabs{gap:2px;padding:4px;background:var(--soft);border-radius:12px}
.tabs button{flex:1;background:transparent;color:var(--muted);min-height:32px;font-size:13px;padding:6px;white-space:nowrap;gap:4px}
.tabs button[aria-pressed=true]{color:var(--accent);background:var(--card);box-shadow:0 1px 5px #0001}
#tabs button:first-child{flex:1.55}
#toggle{display:none}
#search{width:100%;margin:12px 0;padding-left:13px}
#list{max-height:calc(100vh - 322px);min-height:120px;overflow:auto;scrollbar-width:thin}
.library-item{gap:3px;padding:6px 7px;border-radius:10px;margin-bottom:3px}
.library-item.active{color:var(--accent);background:var(--tint)}
.library-item .pick{background:none;display:block;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;padding:5px;font-weight:500}
.library-item small{display:block;font-size:12px;margin-top:3px;font-variant-numeric:tabular-nums}
.library-item .icon{background:var(--soft);color:var(--accent)}.library-item .icon.on{color:var(--on);background:var(--accent)}
.asidefoot{padding:10px 6px 2px;border-top:1px solid var(--line);margin-top:8px}
.empty{padding:24px 12px;text-align:center;color:var(--muted)}
.fields{align-items:flex-end;flex-wrap:wrap;gap:12px}.fields label{display:grid;gap:5px;flex:1;min-width:130px}
label input,label select{color:var(--ink);width:100%;font-size:15px}input[readonly]{background:var(--soft);color:var(--muted)}
.fields label.short{min-width:85px;flex:.25}
.editbar,.controls,.footer,.group{flex-wrap:wrap}.editbar .tabs{margin-left:auto}
#plot{padding:8px 4px 0;background:var(--soft);border:1px solid var(--line);border-radius:14px}
svg{display:block;width:100%;height:201px;user-select:none;touch-action:pan-y}
svg .note{fill:var(--accent);cursor:move;touch-action:none}svg .chosen{fill:#df873b}svg .edge{cursor:ew-resize;touch-action:none}
svg text{fill:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}svg .grid{stroke:var(--line);stroke-dasharray:3 4}
#info{margin-top:8px;display:flex;gap:10px;justify-content:space-between;font-size:13px;color:var(--muted);font-variant-numeric:tabular-nums}
#info.bad,#notice.bad{color:var(--warn)}
.step{display:grid;grid-template-columns:24px minmax(64px,.8fr) minmax(80px,1fr) minmax(80px,1fr) auto;align-items:center;gap:8px;padding:8px;border-radius:12px}
.step.active{background:var(--tint)}.step input,.step select{padding:7px;width:100%;font-size:15px}
.step label{display:grid;gap:3px;font-size:12px}.step .tools{gap:1px;align-self:end}
.index{font-size:13px;color:var(--muted);text-align:center}
#steps{max-height:350px;overflow:auto;margin-top:6px}.controls{margin-top:10px}
.footer{border-top:1px solid var(--line);padding-top:16px}.footer .icon{margin-left:auto}
#notice{color:var(--accent);font-weight:500;overflow-wrap:anywhere}
[hidden],#notice:empty{display:none!important}
dialog{max-width:min(470px,94vw);padding:24px;box-shadow:0 16px 80px #0003}
dialog::backdrop{background:#10222d70}dialog p{margin:16px 0;white-space:pre-line;overflow-wrap:anywhere}
dialog textarea{width:100%;height:200px;font:13px monospace;margin-bottom:16px}
@container (max-width:1060px){main{grid-template-columns:280px minmax(0,1fr);padding:14px;gap:12px}article{padding:16px}.step{grid-template-columns:20px 1fr 1fr 1fr}.step .tools{grid-column:2/-1;justify-self:end}}
.page{container-type:inline-size}
@container (max-width:790px){main{grid-template-columns:minmax(0,1fr);padding:10px}.top{padding:0 10px;gap:7px}.top strong{font-size:17px}#list{max-height:220px}.top .health{font-size:0;gap:0}#hub{max-width:42vw}
#toggle{display:inline-flex}aside{padding:10px 6px}.bar{gap:4px}aside h2{display:none}
aside.fold .bar{margin-bottom:0}aside.fold>:not(.bar){display:none}
aside.fold #toggle ha-icon{transform:rotate(180deg)}
article{padding:14px;gap:14px}.fields label{min-width:115px}.fields label:first-child{flex-basis:100%}.fields label.short{flex:.45}
.editbar h3{display:none}.editbar .tabs{width:100%}.footer button{flex:1}.footer .spacer{display:none}.step{gap:5px;padding:7px 4px;grid-template-columns:18px 1fr 1fr 1fr}.step .tools{grid-column:1/-1}.step input,.step select{font-size:16px}.tools{gap:4px}
svg{height:178px}.fields input{font-size:16px}.controls button{padding:8px 9px}.group h2{flex-basis:100%}}
`;

class HubSoundEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:"open"});
    this.el=id=>this.shadowRoot.getElementById(id);
    this.tab="builtins";
    this.graph=true;
    this.shadowRoot.innerHTML=`<style>${styles}</style><div class="page">
      <div class="top"><ha-menu-button id="menu"></ha-menu-button><strong>Звуки хаба</strong>
        <span class="spacer"></span><span id="health" class="health"></span>
        <select id="hub" aria-label="Хаб"></select></div>
      <main>
        <aside>
          <div class="bar"><h2>Библиотека</h2><button data-a="toggle" id="toggle" aria-expanded="true">Библиотека ${icon("chevron-up")}</button><span class="spacer"></span>
            ${tools("refresh","refresh","Обновить список")}
            <button class="primary" data-a="new">${icon("plus")} Создать</button></div>
          <div class="tabs" id="tabs"></div>
          <input type="search" id="search" placeholder="Поиск по названию или ID" aria-label="Поиск сигнала">
          <div id="list"></div>
          <div class="asidefoot"><button data-a="import">${icon("tray-arrow-down")} Импорт JSON</button>
            <input id="file" type="file" accept=".json,application/json" hidden></div>
        </aside>
        <article>
          <div id="notice" role="status">Загружаю библиотеку…</div>
          <section id="workspace" hidden>
            <div class="group"><h2 id="heading"></h2><span class="spacer"></span>
              <button data-a="clone" class="minor">${icon("content-copy")} Копия</button>
              ${tools("export","tray-arrow-up","Экспорт JSON")}
              ${tools("yaml","code-tags","Скопировать действие YAML")}
              ${tools("delete","trash-can-outline","Удалить сигнал")}</div>
            <div class="fields" style="margin-top:16px">
              <label>Название<input id="name" maxlength="80" autocomplete="off"></label>
              <label>ID для автоматизаций<input id="key" maxlength="48" autocomplete="off" spellcheck="false"></label>
              <label class="short">Повторы<input id="repeat" type="number" step="1" min="1" max="20"></label>
            </div>
          </section>
          <section id="studio" hidden>
            <div class="editbar"><h3>Последовательность</h3><div class="tabs">
              <button data-a="graph">${icon("chart-timeline-variant")} Шкала</button>
              <button data-a="rows">${icon("format-list-numbered")} Шаги</button></div></div>
            <div id="plot" style="margin-top:12px"><svg id="svg" aria-label="Время и частота тонов"></svg></div>
            <div id="info" role="status"></div>
            <div id="steps"></div>
            <div class="controls">
              <button data-a="tone">${icon("plus")} Тон</button><button data-a="pause">${icon("plus")} Пауза</button>
              <span class="spacer"></span>${tools("undo","undo","Отменить последнее изменение")}
            </div>
            <p class="hint" id="hint" style="margin-top:10px"></p>
          </section>
          <div class="footer" id="footer" hidden>
            <button data-a="listen" class="minor"></button>
            <button data-a="send">${icon("bullhorn-outline")} На хабе</button>
            <span class="spacer"></span><button class="primary" data-a="save">${icon("content-save-outline")} Сохранить</button>
          </div>
          <p class="hint" id="help"></p>
        </article>
      </main>
      <dialog id="modal"><form method="dialog"><h2 id="question"></h2><p id="details"></p>
        <textarea readonly id="text" hidden aria-label="Код YAML"></textarea>
        <div class="bar"><span class="spacer"></span><button value="cancel">Отмена</button>
        <button id="proceed" class="primary" value="ok"></button></div></form></dialog>
    </div>`;
    this.btn=a=>this.shadowRoot.querySelector('[data-a="'+a+'"]');
    this.shadowRoot.addEventListener("click",event=>{
      const button=event.target.closest("[data-a]");
      if(button && !button.disabled) this.action(button.dataset.a,button).catch(err=>this.error(err));
    });
    this.el("hub").onchange=()=>this.updateHealth();
    this.el("search").oninput=()=>this.renderList();
    this.el("file").onchange=()=>this.importFile().catch(err=>this.error(err));
    for (const id of ["name","key","repeat"]) this.el(id).oninput=()=>{
      this.dirty=true;
      this.draft[id]=id==="repeat"?this.el(id).valueAsNumber:this.el(id).value;
      this.update();
    };
    this.el("steps").oninput=e=>{
      const {idx,prop}=e.target.dataset;
      if (!prop) return;
      this.checkpoint();
      this.selected=Number(idx);
      this.draft.steps[idx][prop]=e.target.valueAsNumber;
      this.update();
    };
    const svg=this.el("svg");
    svg.onpointerdown=e=>this.startDrag(e);
    svg.onpointermove=e=>this.moveDrag(e);
    svg.onpointerup=svg.onpointercancel=svg.onlostpointercapture=()=>{
      if(this.drag){this.drag=null; this.rows();this.update();}
    };
    this.resize=new ResizeObserver(()=>{if(this.draft) this.draw();});
    this.onLeave=()=>this.stop();
  }

  connectedCallback(){
    this.resize.observe(this.el("svg"));
    window.addEventListener("pagehide",this.onLeave);
    this.start();
  }
  disconnectedCallback(){
    this.resize.disconnect();
    window.removeEventListener("pagehide",this.onLeave);
    this.stop();
    this.ctx?.close();
    this.ctx=null;
  }
  set narrow(value){this.el("menu").narrow=value;}
  set hass(value){
    this._hass=value;
    this.el("menu").hass=value;
    this.toggleAttribute("dark",!!value.themes?.darkMode);
    this.start();
    if (this.data) this.updateHealth();
  }
  start(){
    if (this.isConnected && this._hass && !this.started) {
      this.started=true;
      this.load().catch(err=>this.error(err));
    }
  }
  message(text="",bad=false){
    this.el("notice").textContent=text;
    this.el("notice").className=bad?"bad":"";
  }
  error(err){this.message(err.message || "Не удалось выполнить действие.",true);}
  async load(){
    const data=await this._hass.callWS({type:api+"list"});
    this.data=data;
    const dest=this.el("hub").value || new URLSearchParams(location.search).get("hub");
    this.el("hub").innerHTML=data.hubs.map(h=>`<option value="${escape(h.id)}">${escape(h.name)}</option>`).join("");
    if(dest) this.el("hub").value=dest;
    if(!this.hub) throw Error("Хаб недоступен. Откройте редактор со страницы устройства.");
    const key=this.key && Object.hasOwn(data[this.tab],this.key)?this.key:null;
    this.open(key?this.tab:"builtins",key || "double");
    if(data.read_only)this.message("Хранилище недоступно для записи.",true);
  }
  get hub(){return this.data?.hubs.find(h=>h.id===this.el("hub").value);}
  get locked(){return !!this.key && this.group!=="saved";}
  get ready(){
    const h=this.hub;
    if(!h) return "Нет хаба";
    const state=id=>this._hass.states[id]?.state;
    if(!state(h.button)||state(h.button)==="unavailable")return "Кнопка недоступна";
    if(state(h.transport)==="cloud")return "Выбран режим облака";
    if(state(h.siren)==="on")return "Сирена активна";
    if(state(h.connection)!=="on")return "Нет связи Glagol";
    return "";
  }
  updateHealth(){
    const reason=this.ready;
    const status=this.el("health");
    status.textContent=reason || "Glagol";
    status.classList.toggle("ok",!reason);
    this.btn("send").disabled=!!reason||!this.signal||this.busy;
    this.el("help").textContent=reason || "Предпрослушивание работает на этом устройстве. Для сигнала в комнате нажмите «На хабе».";
  }
  record(group,key){
    if(group==="saved")return structuredClone(this.data.saved[key]);
    return {name:group==="builtins"?(titles[key] || key):key,steps:structuredClone(this.data[group][key]),repeat:1};
  }
  open(group,key,record=null){
    this.stop();
    this.group=this.tab=group;
    this.key=key;
    this.dirty=!key;
    this.draft={...(record || this.record(group,key)),key:key || ""};
    this.selected=0;
    this.history=[];
    this.el("search").value="";
    this.fold(true);
    this.message();
    this.render();
  }
  fold(value){
    this.shadowRoot.querySelector("aside").classList.toggle("fold",value);
    this.el("toggle").setAttribute("aria-expanded",String(!value));
  }
  renderList(){
    const query=this.el("search").value.toLowerCase();
    this.el("tabs").innerHTML=Object.entries(groups).map(([k,v])=>
      `<button data-a="tab" data-group="${k}" aria-pressed="${this.tab===k}">${v} ${Object.keys(this.data[k]).length}</button>`).join("");
    this.el("list").innerHTML=Object.keys(this.data[this.tab]).map(key=>{
      const r=this.record(this.tab,key);
      if(!(key+" "+r.name).toLowerCase().includes(query))return "";
      const active=this.key===key && this.group===this.tab;
      const playing=this.playing===this.tab+"/"+key;
      const ms=compile(r.steps,r.repeat).duration;
      return `<div class="library-item ${active?"active":""}" data-key="${key}">
        <button class="icon ${playing?"on":""}" data-a="sample" aria-label="Прослушать · ${escape(r.name)}">${icon(playing?"stop":"play")}</button>
        <button data-a="pick" class="pick" title="${escape(r.name)}">${escape(r.name)}
        <small>${key} · ${ms} мс</small></button></div>`;
    }).join("") || `<p class="empty">${query?"Ничего не найдено":this.tab==="saved"?"Создайте сигнал или скопируйте готовый.":"В файле нет сигналов."}</p>`;
  }
  render(){
    this.renderList();
    for(const id of ["workspace","studio","footer"])this.el(id).hidden=false;
    for(const id of ["name","key","repeat"])this.el(id).value=this.draft[id];
    this.el("key").readOnly=!!this.key;
    this.el("name").readOnly=this.el("repeat").readOnly=this.locked;
    this.el("heading").textContent=this.locked?groups[this.group]+" · просмотр":this.key?"Мой сигнал":"Новый сигнал";
    this.btn("delete").hidden=!this.key||this.locked;
    this.btn("delete").disabled=this.data.read_only;
    for(const a of ["pause","tone","undo","save"])this.btn(a).hidden=this.locked;
    this.btn("graph").setAttribute("aria-pressed",this.graph);
    this.btn("rows").setAttribute("aria-pressed",!this.graph);
    this.el("plot").hidden=!this.graph;
    this.el("hint").textContent=this.locked?"Чтобы изменить этот сигнал, создайте копию.":this.graph?
      "Перетаскивайте тон по высоте и времени. Потяните правый край для изменения длины. На шкале один цикл.":
      "Время в миллисекундах, шаг 5 мс. Пауза в конце разделяет повторы.";
    this.rows();
    this.update();
  }
  rows(){
    const {steps}=this.draft;
    this.selected=clamp(this.selected,0,Math.max(0,steps.length-1));
    this.el("steps").innerHTML=steps.map((s,i)=>{
      if(this.graph && i!==this.selected)return "";
      const pause="pause" in s;
      const input=(key,label,min,max,increment)=>`<label>${label}<input type="number" data-idx="${i}" data-prop="${key}" min="${min}" max="${max}" step="${increment}" value="${s[key]}" ${this.locked?"readonly":""}></label>`;
      return `<div class="step ${i===this.selected?"active":""}" data-index="${i}">
        <span class="index">${i+1}</span><strong>${pause?"Пауза":"Тон"}</strong>
        ${pause?"<span></span>":"midi" in s?input("midi","MIDI",57,105,1):input("hz","Гц",220,3520,"any")}
        ${input(pause?"pause":"ms","мс",5,5000,5)}
        <div class="tools">
        ${this.graph?tools("prev","chevron-left","Предыдущий шаг",i===0)+tools("next","chevron-right","Следующий шаг",i===steps.length-1):""}
        ${this.locked?"":tools("up","arrow-up","Переместить раньше",!i)+tools("down","arrow-down","Переместить позже",i===steps.length-1)+tools("duplicate","content-duplicate","Дублировать шаг",steps.length>=64)+tools("remove","delete-outline","Убрать шаг")}
        </div></div>`;
    }).join("");
  }
  update(){
    try{
      this.signal=compile(this.draft.steps,this.draft.repeat);
      const {duration,bytes}=this.signal;
      this.el("info").className="";
      this.el("info").innerHTML=`<span>${duration} / 5000 мс</span><span>${bytes} / 256 байт</span>`;
    }catch(err){
      this.signal=null;
      this.el("info").className="bad";
      this.el("info").textContent=err.message;
    }
    for(const a of ["export","yaml","listen","clone"])this.btn(a).disabled=!this.signal;
    this.btn("export").disabled=!this.signal || !validKey(this.draft.key) || !this.draft.name.trim();
    this.btn("listen").innerHTML=this.playing==="draft"?icon("stop")+" Стоп":icon("play")+" Прослушать";
    this.btn("save").disabled=this.data.read_only||!this.signal||this.busy;
    this.btn("undo").disabled=!this.history.length;
    this.btn("tone").disabled=this.btn("pause").disabled=this.draft.steps.length>=64;
    this.updateHealth();
    this.draw();
  }

  draw(){
    const svg=this.el("svg"), w=svg.clientWidth, h=svg.clientHeight;
    if(!this.graph || !w || !h)return;
    const steps=this.draft.steps;
    if(steps.some(s=>!Number.isFinite(lengthOf(s)) || lengthOf(s)<=0 || lengthOf(s)>5000 ||
        (!("pause" in s) && !(pitch(s)>=57 && pitch(s)<=105)))){
      svg.replaceChildren();return;
    }
    const total=steps.reduce((n,s)=>n+lengthOf(s),0);
    const span=this.drag?.span || Math.max(500,Math.ceil(total/250)*250);
    const scale=(w-60)/span;
    this.axis={span,scale,h};
    const y=key=>18+(105-key)*(h-57)/48;
    let shape="";
    for(const k of [57,69,81,93,105]){
      shape+=`<text x="5" y="${y(k)+4}">${Math.round(hz(k))}</text>
        <path class="grid" d="M43 ${y(k)}H${w-10}"/>`;
    }
    const ticks=w>510?5:3;
    for(let i=0;i<=ticks;i++){
      const n=Math.round(span*i/ticks), x=44+n*scale;
      shape+=`<text x="${x}" y="${h-9}" text-anchor="${i===ticks?"end":"middle"}">${n}${i===ticks?" мс":""}</text>`;
    }
    let time=0;
    steps.forEach((s,i)=>{
      const x=44+time*scale,width=lengthOf(s)*scale;
      time+=lengthOf(s);
      if("pause" in s){
        shape+=`<rect data-note="${i}" x="${x}" width="${width}" y="5" height="${h-33}" fill="var(--accent)" opacity="${i===this.selected ? .17 : .045}" style="cursor:pointer"/>`;
        return;
      }
      const top=y(pitch(s))-10;
      const title=`${Math.round(hz(pitch(s)))} Гц · ${s.ms} мс`;
      shape+=`<rect data-note="${i}" class="note ${i===this.selected?"chosen":""}" rx="5" x="${x}" y="${top}" width="${Math.max(width-1,3)}" height="20"><title>${title}</title></rect>`;
      if(width>94)shape+=`<text x="${x+7}" y="${top+14}" style="pointer-events:none;fill:var(--on);font-weight:550">${Math.round(hz(pitch(s)))} Гц</text>`;
      if(!this.locked && width>21)shape+=`<rect class="edge" data-note="${i}" data-edge="1" x="${x+width-14}" y="${top}" width="14" height="20" fill="transparent"/>
      <path d="M${x+width-7} ${top+5}v10" stroke="var(--on)" stroke-width="2" pointer-events="none"/>`;
    });
    svg.innerHTML=shape;
  }
  checkpoint(){
    this.stop();
    this.history.push(structuredClone(this.draft.steps));
    if(this.history.length>50)this.history.shift();
    this.dirty=true;
    this.message();
  }
  startDrag(e){
    if(e.target.dataset.note===undefined || this.drag || e.button!==0)return;
    e.preventDefault();
    const i=Number(e.target.dataset.note);
    this.selected=i;
    if(!this.locked && !("pause" in this.draft.steps[i])){
      this.el("svg").setPointerCapture(e.pointerId);
      this.drag={...this.axis,i,steps:structuredClone(this.draft.steps),edge:!!e.target.dataset.edge,
        pointer:e.pointerId,x:e.clientX,y:e.clientY};
    }
    this.rows();this.draw();
  }
  moveDrag(e){
    const d=this.drag;
    if(!d || d.pointer!==e.pointerId)return;
    if(!d.changed){
      if(Math.hypot(e.clientX-d.x,e.clientY-d.y)<4)return;
      this.checkpoint();
      d.changed=true;
    }
    const steps=structuredClone(d.steps),s=steps[d.i];
    this.selected=d.i;
    const dt=snap((e.clientX-d.x)/d.scale);
    if(d.edge)s.ms=clamp(s.ms+dt,5,5000);
    else{
      const k=clamp(pitch(s)-Math.round((e.clientY-d.y)*48/(d.h-57)),57,105);
      if(k!==pitch(s)){
        if("midi" in s)s.midi=k;
        else s.hz=Number(hz(k).toFixed(2));
      }
      const prior=steps[d.i-1];
      if(prior?.pause){
        prior.pause=clamp(prior.pause+dt,0,5000);
        if(!prior.pause){steps.splice(d.i-1,1);this.selected--;}
      }else if(dt>0 && steps.length<64){
        steps.splice(d.i,0,{pause:Math.min(dt,5000)});this.selected++;
      }
    }
    this.draft.steps=steps;
    this.rows();this.update();
  }
  editStep(action,button){
    const steps=this.draft.steps;
    let i=Number(button.closest("[data-index]")?.dataset.index ?? this.selected);
    if(action==="prev")i--;
    else if(action==="next")i++;
    else if(!this.locked){
      if(action==="undo"){
        this.stop();
        this.draft.steps=this.history.pop();
      }else{
        this.checkpoint();
        if(action==="up"||action==="down"){
          const j=i+(action==="up"?-1:1);
          [steps[i],steps[j]]=[steps[j],steps[i]];i=j;
        }else if(action==="remove")steps.splice(i,1);
        else if(action==="duplicate"){steps.splice(i+1,0,{...steps[i]});i++;}
        else{steps.push(action==="tone"?{hz:880,ms:150}:{pause:100});i=steps.length-1;}
      }
    }
    this.selected=i;
    this.rows();this.update();
    if(!this.graph)this.el("steps").querySelector(".active")?.scrollIntoView({block:"nearest"});
  }
  stop(){
    for(const node of this.audio || []){node.onended=null;node.stop();}
    this.audio=[];
    if(this.playing){
      this.playing=null;
      this.renderList();
      this.update();
    }
  }
  async preview(signal,key){
    const same=this.playing===key;
    this.stop();
    if(same)return;
    this.ctx??=new AudioContext();
    await this.ctx.resume();
    if(!this.isConnected || this.playing)return;
    const base=this.ctx.currentTime+.03;
    for(const note of signal.notes){
      const osc=this.ctx.createOscillator(), gain=this.ctx.createGain();
      const start=base+note.start/1000, end=start+note.ms/1000,fade=Math.min(.005,note.ms/3000);
      osc.type="triangle";
      osc.frequency.value=hz(note.key);
      gain.gain.setValueAtTime(0,start);
      gain.gain.linearRampToValueAtTime(.035,start+fade);
      gain.gain.setValueAtTime(.035,end-fade);
      gain.gain.linearRampToValueAtTime(0,end);
      osc.connect(gain);gain.connect(this.ctx.destination);
      osc.start(start);osc.stop(end);this.audio.push(osc);
    }
    this.audio.at(-1).onended=()=>this.stop();
    this.playing=key;
    this.renderList();this.update();
  }
  ask(title,details,ok,text=""){
    this.stop();
    const dialog=this.el("modal");
    this.el("question").textContent=title;
    this.el("details").textContent=details;
    this.el("proceed").textContent=ok;
    this.el("text").hidden=!text;
    this.el("text").value=text;
    dialog.returnValue="cancel";
    dialog.showModal();
    if(text)this.el("text").select();
    return new Promise(resolve=>dialog.onclose=()=>resolve(dialog.returnValue==="ok"));
  }
  async discard(){
    return !this.dirty || await this.ask("Отменить правки?","Несохранённые изменения будут потеряны.","Продолжить");
  }
  async send(){
    const hub=this.hub;
    if(!hub || this.ready || !this.signal)return;
    const payload={entity_id:hub.button,sequence:this.draft.steps,repeat:this.draft.repeat};
    if(!await this.ask("Включить зуммер?",hub.name+" · "+this.signal.duration+" мс. Сигнал может быть громким. Досрочная остановка для разового сигнала недоступна.","Воспроизвести"))return;
    if(this.ready || this.hub!==hub)throw Error("Проверьте связь с выбранным хабом.");
    await this._hass.callService("yandex_station","play_hub_sequence",payload);
    this.message("Хаб подтвердил приём команды.");
  }
  async change(remove=false){
    const {name,key,steps,repeat}=this.draft;
    if(!validKey(key))throw Error("ID должен начинаться с a–z и содержать только a–z, 0–9 и _. До 48 знаков.");
    if(!name.trim() || name.length>80)throw Error("Введите название длиной до 80 символов.");
    const action=remove?"delete":this.key?"update":"create";
    if(remove && !await this.ask("Удалить «"+name+"»?","Кнопки и автоматизации, где используется "+key+", перестанут воспроизводить этот сигнал.","Удалить"))return;
    const msg={type:api+"change",key,action,revision:this.data.revision};
    if(!remove)msg.record={name:name.trim(),steps,repeat};
    this.shadowRoot.querySelector("main").inert=true;
    try{this.data=await this._hass.callWS(msg);}
    finally{this.shadowRoot.querySelector("main").inert=false;}
    this.open(remove?"builtins":"saved",remove?"double":key);
    if(remove){this.tab="saved";this.renderList();this.fold(false);}
    this.message(remove?"Сигнал удалён.":"Сохранено. Сигнал доступен в настройках хаба.");
  }
  async importFile(){
    const file=this.el("file").files[0];
    this.el("file").value="";
    if(!file || !await this.discard())return;
    if(file.size>65536)throw Error("Файл больше 64 КиБ.");
    let record;
    try{record=JSON.parse(await file.text());}catch{throw Error("Проверьте формат JSON.");}
    if(!record || record.version!==1 || !validKey(record.key) || typeof record.name!=="string" || record.name.length>80)
      throw Error("Выберите JSON-файл, экспортированный из редактора.");
    compile(record.steps,record.repeat);
    this.copy(record);
  }
  copy(source){
    const {key,name,steps,repeat}=source;
    this.open("saved",null,{name,steps:structuredClone(steps),repeat});
    const taken=id=>Object.keys(groups).some(group=>Object.hasOwn(this.data[group],id));
    let next=key || "signal",n=1;
    while(taken(next))next=(key || "signal").slice(0,42)+"_"+(++n);
    this.el("key").value=this.draft.key=next;
    this.update();
    this.el("name").focus();
  }
  download(){
    const data=JSON.stringify({version:1,...this.draft},null,2);
    const url=URL.createObjectURL(new Blob([data],{type:"application/json"}));
    const a=document.createElement("a");
    a.href=url;
    a.download=this.draft.key+".json";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  async yaml(){
    const named=this.key && !this.dirty;
    const data=named?"  sound: "+JSON.stringify(this.key):
      "  sequence: "+JSON.stringify(this.draft.steps)+"\n  repeat: "+this.draft.repeat;
    const yaml="action: yandex_station.play_hub_"+(named?"sound":"sequence")+
      "\ntarget:\n  entity_id: "+this.hub.button+"\ndata:\n"+data;
    if(await this.ask("Действие для автоматизации","Выполнение этого действия включает зуммер.","Копировать",yaml)){
      try{await navigator.clipboard.writeText(yaml);this.message("YAML скопирован.");}
      catch{await this.ask("Скопируйте YAML вручную","Выделите текст и скопируйте его.","Закрыть",yaml);}
    }
  }
  async action(a,button){
    if(this.busy)return;
    if(a==="refresh"){
      if(await this.discard())await this.load();
      return;
    }
    if(!this.data || !this.hub)return;
    this.message();
    if(a==="toggle"){this.fold(this.el("toggle").getAttribute("aria-expanded")==="true");return;}
    if(a==="tab"){
      this.tab=button.dataset.group;this.el("search").value="";this.renderList();return;
    }
    if(a==="graph"||a==="rows"){this.graph=a==="graph";this.render();return;}
    if(a==="pick"||a==="sample"){
      const key=button.parentElement.dataset.key;
      if(a==="sample"){
        const rec=this.record(this.tab,key);
        return this.preview(compile(rec.steps,rec.repeat),this.tab+"/"+key);
      }
      if(await this.discard())this.open(this.tab,key);
      return;
    }
    if(a==="import"){this.el("file").click();return;}
    if(a==="export")return this.download();
    if(a==="yaml")return this.yaml();
    if(a==="listen")return this.preview(this.signal,"draft");
    if(a==="new"){
      if(await this.discard())this.copy({key:"signal",name:"Новый сигнал",steps:[{hz:660,ms:150}],repeat:1});
      return;
    }
    if(a==="clone")return this.copy({...this.draft,name:(this.draft.name+" · копия").slice(0,80)});
    if(["tone","pause","duplicate","remove","prev","next","up","down","undo"].includes(a)){
      this.editStep(a,button);return;
    }
    if(["send","save","delete"].includes(a)){
      this.busy=true;
      try{
        if(a==="send")await this.send();
        else await this.change(a==="delete");
      }finally{this.busy=false;this.update();}
    }
  }
}
if(!customElements.get("yandex-hub-sounds"))customElements.define("yandex-hub-sounds",HubSoundEditor);
