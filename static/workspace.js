(() => {
  'use strict';
  const sidebar = document.getElementById('sidebar');
  const menu = document.getElementById('menu-button');
  function closeMenu() { sidebar?.classList.remove('open'); menu?.setAttribute('aria-expanded','false'); }
  menu?.addEventListener('click', () => { const open = sidebar.classList.toggle('open'); menu.setAttribute('aria-expanded',String(open)); });
  document.getElementById('sidebar-scrim')?.addEventListener('click',closeMenu);
  document.addEventListener('keydown', event => {
    if(event.key === 'Escape') closeMenu();
    if((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && !event.target.matches('input,textarea,select,[contenteditable="true"]')) {
      event.preventDefault(); location.assign(document.getElementById('search-trigger').href);
    }
  });
  document.querySelectorAll('[data-dismiss-notice]').forEach(button => button.addEventListener('click',() => button.closest('p').remove()));
  const host = document.getElementById('workspace-enquiries');
  if(!host) return;
  const panel = document.getElementById('workspace-attention');
  const noMatches = document.getElementById('workspace-no-matches');
  const notice = document.getElementById('workspace-live-notice');
  let activeFilter = 'all';
  let busy = false;
  let latest = Number(host.querySelector('[data-latest-enquiry]')?.dataset.latestEnquiry || 0);
  function filter() {
    let shown = 0;
    panel.querySelectorAll('[data-enquiry-kind]').forEach(row => {
      row.hidden = activeFilter !== 'all' && row.dataset.enquiryKind !== activeFilter;
      if(!row.hidden) shown++;
    });
    noMatches.hidden = shown > 0;
    const total = Number(host.querySelector('[data-visible-enquiries]')?.dataset.visibleEnquiries || 0) + panel.querySelectorAll('[data-enquiry-kind="quotes"]').length;
    document.getElementById('workspace-task-count').textContent = activeFilter === 'all' ? total : shown;
  }
  panel.querySelectorAll('[data-task-filter]').forEach(button => button.addEventListener('click',() => {
    activeFilter = button.dataset.taskFilter;
    panel.querySelectorAll('[data-task-filter]').forEach(item => { const selected=item===button; item.classList.toggle('selected',selected);item.setAttribute('aria-pressed',String(selected)); });
    filter();
  }));
  async function refresh() {
    if(busy || document.hidden || host.contains(document.activeElement)) return;
    busy = true;
    try {
      const response = await fetch(host.dataset.refreshUrl,{credentials:'same-origin',cache:'no-store'});
      if(!response.ok || response.redirected) return;
      const html = await response.text();
      const doc = new DOMParser().parseFromString(html,'text/html');
      if(!doc.querySelector('[data-enquiry-total]')) throw new Error('Unexpected enquiry response');
      const next = Number(doc.querySelector('[data-latest-enquiry]')?.dataset.latestEnquiry || 0);
      host.replaceChildren(...doc.body.childNodes);
      if(next > latest) notice.textContent = 'A new customer enquiry has arrived.';
      else notice.textContent = '';
      latest = Math.max(latest,next);
      filter();
    } catch { notice.textContent = 'Enquiry updates could not refresh. Reload to check the latest status.'; }
    finally { busy=false; }
  }
  filter();
  setInterval(refresh,15000);
  document.addEventListener('visibilitychange',() => {if(!document.hidden)refresh();});
})();
