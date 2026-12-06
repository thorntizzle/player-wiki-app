(() => {
  const reader = document.querySelector("[data-play-npc-statblock]");
  if (!reader) return;
  const body = reader.querySelector("[data-play-npc-body]");
  const outline = reader.querySelector("[data-play-npc-outline]");
  const headings = Array.from(body.querySelectorAll("h1, h2, h3, h4, h5, h6"))
    .filter(heading => heading.textContent.trim());
  if (!headings.length) return;
  const rank = headings.reduce((lowest, heading) => Math.min(lowest, Number(heading.tagName[1])), 6);
  const sections = headings.filter(heading => Number(heading.tagName[1]) === rank);
  if (sections.length < 2) return;

  const links = document.createElement("ul");
  for (const [index, section] of sections.entries()) {
    if (!section.id) {
      let id = `npc-statblock-section-${index + 1}`;
      while (document.getElementById(id)) id += "-section";
      section.id = id;
    }
    section.tabIndex = -1;
    const link = document.createElement("a");
    link.href = `#${encodeURIComponent(section.id)}`;
    link.textContent = section.textContent.trim();
    const item = document.createElement("li");
    item.append(link);
    links.append(item);
  }
  outline.append(links);
  outline.hidden = false;
})();
