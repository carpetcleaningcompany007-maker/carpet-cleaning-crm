document.getElementById('add-protection')?.addEventListener('click', () => {
  const input = [...document.querySelectorAll('input[name="description"]')].find(el => !el.value.trim());
  if (!input) { window.alert('All service lines are in use. Clear a line to add protection.'); return; }
  input.value = 'Optional carpet and upholstery protection';
  input.closest('.document-line').querySelector('input[name="unit_price"]').focus();
});
