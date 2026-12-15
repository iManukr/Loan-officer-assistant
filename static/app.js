const money = n => `KES ${Number(n || 0).toLocaleString('en-KE')}`;
const recommendation = person => person.recommended == null ? 'Needs human review' : money(person.recommended);
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const initials = name => name.split(' ').slice(0,2).map(part => part[0]).join('').toUpperCase();
const $ = selector => document.querySelector(selector);
let applicants = [];
let toastTimer;
let assistantSession = sessionStorage.getItem('sautiAssistantSession') || (() => {
  const value = crypto.randomUUID(); sessionStorage.setItem('sautiAssistantSession', value); return value;
})();

async function api(url, options) {
  const response = await fetch(url, options);
  const contentType = response.headers.get('content-type') || '';
  let payload;
  if (contentType.includes('application/json')) {
    try { payload = await response.json(); }
    catch { throw new Error(`The server returned invalid JSON (${response.status}). Please retry.`); }
  } else {
    const body = (await response.text()).trim();
    if (!response.ok) throw new Error(body || `Request failed (${response.status}).`);
    throw new Error(`The server returned an unexpected response (${response.status}). Please retry.`);
  }
  if (!response.ok) throw new Error(payload.detail || payload.reply || `Request failed (${response.status}).`);
  return payload;
}
function showToast(message) {
  const toast = $('#toast'); toast.textContent = message; toast.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => toast.classList.remove('show'), 3300);
}
function riskClass(band) { return `risk-${String(band).toLowerCase()}`; }
function applicantCard(person) {
  return `<article class="applicant-card" data-applicant="${escapeHtml(person.applicant_id)}" tabindex="0" role="button" aria-label="Open ${escapeHtml(person.name)} profile">
    <div class="applicant-top"><div class="person"><div class="person-avatar">${escapeHtml(initials(person.name))}</div><div><div class="person-name">${escapeHtml(person.name.replace(' (fictional)',''))}</div><div class="person-business">${escapeHtml(person.business)}</div></div></div><span class="risk-badge ${riskClass(person.band)}">${escapeHtml(person.band)} risk</span></div>
    <div class="card-score"><span class="score-label">Indicative score</span><span class="score-number">${person.score}<small> / 100</small></span></div><div class="mini-meter"><span style="width:${person.score}%"></span></div>
    <div class="card-details"><div><div class="request-label">INDICATIVE / REQUESTED</div><div class="request-amount">${escapeHtml(recommendation(person))} <span style="color:#aaa096;font-weight:400">/ ${money(person.requested)}</span></div><small>${escapeHtml(person.decision_status)}</small></div><span class="card-open">View profile&nbsp; →</span></div></article>`;
}
async function loadDashboard() {
  const data = await api('/api/dashboard'); applicants = data.applicants;
  $('#m-applicants').textContent = String(applicants.length).padStart(2,'0');
  $('#m-review').textContent = String(data.review_count).padStart(2,'0');
  $('#m-requested').textContent = money(data.portfolio_requested);
  $('#m-transactions').textContent = data.transaction_count.toLocaleString();
  $('#applicant-count').textContent = String(applicants.length).padStart(2,'0');
  $('#nav-count').textContent = applicants.length;
  $('#applicant-list').innerHTML = applicants.map(applicantCard).join('');
  $('#category-filter').insertAdjacentHTML('beforeend', data.categories.map(c=>`<option value="${escapeHtml(c)}">${escapeHtml(c.replaceAll('_',' '))}</option>`).join(''));
  $('#person-filter').insertAdjacentHTML('beforeend', applicants.map(p=>`<option value="${escapeHtml(p.applicant_id)}">${escapeHtml(p.applicant_id)}</option>`).join(''));
  $('#applicant-list').addEventListener('click', event => { const card=event.target.closest('[data-applicant]'); if(card) openApplicant(card.dataset.applicant); });
  $('#applicant-list').addEventListener('keydown', event => { const card=event.target.closest('[data-applicant]'); if(card&&(event.key==='Enter'||event.key===' ')){event.preventDefault();openApplicant(card.dataset.applicant);} });
}
async function loadTransactions() {
  const params = new URLSearchParams();
  const person=$('#person-filter').value,category=$('#category-filter').value,search=$('#transaction-search').value.trim();
  if(person)params.set('applicant_id',person); if(category)params.set('category',category);if(search)params.set('search',search);params.set('limit','10');
  try {
    const {transactions,count}=await api(`/api/transactions?${params}`);
    $('#transaction-count').textContent=`Showing ${count} recent transaction${count===1?'':'s'}`;
    $('#transaction-rows').innerHTML=transactions.length?transactions.map(row=>{
      const isIn=Number(row.in)>0, amount=isIn?row.in:row.out;
      const categoryName=row.category.replaceAll('_',' ');
      return `<tr><td><span class="transaction-title" title="${escapeHtml(row.details)}">${escapeHtml(row.details)}</span><span class="transaction-ref">${escapeHtml(row.receipt_no)} · ${escapeHtml(row.status)}</span></td><td>${escapeHtml(row.applicant_id)}</td><td><span class="category-tag">${escapeHtml(categoryName)}${row.uncertain?' · review':''}</span></td><td class="${isIn?'amount-in':'amount-out'}">${isIn?'+':'−'}${Number(amount).toLocaleString('en-KE')}</td><td>${escapeHtml(row.date.slice(5,10))}</td></tr>`;
    }).join(''):'<tr><td colspan="5" class="empty-state">No matching transactions found.</td></tr>';
  } catch(error) { $('#transaction-rows').innerHTML=`<tr><td colspan="5" class="empty-state">${escapeHtml(error.message)}</td></tr>`; }
}
async function openApplicant(id) {
  try {
    const person=await api(`/api/applicants/${encodeURIComponent(id)}`);
    $('#modal-content').innerHTML=`<div class="section-kicker">APPLICANT PROFILE · ${escapeHtml(person.applicant_id)}</div><h2 id="modal-title">${escapeHtml(person.name.replace(' (fictional)',''))}</h2><p class="modal-sub">${escapeHtml(person.business)} · ${escapeHtml(person.product)}</p>
      <div class="modal-score"><strong>${person.score}</strong><span>of 100 · <b class="risk-badge ${riskClass(person.band)}">${escapeHtml(person.band)} risk</b><br>${escapeHtml(person.decision_status)}${person.human_review_required?' · Human review required':''}<br>Indicative amount: ${escapeHtml(recommendation(person))} of ${money(person.requested)}</span></div>
      <div class="modal-stat-grid"><div class="modal-stat"><span>AVERAGE MONTHLY INFLOW</span><strong>${money(person.avg_in)}</strong></div><div class="modal-stat"><span>AVERAGE MONTHLY OUTFLOW</span><strong>${money(person.avg_out)}</strong></div><div class="modal-stat"><span>BETTING SPEND</span><strong>${money(person.betting)}</strong></div><div class="modal-stat"><span>LOAN REPAYMENTS</span><strong>${money(person.repayments)}</strong></div><div class="modal-stat"><span>LOW BALANCE EVENTS</span><strong>${person.low} transactions</strong></div><div class="modal-stat"><span>INCOME RECEIVED</span><strong>${person.income_months} of ${person.months} months</strong></div></div>
      <h3 style="font:700 12px Manrope;margin:19px 0 7px">What shaped this score</h3><ul class="reason-list">${person.reasons.map(reason=>`<li>${escapeHtml(reason)}</li>`).join('')}</ul>
      <div class="modal-actions"><button class="button button-dark" id="draft-email">Prepare email draft</button><button class="button button-outline" id="view-person-transactions">View transactions</button></div>`;
    $('#detail-modal').hidden=false;
    $('#draft-email').addEventListener('click',()=>draftEmail(person));
    $('#view-person-transactions').addEventListener('click',()=>{$('#person-filter').value=person.applicant_id;$('#detail-modal').hidden=true;loadTransactions();location.hash='#transactions';});
  } catch(error) { showToast(error.message); }
}
async function draftEmail(person) {
  const request=window.prompt('What would you like to ask the applicant for?','their last three months of receipts');
  if(request===null||!request.trim())return;
  try {
    const pending=await api('/api/drafts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({applicant_id:person.applicant_id,request,approved:false})});
    const approved=window.confirm(`Approve this exact draft proposal?\nTo: ${pending.proposal.recipient}\nSubject: ${pending.proposal.subject}\n\n${pending.proposal.body}\n\nDestination: ${pending.proposal.destination}\nIt will not be sent.`);
    if(!approved){
      await api('/api/drafts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({applicant_id:person.applicant_id,request,approved:false,approval_token:pending.approval_token})});
      return;
    }
    const result=await api('/api/drafts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({applicant_id:person.applicant_id,request,approved:true,approval_token:pending.approval_token})});
    $('#detail-modal').hidden=true;showToast(`Draft saved to ${result.file} · not sent`);
  }
  catch(error){showToast(error.message);}
}
async function sendAssistant(message) {
  if(!message.trim())return;
  const transcript=$('#assistant-response'); transcript.hidden=false;
  const turn=document.createElement('article'); turn.className='assistant-turn';
  const userMessage=document.createElement('div'); userMessage.className='assistant-user-bubble'; userMessage.textContent=message;
  const response=document.createElement('div'); response.className='assistant-response'; response.setAttribute('aria-label','Sauti response'); response.textContent='Checking that for you…';
  turn.append(userMessage,response); transcript.append(turn); turn.scrollIntoView({block:'nearest',behavior:'smooth'});
  try {
    const data=await api('/api/assistant',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message,session_id:assistantSession})});
    if(data.session_ended){
      transcript.replaceChildren();
      const ended=document.createElement('div'); ended.className='assistant-response assistant-session-ended'; ended.textContent=data.reply;
      transcript.append(ended); transcript.hidden=false;
      assistantSession=crypto.randomUUID(); sessionStorage.setItem('sautiAssistantSession',assistantSession);
      $('#assistant-form').scrollIntoView({block:'nearest',behavior:'smooth'});
      return;
    }
    renderAssistantResponse(response,data);
    $('#assistant-form').scrollIntoView({block:'nearest',behavior:'smooth'});
  }
  catch(error){response.textContent=error.message;}
}
function renderAssistantResponse(response,data) {
  const action=data.pending_action;
  if(!action){
    const choices=(data.choices||[]).map(choice=>`<button class="suggestion assistant-choice" data-choice="${escapeHtml(choice)}">${escapeHtml(choice)}</button>`).join('');
    response.innerHTML=`<div>${escapeHtml(data.reply)}</div>${choices?`<div class="assistant-choice-list">${choices}</div>`:''}`;
    return;
  }
  let summary='';
  if(action.kind==='email') summary=`<div class="action-detail"><strong>Email draft for ${escapeHtml(action.recipient)}</strong><span>Request: ${escapeHtml(action.request)}</span><span>Subject: ${escapeHtml(action.subject)}</span><div style="white-space:pre-wrap;font-size:9px">${escapeHtml(action.body)}</div><span>Destination: ${escapeHtml(action.destination)} · will not be sent</span></div>`;
  if(action.kind==='calendar') {
    const [date,startTime]=action.start.split('T'),endTime=action.end.split('T')[1];
    const dateLabel=new Date(`${date}T12:00:00Z`).toLocaleDateString('en-KE',{weekday:'short',day:'numeric',month:'short',year:'numeric',timeZone:'UTC'});
    const timeLabel=`${startTime}–${endTime} EAT`;
    summary=`<div class="action-detail"><strong>${escapeHtml(action.operation)}: ${escapeHtml(action.title)}</strong><span>${escapeHtml(dateLabel)} · ${escapeHtml(timeLabel)}</span><span>Local calendar only</span></div>`;
  }
  response.innerHTML=`<div>${escapeHtml(data.reply)}</div>${summary}<div class="assistant-action-buttons"><button class="button button-dark assistant-approve" data-kind="${escapeHtml(action.kind)}" data-token="${escapeHtml(action.token)}">${action.kind==='email'?'Approve & save draft':'Approve calendar change'}</button><button class="button button-outline assistant-cancel" data-kind="${escapeHtml(action.kind)}" data-token="${escapeHtml(action.token)}">Cancel</button></div>`;
}
async function resolveAssistantAction(button,approved) {
  const response=button.closest('.assistant-turn')?.querySelector('.assistant-response')||$('#assistant-response');
  button.disabled=true;
  try {
    const data=await api('/api/assistant/approve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:button.dataset.token,approved})});
    response.textContent=data.reply;
  } catch(error) {response.textContent=error.message;}
}
$('#assistant-response').addEventListener('click',event=>{
  const choice=event.target.closest('.assistant-choice');
  if(choice){sendAssistant(choice.dataset.choice);return;}
  const button=event.target.closest('.assistant-approve,.assistant-cancel');
  if(button)resolveAssistantAction(button,button.classList.contains('assistant-approve'));
});
$('#assistant-form').addEventListener('submit',event=>{event.preventDefault();const input=$('#assistant-input');sendAssistant(input.value);input.value='';});
document.querySelectorAll('.suggestion').forEach(button=>button.addEventListener('click',()=>sendAssistant(button.dataset.prompt)));
$('#transaction-search').addEventListener('input',()=>{clearTimeout(window.searchDelay);window.searchDelay=setTimeout(loadTransactions,180);});
$('#category-filter').addEventListener('change',loadTransactions);$('#person-filter').addEventListener('change',loadTransactions);
$('#review-button').addEventListener('click',()=>location.hash='#applicants');
document.querySelectorAll('[data-close]').forEach(button=>button.addEventListener('click',()=>$('#detail-modal').hidden=true));
$('#detail-modal').addEventListener('click',event=>{if(event.target.id==='detail-modal')event.target.hidden=true;});
document.addEventListener('keydown',event=>{if(event.key==='Escape')$('#detail-modal').hidden=true;});
Promise.all([loadDashboard(),loadTransactions()]).catch(error=>{showToast(`Unable to load workspace: ${error.message}`);$('#applicant-list').innerHTML=`<div class="loading-card">${escapeHtml(error.message)}. Start the FastAPI server and refresh.</div>`;});
