// craftsman shell — preserved across projection
console.debug("language-x web client shell");
/* @lx:owned CheckoutCard */
function lx_CheckoutCard() {
  const root = document.querySelector('[data-lx-view="CheckoutCard"]');
  if (!root) return;
  const onTapByAction = {"SubmitButton": "execute(Checkout)"};
  const errorCodes = ["INSUFFICIENT_STOCK"];
  root.addEventListener('click', (ev) => {
    const btn = ev.target.closest('[data-lx-action]');
    if (!btn || !root.contains(btn)) return;
    const action = btn.getAttribute('data-lx-action');
    const inputs = {};
    root.querySelectorAll('[data-lx-input]').forEach((label) => {
      const key = label.getAttribute('data-lx-input');
      const input = label.querySelector('input');
      if (key && input) inputs[key] = input.value;
    });
    const onTap = onTapByAction[action] || null;
    console.info('lx:action', { view: "CheckoutCard", action, inputs, onTap });
    
    // Reset errors
    errorCodes.forEach((code) => {
      const el = root.querySelector('[data-lx-error="' + code + '"]');
      if (el) el.hidden = true;
    });

    const qty = parseInt(inputs['QuantitySelector'] || '1', 10);
    if (qty > 10) {
      const errEl = root.querySelector('[data-lx-error="INSUFFICIENT_STOCK"]');
      if (errEl) errEl.hidden = false;
    } else {
      btn.innerText = "✓ Order Placed!";
      btn.style.background = "linear-gradient(135deg, #10b981 0%, #059669 100%)";
      setTimeout(() => {
        btn.innerText = "Complete Purchase";
        btn.style.background = "";
      }, 2500);
    }
  });
}
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', lx_CheckoutCard);
} else {
  lx_CheckoutCard();
}
/* @lx:end */
