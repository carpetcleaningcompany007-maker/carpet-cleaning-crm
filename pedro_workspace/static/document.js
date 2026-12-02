document.getElementById('print-document')?.addEventListener('click', () => window.print());
document.querySelectorAll('[data-confirm-delete]').forEach(form => {
  form.addEventListener('submit', event => {
    const sent = form.dataset.sent === 'yes';
    const detail = sent ? ' If it has already been sent, the customer will still have their copy.' : '';
    const totals = form.dataset.kind === 'invoice' ? ' Recorded payments remain in income unless removed separately.' : '';
    if (!window.confirm(`Delete this ${form.dataset.kind}? You can restore it later.${detail}${totals}`)) event.preventDefault();
  });
});
