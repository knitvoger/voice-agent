import { validateCatalog } from "./catalog.mjs";

const grid = document.querySelector("#demo-grid");

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

const icons = {
  "stt": "\uD83C\uDFA7",
  "cost-lab": "\uD83D\uDCCA",
  "azure-realtime": "\uD83C\uDF99\uFE0F",
  "hd-voice": "\u2728",
  "avatar": "\uD83C\uDFAC",
};

function renderCard(demo) {
  const card = element("article", "demo-card", "");
  card.dataset.status = demo.status;
  card.dataset.demo = demo.id;
  const titleId = `demo-${demo.id}`;
  card.setAttribute("aria-labelledby", titleId);
  const top = element("div", "card-top", "");
  const badgeGroup = element("div", "card-badge-group", "");
  const icon = element("span", "card-icon", icons[demo.id] || "\uD83D\uDD0A");
  icon.setAttribute("aria-hidden", "true");
  badgeGroup.append(icon, element("span", "category", demo.category));
  top.append(
    badgeGroup,
    element("span", "status", demo.status === "ready" ? "Available now" : "Coming soon"),
  );
  const title = element("h3", "", demo.title);
  title.id = titleId;
  card.append(top, title, element("p", "", demo.description), element("span", "card-note", demo.note));
  if (demo.status === "ready") {
    const link = element("a", "card-link", demo.action);
    link.href = demo.href;
    const arrow = element("span", "", "\u2192");
    arrow.setAttribute("aria-hidden", "true");
    link.append(arrow);
    card.append(link);
  } else {
    card.append(element("span", "card-pending", "Watch this space"));
  }
  return card;
}

try {
  const response = await fetch(new URL("./demos.json", import.meta.url));
  if (!response.ok) throw new Error(`Catalog request failed: HTTP ${response.status}`);
  const catalog = validateCatalog(await response.json());
  grid.replaceChildren(...catalog.map(renderCard));
  document.querySelector("#direct-links").hidden = true;
} catch (error) {
  console.error("Unable to load demo catalog:", error);
  const message = document.querySelector("#catalog-error");
  message.textContent = "The demo catalog could not load. Reload the page or use the direct links below.";
  message.hidden = false;
} finally {
  grid.setAttribute("aria-busy", "false");
}
