for (const [groupIndex, group] of document.querySelectorAll('.platform-tabs').entries()) {
  const sections = [...group.querySelectorAll(':scope > details')];
  if (sections.length < 2) continue;

  const tabList = document.createElement('div');
  tabList.setAttribute('role', 'tablist');
  tabList.setAttribute('aria-label', group.getAttribute('aria-label'));
  group.prepend(tabList);

  const panels = [];
  const tabs = sections.map((section, index) => {
    const summary = section.querySelector('summary');
    const id = `platform-${groupIndex}-${index}`;
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.id = `${id}-tab`;
    tab.textContent = summary.textContent.trim();
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', id);
    tabList.append(tab);

    const panel = document.createElement('div');
    panel.id = id;
    panel.tabIndex = 0;
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', tab.id);
    summary.remove();
    panel.append(...section.childNodes);
    section.replaceWith(panel);
    panels.push(panel);
    return tab;
  });

  function select(index, focus = false) {
    tabs.forEach((tab, current) => {
      const active = current === index;
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      panels[current].hidden = !active;
    });
    if (focus) tabs[index].focus();
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => select(index));
    tab.addEventListener('keydown', (event) => {
      let target;
      switch (event.key) {
        case 'ArrowLeft': target = (index + tabs.length - 1) % tabs.length; break;
        case 'ArrowRight': target = (index + 1) % tabs.length; break;
        case 'Home': target = 0; break;
        case 'End': target = tabs.length - 1; break;
        default: return;
      }
      event.preventDefault();
      select(target, true);
    });
  });

  select(0);
}
