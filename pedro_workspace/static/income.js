document.querySelectorAll('[data-income-remove]').forEach(form => {
  form.addEventListener('submit', event => {
    if (!window.confirm('Remove this payment from the income figures? If a receipt has been sent, the customer still has their copy.')) event.preventDefault();
  });
});
