document.querySelectorAll('.email-message-frame').forEach((frame) => {
  const resize = () => {
    try {
      const doc = frame.contentDocument;
      if (doc && doc.documentElement) frame.style.height = `${Math.max(500, doc.documentElement.scrollHeight + 12)}px`;
    } catch (_) { /* The preview remains scrollable if the browser restricts access. */ }
  };
  frame.addEventListener('load', () => {
    resize();
    try { frame.contentDocument.querySelectorAll('img').forEach((img) => img.addEventListener('load', resize)); } catch (_) {}
  });
  window.addEventListener('resize', resize);
});

// Customer email link update 2026-12-02
