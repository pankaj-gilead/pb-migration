"""Self-contained HTML report for one pipeline run.

The report embeds the run's results as JSON and renders them with a small
inline script, so it opens offline from disk (double-click) or through the
local demo server (python demo/server.py -> /runs). No external resources.
"""

import json
from html import escape

STATUS_HELP = {
    "processed": ("ok", "Text extracted (embedded or via Windows OCR), classified, template-matched and "
                        "metadata extracted."),
    "ocr_required": ("warn", "PDF has no text layer (scanned/image-only) and OCR was off, failed, or found no text."),
    "insufficient_text": ("warn", "PDF has some text but less than the minimum; may be partly scanned."),
    "no_extractable_text": ("warn", "File opened but contained no text."),
    "unsupported_format": ("muted", "File type is not one of PDF, DOCX, XLSX, TXT, CSV (or has no extension)."),
    "parse_error": ("err", "File is corrupt or could not be opened."),
    "skipped_size_limit": ("muted", "File is larger than the configured size limit."),
    "skipped_unchanged": ("muted", "Incremental mode: unchanged since the last successful run."),
    "duplicate_content": ("muted", "Identical content was already processed in this run."),
    "download_error": ("err", "File could not be downloaded from SharePoint."),
    "access_denied": ("err", "SharePoint returned 401/403 for this file."),
    "error": ("err", "Unexpected processing error; see the reason column."),
    "listed": ("muted", "Discovery only (--list-only); content was not downloaded."),
}

FIELD_GROUPS = [
    ("Business metadata", ["type_of_document", "third_party_type", "third_party_category", "country_territory",
                           "nature_of_relationship", "therapeutic_area", "service_line_category"]),
    ("SDEA metadata", ["main_business_agreement", "organization", "protocol", "effective_date", "products"]),
    ("Additional fields", ["third_party_name", "agreement_title", "agreement_type", "agreement_status",
                           "agreement_version", "execution_date", "expiration_date", "agreement_parties",
                           "related_agreement", "related_agreement_date", "product_names", "active_ingredients",
                           "regulatory_responsibilities", "safety_reporting_timelines",
                           "termination_conditions", "contractual_obligations", "financial_terms"]),
]

STYLE = """
:root{--bg:#f3f6fb;--card:#fff;--ink:#17263d;--muted:#64748b;--line:#e1e8f2;--ok:#087f5b;--okbg:#e6f6ef;
--warn:#8a5a00;--warnbg:#fff3dc;--err:#b42318;--errbg:#fee9e7;--mut:#475569;--mutbg:#eef2f7;--blue:#2463e6}
*{box-sizing:border-box}body{margin:0;font:14px/1.55 'Segoe UI',Arial,sans-serif;background:var(--bg);color:var(--ink)}
header.top{background:#102a49;color:#fff;padding:22px 34px}header.top h1{margin:0;font-size:24px}
header.top p{margin:4px 0 0;color:#c7d7ee}main{max-width:1500px;margin:auto;padding:24px 34px}
.notice{border:1px solid #b9ccef;background:#eaf2ff;border-radius:10px;padding:12px 16px;color:#2d4b78;margin-bottom:18px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:14px;margin-bottom:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}
.card .n{font-size:30px;font-weight:800}.card .l{color:var(--muted);font-weight:600;font-size:13px}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;margin-bottom:18px}
h2{font-size:17px;margin:0 0 12px}h3{font-size:14px;margin:18px 0 8px;color:#2b4a72}
table{width:100%;border-collapse:collapse}th{font-size:11px;text-transform:uppercase;letter-spacing:.6px;color:#62758e;
background:#f8fafd;text-align:left;padding:10px 12px;position:sticky;top:0}td{padding:10px 12px;border-top:1px solid #edf1f6;vertical-align:top}
tbody tr.row{cursor:pointer}tbody tr.row:hover td{background:#f5f9ff}tr.sel td{background:#e8f0ff!important}
.pill{display:inline-block;border-radius:999px;padding:2px 10px;font-size:11px;font-weight:700;white-space:nowrap}
.ok{background:var(--okbg);color:var(--ok)}.warn{background:var(--warnbg);color:var(--warn)}.err{background:var(--errbg);color:var(--err)}
.muted{background:var(--mutbg);color:var(--mut)}.fname{font-weight:650;color:#25466e;word-break:break-word}
.tools{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}input,select{font:inherit;border:1px solid #d2ddeb;border-radius:8px;padding:8px 10px}
input{min-width:260px}.tablewrap{max-height:560px;overflow:auto;border:1px solid var(--line);border-radius:10px}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px}.kv div{background:#f7faff;border:1px solid #e5edf7;border-radius:8px;padding:9px 12px;overflow-wrap:anywhere}
.kv b{display:block;font-size:12px;color:#526a85}.ev{color:#475569;font-size:12px;max-width:520px}.small{font-size:12px;color:var(--muted)}
.legend td{padding:7px 12px}#detail{display:none}#detail.show{display:block}
"""

SCRIPT = """
(()=>{'use strict';
const data=JSON.parse(document.getElementById('run-data').textContent);
const help=JSON.parse(document.getElementById('status-help').textContent);
const groups=JSON.parse(document.getElementById('field-groups').textContent);
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=v=>v===null||v===undefined||v===''||(Array.isArray(v)&&!v.length)?'<span class="small">—</span>':Array.isArray(v)?v.map(esc).join('<br>'):esc(v);
const pill=s=>`<span class="pill ${(help[s]||['muted'])[0]}">${esc(s)}</span>`;
const docs=data.documents;
const statuses=[...new Set(docs.map(d=>d.processing.status))].sort();
$('status').innerHTML='<option value="">All statuses</option>'+statuses.map(s=>`<option>${esc(s)}</option>`).join('');
function rows(){const q=$('q').value.toLowerCase(),st=$('status').value;
 const list=docs.map((d,i)=>[d,i]).filter(([d])=>(!st||d.processing.status===st)&&(!q||JSON.stringify([d.file,d.classification,d.template_match]).toLowerCase().includes(q)));
 $('count').textContent=`Showing ${list.length} of ${docs.length} documents. Click a row for full details.`;
 $('rows').innerHTML=list.map(([d,i])=>{const c=d.classification||{},t=d.template_match||{},r=d.review||{};
  return `<tr class="row" data-i="${i}"><td class="fname">${esc(d.file.relative_path||d.file.file_name)}</td><td>${pill(d.processing.status)}</td>
  <td>${fmt(c.family)}</td><td>${t.best_template?esc(t.best_template):t.status?`<span class="small">${esc(t.status)}</span>`:'—'}</td><td>${t.confidence?`<span class="pill ${t.confidence==='high'?'ok':t.confidence==='medium'?'warn':'muted'}">${esc(t.confidence)}</span>`:'—'}</td>
  <td>${r.fields_requiring_review?r.fields_requiring_review.length:'—'}</td><td class="ev">${esc(d.processing.reason||'')}</td></tr>`}).join('')||'<tr><td colspan="7" class="small">No documents match.</td></tr>';}
function detail(i){const d=docs[i],f=d.file,p=d.processing,c=d.classification,t=d.template_match,b=d.business_metadata;
 document.querySelectorAll('tr.sel').forEach(x=>x.classList.remove('sel'));const tr=document.querySelector(`tr[data-i="${i}"]`);if(tr)tr.classList.add('sel');
 let h=`<h2>${esc(f.file_name)}</h2><p>${pill(p.status)} <span class="small">${esc((help[p.status]||['',''])[1])}</span></p>`;
 if(p.reason)h+=`<p class="small"><b>Reason:</b> ${esc(p.reason)}</p>`;
 const kv=o=>'<div class="kv">'+Object.entries(o).map(([k,v])=>`<div><b>${esc(k.replace(/_/g,' '))}</b>${fmt(typeof v==='object'&&v&&!Array.isArray(v)?JSON.stringify(v):v)}</div>`).join('')+'</div>';
 h+='<h3>File</h3>'+kv(Object.assign({},f,d.source_metadata&&{created_by:d.source_metadata.created_by,modified_by:d.source_metadata.modified_by}));
 if(p.parse_details&&Object.keys(p.parse_details).length){const pd=Object.assign({},p.parse_details);delete pd.page_text_chars;h+='<h3>Parsing</h3>'+kv(pd);}
 if(d.permissions&&d.permissions.status)h+='<h3>Permissions</h3>'+kv({status:d.permissions.status,inherited:d.permissions.inherited,note:d.permissions.note});
 if(d.register){const rg=d.register,rr=rg.record||{};h+='<h3>Document register</h3>'+kv({register_status:rg.status,document_id:rg.document_id,contract_id:rr.ContractID,register_name:rr.Name,register_document_type:rr.DocumentType,class_type:rr.Classtype,created:rr.CreationDate,document_type_check:rg.document_type_check});}
 if(c)h+='<h3>1. Classification — what type of document is this?</h3>'+kv({family:c.family,method:c.method,rule_score:c.rule_score,matched_terms:c.matched_terms});
 if(t){const cand=a=>`${a.template} (match ${a.match_score}; repository ${a.repository_score})`;h+='<h3>2. Template matching — which known template is most similar?</h3>'+(t.note?`<p class="small"><b>Note:</b> ${esc(t.note)}</p>`:'')+kv({status:t.status,best_template:t.best_template,match_score:t.score,score_margin:t.score_margin,confidence:t.confidence,review_required:t.review_required,extraction_rule_set:t.extraction_rule_set,alternatives:(t.alternatives||[]).map(cand),closest_reference_templates:(t.closest_reference_templates||[]).map(cand),ranking:t.ranking});
  if(t.evidence&&t.evidence.matched_headings&&t.evidence.matched_headings.length)h+=`<p class="small"><b>Matched headings:</b> ${t.evidence.matched_headings.map(esc).join(' · ')}</p>`;}
 if(b){h+='<h3>3. Extracted metadata</h3>';
  for(const [title,names] of groups){h+=`<h3 style="margin-top:12px">${esc(title)}</h3><div class="tablewrap" style="max-height:none"><table><thead><tr><th>Field</th><th>Value</th><th>Type</th><th>Confidence</th><th>Review</th><th>Source / method</th><th>Evidence</th></tr></thead><tbody>`+
   names.map(n=>{const x=b[n]||{};const rv=x.review_status==='accepted'?'ok':x.review_status==='missing'?'muted':'warn';
    return `<tr><td><b>${esc(n.replace(/_/g,' '))}</b></td><td>${fmt(x.value)}${x.alternatives?`<div class="small">Also found: ${x.alternatives.map(esc).join(', ')}</div>`:''}${x.note?`<div class="small">${esc(x.note)}</div>`:''}</td><td>${fmt(x.value_type)}</td><td>${fmt(x.confidence)}</td><td><span class="pill ${rv}">${esc(x.review_status||'')}</span></td><td class="small">${esc(x.source||'')}<br>${esc(x.method||'')}</td><td class="ev">${fmt(x.evidence)}</td></tr>`}).join('')+'</tbody></table></div>';}}
 $('detail').innerHTML=h;$('detail').classList.add('show');$('detail').scrollIntoView({behavior:'smooth'});}
$('rows').addEventListener('click',e=>{const r=e.target.closest('tr.row');if(r)detail(+r.dataset.i)});
$('q').addEventListener('input',rows);$('status').addEventListener('change',rows);rows();
})();
"""


def _json_script(element_id, payload):
    text = json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/")
    return f'<script type="application/json" id="{element_id}">{text}</script>'


def render_run_report(run_info, records):
    counts = run_info.get("status_counts") or {}
    total = len(records)
    title = f"Pipeline run - {run_info.get('source', '')} - {run_info.get('started_at_utc', '')[:19]}"
    location = run_info.get("site_url") or run_info.get("root") or ""
    if run_info.get("library"):
        location += f" / {run_info['library']}"

    cards = [("Documents", total, "")]
    ocr_count = sum(1 for r in records if "windows_ocr" in ((r.get("processing") or {}).get("extraction_method") or ""))
    if ocr_count:
        cards.append(("Read with OCR", ocr_count, "warn"))
    for status in ("processed", "ocr_required", "unsupported_format", "parse_error", "error"):
        if counts.get(status):
            cards.append((status.replace("_", " ").capitalize(), counts[status], STATUS_HELP[status][0]))
    for status, count in sorted(counts.items()):
        if status not in ("processed", "ocr_required", "unsupported_format", "parse_error", "error"):
            cards.append((status.replace("_", " ").capitalize(), count, STATUS_HELP.get(status, ("muted",))[0]))
    card_html = "".join(
        f'<div class="card"><div class="l">{escape(label)}</div>'
        f'<div class="n {cls}" style="background:none">{n}</div></div>'
        for label, n, cls in cards)

    legend = "".join(
        f'<tr><td><span class="pill {css}">{escape(s)}</span></td><td>{counts.get(s, 0)}</td>'
        f'<td>{escape(meaning)}</td></tr>'
        for s, (css, meaning) in STATUS_HELP.items() if counts.get(s))

    errors = "".join(f"<li>{escape(e)}</li>" for e in run_info.get("errors") or [])
    error_html = f'<div class="panel"><h2>Run errors</h2><ul>{errors}</ul></div>' if errors else ""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>{STYLE}</style></head><body>
<header class="top"><h1>Document Pipeline Report</h1>
<p>{escape(run_info.get('source', '').capitalize())} · {escape(location)} ·
started {escape(run_info.get('started_at_utc', '')[:19])} UTC</p></header>
<main>
<div class="notice"><b>How to read this report.</b> Classification answers "what type of document is this?";
template matching answers "which known model template is it most similar to?". Template candidates are
<b>unverified</b> similarity rankings, and confidence levels are rule-based labels, not probabilities.
Fields marked <i>review_required</i> must be checked against the original document. Documents read with
Windows OCR (see <i>extraction method</i>) can contain recognition errors, so all their fields require review.
Contains confidential extracted data — do not share outside approved channels.</div>
<div class="cards">{card_html}</div>
{error_html}
<div class="panel"><h2>What the statuses mean</h2><table class="legend">
<thead><tr><th>Status</th><th>Count</th><th>Meaning</th></tr></thead><tbody>{legend}</tbody></table></div>
<div class="panel"><h2>Documents</h2><div class="tools"><input id="q" placeholder="Search file, family, template..." aria-label="Search">
<select id="status" aria-label="Filter by status"></select><span class="small" id="count"></span></div>
<div class="tablewrap"><table><thead><tr><th>File</th><th>Status</th><th>Document family</th><th>Best template candidate</th>
<th>Template confidence</th><th>Fields to review</th><th>Reason</th></tr></thead><tbody id="rows"></tbody></table></div></div>
<div class="panel" id="detail"></div>
</main>
{_json_script("run-data", {"run": run_info, "documents": records})}
{_json_script("status-help", STATUS_HELP)}
{_json_script("field-groups", FIELD_GROUPS)}
<script>{SCRIPT}</script></body></html>"""
