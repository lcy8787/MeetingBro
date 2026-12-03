
(() => {
  const all = () => [...document.querySelectorAll('[data-expandable]')];
  document.querySelector('[data-expand]').addEventListener('click', () => all().forEach(x => x.open = true));
  document.querySelector('[data-collapse]').addEventListener('click', () => all().forEach(x => x.open = false));
  document.querySelector('[data-print]').addEventListener('click', () => window.print());
  let before = [];
  window.addEventListener('beforeprint', () => { before = all().map(x => x.open); all().forEach(x => x.open = true); });
  window.addEventListener('afterprint', () => { all().forEach((x, i) => x.open = before[i] ?? false); });
  document.querySelectorAll('[data-lesson]').forEach(lesson => {
    const tablist = lesson.querySelector('[data-lesson-tabs]');
    if (tablist) {
      const tabs = [...tablist.querySelectorAll('[role="tab"]')];
      const panels = tabs.map(tab => document.getElementById(tab.getAttribute('aria-controls')));
      const selectTab = (next, focus = false) => {
        tabs.forEach((tab, i) => {
          const selected = next === i;
          tab.setAttribute('aria-selected', String(selected));
          tab.tabIndex = selected ? 0 : -1;
          panels[i].hidden = !selected;
        });
        if (focus) tabs[next].focus();
      };
      tabs.forEach((tab, i) => {
        panels[i].setAttribute('role', 'tabpanel');
        panels[i].setAttribute('aria-labelledby', tab.id);
        panels[i].tabIndex = 0;
        tab.addEventListener('click', () => selectTab(i));
        tab.addEventListener('keydown', event => {
          const next = {
            ArrowLeft: (i - 1 + tabs.length) % tabs.length,
            ArrowRight: (i + 1) % tabs.length,
            Home: 0,
            End: tabs.length - 1,
          }[event.key];
          if (next === undefined) return;
          event.preventDefault();
          selectTab(next, true);
        });
      });
      selectTab(0);
      tablist.hidden = false;
    }
    if (lesson.hasAttribute('data-layered-example')) {
      const controls = lesson.querySelector('[data-layer-controls]');
      const buttons = [...lesson.querySelectorAll('[data-layer-choice]')];
      const words = [...lesson.querySelectorAll('[data-word-layer]')];
      const notes = [...lesson.querySelectorAll('[data-layer-note]')];
      const selectLayer = selected => {
        buttons.forEach((button, index) => button.setAttribute('aria-pressed', String(index === selected)));
        words.forEach(word => {
          const first = word.dataset.wordLayer;
          const active = first !== '' && Number(first) <= selected;
          word.classList.toggle('lesson-word-active', active);
          word.classList.toggle('lesson-word-dim', first !== '' && !active);
        });
        notes.forEach(note => { note.hidden = Number(note.dataset.layerNote) !== selected; });
      };
      buttons.forEach((button, index) => button.addEventListener('click', () => selectLayer(index)));
      selectLayer(0);
      if (controls) controls.hidden = false;
    }
  });
  const key = document.querySelector('main').dataset.reportKey;
  document.querySelectorAll('[data-action]').forEach(input => {
    const id = key + ':' + input.dataset.action;
    try { const saved = localStorage.getItem(id); if (saved !== null) input.checked = saved === 'true'; } catch (_) {}
    input.addEventListener('change', () => { try { localStorage.setItem(id, String(input.checked)); } catch (_) {} });
  });
  const sendHeight = () => { if (parent !== window) parent.postMessage({type:'meetingbro-report-height', height:Math.ceil(document.querySelector('main').getBoundingClientRect().height) + 48}, '*'); };
  new ResizeObserver(sendHeight).observe(document.querySelector('main'));
  sendHeight();
})();
