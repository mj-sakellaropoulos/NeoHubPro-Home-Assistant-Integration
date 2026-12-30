// Read only the two configured event entities through the current HA session.
const style = `
:host{display:block;color:var(--primary-text-color);container-type:inline-size}
main{max-width:1120px;margin:auto;padding:16px;display:grid;gap:16px}
ha-card{display:block;overflow:hidden}
header,footer,.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.controls{padding:16px 20px}
h2{line-height:1.35;font-size:19px;font-weight:500;margin:0}
header ha-icon{color:var(--primary-color)}
.count,footer,.hint,time span{font-size:13px;color:var(--secondary-text-color)}
.count{margin-inline-start:auto}
input,select,button{color:inherit;font:inherit;box-sizing:border-box;border:1px solid var(--divider-color);border-radius:9px;background:var(--card-background-color);padding:9px 12px;min-height:40px}
input{flex:1;min-width:140px}
button{cursor:pointer;color:var(--primary-color);font-weight:500}
button:disabled{color:var(--disabled-text-color);cursor:default}
button:hover:enabled,tbody tr.entry:hover{background:color-mix(in srgb,var(--primary-color) 7%,transparent)}
.hint{padding:0 20px 14px;overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse;font-size:14px}
td,th{text-align:start;padding:10px 16px;border-block-start:1px solid var(--divider-color);overflow-wrap:anywhere}
th{color:var(--secondary-text-color);font-size:12px;letter-spacing:.04em;text-transform:uppercase;background:var(--secondary-background-color)}
td:first-child{width:116px;font-variant-numeric:tabular-nums;white-space:nowrap}
time span{display:block}
td:last-child{width:36px;padding-inline-start:0}
.entry{cursor:pointer}
td button{padding:4px;border:0;min-height:32px;background:transparent}
.badge{display:inline-block;padding:4px 10px;border-radius:16px;font-weight:500;color:var(--primary-color);background:color-mix(in srgb,currentColor 10%,transparent)}
.arm{color:var(--warning-color,#c67900)}
.disarm{color:var(--success-color,#228550)}
code{font-size:13px}
dl{margin:4px 0;display:grid;grid-template-columns:minmax(100px,auto) 1fr;gap:6px 16px;white-space:normal}
dd{margin:0;overflow-wrap:anywhere}
dt{color:var(--secondary-text-color)}
footer{padding:10px 16px;border-top:1px solid var(--divider-color)}
footer span{margin-inline-end:auto}
@container(max-width:700px){
main{padding:8px;gap:10px}
.controls,header,footer{padding:12px;gap:8px}
input{flex-basis:100%}
select{flex:1;min-width:0;padding-inline:5px}
.hint{padding-inline:12px}
thead{display:none}
.entry{display:grid;grid-template-columns:1fr 1fr auto;align-items:center;border-top:1px solid var(--divider-color);padding:8px;gap:2px}
td,td:first-child,td:last-child{padding:3px 5px;width:auto;border:none;white-space:normal}
td:last-child{grid-column:3;grid-row:1}
td[data-field="Event"]{grid-column:1/3;grid-row:2}
td[data-field="Mode"]:before{content:"Mode · ";color:var(--secondary-text-color)}
td[data-field="User"]:before{content:"User · ";color:var(--secondary-text-color)}
.detail{display:block;padding:8px 12px;background:var(--secondary-background-color)}
table,tbody{display:block}
}
`;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function button(label, click) {
  const b = el("button", label);
  b.type = "button";
  b.onclick = click;
  return b;
}

const friendly = value => value ? String(value).replaceAll("_", " ").replace(/^./, c => c.toUpperCase()) : "—";
const area = p => p === 0 ? "System" : p == null ? "Unknown" : "Partition " + p;
const user = a => a.user_name || (a.user_number != null ? "User " + a.user_number : "—");

class NeoHubActivity extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode:"open"});
    this.sequence = 0;
    this.pages = [0, 0];
    this.expanded = new Set();
    this.rows = [new Map(), new Map()];
  }

  setConfig(config) {
    const ids = [config.arm_disarm, config.event_buffer];
    if (ids.some(id => !/^event\.[a-z0-9_]+$/.test(id)) || ids[0] === ids[1])
      throw new Error("Set arm_disarm and event_buffer to distinct event entity IDs.");
    this.ids = ids;
    this.pageSize = Math.min(50, Math.max(3, parseInt(config.page_size, 10) || 8));
    this.rows = [new Map(), new Map()];
    this.expanded.clear();
    this.sequence++;
    this.shadowRoot.innerHTML = `<style>${style}</style>
    <main><ha-card>
      <div class="controls">
        <input type="search" placeholder="Search user, event, source or code" aria-label="Search activity">
        <select aria-label="Partition"><option value="">All partitions</option></select>
        <select aria-label="History period">
          <option value="1">Last hour</option><option value="24" selected>Last 24 hours</option>
          <option value="72">Last 3 days</option><option value="168">Last 7 days</option>
        </select>
        <button type="button">Refresh</button>
      </div>
      <div class="hint" role="status"></div>
    </ha-card><ha-card></ha-card><ha-card></ha-card></main>`;
    const root = this.shadowRoot;
    this.search = root.querySelector("input");
    [this.partition, this.period] = root.querySelectorAll("select");
    this.hint = root.querySelector(".hint");
    this.cards = [...root.querySelectorAll("ha-card")].slice(1);
    this.search.oninput = this.partition.onchange = () => this.resetPages();
    this.period.onchange = () => { this.resetPages(); this.load(); };
    root.querySelector("button").onclick = () => this.load();
    this.start();
  }

  getCardSize() { return 16; }
  connectedCallback() { this.start(); }
  disconnectedCallback() {
    this.sequence++;
    clearTimeout(this.catchup);
    clearInterval(this.timer);
    this.active = false;
  }

  start() {
    if (!this.isConnected || !this.ids || !this.api) return;
    this.active = true;
    clearInterval(this.timer);
    this.timer = setInterval(() => this.load(), 60000);
    this.load();
  }

  set hass(value) {
    const previous = this.api;
    this.api = value;
    if (!this.active || previous?.connection !== value.connection) return this.start();
    let changed = false;
    this.ids.forEach((id,i) => {
      const state = value.states[id];
      if (state === previous?.states[id]) return;
      this.add(this.rows[i], state);
      changed = true;
    });
    if (changed) {
      this.render();
      // Recorder may flush a same-second burst after the last state update.
      clearTimeout(this.catchup);
      this.catchup = setTimeout(() => this.load(), 6500);
    }
  }

  get cutoff() { return Date.now() - Number(this.period.value) * 3600000; }

  add(map, state) {
    const stamp = state?.s ?? state?.state;
    const a = state?.a ?? state?.attributes;
    const time = Date.parse(stamp);
    // Restoring an entity after HA restarts repeats its previous event timestamp.
    if (!Number.isFinite(time) || time < this.cutoff || !a?.event_type) return;
    map.set(stamp, {stamp, time, a});
  }

  async load() {
    const seq = ++this.sequence;
    this.hint.textContent = "Loading recorded activity…";
    try {
      const result = await this.api.callWS({
        type:"history/history_during_period", entity_ids:this.ids,
        start_time:new Date(this.cutoff).toISOString(), include_start_time_state:false,
        significant_changes_only:false, minimal_response:false, no_attributes:false
      });
      if (seq !== this.sequence) return;
      this.rows = this.ids.map((id,i) => {
        const map = new Map();
        for (const state of result?.[id] ?? []) this.add(map, state);
        for (const [key,row] of this.rows[i]) {
          if (row.time >= Math.max(this.cutoff, Date.now()-30000) && !map.has(key)) map.set(key,row);
        }
        this.add(map,this.api.states[id]);
        return map;
      });
      this.render();
      const missing = this.ids.filter(id => !this.api.states[id]);
      this.hint.textContent = missing.length ? "Check entity IDs or permissions · " + missing.join(", ") :
        "Home Assistant history · " + this.zone + " · Select a row for details";
    } catch (error) {
      if (seq !== this.sequence) return;
      this.hint.textContent = "History unavailable · " + (error.message || "Check Recorder and History permissions.");
    }
  }

  get zone() {
    return this.api.locale?.time_zone === "local" ? Intl.DateTimeFormat().resolvedOptions().timeZone : this.api.config.time_zone;
  }

  resetPages() {
    this.pages = [0,0];
    this.render();
  }

  render() {
    const cutoff = this.cutoff;
    const lists = this.rows.map(map => [...map.values()].filter(r => r.time >= cutoff)
      .sort((a,b) => b.time - a.time || b.stamp.localeCompare(a.stamp)));
    const parts = new Set(lists.flat().map(r => r.a.partition).filter(p => p != null));
    const selected = this.partition.value;
    this.partition.replaceChildren(new Option("All partitions",""));
    for (const p of [...parts].sort((a,b)=>a-b)) this.partition.add(new Option(area(p),String(p)));
    if (selected && parts.has(Number(selected))) this.partition.value = selected;
    const query = this.search.value.trim().toLowerCase();
    lists.forEach((list,i) => {
      const filtered = list.filter(({a}) =>
        (!this.partition.value || String(a.partition) === this.partition.value) &&
        (!query || [a.description,a.code,a.action,a.mode,a.source,friendly(a.source),a.user_number,
          a.user_name,a.codes,a.payload,a.group,area(a.partition)].join(" ").toLowerCase().includes(query)));
      this.table(i,filtered);
    });
  }

  table(i,rows) {
    const card = this.cards[i];
    const header = el("header");
    const icon = el("ha-icon");
    icon.setAttribute("icon", i ? "mdi:format-list-bulleted" : "mdi:shield-lock-outline");
    header.append(icon, el("h2",i ? "Event buffer" : "Arm / disarm history"),
      el("span",rows.length + (rows.length === 1 ? " record" : " records"),"count"));
    card.replaceChildren(header);
    if (!rows.length) {
      card.append(el("div", "No matching records in this period.", "hint"));
      return;
    }
    const pages = Math.ceil(rows.length/this.pageSize);
    this.pages[i] = Math.min(this.pages[i], pages-1);
    const start = this.pages[i]*this.pageSize;
    const table = el("table");
    const titles = i ? ["Time","Partition","Event","Code"] : ["Time","Action","Mode","User","Source","Partition"];
    const head = table.createTHead().insertRow();
    for (const title of [...titles,""]) head.append(el("th",title));
    const body = table.createTBody();
    const date = new Intl.DateTimeFormat(undefined,{month:"short",day:"numeric",timeZone:this.zone});
    const clock = new Intl.DateTimeFormat(undefined,{hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23",timeZone:this.zone});
    for (const {a,stamp,time} of rows.slice(start,start+this.pageSize)) {
      const key = i + "/" + stamp;
      const row = body.insertRow();
      row.className = "entry";
      const when = el("time",clock.format(time));
      when.dateTime = stamp;
      when.append(el("span",date.format(time)));
      const cells = i ? [when,area(a.partition),a.description || "Undecoded record",el("code",a.code || "—")] :
        [when,el("span",a.action === "arm" ? "Armed" : "Disarmed","badge " + a.action),
         friendly(a.mode),user(a),friendly(a.source),area(a.partition)];
      cells.forEach((value,n) => {
        const cell = row.insertCell();
        cell.dataset.field = titles[n];
        cell.append(value);
      });
      const toggle = button("", null);
      toggle.setAttribute("aria-label","Details for " + (a.description || a.action) + " at " + clock.format(time));
      row.insertCell().append(toggle);
      const details = body.insertRow();
      const cell = details.insertCell();
      cell.className = "detail";
      cell.colSpan = titles.length+1;
      const show = () => {
        const open = this.expanded.has(key);
        toggle.textContent = open ? "−" : "+";
        toggle.setAttribute("aria-expanded",String(open));
        details.hidden = !open;
        if (!open || cell.childElementCount) return;
        const dl = el("dl");
        const fields = i ? ["partition","description","code","group","index","payload"] :
          ["partition","action","mode","source","user_number","user_name","codes"];
        for (const field of ["recorded","received_at",...fields]) {
          const v = field === "recorded" ? stamp : a[field];
          if (v == null || v === "") continue;
          dl.append(el("dt",friendly(field)),el("dd",Array.isArray(v) ? v.join(" · ") : v));
        }
        cell.append(dl);
      };
      row.onclick = () => {
        if (!this.expanded.delete(key)) this.expanded.add(key);
        show();
      };
      show();
    }
    const footer = el("footer");
    const move = delta => { this.pages[i] += delta; this.table(i,rows); };
    const prev = button("Previous",()=>move(-1));
    const next = button("Next",()=>move(1));
    prev.disabled = !start;
    next.disabled = this.pages[i] === pages-1;
    footer.append(el("span", (start+1) + "–" + Math.min(start+this.pageSize,rows.length) + " of " + rows.length),prev,next);
    card.append(table,footer);
  }
}

if (!customElements.get("neohub-activity")) {
  customElements.define("neohub-activity", NeoHubActivity);
  window.customCards ??= [];
  window.customCards.push({type:"neohub-activity", name:"NeoHubPro activity",
    description:"Recorded arm/disarm summaries and individual live panel events. Configure both event IDs in YAML."});
}
