const money = amount => `KES ${Number(amount || 0).toLocaleString('en-KE')}`;
const safe = value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const profileSelect = document.querySelector('#profile-select');
const queryApplicant = new URLSearchParams(location.search).get('applicant');
if (['A-101','A-102','A-103'].includes(queryApplicant)) profileSelect.value = queryApplicant;

async function loadProgress(applicantId) {
  try {
    const response = await fetch(`/api/customer/${encodeURIComponent(applicantId)}/progress`);
    const progress = await response.json();
    if (!response.ok) throw new Error(progress.detail || 'We could not load your application right now.');
    document.querySelector('#customer-name').textContent = progress.name.split(' ')[0];
    document.querySelector('#application-ref').textContent = `REFERENCE ${progress.applicant_id}`;
    document.querySelector('#application-status').textContent = progress.status;
    document.querySelector('#next-step').textContent = progress.next_step;
    document.querySelector('#completed-count').textContent = progress.completed_steps;
    document.querySelector('#total-count').textContent = progress.total_steps;
    document.querySelector('#progress-fill').style.width = `${progress.progress_percent}%`;
    document.querySelector('#loan-product').textContent = progress.product;
    document.querySelector('#customer-business').textContent = progress.business;
    document.querySelector('#loan-amount').textContent = money(progress.requested);
    document.querySelector('#detail-ref').textContent = progress.applicant_id;
    document.querySelector('#statement-period').textContent = progress.statement_period;
    document.querySelector('#transaction-total').textContent = `${progress.statement_transactions.toLocaleString()} transactions`;
    document.querySelector('#timeline').innerHTML = progress.steps.map((step, index) => {
      const state = safe(step.state);
      const marker = state === 'complete' ? '✓' : state === 'current' ? '•' : String(index + 1).padStart(2, '0');
      const label = state === 'complete' ? 'Complete' : state === 'current' ? 'In progress' : 'Coming up';
      return `<article class="timeline-item ${state}"><span class="step-marker" aria-hidden="true">${marker}</span><div class="timeline-copy"><strong>${safe(step.title)}</strong><p>${safe(step.detail)}</p></div><span class="step-state">${label}</span></article>`;
    }).join('');
  } catch (error) {
    document.querySelector('#customer-name').textContent = 'there';
    document.querySelector('#next-step').innerHTML = `<span class="portal-error">${safe(error.message)}</span>`;
  }
}

profileSelect.addEventListener('change', () => {
  const applicantId = profileSelect.value;
  history.replaceState(null, '', `/customer?applicant=${encodeURIComponent(applicantId)}`);
  loadProgress(applicantId);
});

loadProgress(profileSelect.value);
