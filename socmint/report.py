"""Self-contained HTML report (one file, data embedded, Chart.js + vis-network from CDN)."""
from __future__ import annotations

import html
import json
from pathlib import Path

TEMPLATE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SOCMINT report: __TOPIC__</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#14181f;--mute:#5b6472;--line:#e3e6eb;--accent:#2457d6;--bad:#c0392b;--warn:#b7791f;--ok:#2f855a}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 -apple-system,Segoe UI,Inter,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{background:#0f1724;color:#fff;padding:22px 32px}header h1{margin:0;font-size:20px}header p{margin:4px 0 0;color:#aab3c2}
.badge{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600;background:#e8eefc;color:var(--accent)}
.b-high{background:#fde8e6;color:var(--bad)}.b-medium{background:#fdf2e0;color:var(--warn)}.b-low{background:#eef1f4;color:var(--mute)}
main{max-width:1280px;margin:0 auto;padding:24px 32px}
nav{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:18px}nav a{padding:6px 12px;border-radius:6px;background:var(--card);border:1px solid var(--line);color:var(--ink);text-decoration:none}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:22px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px}.kpi b{display:block;font-size:26px}.kpi span{color:var(--mute);font-size:12px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:18px 20px;margin-bottom:22px}
h2{font-size:16px;margin:0 0 12px}h3{font-size:14px;margin:14px 0 6px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--mute);font-weight:600;background:#fafbfc;position:sticky;top:0}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px}@media(max-width:900px){.grid2{grid-template-columns:1fr}}
.group{border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin-bottom:12px}
.mute{color:var(--mute)}a{color:var(--accent)}ul{margin:6px 0;padding-left:18px}
#net{height:460px;border:1px solid var(--line);border-radius:8px}
.path{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:6px 0}.hop{padding:4px 10px;border-radius:6px;background:#eef3ff;font-weight:600}
.scroll{max-height:520px;overflow:auto}input{padding:6px 10px;border:1px solid var(--line);border-radius:6px;width:280px}
.warn{background:#fff8e6;border-color:#f0d9a8}
</style></head><body>
<header><h1>Coordinated activity &amp; narrative report — <span id="t"></span></h1><p id="sub"></p></header>
<main>
<nav><a href="#narr">Narratives</a><a href="#groups">Coordinated groups</a><a href="#net-s">Network</a><a href="#orig">Origins &amp; spread</a><a href="#posts">Posts</a><a href="#evalSec">Accuracy</a></nav>
<div id="errors"></div>
<div class="kpis" id="kpis"></div>
<section id="narr"><h2>Main narratives</h2>
 <div class="grid2"><div><canvas id="chTime" height="220"></canvas></div><div><canvas id="chPlat" height="220"></canvas></div></div>
 <table id="narrTbl" style="margin-top:14px"></table></section>
<section id="groups"><h2>Groups of accounts that appear to act together</h2><p class="mute">A group is reported only when several independent signals connect its accounts. Treat these as leads for an analyst, not verdicts.</p><div id="groupList"></div></section>
<section id="net-s"><h2>Coordination network</h2><p class="mute">Nodes are accounts in flagged groups (colour = group); edges are the evidence links between them.</p><div id="net"></div></section>
<section id="orig"><h2>Where each narrative started and how it spread</h2><div id="origList"></div></section>
<section id="posts"><h2>Posts</h2><input id="q" placeholder="Filter posts…"> <span class="mute" id="pc"></span><div class="scroll"><table id="postTbl"></table></div></section>
<section id="evalSec"></section>
</main>
<script>
const R = __DATA__;
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const PAL = ["#2457d6","#d6542f","#2f9e6e","#8e44ad","#c99a00","#16a2b8","#e0457b","#6b7a8f","#7cb342","#a0522d"];
const PF = {x:"#14181f",telegram:"#2aa3dd",youtube:"#e02a2a",tiktok:"#25f4ee",instagram:"#c13584",facebook:"#1877f2"};
const m = R.meta;
document.getElementById("t").textContent = m.topic;
document.getElementById("sub").textContent = `${m.since.slice(0,16)} → ${m.until.slice(0,16)} · ${m.platforms.join(", ")} · mode: ${m.mode} · generated ${m.generated_at.slice(0,16)} UTC`;
if (Object.keys(m.collector_errors||{}).length) document.getElementById("errors").innerHTML =
  `<section class="warn"><b>Collector problems:</b><ul>${Object.entries(m.collector_errors).map(([k,v])=>`<li>${esc(k)}: ${esc(v)}</li>`).join("")}</ul></section>`;
const flagged = R.accounts.filter(a=>a.group).length;
const kp = [[m.post_count,"posts"],[m.account_count,"accounts"],[R.narratives.filter(n=>n.id>=0).length,"narratives"],[R.groups.length,"coordinated groups"],[flagged,"accounts in groups"]];
document.getElementById("kpis").innerHTML = kp.map(([v,l])=>`<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("");
const nar = R.narratives.filter(n=>n.id>=0);
const nlab = Object.fromEntries(R.narratives.map(n=>[n.id, n.label]));
// timeline
const buckets = [...new Set(nar.flatMap(n=>n.timeline.map(t=>t.bucket)))].sort();
new Chart(chTime,{type:"line",data:{labels:buckets,datasets:nar.map((n,i)=>{const c={};n.timeline.forEach(t=>c[t.bucket]=(c[t.bucket]||0)+t.count);
 return {label:`#${n.id} ${n.label}`,data:buckets.map(b=>c[b]||0),borderColor:PAL[i%10],backgroundColor:PAL[i%10],tension:.25,pointRadius:0,borderWidth:2}})},
 options:{plugins:{title:{display:true,text:"Volume over time by narrative"},legend:{labels:{boxWidth:10,font:{size:11}}}},scales:{x:{ticks:{maxTicksLimit:10}},y:{beginAtZero:true,title:{display:true,text:"posts"}}}}});
const pfs = m.platforms;
new Chart(chPlat,{type:"bar",data:{labels:nar.map(n=>`#${n.id} ${n.label.slice(0,28)}`),datasets:pfs.map(p=>({label:p,data:nar.map(n=>n.by_platform[p]||0),backgroundColor:PF[p]||"#888"}))},
 options:{indexAxis:"y",plugins:{title:{display:true,text:"Posts per narrative and platform"}},scales:{x:{stacked:true,title:{display:true,text:"posts"}},y:{stacked:true,ticks:{font:{size:11}}}}}});
const gByNar = {}; R.groups.forEach(g=>Object.entries(g.narratives).forEach(([nid,c])=>{(gByNar[nid]=gByNar[nid]||[]).push(`${g.id} (${c})`)}));
narrTbl.innerHTML = `<tr><th>#</th><th>Narrative</th><th>Key terms</th><th>Posts</th><th>Engagement</th><th>Platforms</th><th>Pushed by groups</th><th>Example</th></tr>` +
 R.narratives.map(n=>`<tr><td>${n.id}</td><td><b>${esc(n.label)}</b>${n.summary?`<div class="mute">${esc(n.summary)}</div>`:""}<div class="mute">label: ${n.label_source}</div></td><td>${esc(n.terms.join(", "))}</td><td>${n.volume}</td><td>${n.engagement}</td><td>${Object.entries(n.by_platform).map(([k,v])=>`${k}: ${v}`).join("<br>")}</td><td>${(gByNar[n.id]||[]).join(", ")||"—"}</td><td>${n.samples[0]?`<a href="${esc(n.samples[0].url)}" target="_blank">${esc(n.samples[0].text.slice(0,110))}…</a>`:""}</td></tr>`).join("");
// groups
const acc = Object.fromEntries(R.accounts.map(a=>[a.key,a]));
groupList.innerHTML = R.groups.length ? R.groups.map(g=>`<div class="group"><b>${g.id}</b> <span class="badge b-${g.confidence}">${g.confidence} confidence</span>
 <span class="mute">· ${g.accounts.length} accounts · ${g.post_count} posts · ${Object.entries(g.platforms).map(([k,v])=>`${k} ${v}`).join(", ")} · active ${g.first_seen.slice(0,16)} → ${g.last_seen.slice(0,16)}</span>
 <h3>Why these accounts are grouped</h3><ul>${g.reasons.map(r=>`<li>${esc(r)}</li>`).join("")}</ul>
 <h3>Narratives pushed</h3><div>${Object.entries(g.narratives).map(([k,v])=>`#${k} ${esc(nlab[k]||"")} (${v})`).join(" · ")}</div>
 <h3>Accounts</h3><div class="mute">${g.accounts.map(k=>{const a=acc[k];return `${esc(a.platform)}:@${esc(a.handle)}${a.created_at?` <small>(created ${a.created_at.slice(0,10)})</small>`:""}`}).join(", ")}</div>
 <details><summary>Evidence (${g.evidence.length})</summary><table><tr><th>Signal</th><th>Accounts</th><th>Detail</th><th>Posts</th></tr>${g.evidence.map(e=>`<tr><td>${esc(e.signal)}</td><td>@${esc(e.a)} ↔ @${esc(e.b)}</td><td>${esc(e.detail)}</td><td>${e.posts.map((u,i)=>`<a href="${esc(u)}" target="_blank">link ${i+1}</a>`).join(" ")}</td></tr>`).join("")}</table></details></div>`).join("") : "<p>No coordinated groups met the evidence threshold.</p>";
// network
if (window.vis && R.groups.length){
 const gi = Object.fromEntries(R.groups.flatMap((g,i)=>g.accounts.map(a=>[a,i])));
 const nodes = Object.keys(gi).map(k=>({id:k,label:"@"+acc[k].handle,color:PAL[gi[k]%10],shape:"dot",size:10,font:{size:10},title:`${acc[k].platform} · ${R.groups[gi[k]].id}`}));
 const edges = []; R.groups.forEach(g=>g.evidence.forEach(e=>{const a=g.accounts.find(k=>acc[k].handle===e.a),b=g.accounts.find(k=>acc[k].handle===e.b); if(a&&b) edges.push({from:a,to:b,title:e.signal,color:{color:"#c5ccd8"}})}));
 new vis.Network(document.getElementById("net"),{nodes,edges},{physics:{stabilization:{iterations:200}},interaction:{hover:true}});
} else { document.getElementById("net").innerHTML = "<p class='mute' style='padding:12px'>Network view needs the vis-network script (online) and at least one group.</p>"; }
// origins
origList.innerHTML = R.origins.filter(o=>o.narrative_id>=0).map(o=>`<div class="group"><b>#${o.narrative_id} ${esc(o.label)}</b>
 <div class="path">${o.path.map((p,i)=>`${i?"→":""}<span class="hop" style="border-left:4px solid ${PF[p.platform]||"#888"}">${esc(p.platform)} <small class="mute">${p.time.slice(0,16)} @${esc(p.account)}${p.group?` [${p.group}]`:""}</small></span>`).join("")}</div>
 ${o.bridges.length?`<div class="mute">Explicit cross-platform links: ${o.bridges.map(b=>`${esc(b.hop)} ×${b.count} (first ${b.first.slice(0,16)}, <a href="${esc(b.example)}" target="_blank">example</a>)`).join("; ")}</div>`:""}
 <div class="mute">Share of the first 50 posts from flagged groups: <b>${Math.round(o.coordinated_share_of_first_50*100)}%</b></div>
 <h3>First posts</h3><table><tr><th>Time (UTC)</th><th>Platform</th><th>Account</th><th>Group</th><th>Text</th></tr>${o.first_posts.map(f=>`<tr><td>${f.time.slice(0,16)}</td><td>${esc(f.platform)}</td><td>@${esc(f.account)}</td><td>${f.group||""}</td><td><a href="${esc(f.url)}" target="_blank">${esc(f.text.slice(0,140))}</a></td></tr>`).join("")}</table></div>`).join("");
// posts
const accG = Object.fromEntries(R.accounts.map(a=>[a.key,a.group]));
function drawPosts(f){const rows=R.posts.filter(p=>!f||(p.text+p.account_handle+p.platform).toLowerCase().includes(f)).slice(0,500);
 pc.textContent=`showing ${rows.length} of ${R.posts.length}`;
 postTbl.innerHTML=`<tr><th>Time (UTC)</th><th>Platform</th><th>Account</th><th>Group</th><th>Narr.</th><th>Text</th><th>Media</th><th>Eng.</th><th>Link</th></tr>`+rows.map(p=>`<tr><td>${p.created_at.slice(0,16)}</td><td>${p.platform}</td><td>@${esc(p.account_handle)}</td><td>${accG[p.account_key]||""}</td><td>${p.narrative_id}</td><td>${esc(p.text.slice(0,200))}</td><td>${p.photos.length?`📷${p.photos.length}`:""} ${p.videos.length?`🎬${p.videos.length}`:""}</td><td>${p.engagement}</td><td><a href="${esc(p.url)}" target="_blank">open</a></td></tr>`).join("")}
drawPosts(""); q.oninput=e=>drawPosts(e.target.value.toLowerCase());
// eval
if (R.evaluation){const e=R.evaluation; evalSec.innerHTML=`<h2>Accuracy against planted ground truth (synthetic scenario)</h2>
 <div class="kpis"><div class="kpi"><b>${e.precision}</b><span>precision</span></div><div class="kpi"><b>${e.recall}</b><span>recall</span></div><div class="kpi"><b>${e.f1}</b><span>F1</span></div><div class="kpi"><b>${e.false_positives.length}</b><span>false positive accounts</span></div><div class="kpi"><b>${e.false_negatives.length}</b><span>false negative accounts</span></div></div>
 <table><tr><th>True group</th><th>Members</th><th>Found</th><th>Recall</th><th>Matched to</th></tr>${Object.entries(e.per_true_group).map(([k,v])=>`<tr><td>${k}</td><td>${v.members}</td><td>${v.found}</td><td>${v.recall}</td><td>${JSON.stringify(v.matched_groups)}</td></tr>`).join("")}</table>
 <p class="mute">False positives: ${e.false_positives.map(k=>"@"+esc(acc[k]?.handle||k)).join(", ")||"none"}<br>False negatives: ${e.false_negatives.map(k=>"@"+esc(acc[k]?.handle||k)).join(", ")||"none"}</p>`;}
else evalSec.style.display="none";
</script></body></html>"""


VENDOR = Path(__file__).parent / "vendor"
CDN = {
    "chart.umd.min.js": '<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>',
    "vis-network.min.js": '<script src="https://cdn.jsdelivr.net/npm/vis-network@9.1.9/standalone/umd/vis-network.min.js"></script>',
}


def render_html(result: dict, inline_libs: bool = True) -> str:
    """Libraries are inlined from socmint/vendor so the report works offline and can be emailed;
    falls back to the CDN tags if the vendor files are missing."""
    data = json.dumps(result, ensure_ascii=False, default=str).replace("</", "<\\/")
    page = TEMPLATE
    for fname, tag in CDN.items():
        f = VENDOR / fname
        if inline_libs and f.exists():
            page = page.replace(tag, "<script>" + f.read_text(encoding="utf-8").replace("</script", "<\\/script") + "</script>")
    return page.replace("__DATA__", data).replace("__TOPIC__", html.escape(result["meta"]["topic"]))
