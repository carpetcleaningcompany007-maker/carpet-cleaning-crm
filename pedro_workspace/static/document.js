document.getElementById('print-document')?.addEventListener('click', () => window.print());
document.querySelectorAll('[data-confirm-delete]').forEach(form => {
  form.addEventListener('submit', event => {
    const sent = form.dataset.sent === 'yes';
    const detail = sent ? ' If it has already been sent, the customer will still have their copy.' : '';
    const totals = sent && form.dataset.kind === 'invoice' ? ' It will be removed from performance totals until restored.' : '';
    if (!window.confirm(`Delete this ${form.dataset.kind}? You can restore it later.${detail}${totals}`)) event.preventDefault();
  });
});
