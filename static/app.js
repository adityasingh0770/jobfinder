"use strict";
const $ = id => document.getElementById(id);
const fields = ["keyword","location","category","level","window","status","sort","workplace","match","exclude","source"];
const flags = ["contact","due","strict","profile","archived"];
const states = ["Not applied","Saved","Applied","Interview","Offer","Rejected","Withdrawn"];
const defaults = {sort:"rank", match:"any", window:"any"};
const pageSize = 20;
let mode = "live", tab = "search", offset = 0, sequence = 0, timer, activeJob;
let settings = {boards:[], searches:{}, skills:""};
let pendingCSV = "", importVersion = 0;

function node(tag, text, cls) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
}
function action(text, fn, cls) {
  const button = node("button", text, cls);
  button.onclick = fn;
  return button;
}
function link(job) {
  const a = node("a", job.sample ? "Example ↗" : "Apply ↗");
  a.href = job.apply_url;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}
function notice(message="", error=false) {
  $("notice").textContent = message;
  $("notice").hidden = !message;
  $("notice").classList.toggle("error", error);
}
async function api(path, method="GET", body) {
  const options = {method};
  if (body !== undefined) {
    options.headers = {"Content-Type":"application/json"};
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/api/"+path, options);
  const data = await response.json();
  if (!response.ok) {
    const reason = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail;
    throw new Error(reason || "Request failed. Please try again.");
  }
  return data;
}
function query() {
  const data = {mode, tracked:tab==="tracked"};
  for (const key of fields) data[key] = $(key).value;
  for (const key of flags) data[key] = $(key).checked;
  return data;
}
function setFilters(data={}) {
  for (const key of fields) $(key).value = data[key] ?? defaults[key] ?? "";
  for (const key of flags) $(key).checked = Boolean(data[key]);
  offset = 0;
}
function dateText(value) {
  return value ? new Date(value).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"}) : "Unknown";
}
function dateLabel(job) {
  if (!job.date_at) return "Publication date unknown";
  return job.date_kind + " · " + dateText(job.date_at);
}
function card(job) {
  const article = node("article");
  const top = node("div", undefined, "jobtop");
  const company = node("div", undefined, "company");
  const name = node("div");
  const open = () => showJob(job);
  name.append(action(job.title, open, "jobtitle"), node("p", job.company+" · "+job.location));
  company.append(node("span", job.company.slice(0,2).toUpperCase(), "avatar"), name);
  top.append(company, node("span", job.score+" pts", "score"));
  const tags = node("div", undefined, "tags");
  const tag = (text, cls="") => tags.append(node("span",text,cls));
  tag(job.category);
  tag(job.eligibility, job.eligibility==="Entry-level" ? "fresh" : "");
  if (job.workplace!=="Unknown") tag(job.workplace);
  if (job.recency==="1h" || job.recency==="24h") tag("Published ≤"+job.recency, "fresh");
  if (job.status!=="Not applied") tag(job.status, "fresh");
  if (job.due) tag("Follow-up due "+job.follow_up, "warn");
  if (!job.active) tag("Archived", "warn");
  if (job.email) tag("Contact listed");
  const info = node("div", undefined, "bar");
  const controls = node("div", undefined, "actions");
  controls.append(action("Details & notes",open));
  if (job.active && !job.sample) controls.append(link(job));
  info.append(node("small",job.source+" · "+dateLabel(job)), controls);
  article.append(top,tags);
  if (job.matches.length) article.append(node("p","Matched · "+job.matches.join(", "), "excerpt"));
  if (job.description) article.append(node("p",job.description,"excerpt"));
  article.append(info);
  return article;
}
function report(item) {
  const block = node("div",undefined,"event");
  block.append(node("strong", item.board+" · "+item.state));
  if (item.at) block.append(node("p", dateText(item.at)));
  block.append(node("p", [item.received+" received", item.added+" new", item.changed+" updated",
    item.archived+" archived", item.restored+" reopened", item.skipped+" skipped", item.requests+" requests"].join(" · ")));
  if (item.detail) block.append(node("p",item.detail));
  return block;
}
async function refresh() {
  clearTimeout(timer);
  const seq = ++sequence;
  $("workspace").hidden = tab==="runs" || tab==="inbox";
  $("inbox").hidden = tab!=="inbox";
  $("addOpen").hidden = mode==="demo";
  $("history").hidden = tab!=="runs";
  $("heading").textContent = {search:"Find your next role",tracked:"Your applications",inbox:"Your inbox",runs:"Sync history"}[tab];
  $("mode").textContent = tab==="runs" ? "EMPLOYER FEEDS" : mode==="demo" ? "DEMO · FICTIONAL LISTINGS" : "PERSONAL WORKSPACE";
  $("demo").textContent = mode==="demo" ? "Exit demo" : "Try demo";
  for (const button of document.querySelectorAll("[data-tab]")) button.classList.toggle("active", button.dataset.tab===tab);
  try {
    if (tab==="inbox") {
      await displayInbox(seq);
      return;
    }
    if (tab==="runs") {
      const [runs, cfg] = await Promise.all([api("runs"),api("preferences")]);
      if (sequence!==seq) return;
      $("scheduleStatus").textContent=(cfg.interval ? "Next automatic refresh · "+dateText(cfg.next_sync) : "Automatic refresh is off")+
        (cfg.last_auto ? " · Last automatic run "+dateText(cfg.last_auto.at)+" · "+cfg.last_auto.summary : "");
      $("reports").replaceChildren(...runs.map(report));
      if (!runs.length) $("reports").append(node("p","No sync attempts yet."));
      return;
    }
    const params = new URLSearchParams(query());
    $("export").href = "/api/export?"+params;
    params.set("limit",pageSize);
    params.set("offset",offset);
    const data = await api("jobs?"+params);
    if (sequence!==seq) return;
    if (offset && offset>=data.total) {
      offset = 0;
      return refresh();
    }
    $("total").textContent = data.total;
    $("entry").textContent = data.stats.entry_level;
    $("recent").textContent = data.stats.last_24h;
    $("applied").textContent = data.stats.applied;
    $("dueCount").textContent = data.stats.due;
    $("countText").textContent = tab==="tracked" ? "Tracked roles" : "Opportunities";
    $("analysis").hidden = !data.insights.length;
    $("analysisCount").textContent = "Mentions across "+data.total+" results, counted once per job. A mention may be optional.";
    $("distribution").replaceChildren(...data.insights.map(item=>{
      const line=node("div",undefined,"signal");
      const bar=node("progress");
      bar.max=data.total;
      bar.value=item.jobs;
      line.append(node("span",item.skill),bar,node("span",String(item.jobs)),node("small",item.listed?"In profile":""));
      return line;
    }));
    $("jobs").replaceChildren(...data.jobs.map(card));
    if (!data.jobs.length) {
      const empty = node("div",undefined,"empty");
      empty.append(node("h2",tab==="tracked" ? "No applications in this view" : "No matching roles"));
      empty.append(node("p",tab==="tracked" ? "Open a role in Explore and change its stage to start tracking." :
        mode==="demo" ? "Clear a filter to see more examples." : "Sync employer boards, import a CSV or try the fictional demo."));
      empty.append(action("Clear filters", reset));
      if (mode==="live") empty.append(action("Try demo", toggleDemo,"primary"));
      $("jobs").append(empty);
    }
    $("pages").hidden = data.total<=pageSize;
    $("pageInfo").textContent = (offset+1)+"–"+Math.min(data.total,offset+pageSize)+" of "+data.total;
    $("prev").disabled = offset===0;
    $("next").disabled = offset+pageSize>=data.total;
  } catch (error) {
    if (seq===sequence) notice(error.message,true);
  }
}
function reset() {
  setFilters({archived:tab==="tracked"});
  $("saved").value = "";
  $("forget").hidden = true;
  refresh();
}
function chooseTab(next) {
  inboxName=""; inboxOffset=0;
  tab = next;
  notice();
  reset();
}
async function toggleDemo() {
  try {
    if (mode==="live") {
      await api("demo","POST");
      mode = "demo";
    } else mode = "live";
    chooseTab("search");
  } catch (error) { notice(error.message,true); }
}
async function showJob(listing) {
  try {
    const job = await api("jobs/"+listing.id);
    activeJob = job;
    $("title").textContent = job.title;
    $("meta").textContent = [job.company,job.location,job.employment,dateLabel(job),"First seen "+dateText(job.first_seen)].join(" · ");
    const b = listing.breakdown || job.breakdown;
    $("why").textContent = "Score "+(listing.score??job.score)+" · experience "+b.experience+" · publication "+b.publication+
        " · relevance "+b.relevance+". "+job.eligibility_reason+
        (listing.missing?.length ? ". Keywords absent from listing: "+listing.missing.join(", ") : "");
    $("description").textContent = job.description || "See the original listing for details.";
    $("email").textContent = job.email ? job.email+"\n"+job.email_evidence : "No recruiting inbox identified. Use the employer listing.";
    $("stage").value = job.status;
    $("follow").value = job.follow_up;
    $("notes").value = job.notes;
    $("apply").hidden = !job.active || Boolean(job.sample);
    $("apply").href = job.apply_url;
    $("detailError").textContent = "";
    $("timeline").replaceChildren(...job.history.map(e => node("div", dateText(e.at)+" · "+e.event+" · "+e.detail, "event")));
    for (const d of $("detail").querySelectorAll("details")) d.open=false;
    if (!$("detail").open) $("detail").showModal();
  } catch (error) { notice(error.message,true); }
}
$("update").onclick = async () => {
  $("update").disabled = true;
  try {
    await api("jobs/"+activeJob.id,"PATCH",{status:$("stage").value,notes:$("notes").value,
      follow_up:$("follow").value,revision:activeJob.revision});
    $("detail").close();
    await refresh();
  } catch (error) { $("detailError").textContent=error.message; }
  finally { $("update").disabled=false; }
};
function loadSaved(searches) {
  settings.searches=searches;
  $("saved").replaceChildren(new Option("Select a search",""));
  for (const name of Object.keys(searches)) $("saved").add(new Option(name,name));
  $("forget").hidden=true;
}
$("saved").onchange = async () => {
  const q=settings.searches[$("saved").value];
  $("forget").hidden=!q;
  if (!q) return;
  try {
    if (q.mode==="demo") await api("demo","POST");
    mode=q.mode;
    tab=q.tracked ? "tracked" : "search";
    setFilters(q);
    refresh();
  } catch (error) { notice(error.message,true); }
};
$("forget").onclick=async()=>{
  try { loadSaved(await api("searches?name="+encodeURIComponent($("saved").value),"DELETE")); }
  catch (error) { notice(error.message,true); }
};
$("saveSearch").onclick=()=>{
  $("searchName").value=$("saved").value;
  $("saveError").textContent="";
  $("saveDialog").showModal();
};
$("confirmSearch").onclick=async()=>{
  try {
    const name=$("searchName").value.trim();
    loadSaved(await api("searches","POST",{name,filters:query()}));
    $("saved").value=name;
    $("forget").hidden=false;
    $("saveDialog").close();
  } catch (error) { $("saveError").textContent=error.message; }
};
$("extract").onclick=async()=>{
  if (!$("resume").value.trim()) return;
  try {
    const data=await api("skills","POST",{text:$("resume").value});
    $("resume").value="";
    $("suggestions").textContent=data.skills.length ? data.skills.join(", ") : "No known skills found. Add skills manually.";
    if (data.skills.length) $("suggestions").append(action("Use these skills",()=>{
      $("skills").value=data.skills.join(", ").slice(0,250);
    },"link"));
  } catch(error) { $("suggestions").textContent=error.message; }
};
$("config").onclose=()=>{ $("resume").value=""; $("suggestions").replaceChildren(); };
function openConfig() {
  $("interval").value=String(settings.interval||0);
  $("boards").value=settings.boards.join("\n");
  $("skills").value=settings.skills;
  if (!$("syncRun").disabled) $("syncReport").replaceChildren();
  $("config").showModal();
}
$("preset").onclick=()=>{
  const boards=new Set([...$("boards").value.split("\n").filter(Boolean),"greenhouse:airbnb","lever:hevodata","ashby:secfix"]);
  $("boards").value=[...boards].join("\n");
};
async function saveConfig(sync) {
  const boards=$("boards").value.split(/[\n,]+/).map(v=>v.trim()).filter(Boolean);
  $("syncRun").disabled=$("savePrefs").disabled=true;
  try {
    if (sync && !boards.length) throw new Error("Add at least one employer board.");
    settings=await api("preferences","PUT",{boards,skills:$("skills").value,interval:Number($("interval").value)});
    $("boards").value=settings.boards.join("\n");
    if (sync) {
      $("syncReport").textContent="Fetching employer feeds…";
      const result=await api("sync","POST",{boards:settings.boards});
      $("syncReport").replaceChildren(...result.boards.map(report));
      mode="live";
      chooseTab("search");
      notice("Sync finished. Check Sync history for skipped rows and board errors.");
    } else {
      $("config").close();
      refresh();
    }
  } catch (error) { $("syncReport").textContent=error.message; }
  finally { $("syncRun").disabled=$("savePrefs").disabled=false; }
}
$("importOpen").onclick=()=>{
  importVersion++;
  $("file").value="";
  $("preview").textContent="";
  $("commit").disabled=true;
  $("importDialog").showModal();
};
$("file").onchange=async()=>{
  const version=++importVersion;
  $("commit").disabled=true;
  const file=$("file").files[0];
  if (!file) return;
  try {
    if (file.size>2000000) throw new Error("File exceeds 2 MB.");
    const text=await file.text();
    const result=await api("import","POST",{text});
    if (version!==importVersion) return;
    pendingCSV=text;
    $("preview").textContent=[result.valid+" new · "+result.existing+" existing · "+result.invalid+" skipped",
      ...result.issues.map(r=>"Line "+r.line+" · "+r.issue)].join("\n");
    $("commit").disabled=!result.valid;
  } catch (error) { if (version===importVersion) $("preview").textContent=error.message; }
};
$("commit").onclick=async()=>{
  $("commit").disabled=true;
  try {
    const result=await api("import","POST",{text:pendingCSV,commit:true});
    $("importDialog").close();
    pendingCSV="";
    mode="live";
    chooseTab("search");
    notice(result.valid+" new listings imported.");
  } catch (error) { $("preview").textContent=error.message; }
};
for (const status of states) {
  $("status").add(new Option(status,status));
  $("stage").add(new Option(status,status));
}
for (const key of [...fields,...flags]) $(key).oninput=()=>{
  if (key==="profile" && $("profile").checked && !settings.skills) {
    $("profile").checked=false;
    openConfig();
    return;
  }
  if (key==="strict" && $("strict").checked && $("window").value==="unknown") $("window").value="any";
  if (key==="window" && $("window").value==="unknown") $("strict").checked=false;
  offset=0;
  sequence++;
  clearTimeout(timer);
  timer=setTimeout(refresh,160);
};
for (const button of document.querySelectorAll("[data-close]")) button.onclick=()=>button.closest("dialog").close();
for (const button of document.querySelectorAll("[data-tab]")) button.onclick=()=>chooseTab(button.dataset.tab);
$("prev").onclick=()=>{offset=Math.max(0,offset-pageSize);refresh();};
$("next").onclick=()=>{offset+=pageSize;refresh();};
$("settings").onclick=$("syncOpen").onclick=openConfig;
$("syncRun").onclick=()=>saveConfig(true);
$("savePrefs").onclick=()=>saveConfig(false);
$("reset").onclick=reset;
$("demo").onclick=toggleDemo;
if (matchMedia("(max-width:680px)").matches) {
  $("filters").classList.add("folded");
  const expand=action("Show",()=>{
    expand.textContent=$("filters").classList.toggle("folded") ? "Show" : "Hide";
  });
  $("filters").querySelector(".bar").append(expand);
}
let inboxName="", inboxOffset=0;
function showGroup(name="", start=0) {
  inboxName=name;
  inboxOffset=start;
  refresh();
}
async function displayInbox(seq) {
  const params=new URLSearchParams({mode,offset:inboxOffset});
  if (inboxName) params.set("name",inboxName);
  const result=await api("inbox?"+params);
  if (seq!==sequence) return;
  $("calendar").href="/api/calendar.ics?mode="+mode;
  $("allDue").textContent="All due ("+result.due_count+")";
  $("allDue").disabled=!result.due_count;
  const list=$("dueList");
  list.replaceChildren();
  if (!result.due_count) list.append(node("p","No follow-ups due today."));
  for (const job of result.due) {
    const row=node("div",undefined,"bar inboxRow");
    row.append(action(job.title+" · "+job.company,()=>showJob(job),"jobtitle"),
      node("small",job.status+" · "+job.follow_up));
    list.append(row);
  }
  const container=$("messages");
  container.replaceChildren();
  if (inboxName) container.append(action("← All searches",()=>showGroup(),"link"));
  if (!result.groups.length) container.append(node("p","Save filters in Explore to start watching for matches."));
  for (const group of result.groups) {
    const section=node("section",undefined,"watch");
    const header=node("div",undefined,"bar");
    header.append(node("h3",group.name+" · "+group.count+" new"));
    if (group.count) {
      const read=action("Mark all "+group.count+" reviewed",async()=>{
        read.disabled=true;
        try {
          await api("inbox/read","POST",{name:group.name,through:result.through});
          showGroup();
        } catch(error) { read.disabled=false; notice(error.message,true); }
      });
      header.append(read);
    }
    section.append(header,...group.jobs.map(card));
    if (!inboxName && group.count>3) section.append(action("See all matches",()=>showGroup(group.name)));
    if (inboxName && inboxOffset>0) section.append(action("Previous",()=>showGroup(group.name,Math.max(0,inboxOffset-10))));
    if (inboxName && group.count>inboxOffset+10) section.append(action("Next",()=>showGroup(group.name,inboxOffset+10)));
    container.append(section);
  }
}
$("allDue").onclick=()=>{
  tab="search";
  setFilters({due:true,archived:true,sort:"followup"});
  refresh();
};
$("refreshInbox").onclick=()=>showGroup();
$("markApplied").onclick=()=>{ $("stage").value="Applied"; };
$("week").onclick=()=>{
  const due=new Date();
  due.setDate(due.getDate()+7);
  $("follow").value=[due.getFullYear(),String(due.getMonth()+1).padStart(2,"0"),String(due.getDate()).padStart(2,"0")].join("-");
};
$("clearFollow").onclick=()=>{ $("follow").value=""; };
$("addOpen").onclick=()=>{
  $("addForm").reset();
  $("addError").textContent="";
  $("addDialog").showModal();
};
$("addForm").onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget;
  const submit=form.querySelector("button");
  submit.disabled=true;
  try {
    const result=await api("capture","POST",Object.fromEntries(new FormData(form)));
    $("addDialog").close();
    mode="live";
    chooseTab("search");
    notice(result.added?"Listing added. Choose a stage to track it.":"This job is already in your workspace.");
    await showJob(result);
  } catch(error) { $("addError").textContent=error.message; }
  finally { submit.disabled=false; }
};
api("preferences").then(value=>{settings=value;loadSaved(value.searches);}).catch(e=>notice(e.message,true));
refresh();
